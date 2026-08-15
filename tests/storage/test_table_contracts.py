"""三库表所有权契约测试：真实建库并逐一对比 sqlite_master。

任何 store 增删表/视图而未同步 ``unilabos/storage/table_contracts.py``
时，本测试失败并打印缺少/多出的对象名。
"""

from __future__ import annotations

import sqlite3

from unilabos.storage.table_contracts import (
    DEVICE_STATE_DB,
    INVENTORY_DB,
    TABLE_CONTRACTS,
    WORKFLOW_HISTORY_DB,
    diff_against_contract,
)


def test_contract_covers_exactly_three_databases():
    assert set(TABLE_CONTRACTS) == {
        "inventory.db",
        "device_state.db",
        "workflow_history.db",
    }
    # edge_control.db 明确不在契约范围内
    assert "edge_control.db" not in TABLE_CONTRACTS


def test_contract_shape_matches_spec():
    assert len(INVENTORY_DB.tables) == 18
    assert len(INVENTORY_DB.views) == 4
    assert len(DEVICE_STATE_DB.tables) == 2
    assert not DEVICE_STATE_DB.views
    assert len(WORKFLOW_HISTORY_DB.tables) == 18
    assert not WORKFLOW_HISTORY_DB.views


def test_inventory_db_matches_contract(tmp_path):
    from unilabos.app.scheduler.inventory.store import InventoryStore

    path = tmp_path / "inventory.db"
    store = InventoryStore(str(path))
    store.close()
    with sqlite3.connect(path) as connection:
        assert diff_against_contract(connection, "inventory.db") == []


def test_device_state_db_matches_contract(tmp_path):
    from unilabos.app.scheduler.device_state import DeviceStateStore

    path = tmp_path / "device_state.db"
    DeviceStateStore(str(path))
    with sqlite3.connect(path) as connection:
        assert diff_against_contract(connection, "device_state.db") == []


def test_workflow_history_db_matches_contract(tmp_path):
    from unilabos.app.scheduler.history import WorkflowHistoryStore
    from unilabos.workflow.store import WorkflowStore

    path = tmp_path / "workflow_history.db"
    WorkflowHistoryStore(str(path))
    WorkflowStore(path)
    with sqlite3.connect(path) as connection:
        assert diff_against_contract(connection, "workflow_history.db") == []
