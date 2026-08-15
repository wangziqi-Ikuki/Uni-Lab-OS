"""Wire models for the Agent Lab HTTP interface."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


AgentRole = Literal["system", "user", "assistant", "tool"]
ToolCallState = Literal["running", "awaiting_approval", "succeeded", "failed", "rejected"]


class AgentMessage(BaseModel):
    uuid: str
    session_uuid: str
    sequence: int
    role: AgentRole
    content: str
    tool_call_uuid: Optional[str] = None
    created_at: str


class AgentToolCall(BaseModel):
    uuid: str
    session_uuid: str
    message_uuid: Optional[str] = None
    name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    state: ToolCallState
    risk: Literal["read", "write", "execute"] = "read"
    requires_approval: bool = False
    approval_reason: str = ""
    created_at: str
    resolved_at: Optional[str] = None


class AgentSessionSummary(BaseModel):
    uuid: str
    title: str
    provider: str
    model: str
    status: str
    context: Dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class AgentSession(AgentSessionSummary):
    messages: List[AgentMessage] = Field(default_factory=list)
    tool_calls: List[AgentToolCall] = Field(default_factory=list)


class CreateAgentSessionIn(BaseModel):
    title: str = "实验环境探索"
    context: Dict[str, Any] = Field(default_factory=dict)


class SendAgentMessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    context: Dict[str, Any] = Field(default_factory=dict)


class ResolveToolCallIn(BaseModel):
    reason: str = Field(default="", max_length=2000)


class AgentTurn(BaseModel):
    session: AgentSession
    assistant_message: AgentMessage
    tool_calls: List[AgentToolCall] = Field(default_factory=list)


class AgentToolDefinition(BaseModel):
    name: str
    description: str
    input_schema: Dict[str, Any]
    risk: Literal["read", "write", "execute"]
    requires_approval: bool


class AgentCapabilities(BaseModel):
    status: str = "ok"
    provider: str
    model: str
    provider_configured: bool
    local_fallback: bool
    persistence: str
    driver_workspace: str
    tools: List[AgentToolDefinition]
