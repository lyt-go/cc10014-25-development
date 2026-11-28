"""竣工备案缺件 / 补件联动测试。

覆盖：按报告查缺件、补件工作台、档案入库核销锚点、转交后重复提交、
同名另一期报告不互相核销、备案在途遇到迟到附件时的回执与待办。
"""
from __future__ import annotations

import threading

import pytest

from app.services import filing
from app.services.archive_mgmt import ArchiveMgmtService
from app.services.completion_summary import CompletionSummaryService
from app.store import store


@pytest.fixture(autouse=True)
def reset_store():
    store._idempotent_log.clear()
    store._resource_locks.clear()
    store._sequences.clear()
    from app.seed import SEED_ROWS
    for name in list(store._tables.keys()):
        if name in SEED_ROWS:
            store._tables[name] = [dict(row) for row in SEED_ROWS[name]]
        else:
            store._tables[name] = []
    yield


completion = CompletionSummaryService()
archive = ArchiveMgmtService()


def report_two() -> dict:
    return store.find("completion_summary", 2)


def requirement(report_id: int, name: str) -> dict:
    filing.ensure_requirements(store.find("completion_summary", report_id))
    for row in filing.requirements_for(report_id):
        if row.get("附件名称") == name:
            return row
    raise AssertionError(f"报告{report_id}没有附件要求{name}")


def add_archived(archive_name: str, **linkage) -> dict:
    entry, missing = archive.create_entry({
        "档案名称": archive_name,
        "档案类别": linkage.pop("档案类别", "备案补件"),
        "形成日期": "2026-11-01",
        "归档人": linkage.pop("归档人", "李档案"),
        **linkage,
    })
    assert missing == []
    updated, message = archive.run_action(entry["id"], "归档入库")
    assert updated is not None, message
    return store.find("archive_mgmt", entry["id"])


# ── 1. 按报告查缺件 ──
def test_shortage_view_lists_two_of_three_archived():
    view = filing.filing_view(report_two())
    assert view["required_count"] == 3
    assert view["archived_count"] == 2
    assert view["missing_count"] == 1
    assert [row["附件名称"] for row in view["missing"]] == ["竣工图"]
    assert view["complete"] is False


def test_report_without_linkage_gets_default_three_requirements():
    report, _ = completion.create_entry({
        "修缮项目": "钟楼修缮", "开工日期": "2026-01-01", "竣工日期": "2026-06-01",
    })
    reqs = filing.ensure_requirements(report)
    assert {row["附件类型"] for row in reqs} == {"验收报告", "施工日志", "竣工图"}


# ── 2. 执行备案：回执记录核对了哪些、还缺哪些 ──
def test_execute_filing_receipt_lists_checked_and_missing():
    receipt, message = filing.execute_filing(report_two())
    assert receipt["结论"] == "待补充"
    assert receipt["核对数"] == 3
    assert receipt["入库数"] == 2
    assert [gap["附件名称"] for gap in receipt["缺件"]] == ["竣工图"]
    assert report_two()["status"] == "待补充"
    assert "竣工图" in report_two()["备案待办"]
    assert "核对了2份档案" in message or "待补充1份附件" in message


def test_filing_action_path_returns_receipt_number():
    entry, message = completion.run_action(2, "执行备案")
    assert entry is not None, message
    assert entry["status"] == "待补充"
    assert entry["备案回执号"].startswith("BA-")
    assert entry["备案缺件"] == "竣工图"


def test_filing_on_draft_report_rejected():
    entry, message = completion.run_action(1, "执行备案")
    assert entry is None
    assert "提交" in message


# ── 3. 补件工作台：发起、转交、提交 ──
def test_open_supplement_creates_ticket_per_missing_attachment():
    entry, message = completion.run_action(2, "发起补件", {"档案员": "王档案"})
    assert entry is not None, message
    tickets = filing.tickets_for(2)
    assert len(tickets) == 1
    assert tickets[0]["附件名称"] == "竣工图"
    assert tickets[0]["档案员"] == "王档案"
    assert tickets[0]["status"] == filing.TICKET_PENDING


def test_transfer_ticket_to_another_archivist():
    completion.run_action(2, "发起补件", {"档案员": "王档案"})
    ticket_no = filing.tickets_for(2)[0]["单号"]
    entry, message = completion.run_action(
        2, "转交补件", {"ticket_no": ticket_no, "档案员": "赵档案"}
    )
    assert entry is not None, message
    ticket = filing.tickets_for(2)[0]
    assert ticket["档案员"] == "赵档案"
    assert ticket["转交记录"][0]["原档案员"] == "王档案"


