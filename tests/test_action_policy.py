import asyncio
import ast
import json
import time

import pytest

from unilabos.app.ws_client import MessageProcessor, QueueItem, WebSocketClient
from unilabos.registry.action_policy import (
    ERROR_DECISION_TARGET_BACKEND,
    ERROR_DECISION_TARGET_MICRO_BACKEND,
    SUCCESS_TYPE_NORMAL,
    SUCCESS_TYPE_OPERATOR_INTERVENTION,
    SUCCESS_TYPE_SKIP,
    normalize_error_policy,
    resolve_error_options,
)
from unilabos.registry.ast_registry_scanner import (
    _collect_imports,
    _extract_class_body,
)
from unilabos.registry.decorators import action, get_action_meta
from unilabos.ros.nodes.presets.host_node import HostNode
from unilabos.utils.type_check import (
    get_result_info_str,
    serialize_result_info,
)


class CommunicationError(Exception):
    pass


class ModbusCommunicationError(CommunicationError):
    pass


def _policy():
    return {
        "options": {
            "CommunicationError": [
                {"action": "retry", "label": "重试"},
                {
                    "action": "reset_connection",
                    "label": "审批后重置连接",
                    "fallback_action": {
                        "action_name": "reset",
                        "params": {"channel": 2},
                    },
                },
            ],
            "*": [{"action": "abort", "label": "终止"}],
        },
        "max_retries": 2,
        "decision_timeout_seconds": 30,
    }


def test_policy_matches_exception_mro_and_preserves_server_action():
    policy = normalize_error_policy(_policy())

    options = resolve_error_options(
        policy,
        ModbusCommunicationError("offline"),
    )

    assert [option["action"] for option in options] == [
        "retry",
        "reset_connection",
    ]
    assert options[1]["fallback_action"] == {
        "action_name": "reset",
        "params": {"channel": 2},
    }


def test_policy_uses_wildcard_for_unmatched_exception():
    policy = normalize_error_policy(_policy())

    assert resolve_error_options(policy, ValueError("bad")) == [
        {"action": "abort", "label": "终止"}
    ]


def test_policy_accepts_legacy_fallback_action_string():
    policy = normalize_error_policy(
        {
            "options": {
                "ValueError": [
                    {
                        "action": "reset",
                        "label": "重置",
                        "fallback_action": "reset_device",
                    }
                ]
            }
        }
    )

    assert policy["options"]["ValueError"][0]["fallback_action"] == {
        "action_name": "reset_device",
        "params": {},
    }


def test_action_exposes_normalized_policy_in_runtime_and_registry_meta():
    @action(error_policy=_policy())
    def run(self):
        return None

    assert run._action_error_policy == get_action_meta(run)["error_policy"]
    assert run._action_error_policy["options"]["CommunicationError"][1][
        "fallback_action"
    ]["params"] == {"channel": 2}


def test_ast_scanner_preserves_exception_class_option_mapping():
    source = """
from unilabos.registry.decorators import action

class Driver:
    @action(error_policy={
        "options": {
            "ValueError": [
                {
                    "action": "inspect",
                    "label": "人工检查",
                    "fallback_action": {
                        "action_name": "inspect_device",
                        "params": {"station": "A"},
                    },
                }
            ]
        }
    })
    def run(self):
        pass
"""
    tree = ast.parse(source)
    class_node = next(
        node for node in tree.body if isinstance(node, ast.ClassDef)
    )
    extracted = _extract_class_body(class_node, _collect_imports(tree))

    value_error_options = extracted["actions"]["run"]["action_args"][
        "error_policy"
    ]["options"]["ValueError"]
    assert value_error_options[0]["fallback_action"]["params"] == {
        "station": "A"
    }


@pytest.mark.parametrize(
    ("suc_type", "return_value"),
    [
        (SUCCESS_TYPE_NORMAL, {"value": 1}),
        (SUCCESS_TYPE_SKIP, None),
        (SUCCESS_TYPE_OPERATOR_INTERVENTION, {"recovered": True}),
    ],
)
def test_result_info_distinguishes_three_success_types(suc_type, return_value):
    encoded = json.loads(
        get_result_info_str("", True, return_value, suc_type=suc_type)
    )
    serialized = serialize_result_info(
        "",
        True,
        return_value,
        suc_type=suc_type,
    )

    assert encoded == serialized
    assert encoded["suc"] is True
    assert encoded["suc_type"] == suc_type
    assert encoded["return_value"] == return_value


def test_failed_result_does_not_claim_success_type():
    result = serialize_result_info("failed", False, None)

    assert result == {"error": "failed", "suc": False, "return_value": None}


def test_policy_rejects_empty_class_options():
    with pytest.raises(ValueError, match="非空列表"):
        normalize_error_policy({"options": {"ValueError": []}})


