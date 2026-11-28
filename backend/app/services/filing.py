"""备案缺件与补件联动。

竣工报告在提交时按项目建立「必备附件」要求；档案归档入库时按附件实际对应的
来源记录核销缺件（只按锚点，不按附件名称，避免同名报告互相顶替）。
执行备案时对全部附件要求取一次快照，生成不可回写的备案回执：回执记录本次
核对了哪些档案、还缺哪些；后续迟到附件只同步到报告的备案待办，不改历史回执。

三张内部工作表：
- filing_requirement  报告附件要求（每份报告 + 来源记录唯一）
- supplement_ticket   补件单（可转交档案员，受理后回写入库结果）
- filing_receipt      备案回执（快照，只增不改）
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from app.store import store

REQUIREMENT_TABLE = "filing_requirement"
TICKET_TABLE = "supplement_ticket"
RECEIPT_TABLE = "filing_receipt"

REQUIREMENT_PENDING = "待归档"
REQUIREMENT_ARCHIVED = "已入库"

TICKET_PENDING = "待补件"
TICKET_ARCHIVED = "已入库"
TICKET_SETTLED = "已核销"
TICKET_WITHDRAWN = "已撤回"

# 每份竣工报告必备的三份附件：验收报告（按关联验收逐份）、施工日志、竣工图。
# 来源锚点带报告号/验收记录号，同名的另一期报告不会互相核销。
STANDARD_ATTACHMENTS: list[tuple[str, str]] = [
    ("施工日志", "施工日志"),
    ("竣工图", "竣工图"),
]
ACCEPTANCE_ATTACHMENT_TYPE = "验收报告"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _next_id(table: str) -> int:
    rows = store.rows(table)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def filing_lock_key(report_id: int) -> str:
    return f"filing:completion_summary:{int(report_id)}"


@contextmanager
def filing_lock(report_id: int) -> Iterator[bool]:
    """按报告串行化「执行备案」和「补件入库」，保证快照不读到半截状态。"""
    key = filing_lock_key(report_id)
    acquired = store.acquire_resource(key, wait_timeout=15.0)
    try:
        yield acquired
    finally:
        if acquired:
            store.release_resource(key)


# ── 报告附件要求 ──
def requirements_for(report_id: int) -> list[dict[str, Any]]:
    rows = [
        row for row in store.rows(REQUIREMENT_TABLE)
        if int(row.get("report_id", 0)) == int(report_id)
    ]
    return sorted(rows, key=lambda row: int(row.get("id", 0)))


def _anchor(source_module: str, source_record: Any) -> tuple[str, str]:
    return (str(source_module or "").strip(), str(source_record or "").strip())


def add_requirement(
    report_id: int,
    *,
    附件名称: str,
    附件类型: str = "",
    来源模块: str = "completion_summary",
    来源记录: Any = "",
    必备: bool = True,
) -> dict[str, Any]:
    """登记一条附件要求；同一报告内按 (来源模块, 来源记录) 去重。"""
    name = str(附件名称 or "").strip()
    module = str(来源模块 or "completion_summary").strip()
    record = str(来源记录 or "").strip() or f"{int(report_id)}:{name}"
    for row in requirements_for(report_id):
        if _anchor(row.get("来源模块", ""), row.get("来源记录", "")) == (module, record):
            return row
    row = {
        "id": _next_id(REQUIREMENT_TABLE),
        "report_id": int(report_id),
        "附件名称": name,
        "附件类型": str(附件类型 or name),
        "来源模块": module,
        "来源记录": record,
        "必备": bool(必备),
        "status": REQUIREMENT_PENDING,
        "archive_id": None,
        "档案名称": "",
        "补件单号": "",
        "入库批次": None,
        "入库时间": "",
    }
    store.rows(REQUIREMENT_TABLE).append(row)
    return row


def _linked_acceptance_ids(report: dict[str, Any]) -> list[int]:
    raw = report.get("关联验收", "")
    if isinstance(raw, (list, tuple)):
        tokens = list(raw)
    else:
        tokens = str(raw or "").replace("，", ",").replace("、", ",").split(",")
    ids: list[int] = []
    for token in tokens:
        text = str(token).strip()
        if text.isdigit() and int(text) not in ids:
            ids.append(int(text))
    return ids


def ensure_requirements(report: dict[str, Any]) -> list[dict[str, Any]]:
    """报告首次进入备案链路时补齐附件要求。

    验收报告按报告的「关联验收」逐份建立（每份验收报告各自一套必备附件）；
    另有施工日志、竣工图两份全覆盖附件。验收附件在建立要求时即按关联档案回填
    入库状态——只认锚点，同名报告的另一期附件不会被算作已入库。
    """
    report_id = int(report.get("id", 0))
    existing = requirements_for(report_id)
    if not existing:
        linked = _linked_acceptance_ids(report)
        if linked:
            for acc_id in linked:
                acc = store.find("acceptance_record", acc_id)
                process = str((acc or {}).get("验收工序") or "").strip()
                name = f"{process}-验收报告" if process else f"验收报告#{acc_id}"
                add_requirement(
                    report_id,
                    附件名称=name,
                    附件类型=ACCEPTANCE_ATTACHMENT_TYPE,
                    来源模块="acceptance_record",
                    来源记录=str(acc_id),
                )
        else:
            # 未关联具体验收时，验收报告按报告本身作为一份必备附件。
            add_requirement(
                report_id,
                附件名称="验收报告",
                附件类型=ACCEPTANCE_ATTACHMENT_TYPE,
                来源模块="completion_summary",
                来源记录=f"{report_id}:{ACCEPTANCE_ATTACHMENT_TYPE}",
            )
        for 类型, 名称 in STANDARD_ATTACHMENTS:
            add_requirement(
                report_id,
                附件名称=名称,
                附件类型=类型,
                来源模块="completion_summary",
                来源记录=f"{report_id}:{类型}",
            )
        for row in requirements_for(report_id):
            if row.get("status") == REQUIREMENT_ARCHIVED:
                continue
            archive = find_archived_for_requirement(row)
            if archive is not None:
                _bind_requirement(row, archive)
    return requirements_for(report_id)


def find_archived_for_requirement(requirement: dict[str, Any]) -> dict[str, Any] | None:
    """找到已经入库、且锚点正好对应这条附件要求的档案。"""
    anchor = _anchor(requirement.get("来源模块", ""), requirement.get("来源记录", ""))
    report_id = int(requirement.get("report_id", 0))
    for archive in store.rows("archive_mgmt"):
        if archive.get("status") != "已入库":
            continue
        if parse_anchor(archive) != anchor:
            continue
        linked_report = _report_filter(archive)
        if linked_report is not None and linked_report != report_id:
            continue
        return archive
    return None


def _bind_requirement(requirement: dict[str, Any], archive: dict[str, Any]) -> None:
    requirement["status"] = REQUIREMENT_ARCHIVED
    requirement["archive_id"] = archive.get("id")
    requirement["档案名称"] = archive.get("档案名称", "")
    requirement["入库批次"] = archive.get("入库批次")
    requirement["入库时间"] = requirement.get("入库时间") or now_text()


def missing_requirements(report_id: int) -> list[dict[str, Any]]:
    return [row for row in requirements_for(report_id) if row.get("status") != REQUIREMENT_ARCHIVED]


# ── 补件单 ──
def tickets_for(report_id: int) -> list[dict[str, Any]]:
    rows = [
        row for row in store.rows(TICKET_TABLE)
        if int(row.get("report_id", 0)) == int(report_id)
    ]
    return sorted(rows, key=lambda row: int(row.get("id", 0)))


def ticket_for_requirement(requirement_id: int, *, active_only: bool = True) -> dict[str, Any] | None:
    for row in store.rows(TICKET_TABLE):
        if int(row.get("requirement_id", 0)) != int(requirement_id):
            continue
        if active_only and row.get("status") == TICKET_WITHDRAWN:
            continue
        return row
    return None


def create_ticket(
    report: dict[str, Any],
    requirement: dict[str, Any],
    *,
    档案员: str = "",
    备注说明: str = "",
) -> dict[str, Any]:
    existing = ticket_for_requirement(int(requirement["id"]))
    if existing is not None:
        return existing
    seq = store.next_sequence("supplement_ticket")
    ticket = {
        "id": _next_id(TICKET_TABLE),
        "单号": f"SP-{seq:04d}",
        "报告编号": f"竣工报告#{int(report['id'])}",
        "report_id": int(report["id"]),
        "requirement_id": int(requirement["id"]),
        "附件名称": requirement.get("附件名称", ""),
        "附件类型": requirement.get("附件类型", ""),
        "档案员": str(档案员 or "").strip() or "待分配档案员",
        "status": TICKET_PENDING,
        "pending": True,
        "abnormal": False,
        "archive_id": None,
        "入库批次": None,
        "采纳回执": "",
        "转交记录": [],
        "提交记录": [],
        "备注说明": str(备注说明 or ""),
        "创建时间": now_text(),
    }
    store.rows(TICKET_TABLE).append(ticket)
    requirement["补件单号"] = ticket["单号"]
    return ticket


def _ticket_map(report_id: int) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for ticket in tickets_for(report_id):
        if ticket.get("status") == TICKET_WITHDRAWN:
            continue
        result[int(ticket.get("requirement_id", 0))] = ticket
    return result


def refresh_report_todo(report_id: int) -> dict[str, Any] | None:
    """把当前缺件/入库情况同步到报告「备案待办」；历史回执保持不变。"""
    report = store.find("completion_summary", int(report_id))
    if report is None:
        return None
    reqs = requirements_for(report_id)
    tickets = _ticket_map(report_id)
    missing = [row for row in reqs if row.get("status") != REQUIREMENT_ARCHIVED]
    archived = [row for row in reqs if row.get("status") == REQUIREMENT_ARCHIVED]
    todo_parts = []
    for row in missing:
        ticket = tickets.get(int(row["id"]))
        label = f"{row.get('附件名称')}（{ticket['单号']}）" if ticket else f"{row.get('附件名称')}（未发起补件）"
        todo_parts.append(label)
    report["备案缺件"] = "、".join(str(row.get("附件名称")) for row in missing)
    report["备案缺件数"] = len(missing)
    report["备案核对档案"] = "、".join(str(row.get("档案名称")) for row in archived)
    if missing:
        report["备案待办"] = "待补件：" + "；".join(todo_parts)
    elif reqs:
        report["备案待办"] = "全部附件已入库" if report.get("status") == "已备案" else "全部附件已入库，可再次执行备案"
    else:
        report["备案待办"] = "暂无附件要求"
    return report


# ── 档案入库 → 缺件核销 ──
def parse_anchor(archive: dict[str, Any]) -> tuple[str, str] | None:
    raw = str(archive.get("关联记录", "") or "").strip()
    if not raw:
        return None
    module, _, record = raw.partition(":")
    if not module or not record:
        return None
    return module.strip(), record.strip()


def _report_filter(archive: dict[str, Any]) -> int | None:
    raw = archive.get("关联报告", "")
    text = str(raw or "").strip()
    return int(text) if text.isdigit() else None


def report_ids_for_archive(archive: dict[str, Any]) -> list[int]:
    report_ids: set[int] = set()
    report_id = _report_filter(archive)
    if report_id is not None:
        report_ids.add(report_id)
    anchor = parse_anchor(archive)
    if anchor is not None:
        for row in store.rows(REQUIREMENT_TABLE):
            if _anchor(row.get("来源模块", ""), row.get("来源记录", "")) == anchor:
                report_ids.add(int(row.get("report_id", 0)))
    ticket_no = str(archive.get("补件单号", "") or "").strip()
    if ticket_no:
        for ticket in store.rows(TICKET_TABLE):
            if str(ticket.get("单号", "")) == ticket_no:
                report_ids.add(int(ticket.get("report_id", 0)))
    return sorted(rid for rid in report_ids if rid)


def _candidate_requirements(archive: dict[str, Any]) -> list[dict[str, Any]]:
    """找到这份档案实际对应的一条缺件。

    只认锚点（来源模块:来源记录，必要时限定关联报告）；没有锚点时退化为
    「同一报告 + 同一附件类型」，绝不按附件名称跨报告匹配。
    """
    report_id = _report_filter(archive)
    anchor = parse_anchor(archive)
    candidates: list[dict[str, Any]] = []
    if anchor is not None:
        for row in store.rows(REQUIREMENT_TABLE):
            if _anchor(row.get("来源模块", ""), row.get("来源记录", "")) != anchor:
                continue
            if report_id is not None and int(row.get("report_id", 0)) != report_id:
                continue
            candidates.append(row)
    else:
        附件类型 = str(archive.get("附件类型", "") or "").strip()
        if report_id is not None and 附件类型:
            candidates = [
                row for row in requirements_for(report_id)
                if str(row.get("附件类型", "")) == 附件类型
            ]
    candidates.sort(key=lambda row: int(row.get("id", 0)))
    return candidates


def settle_from_archive(archive: dict[str, Any]) -> list[dict[str, Any]]:
    """档案归档入库后核销它实际对应的那一条缺件，并同步补件单/备案待办。

    一份档案只核销一条缺件；返回受影响的缺件行。
    """
    report_ids = report_ids_for_archive(archive)
    locks = [filing_lock(rid) for rid in report_ids]
    acquired = []
    try:
        for lock in locks:
            ctx = lock.__enter__()
            acquired.append((lock, ctx))
        settled: list[dict[str, Any]] = []
        batch = archive.get("入库批次") or store.next_sequence("archive_batch")
        archive["入库批次"] = batch
        for row in _candidate_requirements(archive):
            if row.get("status") == REQUIREMENT_ARCHIVED:
                continue
            row["status"] = REQUIREMENT_ARCHIVED
            row["archive_id"] = archive.get("id")
            row["档案名称"] = archive.get("档案名称", "")
            row["入库批次"] = batch
            row["入库时间"] = now_text()
            settled.append(row)
            ticket = ticket_for_requirement(int(row["id"]))
            if ticket is not None:
                ticket["archive_id"] = archive.get("id")
                ticket["入库批次"] = batch
                if ticket.get("status") == TICKET_PENDING:
                    ticket["status"] = TICKET_ARCHIVED
                    ticket["pending"] = False
            break
        # 补件单号直接指向补件单时，即使锚点缺失也回写补件单入库结果
        ticket_no = str(archive.get("补件单号", "") or "").strip()
        if ticket_no:
            for ticket in store.rows(TICKET_TABLE):
                if str(ticket.get("单号", "")) != ticket_no:
                    continue
                ticket["archive_id"] = archive.get("id")
                ticket["入库批次"] = batch
                if ticket.get("status") == TICKET_PENDING:
                    ticket["status"] = TICKET_ARCHIVED
                    ticket["pending"] = False
                report_ids.append(int(ticket.get("report_id", 0)))
        for rid in sorted({rid for rid in report_ids if rid}):
            refresh_report_todo(rid)
        return settled
    finally:
        for lock, _ in reversed(acquired):
            lock.__exit__(None, None, None)


def ticket_adopted(ticket: dict[str, Any]) -> bool:
    return bool(str(ticket.get("采纳回执", "") or "").strip())


def mark_ticket_archived(ticket: dict[str, Any], archive_id: int | None = None) -> None:
    if ticket.get("status") == TICKET_SETTLED:
        return
    ticket["status"] = TICKET_ARCHIVED
    ticket["pending"] = False
    if archive_id is not None:
        ticket["archive_id"] = archive_id


def mark_ticket_settled(ticket: dict[str, Any], receipt_no: str) -> None:
    ticket["status"] = TICKET_SETTLED
    ticket["pending"] = False
    ticket["采纳回执"] = receipt_no


# ── 执行备案 ──
def _receipt_signature(reqs: list[dict[str, Any]]) -> list[list[Any]]:
    return [
        [int(row.get("id", 0)), str(row.get("status", ""))]
        for row in sorted(reqs, key=lambda row: int(row.get("id", 0)))
    ]


def latest_receipt(report_id: int) -> dict[str, Any] | None:
    rows = [
        row for row in store.rows(RECEIPT_TABLE)
        if int(row.get("report_id", 0)) == int(report_id)
    ]
    if not rows:
        return None
    return max(rows, key=lambda row: int(row.get("id", 0)))


def receipts_for(report_id: int) -> list[dict[str, Any]]:
    return sorted(
        (row for row in store.rows(RECEIPT_TABLE) if int(row.get("report_id", 0)) == int(report_id)),
        key=lambda row: int(row.get("id", 0)),
    )


def execute_filing(report: dict[str, Any], remark: str = "") -> tuple[dict[str, Any], str]:
    """取一次附件快照生成备案回执；齐全→已备案，缺件→待补充。

    在报告级锁内完成：补件单签发、回执写入、报告状态和备案待办同步都在同一临界区，
    因此与「补件入库」并发时不会出现附件已入库但回执/待办两边都看不到的情况。
    """
    report_id = int(report["id"])
    with filing_lock(report_id) as acquired:
        if not acquired:
            return latest_receipt(report_id) or {}, "备案正在被其他操作处理，请稍后重试"
        reqs = ensure_requirements(report)
        signature = _receipt_signature(reqs)
        latest = latest_receipt(report_id)
        if latest is not None and latest.get("签名") == signature:
            refresh_report_todo(report_id)
            return latest, (
                f"备案要求未变化，沿用回执{latest.get('序号')}："
                f"{latest.get('结论')}，缺件{latest.get('缺件数', 0)}份"
            )
        missing = [row for row in reqs if row.get("status") != REQUIREMENT_ARCHIVED]
        archived = [row for row in reqs if row.get("status") == REQUIREMENT_ARCHIVED]

        # 缺件项如果没有补件单，备案时补发，保证补件列表能接住后续的迟到附件
        missing_tickets: dict[int, dict[str, Any]] = {}
        for row in missing:
            missing_tickets[int(row["id"])] = create_ticket(
                report, row, 档案员=report.get("编制人", ""), 备注说明="执行备案时自动签发",
            )

        receipt_id = _next_id(RECEIPT_TABLE)
        receipt_no = f"BA-{receipt_id:04d}"
        结论 = "已备案" if not missing else "待补充"
        checked = [
            {
                "requirement_id": int(row.get("id", 0)),
                "附件名称": row.get("附件名称", ""),
                "附件类型": row.get("附件类型", ""),
                "状态": row.get("status", ""),
                "archive_id": row.get("archive_id"),
                "档案名称": row.get("档案名称", ""),
                "补件单号": row.get("补件单号", ""),
            }
            for row in reqs
        ]
        gaps = [
            {
                "requirement_id": int(row.get("id", 0)),
                "附件名称": row.get("附件名称", ""),
                "补件单号": missing_tickets[int(row["id"])]["单号"],
                "档案员": missing_tickets[int(row["id"])].get("档案员", ""),
            }
            for row in missing
        ]
        receipt = {
            "id": receipt_id,
            "序号": receipt_no,
            "report_id": report_id,
            "结论": 结论,
            "核对档案": checked,
            "核对数": len(checked),
            "入库数": len(archived),
            "缺件": gaps,
            "缺件数": len(gaps),
            "签名": signature,
            "备注说明": remark,
            "生成时间": now_text(),
        }
        store.rows(RECEIPT_TABLE).append(receipt)

        if not missing:
            for row in reqs:
                ticket = ticket_for_requirement(int(row["id"]))
                if ticket is not None:
                    mark_ticket_settled(ticket, receipt_no)

        report["status"] = "已备案" if not missing else "待补充"
        report["pending"] = bool(missing)
        report["abnormal"] = False
        report["备案回执号"] = receipt_no
        report["备案结论"] = 结论
        report["备案时间"] = receipt["生成时间"]
        report["备案回执"] = receipt_no
        refresh_report_todo(report_id)
        if missing:
            names = "、".join(str(row.get("附件名称")) for row in missing[:3])
            return receipt, (
                f"备案待补充{len(missing)}份附件（{names}），已生成回执{receipt_no}，"
                f"补件单{'、'.join(gap['补件单号'] for gap in gaps)}已进入补件列表"
            )
        return receipt, f"备案完成，核对了{len(checked)}份档案，回执{receipt_no}"


# ── 补件提交 / 转交 ──
def _requirement(ticket: dict[str, Any]) -> dict[str, Any] | None:
    for row in store.rows(REQUIREMENT_TABLE):
        if int(row.get("id", 0)) == int(ticket.get("requirement_id", 0)):
            return row
    return None


def transfer_ticket(ticket: dict[str, Any], target: str) -> tuple[dict[str, Any] | None, str]:
    name = str(target or "").strip()
    if not name:
        return None, "请填写接收的档案员"
    if ticket.get("status") != TICKET_PENDING:
        return None, f"补件单{ticket.get('单号')}当前状态「{ticket.get('status')}」，只有待补件可以转交"
    if name == str(ticket.get("档案员", "")):
        return None, f"补件单已由{name}负责，无需转交"
    history = list(ticket.get("转交记录") or [])
    history.append({
        "序号": len(history) + 1,
        "原档案员": ticket.get("档案员", ""),
        "接收档案员": name,
        "时间": now_text(),
    })
    ticket["转交记录"] = history
    ticket["档案员"] = name
    return ticket, f"补件单{ticket.get('单号')}已转交给{name}，缺件「{ticket.get('附件名称')}」仍按原单核销"


def duplicate_submission_note(ticket: dict[str, Any], requirement: dict[str, Any]) -> str:
    ticket_archive = requirement.get("档案名称", "") or "已归档附件"
    return (
        f"附件「{ticket_archive}」已入库，重复提交只核销原缺件「{ticket.get('附件名称')}」，"
        "不会核销其他缺件"
    )


def finish_duplicate_submission(ticket: dict[str, Any], requirement: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """重复提交已归档附件：只补一条提交记录，不动其他缺件。"""
    history = list(ticket.get("提交记录") or [])
    history.append({
        "序号": len(history) + 1,
        "提交人": str(values.get("提交人") or ticket.get("档案员", "")),
        "档案名称": requirement.get("档案名称", ""),
        "时间": now_text(),
        "结果": "重复提交已归档附件，仅核销原缺件",
    })
    ticket["提交记录"] = history
    if not ticket_adopted(ticket):
        mark_ticket_archived(ticket, requirement.get("archive_id"))
    return ticket


def submit_supplement(
    ticket: dict[str, Any],
    values: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    """档案员提交补件：新建/复用档案，走档案入库动作，再回写补件单与缺件。"""
    from app.services.archive_mgmt import ArchiveMgmtService  # 延迟导入避免循环

    requirement = _requirement(ticket)
    if requirement is None:
        return None, f"补件单{ticket.get('单号')}对应的缺件已不存在"
    if ticket.get("status") == TICKET_WITHDRAWN:
        return None, f"补件单{ticket.get('单号')}已撤回，不能提交补件"

    values = dict(values or {})
    档案员 = str(values.get("归档人") or values.get("提交人") or ticket.get("档案员", "")).strip()
    archive_service = ArchiveMgmtService()

    # 1) 原缺件在提交前已经被别的归档核销 → 只核销原来那条
    if requirement.get("status") == REQUIREMENT_ARCHIVED:
        with filing_lock(int(ticket["report_id"])):
            finish_duplicate_submission(ticket, requirement, values)
            refresh_report_todo(int(ticket["report_id"]))
        return ticket, duplicate_submission_note(ticket, requirement)

    # 2) 指定了已入库的档案（补送关联） → 仍只核销原缺件
    archive_id = values.get("archive_id")
    existing_archive = None
    if archive_id not in (None, ""):
        try:
            existing_archive = store.find("archive_mgmt", int(archive_id))
        except (TypeError, ValueError):
            existing_archive = None
        if existing_archive is None:
            return None, f"档案{archive_id}不存在"
        if existing_archive.get("status") == "已入库":
            with filing_lock(int(ticket["report_id"])):
                requirement["status"] = REQUIREMENT_ARCHIVED
                requirement["archive_id"] = existing_archive.get("id")
                requirement["档案名称"] = existing_archive.get("档案名称", "")
                requirement["补件单号"] = ticket.get("单号", "")
                requirement["入库时间"] = now_text()
                requirement["入库批次"] = existing_archive.get("入库批次") or store.next_sequence("archive_batch")
                mark_ticket_archived(ticket, existing_archive.get("id"))
                history = list(ticket.get("提交记录") or [])
                history.append({
                    "序号": len(history) + 1,
                    "提交人": 档案员,
                    "档案名称": existing_archive.get("档案名称", ""),
                    "时间": now_text(),
                    "结果": "关联已入库档案，只核销原缺件",
                })
                ticket["提交记录"] = history
                refresh_report_todo(int(ticket["report_id"]))
            return ticket, f"补件单{ticket.get('单号')}已关联已入库档案「{existing_archive.get('档案名称')}」，只核销原缺件"

    archive: dict[str, Any] | None = existing_archive
    if archive is None:
        archive, missing = archive_service.create_entry({
            "档案名称": values.get("档案名称") or f"{ticket.get('附件名称')}-补件",
            "档案类别": values.get("档案类别") or ticket.get("附件类型") or "备案补件",
            "形成日期": values.get("形成日期") or datetime.now().strftime("%Y-%m-%d"),
            "保管期限": values.get("保管期限") or "永久",
            "密级等级": values.get("密级等级") or "内部",
            "归档人": 档案员,
            "归档状态": "待入库",
            "备注说明": values.get("备注说明") or f"补件单{ticket.get('单号')}",
            "关联记录": f"{requirement.get('来源模块')}:{requirement.get('来源记录')}",
            "关联报告": str(ticket["report_id"]),
            "附件类型": requirement.get("附件类型", ""),
            "补件单号": ticket.get("单号", ""),
        })
        if archive is None:
            return None, f"补件档案缺少必填字段：{'、'.join(missing)}"
    else:
        archive["关联记录"] = f"{requirement.get('来源模块')}:{requirement.get('来源记录')}"
        archive["关联报告"] = str(ticket["report_id"])
        archive["附件类型"] = requirement.get("附件类型", "")
        archive["补件单号"] = ticket.get("单号", "")

    action = "受理补件"
    updated, message = archive_service.run_action(int(archive["id"]), action)
    if updated is None:
        return None, f"档案归档未受理补件单：{message}"

    with filing_lock(int(ticket["report_id"])):
        requirement = _requirement(ticket) or requirement
        if requirement.get("status") == REQUIREMENT_ARCHIVED:
            mark_ticket_archived(ticket, int(archive["id"]))
        else:
            # 兜底：锚点不匹配时也保证只核销本补件单要求的那条缺件
            requirement["status"] = REQUIREMENT_ARCHIVED
            requirement["archive_id"] = archive.get("id")
            requirement["档案名称"] = archive.get("档案名称", "")
            requirement["补件单号"] = ticket.get("单号", "")
            requirement["入库批次"] = archive.get("入库批次")
            requirement["入库时间"] = now_text()
            mark_ticket_archived(ticket, int(archive["id"]))
        history = list(ticket.get("提交记录") or [])
        history.append({
            "序号": len(history) + 1,
            "提交人": 档案员,
            "档案名称": archive.get("档案名称", ""),
            "档案id": archive.get("id"),
            "时间": now_text(),
            "结果": "档案已入库并核销缺件",
        })
        ticket["提交记录"] = history
        refresh_report_todo(int(ticket["report_id"]))
    return ticket, (
        f"补件单{ticket.get('单号')}已由档案归纳入库，核销缺件「{requirement.get('附件名称')}」"
    )


# ── 工作台视图 ──
def filing_view(report: dict[str, Any]) -> dict[str, Any]:
    report_id = int(report["id"])
    reqs = ensure_requirements(report)
    refresh_report_todo(report_id)
    tickets = _ticket_map(report_id)
    missing = [row for row in reqs if row.get("status") != REQUIREMENT_ARCHIVED]
    archived = [row for row in reqs if row.get("status") == REQUIREMENT_ARCHIVED]
    latest = latest_receipt(report_id)

    requirement_items = []
    for row in reqs:
        ticket = tickets.get(int(row["id"]))
        requirement_items.append({
            **dict(row),
            "补件状态": ticket.get("status", "") if ticket else "",
            "档案员": ticket.get("档案员", "") if ticket else "",
            "补件单号": ticket.get("单号", "") if ticket else row.get("补件单号", ""),
            "是否已入库": row.get("status") == REQUIREMENT_ARCHIVED,
        })

    return {
        "report": dict(report),
        "report_id": report_id,
        "requirements": requirement_items,
        "archived": [dict(row) for row in archived],
        "missing": [dict(row) for row in missing],
        "complete": not missing,
        "required_count": len(reqs),
        "archived_count": len(archived),
        "missing_count": len(missing),
        "supplements": [dict(ticket) for ticket in tickets_for(report_id)],
        "latest_receipt": latest,
        "receipts": receipts_for(report_id),
        "filing_todo": report.get("备案待办", ""),
    }