def test_submit_supplement_archives_and_settles_requirement():
    completion.run_action(2, "执行备案")
    ticket = filing.tickets_for(2)[0]
    updated, message = filing.submit_supplement(ticket, {
        "归档人": "赵档案",
        "档案名称": "竣工报告#2-竣工图",
        "形成日期": "2026-11-20",
    })
    assert updated is not None, message
    assert updated["status"] == filing.TICKET_ARCHIVED
    req = requirement(2, "竣工图")
    assert req["status"] == filing.REQUIREMENT_ARCHIVED
    assert report_two()["备案缺件数"] == 0
    assert "全部附件已入库" in report_two()["备案待办"]
    # 档案入库也建立了正式档案行
    assert any(row.get("补件单号") == ticket["单号"] for row in store.rows("archive_mgmt"))


def test_submit_supplement_then_filing_is_complete():
    completion.run_action(2, "执行备案")
    ticket = filing.tickets_for(2)[0]
    filing.submit_supplement(ticket, {"归档人": "赵档案", "档案名称": "竣工图"})
    entry, message = completion.run_action(2, "执行备案")
    assert entry is not None, message
    assert entry["status"] == "已备案"
    assert entry["备案结论"] == "已备案"
    assert entry["备案回执号"]


# ── 4. 已入库附件只核销它实际对应的缺件 ──
def test_archived_attachment_settles_only_its_own_requirement():
    # 施工日志已经入库，备案缺竣工图；再补一份"施工日志"不应核销竣工图
    filing.ensure_requirements(report_two())
    before = {row["附件名称"]: row["status"] for row in filing.requirements_for(2)}
    add_archived("另一份施工日志", 关联记录="completion_summary:2:施工日志", 关联报告="2", 附件类型="施工日志")
    after = {row["附件名称"]: row["status"] for row in filing.requirements_for(2)}
    assert after["竣工图"] == filing.REQUIREMENT_PENDING
    assert after == {**before}


def test_same_named_report_other_period_keeps_its_own_attachment():
    # 另一期报告报告#9 也要求"竣工图"，但锚点不同
    other, _ = completion.create_entry({
        "修缮项目": "偏殿修缮", "开工日期": "2026-02-01", "竣工日期": "2026-07-01",
    })
    other_req = requirement(int(other["id"]), "竣工图")
    assert other_req["来源记录"] == f"{other['id']}:竣工图"

    # 入库报告#9 的竣工图，不能核销报告#2 的竣工图
    add_archived("偏殿竣工图", 关联记录=f"completion_summary:{other['id']}:竣工图",
                 关联报告=str(other["id"]), 附件类型="竣工图")
    assert requirement(2, "竣工图")["status"] == filing.REQUIREMENT_PENDING
    assert requirement(int(other["id"]), "竣工图")["status"] == filing.REQUIREMENT_ARCHIVED


# ── 5. 转交后重复提交已归档附件，只核销原来那条缺件 ──
def test_resubmit_archived_attachment_after_transfer_only_settles_original():
    completion.run_action(2, "发起补件", {"档案员": "王档案"})
    ticket = filing.tickets_for(2)[0]
    completion.run_action(2, "转交补件", {"ticket_no": ticket["单号"], "档案员": "赵档案"})
    ticket = filing.tickets_for(2)[0]
    # 先正常提交一次，让原缺件被核销
    filing.submit_supplement(ticket, {"归档人": "赵档案", "档案名称": "竣工图-正式版"})
    assert requirement(2, "竣工图")["status"] == filing.REQUIREMENT_ARCHIVED
    completed = {row["附件名称"]: row["status"] for row in filing.requirements_for(2)}

    # 赵档案再提交一次已归档的附件：只增加提交记录，不改变任何缺件
    updated, message = filing.submit_supplement(ticket, {"归档人": "赵档案", "档案名称": "竣工图-重复"})
    assert updated is not None
    assert "只核销原缺件" in message or "重复提交" in message
    after = {row["附件名称"]: row["status"] for row in filing.requirements_for(2)}
    assert after == completed
    assert len(updated["提交记录"]) == 2


def test_late_archive_after_ticket_settled_settles_only_original():
    # 报告#2 的补件单在另一份档案里先入库了，补件单核销后再次提交同一附件
    completion.run_action(2, "执行备案")
    ticket = filing.tickets_for(2)[0]
    req = requirement(2, "竣工图")
    add_archived("竣工图-外部归档", 关联记录="completion_summary:2:竣工图",
                 关联报告="2", 附件类型="竣工图")
    assert req["status"] == filing.REQUIREMENT_ARCHIVED

    # 补件单此时再提交：不会把别的缺件（如验收报告）误核销
    other_before = requirement(2, "验收记录样例1-验收报告")["status"]
    updated, message = filing.submit_supplement(ticket, {"归档人": "赵档案"})
    assert updated is not None
    assert requirement(2, "验收记录样例1-验收报告")["status"] == other_before