def test_policy_rejects_duplicate_actions_for_one_exception():
    with pytest.raises(ValueError, match="重复 action"):
        normalize_error_policy(
            {
                "options": {
                    "ValueError": [
                        {"action": "retry", "label": "重试一次"},
                        {"action": "retry", "label": "再次重试"},
                    ]
                }
            }
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_retries", True),
        ("decision_timeout_seconds", False),
    ],
)
def test_policy_rejects_boolean_numeric_settings(field, value):
    policy = {
        "options": {"ValueError": [{"action": "abort", "label": "终止"}]},
        field: value,
    }
    with pytest.raises(ValueError):
        normalize_error_policy(policy)


def test_policy_requires_timeout_action_for_every_exception_class():
    with pytest.raises(ValueError, match="每个异常 options"):
        normalize_error_policy(
            {
                "options": {
                    "CommunicationError": [
                        {"action": "retry", "label": "重试"},
                    ],
                    "ValueError": [
                        {"action": "abort", "label": "终止"},
                    ],
                },
                "default_on_decision_timeout": "retry",
            }
        )


def test_policy_accepts_timeout_action_present_for_every_exception_class():
    policy = normalize_error_policy(
        {
            "options": {
                "CommunicationError": [
                    {"action": "skip", "label": "跳过"},
                ],
                "ValueError": [
                    {"action": "skip", "label": "跳过"},
                ],
            },
            "default_on_decision_timeout": "skip",
        }
    )

    assert policy["default_on_decision_timeout"] == "skip"


def test_failed_result_carries_structured_error_info():
    error_info = {
        "exception_type": "CommunicationError",
        "exception_mro": ["CommunicationError", "Exception"],
    }

    encoded = json.loads(
        get_result_info_str("offline", False, None, error_info=error_info)
    )
    serialized = serialize_result_info(
        "offline",
        False,
        None,
        error_info=error_info,
    )

    assert encoded == serialized
    assert encoded["error_info"] == error_info
    assert "suc_type" not in encoded


class _Logger:
    def info(self, message):
        pass

    def warning(self, message):
        pass


class _DecisionBridge:
    def __init__(self):
        self.reports = []
        self.resolved_reports = []

    def publish_job_error_decision_required(self, report):
        self.reports.append(report)
        return True

    def publish_job_error_decision_resolved(self, report):
        self.resolved_reports.append(report)
        return True


def test_ws_resolved_error_decision_uses_documented_envelope():
    class _Processor:
        def __init__(self):
            self.messages = []

        def send_message(self, message):
            self.messages.append(message)
            return True

    class _Client:
        is_disabled = False
        message_processor = _Processor()

        @staticmethod
        def is_connected():
            return True

    client = _Client()
    report = {"decision_id": "d-1", "selected_action": "abort"}

    assert WebSocketClient.publish_job_error_decision_resolved(client, report)
    assert client.message_processor.messages == [
        {"action": "job_error_decision_resolved", "data": report}
    ]


def test_ws_reconnect_replays_pending_and_resolved_decisions(monkeypatch):
    class _Host:
        @staticmethod
        def get_pending_action_error_decisions(decision_target=None):
            assert decision_target == ERROR_DECISION_TARGET_BACKEND
            return [{"decision_id": "pending-1"}]

        @staticmethod
        def get_resolved_action_error_decisions(decision_target=None):
            assert decision_target == ERROR_DECISION_TARGET_BACKEND
            return [{"decision_id": "resolved-1"}]

    class _Client:
        is_disabled = False

        def __init__(self):
            self.required = []
            self.resolved = []

        @staticmethod
        def is_connected():
            return True

        def publish_job_error_decision_required(self, report):
            self.required.append(report)
            return True

        def publish_job_error_decision_resolved(self, report):
            self.resolved.append(report)
            return True

    monkeypatch.setattr(
        HostNode,
        "get_instance",
        classmethod(lambda cls, index=0: _Host()),
    )
    client = _Client()

    WebSocketClient.report_action_error_decisions(client)

    assert client.required == [{"decision_id": "pending-1"}]
    assert client.resolved == [{"decision_id": "resolved-1"}]


