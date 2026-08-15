"""FastAPI routes for the persisted Agent Lab conversation/tool protocol."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, HTTPException, Query

from unilabos.app.agent_lab.models import (
    AgentCapabilities,
    AgentSession,
    AgentSessionSummary,
    AgentToolCall,
    AgentTurn,
    CreateAgentSessionIn,
    ResolveToolCallIn,
    SendAgentMessageIn,
)
from unilabos.app.agent_lab.service import AgentLabService


_service: AgentLabService | None = None


def get_agent_lab_service() -> AgentLabService:
    global _service
    if _service is None:
        _service = AgentLabService()
    return _service


def create_agent_lab_router(service: AgentLabService | None = None) -> APIRouter:
    current = service or get_agent_lab_service()
    router = APIRouter(prefix="/api/v1/agent", tags=["agent-lab"])

    @router.get("/capabilities", response_model=AgentCapabilities)
    def capabilities():
        return current.capabilities()

    @router.get("/sessions", response_model=List[AgentSessionSummary])
    def sessions(limit: int = Query(default=50, ge=1, le=200)):
        return current.list_sessions(limit)

    @router.post("/sessions", response_model=AgentSession, status_code=201)
    def create_session(body: CreateAgentSessionIn):
        return current.create_session(title=body.title, context=body.context)

    @router.get("/sessions/{session_uuid}", response_model=AgentSession)
    def session_detail(session_uuid: str):
        try:
            return current.get_session(session_uuid)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Agent session not found") from exc

    @router.get("/sessions/{session_uuid}/export", response_model=AgentSession)
    def export_session(session_uuid: str):
        """Stable JSON exploration log for competition evidence and reproduction."""

        try:
            return current.get_session(session_uuid)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Agent session not found") from exc

    @router.post("/sessions/{session_uuid}/messages", response_model=AgentTurn)
    async def send_message(session_uuid: str, body: SendAgentMessageIn):
        try:
            return await current.send_message(
                session_uuid,
                content=body.content,
                context=body.context,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Agent session not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - provider failure must become a visible receipt
            raise HTTPException(status_code=502, detail=f"Agent provider failed: {exc}") from exc

    @router.post("/tool-calls/{tool_call_uuid}/approve", response_model=AgentToolCall)
    def approve_tool_call(tool_call_uuid: str, body: ResolveToolCallIn):
        try:
            return current.approve_tool_call(tool_call_uuid, body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/tool-calls/{tool_call_uuid}/reject", response_model=AgentToolCall)
    def reject_tool_call(tool_call_uuid: str, body: ResolveToolCallIn):
        try:
            return current.reject_tool_call(tool_call_uuid, body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return router


__all__ = ["create_agent_lab_router", "get_agent_lab_service"]
