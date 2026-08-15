"""旧设备注册表兼容接口的离线契约测试（/api/v1/devices、/api/v1/resources）。

背景：5610c28b 起 HostNode.devices_config / resources_config 从嵌套 dict 换成
ResourceTreeSet，但 api.py 中仍对其执行 dict(data)，抛
TypeError: 'ResourceTreeSet' object is not iterable，接口 500。

本测试锁定修复后的响应契约（与初始实现 dict_to_nested_dict 的形状兼容）：
- HTTP 200，envelope 为 Resp（code=0 / data / message）
- data = {根节点 id: 嵌套节点字典}
- 每个节点含 id/name/type/class/config/data/position/parent
- children = {子节点 id: 嵌套字典}（dict 而非 list）
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from unilabos.app.model import RespCode
from unilabos.resources.resource_tracker import ResourceTreeSet
from unilabos.ros.nodes.presets.host_node import HostNode

ROOT_UUID = "11111111-1111-1111-1111-111111111111"
CHILD_UUID = "22222222-2222-2222-2222-222222222222"


def _make_tree_set() -> ResourceTreeSet:
    """构造一棵最小设备树：device 根节点 + 一个子资源节点。"""
    raw_nodes = [
        {
            "id": "mock_host_device",
            "uuid": ROOT_UUID,
            "name": "mock_host_device",
            "parent": None,
            "type": "device",
            "class": "mock_device_class",
            "position": {"x": 0, "y": 0, "z": 0},
            "config": {"port": "COM1"},
            "data": {"status": "idle"},
        },
        {
            "id": "mock_child_plate",
            "uuid": CHILD_UUID,
            "name": "mock_child_plate",
            "parent": "mock_host_device",
            "parent_uuid": ROOT_UUID,
            "type": "plate",
            "class": "",
            "position": {"x": 1, "y": 2, "z": 3},
            "config": {},
            "data": {},
        },
    ]
    return ResourceTreeSet.from_raw_dict_list(raw_nodes)


class _FakeHostNode:
    def __init__(self, tree_set: ResourceTreeSet):
        self.devices_config = tree_set
        self.resources_config = tree_set


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    from unilabos.app.web.api import api as web_api

    host = _FakeHostNode(_make_tree_set())
    monkeypatch.setattr(HostNode, "get_instance", classmethod(lambda cls, timeout=None: host))

    app = FastAPI()
    app.include_router(web_api, prefix="/api/v1")
    return TestClient(app)


def _assert_registry_shape(payload: dict) -> None:
    assert payload["code"] == RespCode.Success
    data = payload["data"]
    assert set(data.keys()) == {"mock_host_device"}

    root = data["mock_host_device"]
    assert root["id"] == "mock_host_device"
    assert root["name"] == "mock_host_device"
    assert root["type"] == "device"
    assert root["class"] == "mock_device_class"
    assert root["parent"] is None
    assert root["config"]["port"] == "COM1"
    assert root["position"] == {"x": 0, "y": 0, "z": 0}

    # children 为 {child_id: 嵌套字典}（与老 dict_to_nested_dict 形状一致）
    assert isinstance(root["children"], dict)
    assert set(root["children"].keys()) == {"mock_child_plate"}
    child = root["children"]["mock_child_plate"]
    assert child["type"] == "plate"
    assert child["parent"] == "mock_host_device"
    assert child["position"] == {"x": 1, "y": 2, "z": 3}
    assert child["children"] == {}


def test_get_devices_returns_nested_registry_dict(client: TestClient) -> None:
    """GET /api/v1/devices：ResourceTreeSet 序列化为 {根 id: 嵌套 dict}，200 不再 500。"""
    resp = client.get("/api/v1/devices")
    assert resp.status_code == 200
    _assert_registry_shape(resp.json())


def test_get_resources_returns_nested_registry_dict(client: TestClient) -> None:
    """GET /api/v1/resources：与 /devices 共享同一序列化路径。"""
    resp = client.get("/api/v1/resources")
    assert resp.status_code == 200
    _assert_registry_shape(resp.json())


def test_get_resources_reads_resources_config_not_devices(monkeypatch) -> None:
    """GET /api/v1/resources 必须读 resources_config（此前误调 devices()）。

    两棵树不同时，/resources 返回资源树、/devices 返回设备树，互不串。
    """
    from unilabos.app.web.api import api as web_api

    host = _FakeHostNode(_make_tree_set())
    host.resources_config = ResourceTreeSet.from_raw_dict_list(
        [
            {
                "id": "mock_root_resource",
                "uuid": "33333333-3333-3333-3333-333333333333",
                "name": "mock_root_resource",
                "parent": None,
                "type": "container",
                "class": "mock_container_class",
                "position": {"x": 0, "y": 0, "z": 0},
                "config": {},
                "data": {},
            }
        ]
    )
    monkeypatch.setattr(HostNode, "get_instance", classmethod(lambda cls, timeout=None: host))

    app = FastAPI()
    app.include_router(web_api, prefix="/api/v1")
    client = TestClient(app)

    resources_data = client.get("/api/v1/resources").json()["data"]
    devices_data = client.get("/api/v1/devices").json()["data"]
    assert set(resources_data.keys()) == {"mock_root_resource"}
    assert resources_data["mock_root_resource"]["type"] == "container"
    assert set(devices_data.keys()) == {"mock_host_device"}


def test_get_devices_host_not_initialized(monkeypatch) -> None:
    """Host 未初始化时保持既有 ErrorHostNotInit 语义（不 500）。"""
    from unilabos.app.web.api import api as web_api

    monkeypatch.setattr(HostNode, "get_instance", classmethod(lambda cls, timeout=None: None))
    app = FastAPI()
    app.include_router(web_api, prefix="/api/v1")
    resp = TestClient(app).get("/api/v1/devices")
    assert resp.status_code == 200
    assert resp.json()["code"] == RespCode.ErrorHostNotInit