class FakeHostDecisionNode:
    _ACTION_ERROR_DECISION_TOMBSTONE_TTL_SECONDS = (
        HostNode._ACTION_ERROR_DECISION_TOMBSTONE_TTL_SECONDS
    )
    _begin_action_error_decision = HostNode._begin_action_error_decision
    _emit_local_action_event = staticmethod(HostNode._emit_local_action_event)
    _handle_action_error_decision_timeout = (
        HostNode._handle_action_error_decision_timeout
    )
    handle_action_error_decision = HostNode.handle_action_error_decision
    _publish_action_error_decision_resolved = (
        HostNode._publish_action_error_decision_resolved
    )
    _prune_action_error_decision_tombstones_locked = (
        HostNode._prune_action_error_decision_tombstones_locked
    )
    _remember_action_error_decision_resolution_locked = (
        HostNode._remember_action_error_decision_resolution_locked
    )
    get_resolved_action_error_decision = (
        HostNode.get_resolved_action_error_decision
    )
    get_resolved_action_error_decisions = (
        HostNode.get_resolved_action_error_decisions
    )
    replay_action_error_decision_resolution = (
        HostNode.replay_action_error_decision_resolution
    )
    _request_goal_cancel = HostNode._request_goal_cancel
    cancel_job = HostNode.cancel_job
    get_pending_action_error_decisions = (
        HostNode.get_pending_action_error_decisions
    )
    cancel_job = HostNode.cancel_job

    def __init__(self):
        import threading

        self.bridge = _DecisionBridge()
        self.bridges = [self.bridge]
        self._goals = {"job-1": object()}
        self._canceled_jobs = set()
        self.cancelled_goals = []
        self._pending_action_error_decisions = {}
        self._resolved_action_error_decisions = {}
        self._pending_action_error_decisions_lock = threading.RLock()
        self._canceled_jobs = set()
        self._error_execution_contexts = {
            "job-1": {
                "item": _queue_item(),
                "action_type": "UniLabJsonCommand",
                "action_kwargs": {"channel": 1},
                "sample_material": {},
                "server_info": None,
                "retry_count": 0,
            }
        }
        self._action_value_mappings = {
            "device-1": {
                "run": {
                    "type": "UniLabJsonCommand",
                    "error_policy": normalize_error_policy(
                        {
                            "options": {
                                "CommunicationError": [
                                    {"action": "retry", "label": "重试"},
                                    {"action": "skip", "label": "跳过"},
                                    {"action": "abort", "label": "终止"},
                                ]
                            },
                            "max_retries": 2,
                            "decision_timeout_seconds": 30,
                        }
                    ),
                },
                "auto-reset": {"type": "UniLabJsonCommand"},
            }
        }
        self.sent_goals = []
        self.finished = []

    def lab_logger(self):
        return _Logger()

    def send_goal(self, *args, **kwargs):
        self.sent_goals.append((args, kwargs))

    def cancel_goal(self, job_id):
        self.cancelled_goals.append(job_id)
        return True

    def _finish_error_handled_job(
        self,
        item,
        status,
        return_info,
        result_data,
    ):
        self.finished.append((item, status, return_info, result_data))
        self._error_execution_contexts.pop(item.job_id, None)
        self._goals.pop(item.job_id, None)
        self._canceled_jobs.discard(item.job_id)


def _queue_item(
    error_decision_target=ERROR_DECISION_TARGET_BACKEND,
):
    return QueueItem(
        task_type="job_call_back_status",
        device_id="device-1",
        action_name="run",
        task_id="task-1",
        job_id="job-1",
        notebook_id="notebook-1",
        device_action_key="/devices/device-1/run",
        error_decision_target=error_decision_target,
    )


def _error_return_info():
    return serialize_result_info(
        "offline",
        False,
        None,
        error_info={
            "action_name": "run",
            "exception_type": "CommunicationError",
            "exception_mro": [
                "CommunicationError",
                "Exception",
                "BaseException",
                "object",
            ],
            "error_message": "offline",
            "traceback": "trace",
        },
    )


def _begin_pending(host, policy=None, item=None):
    if policy is not None:
        host._action_value_mappings["device-1"]["run"]["error_policy"] = (
            normalize_error_policy(policy)
        )
    pending_item = item or _queue_item()
    host._error_execution_contexts["job-1"]["item"] = pending_item
    assert host._begin_action_error_decision(
        pending_item,
        _error_return_info(),
        {"return_info": "failed"},
    )
    decision_id = next(iter(host._pending_action_error_decisions))
    return decision_id


def _decision(
    decision_id,
    action,
    *,
    job_id="job-1",
    device_id="device-1",
    **extra,
):
    return {
        "decision_id": decision_id,
        "job_id": job_id,
        "device_id": device_id,
        "action": action,
        **extra,
    }


def test_host_owns_decision_and_publishes_registry_options():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)

    report = host.bridge.reports[0]
    assert report["decision_id"] == decision_id
    assert report["device_id"] == "device-1"
    assert report["exception_type"] == "CommunicationError"
    assert [option["action"] for option in report["options"]] == [
        "retry",
        "skip",
        "abort",
    ]
    assert report["expires_at"] > report["created_at"]
    assert report["max_retries"] == 2
    assert report["default_on_decision_timeout"] == "abort"
    assert "job-1" not in host._goals

    assert host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "abort"),
    )


