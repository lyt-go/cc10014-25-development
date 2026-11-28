"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 参数化动作（发起补件/转交补件等）的附加参数，基础动作忽略。
    params: dict[str, Any] = Field(default_factory=dict)


class SupplementSubmitPayload(BaseModel):
    """档案员提交补件：可新建补件档案，也可关联一份已入库档案。"""

    values: dict[str, Any] = Field(default_factory=dict)


class SupplementTransferPayload(BaseModel):
    """把待补件转交给另一位档案员。"""

    档案员: str = ""
    ticket_no: str = ""


class SupplementActionPayload(BaseModel):
    action: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
