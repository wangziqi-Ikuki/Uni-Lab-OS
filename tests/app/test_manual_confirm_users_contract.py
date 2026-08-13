"""GET /api/v1/manual-confirm/users 的最小兜底契约测试。

背景：unilabos_manual_confirm placeholder（host_node.manual_confirm /
transfer_manual 与虚拟 workbench 的 assignee_user_ids 参数）需要前端渲染
「确认人」选择控件。调查结论（2026-08-13）：Edge 侧没有用户数据权威——

- 无用户表：workflow_manual_confirmation.assignee_user_ids（workflow/schema.py）
  只存不透明用户 id 字符串数组，confirmed_by 同为不透明 TEXT；
- 无云端用户同步：ws_client / instance_sync / HTTPClient（web/client.py）
  均无 user/member 列表 API；
- inventory 命令 actor 只是审计归属字符串（backend:xxx），非用户目录。

因此本端点是显式的最小兜底：空列表 + 自由输入语义标注。契约：

- HTTP 200，Resp envelope（code=0 / data / message）
- data.users == []（元素约定形状 {"user_id", "display_name"}）
- data.source == "none"（Edge 无用户权威；未来接入权威时扩展取值）
- data.allow_free_input is True（前端应允许自由输入用户 id 字符串）
- 不依赖 HostNode：Host 未初始化时同样返回 200
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from unilabos.app.model import RespCode


@pytest.fixture()
def client() -> TestClient:
    from unilabos.app.web.api import api as web_api

    app = FastAPI()
    app.include_router(web_api, prefix="/api/v1")
    return TestClient(app)


def test_manual_confirm_users_minimal_fallback_contract(client):
    resp = client.get("/api/v1/manual-confirm/users")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["code"] == RespCode.Success
    data = payload["data"]
    assert set(data.keys()) == {"users", "source", "allow_free_input"}
    assert data["users"] == []
    assert data["source"] == "none"
    assert data["allow_free_input"] is True


def test_manual_confirm_users_works_without_host_node(monkeypatch, client):
    """用户列表是静态兜底数据源，Host 未初始化也必须可用（区别于 online-devices）。"""
    from unilabos.ros.nodes.presets.host_node import HostNode

    monkeypatch.setattr(HostNode, "get_instance", classmethod(lambda cls, timeout=None: None))
    resp = client.get("/api/v1/manual-confirm/users")
    assert resp.status_code == 200
    assert resp.json()["code"] == RespCode.Success
