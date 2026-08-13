"""GET /api/v1/devices/{id}/actions/{name}/schema 的 placeholder_keys 契约测试。

背景：placeholder 机制（unilabos/registry/registry.py 构建期把 placeholder_keys /
handles 合入 action_value_mappings，并在导出 schema 时注入
_unilabos_placeholder_info）是前端专用控件（物料/设备/模板下拉、人工确认、
扣减申请）的唯一标记出口。get_action_schema 有两条取数路径：

- 方法1（运行时）：registered_devices → base_node._action_value_mappings
- 方法2（注册表回退）：lab_registry.device_type_registry[klass]

历史缺陷：方法1 不返回 placeholder_keys / handles，导致设备在线（真机模式）时
前端拿不到 placeholder 标记、专用控件降级为普通输入框；设备离线（走注册表回退）
反而正常。本测试锁定两路径响应契约一致：

- HTTP 200，Resp envelope（code=0 / data / message）
- data 必含 device_id / action_name / schema / goal_default / action_type /
  is_busy / current_job_id / handles / placeholder_keys
- 同一 action 两路径的 schema / placeholder_keys / handles 完全一致
- mapping 缺 placeholder_keys / handles 键时回退空 dict（不缺字段）
"""

from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from unilabos.app.model import RespCode
from unilabos.ros.nodes.presets.host_node import HostNode

DEVICE_ID = "mock_placeholder_device"
DEVICE_CLASS = "mock_placeholder_class"
ACTION_NAME = "transfer_material"

ACTION_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "goal": {
            "type": "object",
            "properties": {
                "res_id": {"type": "string"},
                "device_id": {"type": "string"},
            },
            "_unilabos_placeholder_info": {
                "res_id": "unilabos_resources",
                "device_id": "unilabos_devices",
            },
        }
    },
}

PLACEHOLDER_KEYS = {
    "res_id": "unilabos_resources",
    "device_id": "unilabos_devices",
}

HANDLES = {
    "input": [
        {
            "handler_key": "material",
            "label": "物料",
            "data_source": "handle",
            "data_key": "res_id",
        }
    ]
}


def _make_mapping() -> Dict[str, Any]:
    """与注册表构建产物同形的 action_value_mappings 单条 entry。"""
    return {
        "type": "UniLabJsonCommand",
        "schema": ACTION_SCHEMA,
        "goal_default": {"res_id": "", "device_id": ""},
        "handles": HANDLES,
        "placeholder_keys": PLACEHOLDER_KEYS,
    }


class _FakeResContent:
    def __init__(self, node_id: str, klass: str):
        self.id = node_id
        self.klass = klass


class _FakeTree:
    def __init__(self, node_id: str, klass: str):
        self.root_node = type("N", (), {"res_content": _FakeResContent(node_id, klass)})()


class _FakeDevicesConfig:
    def __init__(self):
        self.trees = [_FakeTree(DEVICE_ID, DEVICE_CLASS)]


class _FakeHostNode:
    def __init__(self):
        self.devices_config = _FakeDevicesConfig()
        self._device_action_status: Dict[str, Any] = {}


class _FakeBaseNode:
    def __init__(self, mappings: Dict[str, Any]):
        self._action_value_mappings = mappings


class _FakeLabRegistry:
    def __init__(self, mappings: Dict[str, Any]):
        self.device_type_registry = {DEVICE_CLASS: {"class": {"action_value_mappings": mappings}}}


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    from unilabos.app.web.api import api as web_api

    monkeypatch.setattr(HostNode, "get_instance", classmethod(lambda cls, timeout=None: _FakeHostNode()))

    app = FastAPI()
    app.include_router(web_api, prefix="/api/v1")
    return TestClient(app)


EXPECTED_FIELDS = {
    "device_id",
    "action_name",
    "schema",
    "goal_default",
    "action_type",
    "is_busy",
    "current_job_id",
    "handles",
    "placeholder_keys",
}


def _get_schema_payload(client: TestClient) -> Dict[str, Any]:
    resp = client.get(f"/api/v1/devices/{DEVICE_ID}/actions/{ACTION_NAME}/schema")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["code"] == RespCode.Success
    return payload["data"]


def _assert_contract(data: Dict[str, Any]) -> None:
    assert EXPECTED_FIELDS <= set(data.keys())
    assert data["device_id"] == DEVICE_ID
    assert data["action_name"] == ACTION_NAME
    assert data["schema"] == ACTION_SCHEMA
    assert data["placeholder_keys"] == PLACEHOLDER_KEYS
    assert data["handles"] == HANDLES
    assert data["is_busy"] is False
    assert data["current_job_id"] is None


def test_runtime_path_returns_placeholder_keys(monkeypatch, client):
    """方法1（registered_devices 运行时路径）必须返回 placeholder_keys / handles。"""
    import unilabos.ros.nodes.base_device_node as bdn

    monkeypatch.setattr(
        bdn,
        "registered_devices",
        {DEVICE_ID: {"base_node_instance": _FakeBaseNode({ACTION_NAME: _make_mapping()})}},
    )
    _assert_contract(_get_schema_payload(client))


def test_registry_fallback_path_returns_placeholder_keys(monkeypatch, client):
    """方法2（lab_registry 回退路径）契约不回归。"""
    import unilabos.registry.registry as reg
    import unilabos.ros.nodes.base_device_node as bdn

    monkeypatch.setattr(bdn, "registered_devices", {})
    monkeypatch.setattr(reg, "lab_registry", _FakeLabRegistry({ACTION_NAME: _make_mapping()}))
    _assert_contract(_get_schema_payload(client))


def test_both_paths_return_identical_placeholder_contract(monkeypatch, client):
    """同一 action 运行时/注册表两路径响应完全一致（前端指认的接线级缺口）。"""
    import unilabos.registry.registry as reg
    import unilabos.ros.nodes.base_device_node as bdn

    mapping = _make_mapping()

    monkeypatch.setattr(
        bdn,
        "registered_devices",
        {DEVICE_ID: {"base_node_instance": _FakeBaseNode({ACTION_NAME: mapping})}},
    )
    runtime_data = _get_schema_payload(client)

    monkeypatch.setattr(bdn, "registered_devices", {})
    monkeypatch.setattr(reg, "lab_registry", _FakeLabRegistry({ACTION_NAME: mapping}))
    registry_data = _get_schema_payload(client)

    assert runtime_data == registry_data


def test_runtime_path_missing_keys_falls_back_to_empty_dict(monkeypatch, client):
    """mapping 缺 placeholder_keys / handles 键时字段仍在、值为空 dict。"""
    import unilabos.ros.nodes.base_device_node as bdn

    mapping = _make_mapping()
    del mapping["placeholder_keys"]
    del mapping["handles"]
    monkeypatch.setattr(
        bdn,
        "registered_devices",
        {DEVICE_ID: {"base_node_instance": _FakeBaseNode({ACTION_NAME: mapping})}},
    )
    data = _get_schema_payload(client)
    assert data["placeholder_keys"] == {}
    assert data["handles"] == {}