def test_ws_decision_routes_to_host_not_device(monkeypatch):
    received = []

    class _Host:
        def handle_action_error_decision(
            self,
            decision_id,
            job_id,
            decision,
            *,
            decision_target=None,
        ):
            received.append((decision_id, job_id, decision, decision_target))
            return True

    monkeypatch.setattr(
        HostNode,
        "get_instance",
        classmethod(lambda cls, index=0: _Host()),
    )
    payload = {
        "decision_id": "decision-ws",
        "job_id": "job-ws",
        "device_id": "remote-device",
        "action": "retry",
    }

    asyncio.run(MessageProcessor._handle_job_error_decision(object(), payload))

    assert received == [
        (
            "decision-ws",
            "job-ws",
            payload,
            ERROR_DECISION_TARGET_BACKEND,
        )
    ]


def test_device_node_compatibility_handler_rejects_error_decisions():
    from unilabos.ros.nodes.base_device_node import BaseROS2DeviceNode

    assert not BaseROS2DeviceNode.handle_action_error_decision(
        object(),
        "decision-device",
        "job-device",
        {"action": "retry"},
    )


@pytest.mark.parametrize("missing", ["decision_id", "job_id", "device_id"])
def test_ws_decision_requires_complete_identity(monkeypatch, missing):
    class _Host:
        def handle_action_error_decision(self, *args, **kwargs):
            raise AssertionError("incomplete identity must not reach HostNode")

    monkeypatch.setattr(
        HostNode,
        "get_instance",
        classmethod(lambda cls, index=0: _Host()),
    )
    payload = {
        "decision_id": "decision-ws",
        "job_id": "job-ws",
        "device_id": "remote-device",
        "action": "retry",
    }
    payload.pop(missing)

    asyncio.run(MessageProcessor._handle_job_error_decision(object(), payload))


def test_host_micro_backend_decision_stays_local_and_rejects_cloud_reply():
    from unilabos.app.scheduler.monitor import monitor_bus

    sub_id, event_queue, _ = monitor_bus.subscribe(channels={"action"})
    host = FakeHostDecisionNode()
    try:
        decision_id = _begin_pending(
            host,
            item=_queue_item(ERROR_DECISION_TARGET_MICRO_BACKEND),
        )

        required_event = event_queue.get(timeout=1)
        assert required_event["channel"] == "action"
        assert required_event["type"] == "job_error_decision_required"
        assert required_event["data"]["decision_id"] == decision_id
        assert required_event["data"]["expires_at"] > required_event["data"]["created_at"]
        assert host.bridge.reports == []
        reports = host.get_pending_action_error_decisions(
            ERROR_DECISION_TARGET_MICRO_BACKEND,
        )
        assert [report["decision_id"] for report in reports] == [decision_id]
        assert not host.handle_action_error_decision(
            decision_id,
            "job-1",
            _decision(decision_id, "abort"),
            decision_target=ERROR_DECISION_TARGET_BACKEND,
        )
        assert host.handle_action_error_decision(
            decision_id,
            "job-1",
            _decision(decision_id, "retry"),
            decision_target=ERROR_DECISION_TARGET_MICRO_BACKEND,
        )
        resolved_event = event_queue.get(timeout=1)
        assert resolved_event["type"] == "job_error_decision_resolved"
        assert resolved_event["data"]["selected_action"] == "retry"
        assert (
            host.sent_goals[0][0][0].error_decision_target
            == ERROR_DECISION_TARGET_MICRO_BACKEND
        )
    finally:
        monitor_bus.unsubscribe(sub_id)


def test_local_api_job_targets_host_micro_backend(monkeypatch):
    from unilabos.app.model import JobAddReq
    from unilabos.app.web import controller

    sent = []

    class _Host:
        def send_goal(self, item, *args, **kwargs):
            sent.append(item)

    monkeypatch.setattr(
        HostNode,
        "get_instance",
        classmethod(lambda cls, index=0: _Host()),
    )
    monkeypatch.setattr(
        controller,
        "_get_action_type",
        lambda device_id, action_name: "UniLabJsonCommand",
    )
    monkeypatch.setattr(
        controller,
        "check_device_action_busy",
        lambda device_id, action_name: (False, None),
    )

    result = controller.job_add(
        JobAddReq(
            device_id="device-1",
            action="run",
            sample_material={},
        )
    )

    assert result.status == 1
    assert sent[0].error_decision_target == ERROR_DECISION_TARGET_MICRO_BACKEND


