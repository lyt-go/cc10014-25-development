"""业务路由汇总：竣工备案缺件工作台（固定路径）必须先于通用资源路由注册。"""
from __future__ import annotations

from app.routers import completion_filing, resource

ROUTERS = [completion_filing, resource]