# ── 6. 备案在途遇到迟到附件：回执不改写，待办同步，未采纳补件仍可完成 ──
def test_late_archive_during_filing_keeps_receipt_snapshot(monkeypatch):
    """三份必备附件里两份已入库；先模拟提交第三份与执行备案相遇。

    让备案在生成回执的临界区里停住，同时另一线程把第三份附件归档入库。
    结果：本次备案回执只核对当时的两份入库档案 + 一份缺件；迟到的入库
    同步到备案待办，但回执仍是快照。
    """
    entered = threading.Event()
    release = threading.Event()
    real_signature = filing._receipt_signature

    def slow_signature(reqs):
        entered.set()
        assert release.wait(5), "并发测试等待超时"
        return real_signature(reqs)

    monkeypatch.setattr(filing, "_receipt_signature", slow_signature)

    result: dict = {}

    def do_filing():
        result["receipt"], result["message"] = filing.execute_filing(report_two())

    filer = threading.Thread(target=do_filing)
    filer.start()
    assert entered.wait(5), "备案没有进入快照临界区"

    # 备案快照进行中：档案员把第三份（竣工图）补件入库
    submit_result: dict = {}

    def do_submit():
        ticket = filing.tickets_for(2)[0] if filing.tickets_for(2) else None
        # 备案尚未落库前补件单可能还没签发，直接建一张
        if ticket is None:
            req = requirement(2, "竣工图")
            ticket = filing.create_ticket(report_two(), req, 档案员="赵档案")
        submit_result["ticket"], submit_result["message"] = filing.submit_supplement(
            ticket, {"归档人": "赵档案", "档案名称": "竣工报告#2-竣工图"}
        )

    submitter = threading.Thread(target=do_submit)
    submitter.start()
    # 让补件入库线程先到报告锁前排队（它与备案互斥，这正是要验证的串行点）
    threading.Event().wait(0.2)
    release.set()
    filer.join(10)
    submitter.join(20)

    receipt = result["receipt"]
    assert receipt["结论"] == "待补充"
    assert receipt["入库数"] == 2
    assert [gap["附件名称"] for gap in receipt["缺件"]] == ["竣工图"]
    # 报告待办已同步这次迟到的入库
    assert requirement(2, "竣工图")["status"] == filing.REQUIREMENT_ARCHIVED
    assert report_two()["备案缺件数"] == 0
    assert "全部附件已入库" in report_two()["备案待办"]
    # 迟到的补件也不应被这次备案采纳进回执，但仍记在补件列表里可继续完成
    assert receipt["缺件"][0]["补件单号"]
    ticket = submit_result.get("ticket")
    assert ticket is not None
    assert ticket.get("采纳回执", "") == ""


def test_supplement_not_adopted_can_still_be_completed_by_archivist():
    # 备案发生时报告已齐全，老补件单没被采纳（状态保持待补件）→ 档案员仍可提交
    completion.run_action(2, "发起补件", {"档案员": "王档案"})
    ticket = filing.tickets_for(2)[0]
    entry, message = completion.run_action(2, "执行备案")
    # 此时竣工图还缺 → 备案待补充，补件单仍待补件
    assert entry["status"] == "待补充"
    assert filing.tickets_for(2)[0]["status"] == filing.TICKET_PENDING

    # 档案员补上竣工图后，本次备案没有采纳它，但补件列表可以继续完成
    updated, message = filing.submit_supplement(ticket, {"归档人": "王档案", "档案名称": "竣工图"})
    assert updated is not None, message
    assert updated["status"] == filing.TICKET_ARCHIVED


def test_filing_reuses_receipt_when_requirements_unchanged():
    first, _ = completion.run_action(2, "执行备案")
    second, message = completion.run_action(2, "执行备案")
    assert second["备案回执号"] == first["备案回执号"]
    assert "沿用回执" in message


# ── 7. 档案归档入库直接核销（走档案模块自身动作） ──
def test_archive_intake_settles_requirement_and_ticket():
    completion.run_action(2, "执行备案")
    ticket = filing.tickets_for(2)[0]
    add_archived(
        "竣工报告#2-竣工图",
        关联记录="completion_summary:2:竣工图",
        关联报告="2",
        附件类型="竣工图",
        补件单号=ticket["单号"],
    )
    assert requirement(2, "竣工图")["status"] == filing.REQUIREMENT_ARCHIVED
    assert filing.tickets_for(2)[0]["status"] == filing.TICKET_ARCHIVED
    assert report_two()["备案缺件数"] == 0


# ── 8. 内部工作表不出现在通用模块概览 ──
def test_internal_tables_hidden_from_overview():
    completion.run_action(2, "执行备案")
    names = store.module_names()
    for internal in ("filing_requirement", "supplement_ticket", "filing_receipt"):
        assert internal not in names
    assert len(names) == 18
