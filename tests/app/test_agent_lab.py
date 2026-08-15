from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from unilabos.app.agent_lab.api import create_agent_lab_router
from unilabos.app.agent_lab.provider import (
    LocalExplorerProvider,
    ProviderReply,
    ProviderToolCall,
)
from unilabos.app.agent_lab.service import AgentLabService
from unilabos.app.agent_lab.store import AgentLabStore
from unilabos.app.agent_lab.tools import AgentTool, AgentToolRegistry


class ScriptedProvider:
    name = "test"
    model = "test-model"
    configured = True

    def __init__(self, tool_name: str):
        self.tool_name = tool_name
        self.calls = 0

    async def complete(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            return ProviderReply(
                tool_calls=[
                    ProviderToolCall("provider-call-1", self.tool_name, {"value": 3})
                ]
            )
        return ProviderReply(content="已根据真实工具结果完成分析。")


class FakeTools:
    def __init__(self, tmp_path: Path, *, approval: bool):
        self.driver_workspace = tmp_path / "drivers"
        self.executions = []
        self.tool = AgentTool(
            name="mutate" if approval else "inspect",
            description="test tool",
            input_schema={"type": "object", "properties": {"value": {"type": "integer"}}},
            risk="execute" if approval else "read",
            requires_approval=approval,
            handler=self._execute,
        )

    def _execute(self, arguments):
        self.executions.append(dict(arguments))
        return {"observed": arguments["value"]}

    def definitions(self):
        return [self.tool.public_definition()]

    def openai_definitions(self):
        return [self.tool.openai_definition()]

    def get(self, name):
        if name != self.tool.name:
            raise ValueError(f"unknown Agent Lab tool: {name}")
        return self.tool

    def execute(self, name, arguments):
        return self.get(name).handler(arguments)


def _service(tmp_path: Path, *, approval: bool):
    tools = FakeTools(tmp_path, approval=approval)
    provider = ScriptedProvider(tools.tool.name)
    service = AgentLabService(
        store=AgentLabStore(str(tmp_path / "agent.db")),
        provider=provider,
        tools=tools,
    )
    return service, provider, tools


def test_read_tool_runs_and_persists_audited_turn(tmp_path):
    service, provider, tools = _service(tmp_path, approval=False)
    session = service.create_session(title="test", context={"route": "/devices"})

    import asyncio

    turn = asyncio.run(
        service.send_message(session["uuid"], content="inspect", context={"device": "d1"})
    )

    assert provider.calls == 2
    assert tools.executions == [{"value": 3}]
    assert turn["tool_calls"][0]["state"] == "succeeded"
    detail = service.get_session(session["uuid"])
    assert detail["context"] == {"route": "/devices", "device": "d1"}
    assert [message["role"] for message in detail["messages"]] == [
        "system",
        "user",
        "tool",
        "assistant",
    ]


def test_execute_tool_waits_for_approval_and_is_idempotent(tmp_path):
    service, _provider, tools = _service(tmp_path, approval=True)
    session = service.create_session(title="approval")

    import asyncio

    turn = asyncio.run(service.send_message(session["uuid"], content="run"))
    pending = turn["tool_calls"][0]
    assert pending["state"] == "awaiting_approval"
    assert tools.executions == []

    resolved = service.approve_tool_call(pending["uuid"], "operator checked target")
    assert resolved["state"] == "succeeded"
    assert tools.executions == [{"value": 3}]

    try:
        service.approve_tool_call(pending["uuid"])
    except ValueError as error:
        assert "not awaiting approval" in str(error)
    else:
        raise AssertionError("second approval must not execute twice")
    assert tools.executions == [{"value": 3}]


def test_agent_http_contract(tmp_path):
    service, _provider, tools = _service(tmp_path, approval=True)
    app = FastAPI()
    app.include_router(create_agent_lab_router(service))
    client = TestClient(app)

    capabilities = client.get("/api/v1/agent/capabilities")
    assert capabilities.status_code == 200
    assert capabilities.json()["tools"][0]["requires_approval"] is True

    created = client.post(
        "/api/v1/agent/sessions",
        json={"title": "HTTP test", "context": {"route": "/"}},
    )
    assert created.status_code == 201
    session_uuid = created.json()["uuid"]

    turn = client.post(
        f"/api/v1/agent/sessions/{session_uuid}/messages",
        json={"content": "run"},
    )
    assert turn.status_code == 200
    tool_call = turn.json()["tool_calls"][0]
    assert tool_call["state"] == "awaiting_approval"
    assert tools.executions == []

    rejected = client.post(
        f"/api/v1/agent/tool-calls/{tool_call['uuid']}/reject",
        json={"reason": "wrong device"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["state"] == "rejected"
    assert tools.executions == []

    exported = client.get(f"/api/v1/agent/sessions/{session_uuid}/export")
    assert exported.status_code == 200
    assert exported.json()["tool_calls"][0]["state"] == "rejected"


def test_local_explorer_driver_write_is_truthful_and_approval_gated(tmp_path):
    import asyncio

    driver_workspace = tmp_path / "agent-drivers"
    service = AgentLabService(
        store=AgentLabStore(str(tmp_path / "agent.db")),
        provider=LocalExplorerProvider(),
        tools=AgentToolRegistry(str(driver_workspace)),
    )
    session = service.create_session(title="driver")
    turn = asyncio.run(
        service.send_message(
            session["uuid"],
            content=(
                '/tool write_driver_file {"filename":"demo_driver.py",'
                '"content":"class DemoDriver:\\n    pass\\n"}'
            ),
        )
    )

    pending = turn["tool_calls"][0]
    target = driver_workspace / "demo_driver.py"
    assert pending["state"] == "awaiting_approval"
    assert not target.exists()
    assert "尚未执行" in turn["assistant_message"]["content"]
    assert "已完成" not in turn["assistant_message"]["content"]

    resolved = service.approve_tool_call(pending["uuid"], "reviewed source")
    assert resolved["state"] == "succeeded"
    assert target.read_text(encoding="utf-8") == "class DemoDriver:\n    pass\n"
