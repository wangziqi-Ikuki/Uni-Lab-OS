"""GET /api/v1/inventory/health 的 material_source 字段契约测试。

背景：扣减提案 F 点规定 material_source=backend 模式下扣减命令不可用
（docs/developer_guide/inventory_deduct_proposal.md §5），前端需要只读字段
在提交命令前禁用扣减控件。health 是 inventory 域自己的诊断端点、字段语义
归属正确，故在此暴露。

冻结契约：
- 字段名 ``material_source``，取值枚举 ``microbackend | backend | auto``
- 值 = 启动期 configure_material_startup 归一化后的运行时
  HTTPConfig.material_source；别名（edge/local→microbackend、
  cloud/remote→backend）与未知值在端点内兜底归一，Literal 恒成立
- 响应字段集合冻结为 {status, edge_id, lab_id, material_source}
- ``material_source_effective`` 刻意不暴露：auto 模式的实际命中源是
  逐次查询时决定的（HTTPClient.material_query 先 microbackend 未命中
  再回退 backend），不存在单一运行时值

前端判定约定：health 404/不可达 → 扣减不可用（backend 模式部署不挂
inventory 路由）；200 且 material_source=backend → 禁用；其余 → 可用。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from unilabos.app.scheduler.inventory.api import create_app
from unilabos.app.scheduler.inventory.schemas import InventoryHealthResponse
from unilabos.app.scheduler.inventory.service import InventoryService
from unilabos.app.scheduler.inventory.store import InventoryStore
from unilabos.config.config import HTTPConfig


@pytest.fixture()
def client() -> TestClient:
    service = InventoryService(
        InventoryStore(":memory:"),
        edge_id="edge-mock",
        lab_id="lab-mock",
    )
    return TestClient(create_app(service))


def _get_health(client: TestClient) -> dict:
    resp = client.get("/api/v1/inventory/health")
    assert resp.status_code == 200
    payload = resp.json()
    InventoryHealthResponse.model_validate(payload)
    return payload


@pytest.mark.parametrize("configured", ["microbackend", "backend", "auto"])
def test_health_exposes_configured_material_source(monkeypatch, client, configured):
    monkeypatch.setattr(HTTPConfig, "material_source", configured)
    data = _get_health(client)
    assert data["material_source"] == configured
    assert data["status"] == "ok"
    assert data["edge_id"] == "edge-mock"
    assert data["lab_id"] == "lab-mock"


def test_health_field_set_is_frozen(monkeypatch, client):
    monkeypatch.setattr(HTTPConfig, "material_source", "microbackend")
    data = _get_health(client)
    assert set(data.keys()) == {"status", "edge_id", "lab_id", "material_source"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("edge", "microbackend"),
        ("local", "microbackend"),
        ("cloud", "backend"),
        ("remote", "backend"),
        ("  Backend  ", "backend"),
        ("", "microbackend"),
        ("bogus-value", "microbackend"),
    ],
)
def test_health_normalizes_aliases_and_unknown_values(monkeypatch, client, raw, expected):
    """独立微后端进程可能拿到未归一的原始配置；端点内兜底归一保证枚举恒成立。"""
    monkeypatch.setattr(HTTPConfig, "material_source", raw)
    assert _get_health(client)["material_source"] == expected
