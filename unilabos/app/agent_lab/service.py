"""Auditable Agent loop that mediates model tool calls and Host side effects."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from unilabos.app.agent_lab.provider import AgentProvider, provider_from_environment
from unilabos.app.agent_lab.store import AgentLabStore
from unilabos.app.agent_lab.tools import AgentToolRegistry


SYSTEM_PROMPT = """You are UniLabOS Agent Lab, an auditable scientific environment explorer.
Use tools to inspect actual Host, Slave, device, workflow, Material and Site state before making claims.
Read-only tools may run automatically. Any tool marked approval-required creates a proposal and MUST
wait for the human approval endpoint; never claim a device moved or a file was written before its
tool result says succeeded. Prefer narrow testable experiments, preserve handle parameters, and
summarize observations, hypotheses, actions, feedback, and next decisions. Do not invent device IDs,
action schemas, inventory UUIDs, results, or successful execution.
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_agent_db_path() -> str:
    configured = os.getenv("UNILABOS_AGENT_DB", "").strip()
    if configured:
        return str(Path(configured).expanduser().resolve())
    return str((Path.home() / ".unilabos" / "agent_lab.db").resolve())


class AgentLabService:
    def __init__(
        self,
        *,
        store: Optional[AgentLabStore] = None,
        provider: Optional[AgentProvider] = None,
        tools: Optional[AgentToolRegistry] = None,
    ):
        self.store = store or AgentLabStore(default_agent_db_path())
        self.provider = provider or provider_from_environment()
        self.tools = tools or AgentToolRegistry()

    def capabilities(self) -> Dict[str, Any]:
        return {
            "status": "ok",
            "provider": self.provider.name,
            "model": self.provider.model,
            "provider_configured": bool(self.provider.configured),
            "local_fallback": self.provider.name == "local_explorer",
            "persistence": self.store.path,
            "driver_workspace": str(self.tools.driver_workspace),
            "tools": self.tools.definitions(),
        }

    def create_session(
        self, *, title: str, context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        now = _now()
        session_uuid = str(uuid4())
        self.store.create_session(
            {
                "uuid": session_uuid,
                "title": title.strip() or "实验环境探索",
                "provider": self.provider.name,
                "model": self.provider.model,
                "status": "active",
                "context": context or {},
                "created_at": now,
                "updated_at": now,
            }
        )
        self.store.append_message(
            {
                "uuid": str(uuid4()),
                "session_uuid": session_uuid,
                "role": "system",
                "content": SYSTEM_PROMPT,
                "created_at": now,
            }
        )
        return self.get_session(session_uuid)

    def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.store.list_sessions(limit)

    def get_session(self, session_uuid: str) -> Dict[str, Any]:
        session = self.store.get_session(session_uuid)
        if session is None:
            raise KeyError(session_uuid)
        return {
            **session,
            "messages": self.store.list_messages(session_uuid),
            "tool_calls": self.store.list_tool_calls(session_uuid),
        }

    def _provider_messages(self, session_uuid: str) -> List[Dict[str, Any]]:
        messages: List[Dict[str, Any]] = []
        for message in self.store.list_messages(session_uuid):
            role = message["role"]
            if role == "tool":
                # Historical tool messages cannot be sent as OpenAI ``tool``
                # messages without replaying the matching assistant tool_calls.
                # Preserve the evidence as normal assistant context instead.
                messages.append(
                    {
                        "role": "assistant",
                        "content": (
                            f"[Audited tool result {message.get('tool_call_uuid') or ''}]\n"
                            f"{message['content']}"
                        ),
                    }
                )
            else:
                messages.append({"role": role, "content": message["content"]})
        return messages

    def _append_message(
        self,
        session_uuid: str,
        role: str,
        content: str,
        *,
        tool_call_uuid: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.store.append_message(
            {
                "uuid": str(uuid4()),
                "session_uuid": session_uuid,
                "role": role,
                "content": content,
                "tool_call_uuid": tool_call_uuid,
                "created_at": _now(),
            }
        )

    async def send_message(
        self,
        session_uuid: str,
        *,
        content: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        session = self.store.get_session(session_uuid)
        if session is None:
            raise KeyError(session_uuid)
        if context:
            merged_context = {**session.get("context", {}), **context}
            self.store.update_session_context(session_uuid, merged_context, _now())
        self._append_message(session_uuid, "user", content)
        provider_messages = self._provider_messages(session_uuid)
        created_calls: List[Dict[str, Any]] = []
        final_content = ""

        for _round in range(6):
            reply = await self.provider.complete(
                provider_messages,
                self.tools.openai_definitions(),
            )
            if not reply.tool_calls:
                final_content = reply.content or "我没有产生可执行结论，请补充实验目标。"
                break

            assistant_tool_calls: List[Dict[str, Any]] = []
            for requested in reply.tool_calls:
                assistant_tool_calls.append(
                    {
                        "id": requested.id,
                        "type": "function",
                        "function": {
                            "name": requested.name,
                            "arguments": json.dumps(requested.arguments, ensure_ascii=False),
                        },
                    }
                )
            provider_messages.append(
                {
                    "role": "assistant",
                    "content": reply.content or None,
                    "tool_calls": assistant_tool_calls,
                }
            )

            for requested in reply.tool_calls:
                tool_call_uuid = str(uuid4())
                now = _now()
                tool = None
                try:
                    tool = self.tools.get(requested.name)
                except ValueError as exc:
                    failed = self.store.create_tool_call(
                        {
                            "uuid": tool_call_uuid,
                            "session_uuid": session_uuid,
                            "name": requested.name,
                            "arguments": requested.arguments,
                            "result": {"error": str(exc)},
                            "state": "failed",
                            "risk": "read",
                            "requires_approval": False,
                            "created_at": now,
                            "resolved_at": now,
                        }
                    )
                    result = failed["result"]
                    created_calls.append(failed)
                if tool is None:
                    pass
                elif tool.requires_approval:
                    pending = self.store.create_tool_call(
                        {
                            "uuid": tool_call_uuid,
                            "session_uuid": session_uuid,
                            "name": tool.name,
                            "arguments": requested.arguments,
                            "result": {
                                "status": "awaiting_approval",
                                "message": "Human approval is required before this side effect.",
                            },
                            "state": "awaiting_approval",
                            "risk": tool.risk,
                            "requires_approval": True,
                            "created_at": now,
                        }
                    )
                    result = pending["result"]
                    created_calls.append(pending)
                else:
                    running = self.store.create_tool_call(
                        {
                            "uuid": tool_call_uuid,
                            "session_uuid": session_uuid,
                            "name": tool.name,
                            "arguments": requested.arguments,
                            "state": "running",
                            "risk": tool.risk,
                            "requires_approval": False,
                            "created_at": now,
                        }
                    )
                    try:
                        result = self.tools.execute(tool.name, requested.arguments)
                        finished = self.store.finish_tool_call(
                            tool_call_uuid,
                            state="succeeded",
                            result=result,
                            resolved_at=_now(),
                        )
                    except Exception as exc:  # noqa: BLE001 - tool failure is a journaled observation
                        result = {"error": str(exc), "type": type(exc).__name__}
                        finished = self.store.finish_tool_call(
                            tool_call_uuid,
                            state="failed",
                            result=result,
                            resolved_at=_now(),
                        )
                    created_calls.append(finished or running)

                result_text = json.dumps(result, ensure_ascii=False, default=str)
                self._append_message(
                    session_uuid,
                    "tool",
                    result_text,
                    tool_call_uuid=tool_call_uuid,
                )
                provider_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": requested.id,
                        "name": requested.name,
                        "content": result_text,
                    }
                )
        else:
            final_content = "工具探索轮次达到上限。我已保留全部调用日志，请缩小问题后继续。"

        assistant = self._append_message(session_uuid, "assistant", final_content)
        return {
            "session": self.get_session(session_uuid),
            "assistant_message": assistant,
            "tool_calls": created_calls,
        }

    def approve_tool_call(self, tool_call_uuid: str, reason: str = "") -> Dict[str, Any]:
        claimed = self.store.claim_tool_call(
            tool_call_uuid,
            approval_reason=reason or "approved in Agent Lab UI",
        )
        if claimed is None:
            raise ValueError("tool call is not awaiting approval")
        try:
            result = self.tools.execute(claimed["name"], claimed["arguments"])
            state = "succeeded"
        except Exception as exc:  # noqa: BLE001 - side-effect failure is still a terminal receipt
            result = {"error": str(exc), "type": type(exc).__name__}
            state = "failed"
        finished = self.store.finish_tool_call(
            tool_call_uuid,
            state=state,
            result=result,
            resolved_at=_now(),
        )
        if finished is None:
            raise RuntimeError("tool call terminal update failed")
        self._append_message(
            claimed["session_uuid"],
            "tool",
            json.dumps(result, ensure_ascii=False, default=str),
            tool_call_uuid=tool_call_uuid,
        )
        self._append_message(
            claimed["session_uuid"],
            "assistant",
            f"审批工具 `{claimed['name']}` 已{('执行完成' if state == 'succeeded' else '执行失败')}。",
        )
        return finished

    def reject_tool_call(self, tool_call_uuid: str, reason: str = "") -> Dict[str, Any]:
        result = {"status": "rejected", "reason": reason or "rejected in Agent Lab UI"}
        rejected = self.store.resolve_tool_call(
            tool_call_uuid,
            state="rejected",
            result=result,
            approval_reason=result["reason"],
            resolved_at=_now(),
        )
        if rejected is None:
            raise ValueError("tool call is not awaiting approval")
        self._append_message(
            rejected["session_uuid"],
            "assistant",
            f"已拒绝工具 `{rejected['name']}`，未产生副作用。",
        )
        return rejected
