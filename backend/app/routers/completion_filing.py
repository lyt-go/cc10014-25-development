"""竣工备案缺件 / 补件工作台路由。

这些固定路径必须比通用资源路由 /api/{module}/{entry_id} 先注册，
因此单独成一个 router 并在 ROUTERS 中排在最前面。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import (
    ActionResult,
    SupplementActionPayload,
    SupplementSubmitPayload,
    SupplementTransferPayload,
)
from app.services import filing
from app.store import store

router = APIRouter(prefix="/api", tags=["竣工备案缺件"])


def _report_or_404(report_id: int) -> dict[str, Any]:
    report = store.find("completion_summary", report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"竣工报告 {report_id} 不存在")
    return report


def _ticket_or_404(ticket_no: str) -> dict[str, Any]:
    for ticket in store.rows(filing.TICKET_TABLE):
        if str(ticket.get("单号", "")) == str(ticket_no):
            return ticket
    raise HTTPException(status_code=404, detail=f"补件单 {ticket_no} 不存在")


@router.get("/completion-filing/shortages/{report_id}")
def completion_filing_shortages(report_id: int) -> dict[str, Any]:
    """按竣工报告查找缺件，返回可直接发起补件的工作台数据。"""
    report = _report_or_404(report_id)
    return filing.filing_view(report)


@router.get("/completion-filing/receipts/{report_id}")
def completion_filing_receipts(report_id: int) -> dict[str, Any]:
    """备案回执：本次核对了哪些档案、哪些还需要补。"""
    report = _report_or_404(report_id)
    return {
        "report_id": report_id,
        "status": report.get("status", ""),
        "备案待办": report.get("备案待办", ""),
        "latest": filing.latest_receipt(report_id),
        "receipts": filing.receipts_for(report_id),
    }


@router.get("/completion-filing/supplements")
def completion_filing_supplements(
    report_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    archive_staff: str | None = Query(default=None),
) -> dict[str, Any]:
    """补件列表：按报告/状态/档案员筛选，档案员可在这里继续完成未被采纳的补件。"""
    rows = [dict(row) for row in store.rows(filing.TICKET_TABLE)]
    if report_id is not None:
        rows = [row for row in rows if int(row.get("report_id", 0)) == int(report_id)]
    if status:
        rows = [row for row in rows if row.get("status") == status]
    if archive_staff:
        rows = [row for row in rows if row.get("档案员") == archive_staff]
    return {"items": rows, "total": len(rows)}


@router.post("/completion-filing/supplements/{ticket_no}/transfer")
def completion_filing_transfer(
    ticket_no: str, payload: SupplementTransferPayload
) -> ActionResult:
    """把待补件转交给其他档案员。"""
    ticket = _ticket_or_404(ticket_no)
    updated, message = filing.transfer_ticket(ticket, payload.档案员)
    filing.refresh_report_todo(int(ticket.get("report_id", 0)))
    return ActionResult(ok=updated is not None, message=message, entry=updated)


@router.post("/completion-filing/supplements/{ticket_no}/submit")
def completion_filing_submit(
    ticket_no: str, payload: SupplementSubmitPayload
) -> ActionResult:
    """档案员提交补件：归档入库后把入库结果同步到备案待办。"""
    ticket = _ticket_or_404(ticket_no)
    updated, message = filing.submit_supplement(ticket, payload.values)
    return ActionResult(ok=updated is not None, message=message, entry=updated)


@router.post("/completion-filing/supplements/{ticket_no}/actions")
def completion_filing_ticket_action(
    ticket_no: str, payload: SupplementActionPayload
) -> ActionResult:
    """补件单动作入口：submit（提交）/ transfer（转交）。"""
    ticket = _ticket_or_404(ticket_no)
    action = (payload.action or "submit").strip()
    if action == "transfer":
        updated, message = filing.transfer_ticket(
            ticket, str(payload.params.get("档案员") or "")
        )
    elif action == "submit":
        updated, message = filing.submit_supplement(ticket, payload.params)
    else:
        return ActionResult(ok=False, message=f"补件单不支持动作「{action}」")
    return ActionResult(ok=updated is not None, message=message, entry=updated)
