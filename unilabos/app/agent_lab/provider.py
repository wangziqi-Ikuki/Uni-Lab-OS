"""Provider adapters for Agent Lab.

The production path is OpenAI-compatible and keeps credentials on the Host. A
deterministic local explorer remains available so the environment is usable
without an external model and in competition demos with unreliable internet.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Protocol
from uuid import uuid4

import httpx


@dataclass
class ProviderToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class ProviderReply:
    content: str = ""
    tool_calls: List[ProviderToolCall] = field(default_factory=list)


class AgentProvider(Protocol):
    name: str
    model: str
    configured: bool

    async def complete(
        self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]
    ) -> ProviderReply: ...


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 90.0,
        thinking: str = "",
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.thinking = thinking if thinking in {"enabled", "disabled"} else ""
        self.configured = bool(self.base_url and self.model)

    @property
    def endpoint(self) -> str:
        return f"{self.base_url}/chat/completions"

    async def complete(
        self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]
    ) -> ProviderReply:
        if not self.configured:
            raise RuntimeError("OpenAI-compatible Agent provider is not configured")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if self.thinking:
            payload["thinking"] = {"type": self.thinking}
        if self.thinking != "enabled":
            payload["temperature"] = 0.2
        if tools:
            payload["tools"] = tools
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            response = await client.post(self.endpoint, headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
        try:
            message = body["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("model response does not contain choices[0].message") from exc
        calls: List[ProviderToolCall] = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") or {}
            raw_arguments = function.get("arguments") or "{}"
            if isinstance(raw_arguments, str):
                try:
                    arguments = json.loads(raw_arguments)
                except ValueError as exc:
                    raise RuntimeError(
                        f"model returned invalid JSON arguments for {function.get('name')}"
                    ) from exc
            elif isinstance(raw_arguments, dict):
                arguments = raw_arguments
            else:
                arguments = {}
            calls.append(
                ProviderToolCall(
                    id=str(raw.get("id") or uuid4()),
                    name=str(function.get("name") or ""),
                    arguments=arguments,
                )
            )
        return ProviderReply(content=str(message.get("content") or ""), tool_calls=calls)


class LocalExplorerProvider:
    """Small offline planner that exercises the exact same tool/approval loop."""

    name = "local_explorer"
    model = "unilabos-environment-explorer-v1"
    configured = True

    async def complete(
        self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]
    ) -> ProviderReply:
        if messages and messages[-1].get("role") == "tool":
            tool_name = str(messages[-1].get("name") or "工具")
            content = str(messages[-1].get("content") or "")
            try:
                audited_result = json.loads(content)
            except (TypeError, ValueError):
                audited_result = None
            if (
                isinstance(audited_result, dict)
                and audited_result.get("status") == "awaiting_approval"
            ):
                return ProviderReply(
                    content=(
                        f"`{tool_name}` 已生成待审批计划，尚未执行，也没有产生副作用。"
                        "请在工具卡片中核对参数后批准或拒绝。"
                    )
                )
            return ProviderReply(
                content=(
                    f"已完成 `{tool_name}`。这是环境返回的可审计结果：\n\n"
                    f"```json\n{content[:7000]}\n```\n\n"
                    "你可以继续让我查看动作参数、物料/Site、工作流，或提出一个需要审批的执行计划。"
                )
            )

        user_content = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                user_content = str(message.get("content") or "")
                break
        explicit = re.match(r"\s*/tool\s+([A-Za-z0-9_]+)(?:\s+(\{.*\}))?\s*$", user_content, re.S)
        if explicit:
            try:
                arguments = json.loads(explicit.group(2) or "{}")
            except ValueError:
                return ProviderReply(content="`/tool` 后面的参数必须是 JSON object。")
            return ProviderReply(
                tool_calls=[
                    ProviderToolCall(
                        id=f"local-{uuid4()}",
                        name=explicit.group(1),
                        arguments=arguments,
                    )
                ]
            )

        lowered = user_content.lower()
        if any(word in lowered for word in ("物料", "库存", "material", "inventory", "site")):
            kind = "sites" if "site" in lowered or "库位" in lowered else "materials"
            return ProviderReply(
                tool_calls=[ProviderToolCall(f"local-{uuid4()}", "query_inventory", {"kind": kind, "limit": 20})]
            )
        if any(word in lowered for word in ("动作", "action", "设备能做", "设备能力")):
            return ProviderReply(
                tool_calls=[ProviderToolCall(f"local-{uuid4()}", "list_device_actions", {})]
            )
        if any(word in lowered for word in ("工作流", "workflow", "任务", "调度")):
            return ProviderReply(
                tool_calls=[ProviderToolCall(f"local-{uuid4()}", "inspect_workflows", {})]
            )
        if any(word in lowered for word in ("执行", "控制设备", "写驱动", "运行设备")):
            return ProviderReply(
                content=(
                    "执行和写文件属于审批操作，我不会猜测目标。请给出设备 ID、动作名与 JSON 参数，"
                    "或使用 `/tool invoke_device_action {\"device_id\":\"...\",\"action_name\":\"...\",\"params\":{}}`。"
                )
            )
        return ProviderReply(
            tool_calls=[ProviderToolCall(f"local-{uuid4()}", "inspect_environment", {})]
        )


def provider_from_environment() -> AgentProvider:
    base_url = os.getenv("UNILABOS_AGENT_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("UNILABOS_AGENT_MODEL", "").strip()
    api_key = os.getenv("UNILABOS_AGENT_API_KEY", "").strip()
    thinking = os.getenv("UNILABOS_AGENT_THINKING", "").strip().lower()
    if base_url and model:
        if base_url.endswith("/chat/completions"):
            base_url = base_url[: -len("/chat/completions")]
        # DeepSeek V4 defaults to thinking mode, which requires replaying
        # reasoning_content between tool sub-turns. Agent Lab's generic
        # OpenAI-compatible adapter deliberately uses non-thinking mode unless
        # the operator opts in to provider-specific reasoning replay.
        if not thinking and "api.deepseek.com" in base_url.lower():
            thinking = "disabled"
        return OpenAICompatibleProvider(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_seconds=float(os.getenv("UNILABOS_AGENT_TIMEOUT", "90")),
            thinking=thinking,
        )
    return LocalExplorerProvider()