def test_micro_backend_rest_contract_roundtrip(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from unilabos.app.scheduler.api import create_scheduler_router
    from unilabos.app.scheduler.backend import JobExecutionBackend
    from unilabos.app.web.api import api as web_api
    from unilabos.app.web.controller import job_result_store, store_job_result

    host = FakeHostDecisionNode()
    decision_id = _begin_pending(
        host,
        item=_queue_item(ERROR_DECISION_TARGET_MICRO_BACKEND),
    )
    monkeypatch.setattr(
        HostNode,
        "get_instance",
        classmethod(lambda cls, index=0: host),
    )
    class _Scheduler:
        def snapshot(self):
            return {
                "workflows": {},
                "inflight_jobs": {},
                "reschedule_count": 0,
            }

        def device_status(self):
            return {}

    backend = JobExecutionBackend(host_node_getter=lambda: host)
    app = FastAPI()
    app.include_router(web_api, prefix="/api/v1")
    app.include_router(
        create_scheduler_router(
            lambda: _Scheduler(),
            get_backend=lambda: backend,
        )
    )
    client = TestClient(app)

    paths = app.openapi()["paths"]
    assert "/api/v1/error-decisions" in paths
    assert "/api/v1/error-decisions/{decision_id}" in paths
    assert "/api/v1/monitor/events" in paths
    assert "/api/v1/monitor/snapshot" in paths

    response = client.get("/api/v1/error-decisions")
    assert response.status_code == 200
    assert response.json()["decisions"][0]["decision_id"] == decision_id
    snapshot = client.get("/api/v1/monitor/snapshot")
    assert snapshot.status_code == 200
    assert snapshot.json()["host_ready"] is True
    assert snapshot.json()["pending_error_decisions"][0]["decision_id"] == decision_id

    incomplete = client.post(
        f"/api/v1/error-decisions/{decision_id}",
        json={"action": "skip", "reason": "operator confirmed"},
    )
    assert incomplete.status_code == 422

    request = _decision(
        decision_id,
        "skip",
        reason="operator confirmed",
    )
    response = client.post(
        f"/api/v1/error-decisions/{decision_id}",
        json=request,
    )
    assert response.status_code == 200
    assert response.json() == {"decision_id": decision_id, "status": "delivered"}

    response = client.post(
        f"/api/v1/error-decisions/{decision_id}",
        json=request,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "resolved"
    assert response.json()["replayed"] is True
    assert response.json()["resolution"]["selected_action"] == "skip"

    store_job_result(
        "job-poll",
        "success",
        {"suc": True, "suc_type": "skip", "return_value": None},
    )
    try:
        first = client.get("/api/v1/job/job-poll/status")
        second = client.get("/api/v1/job/job-poll/status")
        assert first.status_code == second.status_code == 200
        assert first.json()["data"] == second.json()["data"]
        assert first.json()["data"]["status"] == 4
    finally:
        job_result_store.get_and_remove("job-poll")


def test_monitor_bus_sse_contract_and_bounded_replay():
    from unilabos.app.scheduler.monitor import MonitorBus

    bus = MonitorBus(history=2)
    bus.emit("action", "job_status", {"job_id": "job-1", "status": "running"})
    bus.emit("action", "job_status", {"job_id": "job-1", "status": "success"})
    bus.emit("action", "job_status", {"job_id": "job-2", "status": "failed"})

    sub_id, _, replay = bus.subscribe(channels={"action"}, backlog=10)
    try:
        assert [event["seq"] for event in replay] == [2, 3]
        assert replay[-1]["channel"] == "action"
        assert replay[-1]["data"] == {"job_id": "job-2", "status": "failed"}
    finally:
        bus.unsubscribe(sub_id)


def test_host_retry_uses_existing_action_client_path_and_new_transport_id():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)

    assert host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "retry"),
    )

    args, kwargs = host.sent_goals[0]
    assert args[0].job_id == "job-1"
    assert args[1] == "UniLabJsonCommand"
    assert args[2] == {"channel": 1}
    assert kwargs["cache_error_context"] is False
    assert kwargs["transport_goal_id"] != "job-1"
    assert host._error_execution_contexts["job-1"]["retry_count"] == 1
    assert HostNode.get_goal_status(host, "job-1") == 2
    assert not host.finished


def test_host_decision_validates_identity_and_first_result_wins():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)

    assert not host.handle_action_error_decision(
        decision_id,
        "other-job",
        _decision(decision_id, "retry", job_id="other-job"),
    )
    assert not host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision("other-decision", "retry"),
    )
    assert host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "skip", result={"ignored": True}),
    )
    assert not host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "abort"),
    )
    assert host.finished[0][1] == "success"
    assert host.finished[0][2]["suc_type"] == SUCCESS_TYPE_SKIP
    assert host.bridge.resolved_reports[0]["selected_action"] == "skip"


@pytest.mark.parametrize("missing", ["decision_id", "job_id", "device_id"])
def test_host_decision_requires_complete_identity(missing):
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)
    decision = _decision(decision_id, "abort")
    decision.pop(missing)

    assert not host.handle_action_error_decision(
        decision_id,
        "job-1",
        decision,
    )
    assert decision_id in host._pending_action_error_decisions


