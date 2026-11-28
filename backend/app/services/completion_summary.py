"""竣工总结领域服务：汇总全部工序后编制竣工报告，前置校验全部工序已完成。

备案以报告要求的附件是否齐全为准：附件要求来自报告本身（三份必备附件 + 显式
关联的验收附件），归档入库按锚点核销缺件；执行备案取一次快照生成回执。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import filing
from app.store import store


class CompletionSummaryService(BaseModuleService):
    MODULE = "completion_summary"
    ENTITY = "竣工报告"
    OPERATION_TERM = "提交报告"
    LIST_FIELDS = ["修缮项目", "开工日期", "竣工日期", "实际工期", "质量评定", "编制人", "报告版本", "备注说明"]
    REQUIRED_FIELDS = ["修缮项目", "开工日期", "竣工日期"]
    STATUS_ORDER = ["编制中", "已提交", "已备案", "待补充"]
    ACTION_RULES = {
        "提交报告": "已提交",
        "执行备案": "已备案",
        "退回补充": "待补充",
    }
    NEGATIVE_ACTIONS = []
    # 备案工作台的参数化动作：由服务自身分派，不走固定的状态映射。
    FILING_ACTIONS = ("发起补件", "转交补件", "同步备案待办")

    # 不作为通用列表字段展示、但需要在详情里保留的备案字段。
    FILING_FIELDS = [
        "关联验收", "关联附件", "备案回执号", "备案回执", "备案结论", "备案时间",
        "备案待办", "备案缺件", "备案缺件数", "备案核对档案",
    ]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        for field in self.FILING_FIELDS:
            if field in values and values.get(field) not in (None, ""):
                entry[field] = values.get(field)
        if values.get("关联验收") or values.get("关联附件"):
            filing.ensure_requirements(entry)
        filing.refresh_report_todo(int(entry["id"]))
        return entry, missing

    def cross_module_verify(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> tuple[bool, str]:
        if action == "提交报告":
            # 1. 所有工序必须完成
            incomplete = [
                r for r in store.rows("work_sequence") if r.get("status") != "已完成"
            ]
            if incomplete:
                names = [r.get("工序名称", "") for r in incomplete[:3]]
                return False, f"尚有{len(incomplete)}道工序未完成，如：{'、'.join(names)}"
            # 2. 所有材料必须签认
            unsigned_materials = [
                r for r in store.rows("material_verify") if r.get("status") not in ("已签认",)
            ]
            if unsigned_materials:
                return False, f"尚有{len(unsigned_materials)}组材料未签认"
            # 3. 所有验收必须签署
            unsigned_acceptance = [
                r for r in store.rows("acceptance_record") if r.get("status") != "已签署"
            ]
            if unsigned_acceptance:
                return False, f"尚有{len(unsigned_acceptance)}条验收未签署"
        if action == "执行备案":
            # 备案只认报告要求的附件是否齐全，不再用全局档案比例放行。
            if entry.get("status") == "编制中":
                return False, "报告尚未提交，请先执行「提交报告」"
        return True, ""

    def cross_module_effect(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> list[dict]:
        effects = []
        if action == "提交报告":
            # 报告进入备案链路时补齐附件要求与备案待办
            filing.ensure_requirements(entry)
            filing.refresh_report_todo(entry_id)
        return effects

    # ── 备案动作：以报告附件要求为准 ──
    def run_action(
        self,
        entry_id: int,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        params = dict(params or {})
        if action == "执行备案":
            return self._execute_filing(entry_id, params)
        if action == "发起补件":
            return self._open_supplement(entry_id, params)
        if action == "转交补件":
            return self._transfer_supplement(entry_id, params)
        if action == "同步备案待办":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            filing.refresh_report_todo(entry_id)
            return entry, entry.get("备案待办", "备案待办已同步")
        if action in self.FILING_ACTIONS:
            return None, f"动作「{action}」需要补件参数，请从备案缺件工作台发起"
        return super().run_action(entry_id, action, params)

    def _execute_filing(
        self, entry_id: int, params: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "编制中":
            return None, "报告尚未提交，请先执行「提交报告」"
        receipt, message = filing.execute_filing(entry, str(params.get("remark") or ""))
        if not receipt:
            return None, message
        if receipt.get("结论") == "已备案":
            # 附件齐全并完成备案后锁定关联记录
            for ws_row in store.rows("work_sequence"):
                ws_row["已备案锁定"] = True
            for acc in store.rows("acceptance_record"):
                acc["已备案锁定"] = True
            for log in store.rows("restoration_log"):
                log["已备案锁定"] = True
        return entry, message

    def _open_supplement(
        self, entry_id: int, params: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        reqs = filing.ensure_requirements(entry)
        missing = [row for row in reqs if row.get("status") != filing.REQUIREMENT_ARCHIVED]
        requirement_id = params.get("requirement_id")
        target_name = str(params.get("附件名称") or "").strip()
        if requirement_id not in (None, ""):
            missing = [row for row in missing if int(row["id"]) == int(requirement_id)]
        elif target_name:
            missing = [row for row in missing if str(row.get("附件名称", "")) == target_name]
        if not missing:
            return None, "没有需要发起补件的缺件"
        tickets = [
            filing.create_ticket(
                entry,
                row,
                档案员=str(params.get("档案员") or entry.get("编制人", "")),
                备注说明=str(params.get("remark") or ""),
            )
            for row in missing
        ]
        filing.refresh_report_todo(entry_id)
        numbers = "、".join(ticket["单号"] for ticket in tickets)
        return entry, f"已发起{len(tickets)}张补件单：{numbers}"

    def _transfer_supplement(
        self, entry_id: int, params: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        ticket_no = str(params.get("ticket_no") or params.get("单号") or "").strip()
        tickets = filing.tickets_for(entry_id)
        if ticket_no:
            tickets = [row for row in tickets if str(row.get("单号", "")) == ticket_no]
        else:
            tickets = [row for row in tickets if row.get("status") == filing.TICKET_PENDING]
        if not tickets:
            return None, "没有可转交的待补件"
        target = str(params.get("档案员") or params.get("接收档案员") or "")
        done = []
        for ticket in tickets:
            _, message = filing.transfer_ticket(ticket, target)
            done.append(message)
        filing.refresh_report_todo(entry_id)
        return entry, "；".join(done)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        base["filing"] = [filing.filing_view(row) for row in store.rows(self.MODULE)]
        return base
