"""MCP-shaped tools backed by the Host microbackend's service layer."""

from __future__ import annotations

import ast
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal
from uuid import uuid4


ToolRisk = Literal["read", "write", "execute"]


def _jsonable(value: Any) -> Any:
    """Return a bounded JSON-compatible copy without leaking runtime objects."""

    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    input_schema: Dict[str, Any]
    risk: ToolRisk
    requires_approval: bool
    handler: Callable[[Dict[str, Any]], Any]

    def public_definition(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "risk": self.risk,
            "requires_approval": self.requires_approval,
        }

    def openai_definition(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


class AgentToolRegistry:
    """Explicit allow-list; there is intentionally no shell or arbitrary HTTP tool."""

    def __init__(self, driver_workspace: str = ""):
        self.driver_workspace = self._resolve_driver_workspace(driver_workspace)
        self._tools = {tool.name: tool for tool in self._build_tools()}

    @staticmethod
    def _resolve_driver_workspace(configured: str) -> Path:
        configured = str(configured or os.getenv("UNILABOS_AGENT_DRIVER_WORKSPACE", "")).strip()
        if configured:
            return Path(configured).expanduser().resolve()
        try:
            from unilabos.config.config import BasicConfig

            working_dir = str(BasicConfig.working_dir or "").strip()
        except Exception:  # noqa: BLE001 - capability inspection must remain available
            working_dir = ""
        root = Path(working_dir).expanduser().resolve() if working_dir else Path.home() / ".unilabos"
        return (root / "agent_drivers").resolve()

    def definitions(self) -> List[Dict[str, Any]]:
        return [tool.public_definition() for tool in self._tools.values()]

    def openai_definitions(self) -> List[Dict[str, Any]]:
        return [tool.openai_definition() for tool in self._tools.values()]

    def get(self, name: str) -> AgentTool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ValueError(f"unknown Agent Lab tool: {name}") from exc

    def execute(self, name: str, arguments: Dict[str, Any]) -> Any:
        tool = self.get(name)
        if not isinstance(arguments, dict):
            raise ValueError("tool arguments must be an object")
        return _jsonable(tool.handler(arguments))

    def _build_tools(self) -> List[AgentTool]:
        object_schema = {"type": "object", "additionalProperties": False}
        return [
            AgentTool(
                "inspect_environment",
                "Inspect Host identity, online devices, HostLink peers, scheduler state and inventory counts.",
                {**object_schema, "properties": {}},
                "read",
                False,
                self._inspect_environment,
            ),
            AgentTool(
                "list_device_actions",
                "List actions exposed by one device, or summarize actions for all online devices.",
                {
                    **object_schema,
                    "properties": {"device_id": {"type": "string"}},
                },
                "read",
                False,
                self._list_device_actions,
            ),
            AgentTool(
                "get_action_schema",
                "Read the exact action parameter schema, defaults, handles and placeholder keys.",
                {
                    **object_schema,
                    "properties": {
                        "device_id": {"type": "string"},
                        "action_name": {"type": "string"},
                    },
                    "required": ["device_id", "action_name"],
                },
                "read",
                False,
                self._get_action_schema,
            ),
            AgentTool(
                "query_inventory",
                "Query Host-authoritative resource templates, materials, sites, lots, instances or ledger.",
                {
                    **object_schema,
                    "properties": {
                        "kind": {
                            "type": "string",
                            "enum": ["templates", "materials", "sites", "lots", "instances", "ledger"],
                        },
                        "query": {"type": "string"},
                        "material_uuid": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    },
                    "required": ["kind"],
                },
                "read",
                False,
                self._query_inventory,
            ),
            AgentTool(
                "inspect_workflows",
                "Inspect live workflow DAGs, in-flight jobs and scheduler counters.",
                {**object_schema, "properties": {}},
                "read",
                False,
                self._inspect_workflows,
            ),
            AgentTool(
                "validate_workflow",
                "Validate a complete Edge workflow including handles without executing it.",
                {
                    **object_schema,
                    "properties": {"workflow": {"type": "object"}},
                    "required": ["workflow"],
                },
                "read",
                False,
                self._validate_workflow,
            ),
            AgentTool(
                "submit_workflow",
                "Submit a validated workflow DAG to the Host scheduler. This can move real devices.",
                {
                    **object_schema,
                    "properties": {"workflow": {"type": "object"}},
                    "required": ["workflow"],
                },
                "execute",
                True,
                self._submit_workflow,
            ),
            AgentTool(
                "invoke_device_action",
                "Run one device action through the Host scheduler as an auditable one-node workflow.",
                {
                    **object_schema,
                    "properties": {
                        "device_id": {"type": "string"},
                        "action_name": {"type": "string"},
                        "params": {"type": "object"},
                        "workflow_id": {"type": "string"},
                    },
                    "required": ["device_id", "action_name"],
                },
                "execute",
                True,
                self._invoke_device_action,
            ),
            AgentTool(
                "cancel_workflow",
                "Cancel a running workflow and propagate cancellation to in-flight device jobs.",
                {
                    **object_schema,
                    "properties": {"workflow_id": {"type": "string"}},
                    "required": ["workflow_id"],
                },
                "execute",
                True,
                self._cancel_workflow,
            ),
            AgentTool(
                "validate_driver_code",
                "Parse a proposed Python driver and report declared classes/actions without writing files.",
                {
                    **object_schema,
                    "properties": {"content": {"type": "string"}},
                    "required": ["content"],
                },
                "read",
                False,
                self._validate_driver_code,
            ),
            AgentTool(
                "write_driver_file",
                "Write validated Python driver source into the bounded Agent driver workspace. Restart/scanning is separate.",
                {
                    **object_schema,
                    "properties": {
                        "filename": {"type": "string", "pattern": "^[A-Za-z0-9_\\-]+\\.py$"},
                        "content": {"type": "string"},
                    },
                    "required": ["filename", "content"],
                },
                "write",
                True,
                self._write_driver_file,
            ),
        ]

    def _inspect_environment(self, _arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.scheduler.integration import (
            get_edge_scheduler,
            get_inventory_service,
        )
        from unilabos.app.web.utils.host_utils import get_host_node_info
        from unilabos.hostlink.client import get_hostlink_client
        from unilabos.hostlink.server import get_hostlink_server

        host = get_host_node_info()
        scheduler = get_edge_scheduler()
        inventory = get_inventory_service()
        server = get_hostlink_server()
        client = get_hostlink_client()
        inventory_counts: Dict[str, int] = {}
        if inventory is not None:
            snapshot = inventory.store.snapshot_rows()
            inventory_counts = {key: len(value) for key, value in snapshot.items()}
        return {
            "host": host,
            "hostlink": {
                "role": "host" if server else ("slave" if client else "disabled"),
                "peers": server.peers() if server else [],
                "client_online": bool(client and client.online),
            },
            "scheduler": scheduler.snapshot() if scheduler is not None else {"enabled": False},
            "inventory": {
                "enabled": inventory is not None,
                "counts": inventory_counts,
            },
            "driver_workspace": str(self.driver_workspace),
        }

    def _list_device_actions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.web.controller import get_device_actions, get_online_devices

        device_id = str(arguments.get("device_id") or "").strip()
        if device_id:
            ok, data = get_device_actions(device_id)
            if not ok:
                raise ValueError(str(data.get("error") if isinstance(data, dict) else data))
            return data
        ok, online = get_online_devices()
        if not ok:
            raise ValueError(str(online.get("error") if isinstance(online, dict) else online))
        result: Dict[str, Any] = {"devices": {}, "total_count": online.get("total_count", 0)}
        for current_id in list((online.get("online_devices") or {}).keys())[:20]:
            action_ok, actions = get_device_actions(current_id)
            result["devices"][current_id] = actions if action_ok else {"error": actions}
        return result

    @staticmethod
    def _get_action_schema(arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.web.controller import get_action_schema

        ok, data = get_action_schema(
            str(arguments.get("device_id") or ""),
            str(arguments.get("action_name") or ""),
        )
        if not ok:
            raise ValueError(str(data.get("error") if isinstance(data, dict) else data))
        return data

    @staticmethod
    def _query_inventory(arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.scheduler.integration import get_inventory_service
        from unilabos.app.scheduler.inventory.backend_contract import BackendResourceService

        inventory = get_inventory_service()
        if inventory is None:
            raise RuntimeError("Host inventory microbackend is not enabled")
        kind = str(arguments.get("kind") or "")
        query = str(arguments.get("query") or "")
        limit = max(1, min(int(arguments.get("limit") or 20), 100))
        resources = BackendResourceService(inventory.store)
        if kind == "templates":
            return resources.list_resource_templates(
                limit=limit, cursor_uuid=None, keyword=query, resource_type=""
            )
        if kind == "materials":
            return resources.list_materials(
                page=1,
                page_size=limit,
                name=query,
                barcode="",
                resource_template_uuid=None,
                with_children=True,
            )
        if kind == "sites":
            material_uuid = str(arguments.get("material_uuid") or "")
            if not material_uuid:
                raise ValueError("material_uuid is required for sites")
            return {"items": resources.list_sites(material_uuid)}
        if kind == "lots":
            return {"items": inventory.store.list_lots(limit)}
        if kind == "instances":
            return {"items": inventory.store.list_instances(limit=limit)}
        if kind == "ledger":
            return {"items": inventory.store.list_ledger(limit=limit)}
        raise ValueError(f"unsupported inventory query kind: {kind}")

    @staticmethod
    def _inspect_workflows(_arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.scheduler.integration import get_edge_scheduler

        scheduler = get_edge_scheduler()
        if scheduler is None:
            raise RuntimeError("Edge scheduler is not enabled")
        return scheduler.snapshot()

    @staticmethod
    def _normalized_workflow(arguments: Dict[str, Any]) -> tuple[Any, Dict[str, Any]]:
        from unilabos.app.scheduler.dag_state import WorkflowRun
        from unilabos.app.scheduler.models import spec_from_dict

        workflow = arguments.get("workflow")
        if not isinstance(workflow, dict):
            raise ValueError("workflow must be an object")
        workflow = dict(workflow)
        workflow.setdefault("workflow_id", f"agent-{uuid4()}")
        spec = spec_from_dict(workflow)
        if not spec.nodes:
            raise ValueError("workflow.nodes must not be empty")
        WorkflowRun(spec)  # cycle/reference validation without scheduling side effects
        return spec, workflow

    @classmethod
    def _validate_workflow(cls, arguments: Dict[str, Any]) -> Dict[str, Any]:
        spec, workflow = cls._normalized_workflow(arguments)
        return {
            "valid": True,
            "workflow_id": spec.workflow_id,
            "node_count": len(spec.nodes),
            "edge_count": len(spec.edges),
            "handle_count": len(spec.handles),
            "workflow": workflow,
        }

    @classmethod
    def _submit_workflow(cls, arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.scheduler.integration import get_edge_scheduler

        scheduler = get_edge_scheduler()
        if scheduler is None:
            raise RuntimeError("Edge scheduler is not enabled")
        spec, _workflow = cls._normalized_workflow(arguments)
        return {
            "workflow_id": spec.workflow_id,
            "submission": scheduler.submit_workflow(spec),
        }

    @classmethod
    def _invoke_device_action(cls, arguments: Dict[str, Any]) -> Dict[str, Any]:
        device_id = str(arguments.get("device_id") or "").strip()
        action_name = str(arguments.get("action_name") or "").strip()
        if not device_id or not action_name:
            raise ValueError("device_id and action_name are required")
        workflow_id = str(arguments.get("workflow_id") or f"agent-action-{uuid4()}")
        workflow = {
            "workflow_id": workflow_id,
            "nodes": [
                {
                    "id": "action",
                    "device_id": device_id,
                    "action_name": action_name,
                    "action_type": "goal",
                    "param": dict(arguments.get("params") or {}),
                    "node_type": "ILab",
                }
            ],
            "edges": [],
            "handles": [],
            "priority": "normal",
        }
        return cls._submit_workflow({"workflow": workflow})

    @staticmethod
    def _cancel_workflow(arguments: Dict[str, Any]) -> Dict[str, Any]:
        from unilabos.app.scheduler.integration import get_edge_scheduler

        scheduler = get_edge_scheduler()
        if scheduler is None:
            raise RuntimeError("Edge scheduler is not enabled")
        workflow_id = str(arguments.get("workflow_id") or "")
        if not workflow_id:
            raise ValueError("workflow_id is required")
        if not scheduler.cancel_workflow(workflow_id):
            raise ValueError(f"workflow not found: {workflow_id}")
        return {"workflow_id": workflow_id, "state": "canceled"}

    @staticmethod
    def _validate_driver_code(arguments: Dict[str, Any]) -> Dict[str, Any]:
        content = str(arguments.get("content") or "")
        if not content.strip():
            raise ValueError("driver content is required")
        if len(content.encode("utf-8")) > 512_000:
            raise ValueError("driver content exceeds 512 KiB")
        tree = ast.parse(content, filename="<agent-driver>")
        classes = [node.name for node in tree.body if isinstance(node, ast.ClassDef)]
        functions = [node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        decorators = sorted(
            {
                getattr(decorator.func, "id", "")
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                for decorator in node.decorator_list
                if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Name)
            }
            - {""}
        )
        return {
            "valid": True,
            "classes": classes,
            "functions": functions,
            "decorators": decorators,
            "bytes": len(content.encode("utf-8")),
        }

    def _write_driver_file(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        filename = str(arguments.get("filename") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.py", filename):
            raise ValueError("filename must be a simple .py basename")
        content = str(arguments.get("content") or "")
        validation = self._validate_driver_code({"content": content})
        self.driver_workspace.mkdir(parents=True, exist_ok=True)
        target = (self.driver_workspace / filename).resolve()
        if target.parent != self.driver_workspace:
            raise ValueError("driver path escapes the configured workspace")
        fd, temporary_name = tempfile.mkstemp(
            dir=str(self.driver_workspace), prefix=f".{filename}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, target)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
        return {
            "written": True,
            "path": str(target),
            "validation": validation,
            "next_step": f"restart or scan UniLabOS with --devices {self.driver_workspace}",
            "written_at": time.time(),
        }