def test_expired_manual_decision_atomically_runs_timeout_default():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)
    pending = host._pending_action_error_decisions[decision_id]
    pending["timer"].cancel()
    pending["error_info"]["expires_at"] = time.time() - 1

    assert not host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "retry"),
    )

    assert not host._pending_action_error_decisions
    assert not host.sent_goals
    assert host.finished[0][1] == "failed"
    assert host.bridge.resolved_reports[0]["selected_action"] == "abort"
    assert host.bridge.resolved_reports[0]["reason"] == "decision_timeout"
    resolved = host.get_resolved_action_error_decision(
        decision_id,
        "job-1",
        "device-1",
        decision_target=ERROR_DECISION_TARGET_BACKEND,
    )
    assert resolved == host.bridge.resolved_reports[0]


def test_resolved_decision_replay_does_not_execute_twice():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)
    assert host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "skip"),
    )

    replayed = host.replay_action_error_decision_resolution(
        decision_id,
        "job-1",
        "device-1",
        decision_target=ERROR_DECISION_TARGET_BACKEND,
    )

    assert replayed == host.bridge.resolved_reports[0]
    assert host.bridge.resolved_reports == [replayed, replayed]
    assert len(host.finished) == 1


def test_host_retry_limit_fails_closed():
    host = FakeHostDecisionNode()
    host._error_execution_contexts["job-1"]["retry_count"] = 1
    host._action_value_mappings["device-1"]["run"]["error_policy"] = (
        normalize_error_policy(
            {
                "options": {
                    "CommunicationError": [
                        {"action": "retry", "label": "重试"}
                    ]
                },
                "max_retries": 1,
            }
        )
    )

    return_info = _error_return_info()
    assert not host._begin_action_error_decision(
        _queue_item(),
        return_info,
        {"return_info": "failed"},
    )
    assert not host.sent_goals
    assert not host._pending_action_error_decisions
    assert not host.bridge.reports
    assert "达到最大重试次数（1）" in return_info["error"]


def test_host_retry_exhaustion_hides_retry_and_timeout_falls_back_to_abort():
    host = FakeHostDecisionNode()
    host._error_execution_contexts["job-1"]["retry_count"] = 1
    decision_id = _begin_pending(
        host,
        {
            "options": {
                "CommunicationError": [
                    {"action": "retry", "label": "重试"},
                    {"action": "abort", "label": "终止"},
                ]
            },
            "max_retries": 1,
            "default_on_decision_timeout": "retry",
        },
    )

    report = host.bridge.reports[0]
    assert [option["action"] for option in report["options"]] == ["abort"]
    assert "达到最大重试次数（1）" in report["error_message"]
    assert report["default_on_decision_timeout"] == "abort"

    host._handle_action_error_decision_timeout(decision_id)

    assert host.finished[0][1] == "failed"
    assert host.bridge.resolved_reports[0]["selected_action"] == "abort"
    assert host.bridge.resolved_reports[0]["reason"] == "decision_timeout"


def test_cancel_pending_error_decision_closes_timer_and_rejects_late_reply():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)
    timer = host._pending_action_error_decisions[decision_id]["timer"]

    assert host.cancel_job("job-1")

    timer.join(timeout=1)
    assert not timer.is_alive()
    assert not host._pending_action_error_decisions
    assert not host._error_execution_contexts
    assert host.finished[0][1] == "canceled"
    assert host.bridge.resolved_reports[0]["selected_action"] == "abort"
    assert host.bridge.resolved_reports[0]["reason"] == "job_canceled"
    assert not host.cancel_job("job-1")
    assert len(host.bridge.resolved_reports) == 1
    assert not host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "retry"),
    )


def test_host_dispatches_registered_fallback_action():
    host = FakeHostDecisionNode()
    options = [
        {
            "action": "reset_connection",
            "label": "重置连接",
            "fallback_action": {
                "action_name": "reset",
                "params": {"channel": 2},
            },
        }
    ]
    decision_id = _begin_pending(
        host,
        {"options": {"CommunicationError": options}},
    )

    assert host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "reset_connection"),
    )

    args, kwargs = host.sent_goals[0]
    assert args[0].action_name == "auto-reset"
    assert args[2] == {"channel": 2}
    assert kwargs["result_item"].action_name == "run"
    assert kwargs["recovery_suc_type"] == SUCCESS_TYPE_OPERATOR_INTERVENTION
    assert kwargs["cache_error_context"] is False


