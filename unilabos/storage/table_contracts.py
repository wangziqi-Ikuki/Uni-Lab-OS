"""三个微后端 SQLite 数据库的表所有权契约（机器可读）。

背景：Edge 微后端把持久化拆成三个独立 SQLite 文件（见
``unilabos/storage/paths.py`` 的 RuntimeStoragePaths）：

- ``inventory.db``    —— 物料/库存/点位（InventoryStore，schema v8）
- ``device_state.db`` —— 设备属性快照与历史（DeviceStateStore）
- ``workflow_history.db`` —— 工作流定义 + 执行历史（WorkflowStore +
  WorkflowHistoryStore 共库）

本模块是「哪张表属于哪个库、由哪个模块建表」的唯一机器可读清单，
供契约测试与前端/后端同学对照。⚠️ 故意 **不含** ``edge_control.db``
（边缘控制平面独立演进，不属于本契约范围）。

维护规则：任何 store 增删表/视图，必须同步更新这里并让
``tests/storage/test_table_contracts.py`` 通过；该测试会真实建库并
逐一对比 sqlite_master。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List


@dataclass(frozen=True)
class DatabaseContract:
    """单个 SQLite 数据库的所有权契约。"""

    filename: str
    owner_modules: tuple  # 建表责任模块（import path）
    tables: FrozenSet[str]
    views: FrozenSet[str] = field(default_factory=frozenset)

    @property
    def all_objects(self) -> FrozenSet[str]:
        return self.tables | self.views


INVENTORY_DB = DatabaseContract(
    filename="inventory.db",
    owner_modules=("unilabos.app.scheduler.inventory.store",),
    tables=frozenset(
        {
            # 库存域（lot/台账/预约）
            "inventory_lot",
            "inventory_ledger",
            "inventory_reservation",
            # 实验室拓扑
            "lab_meta",
            "lab_zone",
            "lab_placement",
            # 物料 canonical（后端契约 v5+）
            "material",
            "material_inventory",
            "material_content_version",
            "material_state_history",
            # 模板
            "resource_template",
            "resource_template_inventory",
            "resource_handle_template",
            # 点位与相对位置（v8 起 site 含 Site v1 字段）
            "site",
            "relative_position",
            # 同步/幂等
            "processed_command",
            "sync_cursor",
            "sync_outbox",
        }
    ),
    views=frozenset(
        {
            # 兼容视图：旧 Edge-local 表名 → canonical 表（INSTEAD OF 触发器可写）
            "inventory_resource_template",
            "material_instance",
            "resource_relation",
            "substance_content",
        }
    ),
)

DEVICE_STATE_DB = DatabaseContract(
    filename="device_state.db",
    owner_modules=("unilabos.app.scheduler.device_state",),
    tables=frozenset(
        {
            "device_property_latest",
            "device_property_history",
        }
    ),
)

WORKFLOW_HISTORY_DB = DatabaseContract(
    filename="workflow_history.db",
    owner_modules=(
        "unilabos.app.scheduler.history",  # workflow_runs / job_runs
        "unilabos.workflow.store",  # 工作流定义 + 任务执行（含 schema.py 迁移）
    ),
    tables=frozenset(
        {
            # 运行历史（WorkflowHistoryStore）
            "workflow_runs",
            "job_runs",
            # 工作流定义（WorkflowStore）
            "workflow",
            "workflow_node",
            "workflow_edge",
            "workflow_node_template",
            "workflow_handle_template",
            "workflow_authoring",
            "workflow_source_registration",
            # 任务执行域
            "workflow_task",
            "workflow_task_command",
            "workflow_node_job",
            "workflow_node_job_result",
            "workflow_node_job_feedback_history",
            "workflow_intervention",
            "workflow_manual_confirmation",
            "execution_lock_lease",
            # 前端事件游标
            "frontend_event",
        }
    ),
)

#: 三库契约总表。⚠️ 不含 edge_control.db（边缘控制平面独立演进）。
TABLE_CONTRACTS: Dict[str, DatabaseContract] = {
    contract.filename: contract
    for contract in (INVENTORY_DB, DEVICE_STATE_DB, WORKFLOW_HISTORY_DB)
}


def list_database_objects(connection: sqlite3.Connection) -> Dict[str, FrozenSet[str]]:
    """返回连接对应库的 {"tables": ..., "views": ...}（排除 sqlite_ 内部表）。"""

    rows = connection.execute(
        "SELECT type, name FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {
        "tables": frozenset(name for kind, name in rows if kind == "table"),
        "views": frozenset(name for kind, name in rows if kind == "view"),
    }


def diff_against_contract(
    connection: sqlite3.Connection, filename: str
) -> List[str]:
    """对照契约返回差异描述列表；为空表示完全一致。"""

    contract = TABLE_CONTRACTS[filename]
    actual = list_database_objects(connection)
    problems: List[str] = []
    for kind, expected in (("tables", contract.tables), ("views", contract.views)):
        missing = expected - actual[kind]
        extra = actual[kind] - expected
        if missing:
            problems.append(f"{filename} 缺少 {kind}: {sorted(missing)}")
        if extra:
            problems.append(f"{filename} 多出未登记 {kind}: {sorted(extra)}")
    return problems
