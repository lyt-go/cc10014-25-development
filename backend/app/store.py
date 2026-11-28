"""内存数据仓库：含线程安全、幂等追踪和跨模块数据协调。

真实项目里这里会换成数据库访问层；当前实现保证克隆下来就能起，且支持并发保护。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from app.seed import SEED_ROWS


class Store:
    _lock = threading.RLock()

    # 备案缺件链路使用的工作表，仅由备案/补件接口维护，不作为通用业务模块展示。
    INTERNAL_MODULES = {"filing_requirement", "supplement_ticket", "filing_receipt"}

    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        # 幂等追踪：{(module, entry_id, action, idempotency_key): timestamp}
        self._idempotent_log: dict[tuple, float] = {}
        # 跨模块锁：{resource_key: thread_id}  用于并发场景 tolerance
        self._resource_locks: dict[str, int] = {}
        # 跨模块锁重入计数：{resource_key: depth}
        self._resource_depth: dict[str, int] = {}
        # 递增序列：入库批次、备案序号等，保证同一仓库内单调递增。
        self._sequences: dict[str, int] = {}

    # ── 基础访问 ──
    def module_names(self) -> list[str]:
        return sorted(name for name in self._tables if name not in self.INTERNAL_MODULES)

    def table_names(self) -> list[str]:
        """返回全部物理表名（含内部备案工作表），供测试与诊断使用。"""
        return sorted(self._tables)

    def next_sequence(self, name: str) -> int:
        """返回指定序列的下一个值；用于入库批次、备案序号等。"""
        with self._lock:
            value = int(self._sequences.get(name, 0)) + 1
            self._sequences[name] = value
            return value

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}

    # ── 幂等性 ──
    def idempotent_key(self, module: str, entry_id: int, action: str) -> str:
        """生成幂等键：模块+记录+动作+小时窗口，避免同小时重复请求。"""
        hour_window = int(time.time() / 3600)
        return f"{module}:{entry_id}:{action}:{hour_window}"

    def check_idempotent(self, module: str, entry_id: int, action: str) -> bool:
        """检查是否已在幂等窗口内执行过。返回 True 表示已执行过。"""
        key = self.idempotent_key(module, entry_id, action)
        with self._lock:
            return key in self._idempotent_log

    def mark_idempotent(self, module: str, entry_id: int, action: str) -> None:
        """标记动作已执行。"""
        key = self.idempotent_key(module, entry_id, action)
        with self._lock:
            self._idempotent_log[key] = time.time()
            # 定期清理超过2小时的日志
            cutoff = time.time() - 7200
            expired = [k for k, v in self._idempotent_log.items() if v < cutoff]
            for k in expired:
                del self._idempotent_log[k]

    # ── 并发保护 ──
    def acquire_resource(self, resource_key: str, wait_timeout: float = 5.0) -> bool:
        """获取资源锁，用于并发操作保护。

        同一线程重复获取同一资源时按重入计数处理，避免「备案 → 补件 →
        档案入库」在同一线程里嵌套时自锁。
        """
        me = threading.get_ident()
        deadline = time.time() + wait_timeout
        with self._lock:
            if self._resource_locks.get(resource_key) == me:
                self._resource_depth[resource_key] = self._resource_depth.get(resource_key, 1) + 1
                return True
            while self._resource_locks.get(resource_key) is not None:
                remaining = deadline - time.time()
                if remaining <= 0:
                    return False
                self._lock.release()
                time.sleep(0.05)
                self._lock.acquire()
            self._resource_locks[resource_key] = me
            self._resource_depth[resource_key] = 1
            return True

    def release_resource(self, resource_key: str) -> None:
        """释放资源锁；重入的只有最外层释放才真正解锁。"""
        me = threading.get_ident()
        with self._lock:
            if self._resource_locks.get(resource_key) != me:
                return
            depth = self._resource_depth.get(resource_key, 1) - 1
            if depth > 0:
                self._resource_depth[resource_key] = depth
                return
            self._resource_depth.pop(resource_key, None)
            self._resource_locks.pop(resource_key, None)

    # ── 跨模块原子更新 ──
    def atomic_update(self, operations: list[dict]) -> list[dict] | None:
        """原子地执行一组操作，全部成功或全部回滚。

        operations: [{"module": ..., "entry_id": ..., "changes": {...}}, ...]
        返回更新后的条目列表，失败返回 None。
        """
        if not operations:
            return []
        snapshots = []
        with self._lock:
            # 快照所有即将修改的条目
            for op in operations:
                row = self.find(op["module"], op["entry_id"])
                if row is None:
                    return None
                snapshots.append(dict(row))
            # 应用变更
            updated = []
            for op in operations:
                row = self.find(op["module"], op["entry_id"])
                if row is None:
                    # 理论上不会到这里，因为上面已检查
                    # 回滚
                    for i, s in enumerate(snapshots):
                        target = self.find(operations[i]["module"], operations[i]["entry_id"])
                        if target is not None:
                            target.clear()
                            target.update(s)
                    return None
                for key, value in op.get("changes", {}).items():
                    row[key] = value
                updated.append(dict(row))
            return updated

    # ── 跨模块查询辅助 ──
    def query_by_field(self, module: str, field: str, value: Any) -> list[dict[str, Any]]:
        """跨模块查询：按字段值查找所有匹配行。"""
        result = []
        for row in self.rows(module):
            if str(row.get(field, "")) == str(value):
                result.append(dict(row))
        return result

    def cross_module_snapshot(self, modules: list[str]) -> dict[str, Any]:
        """返回多个模块的状态快照，供前端跨模块面板使用。"""
        result: dict[str, Any] = {}
        for mod in modules:
            rows = self.rows(mod)
            status_counts: dict[str, int] = {}
            for row in rows:
                s = row.get("status", "")
                status_counts[s] = status_counts.get(s, 0) + 1
            result[mod] = {
                "total": len(rows),
                "by_status": status_counts,
            }
        return result


store = Store()