def test_host_rejects_unconfigured_backend_option_without_consuming_pending():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)

    assert not host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "force_success"),
    )
    assert decision_id in host._pending_action_error_decisions

    assert host.handle_action_error_decision(
        decision_id,
        "job-1",
        _decision(decision_id, "abort"),
    )


# ── P0-3：timeout 默认动作 ∈ options（注册期 + 运行时钳制） ──────────


def test_timeout_default_action_must_be_displayed_option():
    # retry/skip 作为默认动作必须在每个异常类的 options 中
    with pytest.raises(ValueError, match="default_on_decision_timeout"):
        normalize_error_policy(
            {
                "options": {
                    "CommunicationError": [{"action": "retry", "label": "重试"}],
                    "*": [{"action": "abort", "label": "终止"}],
                },
                "default_on_decision_timeout": "skip",
            }
        )
    # abort 是无策略时的失败终态，恒许可
    normalize_error_policy(
        {
            "options": {"CommunicationError": [{"action": "retry", "label": "重试"}]},
            "default_on_decision_timeout": "abort",
        }
    )
    # 声明了对应 option 的 retry 默认动作合法
    normalize_error_policy(
        {
            "options": {"CommunicationError": [{"action": "retry", "label": "重试"}]},
            "default_on_decision_timeout": "retry",
        }
    )


def test_runtime_clamps_timeout_default_when_option_hidden():
    # 注册期合法（retry 在 options），但运行时 retry 被"耗尽隐藏"后，
    # timeout 默认动作钳制为 abort，绝不执行未展示的动作
    host = FakeHostDecisionNode()
    host._error_execution_contexts["job-1"]["retry_count"] = 1
    decision_id = _begin_pending(
        host,
        {
            "options": {
                "CommunicationError": [
                    {"action": "retry", "label": "重试"},
                    {"action": "abort", "label": "终止"},
                ]
            },
            "max_retries": 1,
            "default_on_decision_timeout": "retry",
        },
    )
    report = host.bridge.reports[-1]
    assert [option["action"] for option in report["options"]] == ["abort"]
    assert report["default_on_decision_timeout"] == "abort"

    host._handle_action_error_decision_timeout(decision_id)
    assert host.finished[0][1] == "failed"
    assert not host.sent_goals


# ── yb 语义：决策结果（含超时自动决策）上报后端 bridge ──────────────


def test_timeout_auto_decision_reported_to_backend_bridge():
    host = FakeHostDecisionNode()
    resolved_reports = []
    host.bridge.publish_job_error_decision_resolved = resolved_reports.append
    decision_id = _begin_pending(host)

    host._handle_action_error_decision_timeout(decision_id)

    assert resolved_reports, "超时自动决策必须上报后端 bridge"
    payload = resolved_reports[0]
    assert payload["decision_id"] == decision_id
    assert payload["selected_action"] == "abort"
    assert payload["reason"] == "decision_timeout"
    assert host.finished[0][1] == "failed"


# ── P0-1：cancel 三态闭环（Host 侧） ────────────────────────────────


def test_cancel_job_awaiting_decision_produces_single_canceled_terminal():
    host = FakeHostDecisionNode()
    decision_id = _begin_pending(host)

    assert host.cancel_job("job-1")
    # pending 清理 + timer 取消 + 一次 canceled 终态
    assert decision_id not in host._pending_action_error_decisions
    assert len(host.finished) == 1
    assert host.finished[0][1] == "canceled"
    assert host.finished[0][2]["error"] == "Job was cancelled"
    # 取消后不允许再决策（后续 retry 被拒）
    assert not host.handle_action_error_decision(
        decision_id, "job-1", {"action": "retry"}
    )
    assert not host.sent_goals


def test_cancel_job_running_goal_requests_ros_cancel():
    host = FakeHostDecisionNode()
    assert host.cancel_job("job-1")
    assert host.cancelled_goals == ["job-1"]
    assert "job-1" in host._canceled_jobs
    # 已请求取消的 job 即使失败也不再进入异常决策
    assert not host._begin_action_error_decision(
        _queue_item(),
        _error_return_info(),
        {"return_info": "failed"},
    )


def test_cancel_job_retry_in_flight_marks_and_defers():
    host = FakeHostDecisionNode()
    host._goals.clear()  # goal response 尚未回调，仅存在重试上下文
    assert host.cancel_job("job-1")
    assert "job-1" in host._canceled_jobs
    assert not host.cancelled_goals  # 等 goal 被接受后再补发 ROS 取消

    assert not host.cancel_job("job-unknown")


def test_scheduler_cancel_workflow_propagates_to_dispatcher():
    from unilabos.app.scheduler.models import WorkflowNode, WorkflowSpec
    from unilabos.app.scheduler.service import EdgeScheduler

    class CancelRecordingDispatcher:
        def __init__(self):
            self.dispatched = []
            self.cancelled = []

        def dispatch(self, payload):
            self.dispatched.append(payload)

        def cancel_job(self, job_id):
            self.cancelled.append(job_id)

    dispatcher = CancelRecordingDispatcher()
    scheduler = EdgeScheduler(dispatcher=dispatcher)
    scheduler.submit_workflow(
        WorkflowSpec(
            workflow_id="wf-cancel",
            nodes=[
                WorkflowNode(
                    id="A",
                    device_id="dev1",
                    action_name="run",
                    action_type="goal",
                    param={},
                )
            ],
            edges=[],
        )
    )
    assert len(dispatcher.dispatched) == 1
    job_id = dispatcher.dispatched[0]["job_id"]

    assert scheduler.cancel_workflow("wf-cancel")
    assert dispatcher.cancelled == [job_id]
    # 取消后的 workflow 不再推进（后续完成回调是未知 job）
    result = scheduler.on_job_finished(job_id, False)
    assert result == {"dispatched": []}


def test_backend_cancel_removes_queued_job_and_forwards_running():
    from unilabos.app.scheduler.backend import JobExecutionBackend
    from unilabos.app.scheduler.dispatch import build_job_start_payload

    class _CancelHost:
        def __init__(self):
            self.sent = []
            self.cancelled = []

        def send_goal(self, item, *_args, **_kwargs):
            self.sent.append(item.job_id)

        def cancel_job(self, job_id):
            self.cancelled.append(job_id)
            return True

    fake_host = _CancelHost()
    backend = JobExecutionBackend(host_node_getter=lambda: fake_host)
    backend.start()
    try:
        for job_id in ("job-a", "job-b"):
            backend.dispatch(
                build_job_start_payload(
                    job_id=job_id,
                    task_id="task-1",
                    workflow_id="wf-1",
                    node_id=job_id,
                    device_id="dev1",
                    action_name="run",
                    action_type="goal",
                    action_args={},
                )
            )
        assert backend.wait_idle()
        assert fake_host.sent == ["job-a"]  # job-b 在设备队列排队

        backend.cancel_job("job-b")  # 排队中：直接摘除，不触达 Host
        backend.cancel_job("job-a")  # 运行中：转发 Host.cancel_job
        assert backend.wait_idle()
        assert fake_host.cancelled == ["job-a"]
        assert backend.device_manager.get_job_info("job-b") is None
    finally:
        backend.stop()


# ── P0-2：suc:false 合成/透传 error_info ────────────────────────────


def test_suc_false_synthesizes_action_result_error():
    from unilabos.ros.nodes.base_device_node import _coerce_device_error_info

    info = _coerce_device_error_info("run", False, "driver returned False")
    assert info["exception_type"] == "ActionResultError"
    assert info["exception_mro"][:2] == ["ActionResultError", "Exception"]
    assert info["action_name"] == "run"
    assert "driver returned False" in info["error_message"]

    # dict 失败结果里的 error 文本作为 message
    info = _coerce_device_error_info(
        "run", {"success": False, "error": "valve stuck"}, "native failure"
    )
    assert info["exception_type"] == "ActionResultError"
    assert info["error_message"] == "valve stuck"


def test_suc_false_passes_through_structured_device_error_info():
    from unilabos.ros.nodes.base_device_node import _coerce_device_error_info

    info = _coerce_device_error_info(
        "run",
        {
            "success": False,
            "error_info": {
                "exception_type": "MotorStallError",
                "error_message": "stall detected",
            },
        },
        "native failure",
    )
    assert info["exception_type"] == "MotorStallError"
    # 设备自定义异常挂到 ActionResultError 谱系，可被通配策略匹配
    assert "ActionResultError" in info["exception_mro"]
    assert info["error_message"] == "stall detected"
    assert info["action_name"] == "run"


def test_suc_false_error_info_routes_through_same_policy():
    # 合成的 ActionResultError 走与 Python 异常同一套策略匹配
    host = FakeHostDecisionNode()
    host._action_value_mappings["device-1"]["run"]["error_policy"] = (
        normalize_error_policy(
            {
                "options": {
                    "ActionResultError": [
                        {"action": "retry", "label": "重试"},
                        {"action": "abort", "label": "终止"},
                    ]
                },
            }
        )
    )
    from unilabos.ros.nodes.base_device_node import _coerce_device_error_info

    return_info = serialize_result_info(
        "driver returned an unsuccessful native action result: False",
        False,
        None,
        error_info=_coerce_device_error_info("run", False, "native failure"),
    )
    assert host._begin_action_error_decision(
        _queue_item(),
        return_info,
        {"return_info": "failed"},
    )
    report = host.bridge.reports[-1]
    assert report["exception_type"] == "ActionResultError"
    assert [option["action"] for option in report["options"]] == ["retry", "abort"]
