"""状态联锁（status error handling）测试。

覆盖冻结契约 CONTRACT-status-incidents.md 的核心不变量：

- 注册表 status_policy 归一化校验（default_on_timeout 冻结 hold 等红线）
- incident 状态机：awaiting_decision / recovering / resolved / cleared
- edge trigger + 去重 + cooldown（持续告警不循环创建）
- hold 生命周期与调度器新下发封锁（global / device 两种 scope）
- options 白名单红线（前端只能选 Host 返回的 options）
- REST 契约：GET/POST 形状与 404 / 409 / 422 / 503 语义、snapshot 键
"""

import pytest

from unilabos.app.scheduler.status_incidents import (
    RESOLVE_CONFLICT,
    RESOLVE_INVALID_ACTION,
    RESOLVE_NOT_FOUND,
    RESOLVE_OK,
    STATE_AWAITING_DECISION,
    STATE_CLEARED,
    STATE_RECOVERING,
    STATE_RESOLVED,
    StatusIncidentManager,
)
from unilabos.registry.status_policy import (
    collect_status_policies,
    evaluate_condition,
    normalize_status_policy,
)


def _policy(**overrides):
    policy = {
        "policy_id": "over_temperature",
        "when": {"eq": "ALARM"},
        "clear_when": {"eq": "OK"},
        "cooldown_seconds": 30.0,
        "scope": "device",
        "recovery_action": {"action": "reset_alarm", "params": {"force": True}},
        "retry": {"max_attempts": 2, "backoff_seconds": 0.0},
        "decision_timeout_seconds": 60.0,
    }
    policy.update(overrides)
    return normalize_status_policy(policy)


class _FakeHoldSink:
    def __init__(self):
        self.added = {}
        self.released = []

    def add_dispatch_hold(self, hold_token, scope, device_id="", reason=""):
        self.added[hold_token] = {
            "scope": scope,
            "device_id": device_id,
            "reason": reason,
        }

    def release_dispatch_hold(self, hold_token):
        self.released.append(hold_token)
        self.added.pop(hold_token, None)
        return True


class _FakeMonitor:
    def __init__(self):
        self.events = []

    def emit(self, channel, event_type, data):
        self.events.append((channel, event_type, data))

    def types(self):
        return [event_type for _channel, event_type, _data in self.events]


def _manager(policy=None, executor=None, clock=None):
    active_policy = policy if policy is not None else _policy()
    sink = _FakeHoldSink()
    monitor = _FakeMonitor()
    dispatched = []

    def default_executor(incident_id, device_id, action_name, params):
        job_id = f"recovery-{len(dispatched)}"
        dispatched.append((job_id, incident_id, device_id, action_name, params))
        return job_id

    manager = StatusIncidentManager(
        policy_resolver=lambda device_id, prop: (
            active_policy if prop == "status" else None
        ),
        hold_sink=sink,
        monitor=monitor,
        recovery_executor=executor if executor is not None else default_executor,
        clock=clock if clock is not None else __import__("time").time,
        enable_timers=False,
    )
    manager._test_dispatched = dispatched  # type: ignore[attr-defined]
    return manager, sink, monitor


# ── 注册表归一化 ─────────────────────────────────────────────────────


def test_status_policy_normalization_and_frozen_redlines():
    policy = _policy()
    assert policy["mode"] == "interlock"
    assert policy["hold"] == {"new_dispatch": True, "running": "continue"}
    assert policy["default_on_timeout"] == "hold"
    assert policy["recovery_action"]["action_name"] == "reset_alarm"

    # 冻结红线：超时默认动作只能 hold
    with pytest.raises(ValueError, match="default_on_timeout"):
        normalize_status_policy(
            {"policy_id": "p", "when": {"eq": 1}, "default_on_timeout": "continue"}
        )
    # 冻结红线：hold 不打断在跑动作
    with pytest.raises(ValueError, match="running"):
        normalize_status_policy(
            {"policy_id": "p", "when": {"eq": 1}, "hold": {"running": "stop"}}
        )
    with pytest.raises(ValueError, match="scope"):
        normalize_status_policy(
            {"policy_id": "p", "when": {"eq": 1}, "scope": "site"}
        )
    with pytest.raises(ValueError, match="policy_id"):
        normalize_status_policy({"when": {"eq": 1}})


def test_clear_when_defaults_to_negated_when():
    policy = normalize_status_policy({"policy_id": "p", "when": {"eq": "ALARM"}})
    assert evaluate_condition(policy["clear_when"], "OK")
    assert not evaluate_condition(policy["clear_when"], "ALARM")

    numeric = normalize_status_policy({"policy_id": "p", "when": {"gt": 80}})
    assert evaluate_condition(numeric["when"], 90)
    assert evaluate_condition(numeric["clear_when"], 75)

    member = normalize_status_policy(
        {"policy_id": "p", "when": {"in": ["ALARM", "FAULT"]}}
    )
    assert evaluate_condition(member["when"], "FAULT")
    assert evaluate_condition(member["clear_when"], "OK")
    assert not evaluate_condition(member["clear_when"], "ALARM")


def test_collect_status_policies_from_topic_config():
    from unilabos.registry.decorators import topic_config

    class Driver:
        @property
        @topic_config(
            status_policy={"policy_id": "alarm", "when": {"eq": "ALARM"}}
        )
        def status(self):
            return "OK"

        @topic_config(period=1.0)
        def get_speed(self):
            return 0.0

    policies = collect_status_policies(Driver)
    assert set(policies.keys()) == {"status"}
    assert policies["status"]["policy_id"] == "alarm"


# ── incident 状态机 ─────────────────────────────────────────────────


def test_alarm_creates_incident_applies_hold_and_dedupes():
    manager, sink, monitor = _manager()
    manager.observe("heater-1", "status", "ALARM")
    manager.observe("heater-1", "status", "ALARM")  # 持续告警不重复创建
    manager.observe("heater-1", "other_prop", "ALARM")  # 无策略属性忽略

    incidents = manager.list_incidents()
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident["state"] == STATE_AWAITING_DECISION
    assert incident["policy_id"] == "over_temperature"
    assert incident["observed_value"] == "ALARM"
    assert incident["default_on_timeout"] == "hold"
    assert incident["expires_at"] is None
    assert [option["action"] for option in incident["options"]] == [
        "execute_recovery",
        "resume",
    ]
    # 内部字段不外泄
    assert not any(key.startswith("_") for key in incident)

    # hold 已施加且与 incident 关联
    holds = manager.scheduler_holds()
    assert len(holds) == 1
    assert holds[0]["hold_token"] == incident["hold_token"]
    assert holds[0]["incident_id"] == incident["incident_id"]
    assert holds[0]["scope"] == "device"
    assert incident["hold_token"] in sink.added

    assert monitor.types().count("status_incident_required") == 1


def test_status_self_clear_releases_hold_and_terminates_as_cleared():
    manager, sink, monitor = _manager()
    manager.observe("heater-1", "status", "ALARM")
    incident = manager.list_incidents()[0]

    manager.observe("heater-1", "status", "OK")
    assert manager.list_incidents() == []
    assert sink.released == [incident["hold_token"]]
    assert "status_incident_cleared" in monitor.types()

    terminal = manager.list_incidents(include_terminal=True)
    assert terminal[-1]["state"] == STATE_CLEARED

    # cooldown：终态后立即再告警不创建新 incident
    manager.observe("heater-1", "status", "ALARM")
    assert manager.list_incidents() == []


def test_cooldown_expiry_allows_new_incident_with_new_id():
    fake_now = [1000.0]
    manager, _sink, _monitor = _manager(clock=lambda: fake_now[0])
    manager.observe("heater-1", "status", "ALARM")
    first_id = manager.list_incidents()[0]["incident_id"]
    manager.observe("heater-1", "status", "OK")

    fake_now[0] += 31.0  # 越过 cooldown_seconds=30
    manager.observe("heater-1", "status", "ALARM")
    incidents = manager.list_incidents()
    assert len(incidents) == 1
    assert incidents[0]["incident_id"] != first_id


def test_resume_decision_resolves_and_releases_hold():
    manager, sink, monitor = _manager()
    manager.observe("heater-1", "status", "ALARM")
    incident = manager.list_incidents()[0]

    code, state = manager.resolve(
        incident["incident_id"], {"action": "resume", "reason": "现场已处理"}
    )
    assert (code, state) == (RESOLVE_OK, STATE_RESOLVED)
    assert manager.list_incidents() == []
    assert sink.released == [incident["hold_token"]]
    resolved = [
        data
        for _ch, event_type, data in monitor.events
        if event_type == "status_incident_resolved"
    ]
    assert resolved[0]["selected_action"] == "resume"
    assert resolved[0]["reason"] == "现场已处理"


def test_execute_recovery_success_path_resolves():
    manager, sink, _monitor = _manager()
    manager.observe("heater-1", "status", "ALARM")
    incident = manager.list_incidents()[0]

    code, state = manager.resolve(
        incident["incident_id"], {"action": "execute_recovery"}
    )
    assert (code, state) == (RESOLVE_OK, STATE_RECOVERING)
    job_id, _iid, device_id, action_name, params = manager._test_dispatched[0]
    assert device_id == "heater-1"  # recovery_action.device_id 缺省 = 告警设备
    assert action_name == "reset_alarm"
    assert params == {"force": True}

    # recovering 期间再次提交 → conflict
    assert manager.resolve(incident["incident_id"], {"action": "resume"})[0] == (
        RESOLVE_CONFLICT
    )

    # recovering 中状态自行恢复（恢复动作尚未成功）→ cleared
    manager.observe("heater-1", "status", "OK")
    assert (
        manager.list_incidents(include_terminal=True)[-1]["state"] == STATE_CLEARED
    )

    # 恢复动作成功 + 状态已恢复 → resolved
    manager2, _sink2, monitor2 = _manager()
    manager2.observe("heater-1", "status", "ALARM")
    incident2 = manager2.list_incidents()[0]
    manager2.resolve(incident2["incident_id"], {"action": "execute_recovery"})
    job_id2 = manager2._test_dispatched[0][0]
    manager2._last_values[("heater-1", "status")] = "OK"  # 状态已恢复
    manager2.on_recovery_job_finished(job_id2, True)
    terminal = manager2.list_incidents(include_terminal=True)
    assert terminal[-1]["state"] == STATE_RESOLVED


def test_recovery_failure_returns_to_awaiting_and_exhausts_option():
    manager, _sink, monitor = _manager()
    manager.observe("heater-1", "status", "ALARM")
    incident_id = manager.list_incidents()[0]["incident_id"]

    # 第一次失败：attempts_used=1，回到 awaiting_decision 并重发 required
    manager.resolve(incident_id, {"action": "execute_recovery"})
    manager.on_recovery_job_finished(manager._test_dispatched[0][0], False)
    incident = manager.list_incidents()[0]
    assert incident["state"] == STATE_AWAITING_DECISION
    assert incident["retry"]["attempts_used"] == 1
    assert monitor.types().count("status_incident_required") == 2

    # 第二次失败：预算耗尽（max_attempts=2），execute_recovery 从 options 消失
    manager.resolve(incident_id, {"action": "execute_recovery"})
    manager.on_recovery_job_finished(manager._test_dispatched[1][0], False)
    incident = manager.list_incidents()[0]
    assert [option["action"] for option in incident["options"]] == ["resume"]

    # 红线：耗尽后再提交 execute_recovery 被拒
    assert manager.resolve(incident_id, {"action": "execute_recovery"})[0] == (
        RESOLVE_INVALID_ACTION
    )


def test_recovery_success_but_status_still_alarming_counts_as_failed_attempt():
    manager, _sink, _monitor = _manager()
    manager.observe("heater-1", "status", "ALARM")
    incident_id = manager.list_incidents()[0]["incident_id"]
    manager.resolve(incident_id, {"action": "execute_recovery"})
    # 动作成功但最近观测值仍是 ALARM
    manager.on_recovery_job_finished(manager._test_dispatched[0][0], True)
    incident = manager.list_incidents()[0]
    assert incident["state"] == STATE_AWAITING_DECISION
    assert incident["retry"]["attempts_used"] == 1


def test_resolve_error_codes_not_found_and_invalid_action():
    manager, _sink, _monitor = _manager()
    assert manager.resolve("no-such-id", {"action": "resume"})[0] == RESOLVE_NOT_FOUND

    manager.observe("heater-1", "status", "ALARM")
    incident_id = manager.list_incidents()[0]["incident_id"]
    # 红线：前端不能自行拼装动作
    assert manager.resolve(incident_id, {"action": "restart_lab"})[0] == (
        RESOLVE_INVALID_ACTION
    )
    assert manager.resolve(incident_id, {})[0] == RESOLVE_INVALID_ACTION
    # option 对象形态等价于 action
    code, state = manager.resolve(incident_id, {"option": {"action": "resume"}})
    assert (code, state) == (RESOLVE_OK, STATE_RESOLVED)
    # 终态后 → not_found
    assert manager.resolve(incident_id, {"action": "resume"})[0] == RESOLVE_NOT_FOUND


def test_notify_mode_creates_incident_without_hold():
    manager, sink, _monitor = _manager(policy=_policy(mode="notify"))
    manager.observe("heater-1", "status", "ALARM")
    incident = manager.list_incidents()[0]
    assert incident["mode"] == "notify"
    assert incident["hold_token"] == ""
    assert manager.scheduler_holds() == []
    assert sink.added == {}


# ── 调度器 hold 封锁 ────────────────────────────────────────────────


def _single_node_spec(workflow_id, device_id):
    from unilabos.app.scheduler.models import WorkflowNode, WorkflowSpec

    return WorkflowSpec(
        workflow_id=workflow_id,
        nodes=[
            WorkflowNode(
                id="A",
                device_id=device_id,
                action_name="run",
                action_type="goal",
                param={},
            )
        ],
        edges=[],
    )


def test_device_hold_blocks_only_target_device_new_dispatch():
    from unilabos.app.scheduler.dispatch import RecordingDispatcher
    from unilabos.app.scheduler.service import EdgeScheduler

    dispatcher = RecordingDispatcher()
    scheduler = EdgeScheduler(dispatcher=dispatcher)
    scheduler.add_dispatch_hold("hold-1", scope="device", device_id="dev-held")

    scheduler.submit_workflow(_single_node_spec("wf-held", "dev-held"))
    scheduler.submit_workflow(_single_node_spec("wf-free", "dev-free"))
    dispatched_devices = [payload["device_id"] for payload in dispatcher.dispatched]
    assert dispatched_devices == ["dev-free"]  # 被 hold 设备不下发，其它设备不受影响

    # 释放 hold 自动触发重排，补发被压住的 job
    assert scheduler.release_dispatch_hold("hold-1")
    dispatched_devices = [payload["device_id"] for payload in dispatcher.dispatched]
    assert dispatched_devices == ["dev-free", "dev-held"]
    assert not scheduler.release_dispatch_hold("hold-1")  # 幂等


def test_global_hold_blocks_all_new_dispatch_until_all_released():
    from unilabos.app.scheduler.dispatch import RecordingDispatcher
    from unilabos.app.scheduler.service import EdgeScheduler

    dispatcher = RecordingDispatcher()
    scheduler = EdgeScheduler(dispatcher=dispatcher)
    scheduler.add_dispatch_hold("hold-g", scope="global")
    scheduler.add_dispatch_hold("hold-d", scope="device", device_id="dev-a")

    scheduler.submit_workflow(_single_node_spec("wf-a", "dev-a"))
    scheduler.submit_workflow(_single_node_spec("wf-b", "dev-b"))
    assert dispatcher.dispatched == []

    # 只释放 global：dev-a 仍被 device hold 压住（全部释放才完全恢复）
    scheduler.release_dispatch_hold("hold-g")
    assert [p["device_id"] for p in dispatcher.dispatched] == ["dev-b"]
    scheduler.release_dispatch_hold("hold-d")
    assert [p["device_id"] for p in dispatcher.dispatched] == ["dev-b", "dev-a"]


def test_hold_scope_validation():
    from unilabos.app.scheduler.service import EdgeScheduler

    scheduler = EdgeScheduler()
    with pytest.raises(ValueError):
        scheduler.add_dispatch_hold("t", scope="site")
    with pytest.raises(ValueError):
        scheduler.add_dispatch_hold("t", scope="device", device_id="")


# ── REST 契约（GET/POST/snapshot） ──────────────────────────────────


def _api_client(manager, host_ready=True, with_backend=True):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from unilabos.app.scheduler.api import create_scheduler_router
    from unilabos.app.scheduler.service import EdgeScheduler

    class _Backend:
        status_incidents = manager

        def host_ready(self):
            return host_ready

        def list_error_decisions(self):
            return []

    scheduler = EdgeScheduler()
    app = FastAPI()
    app.include_router(
        create_scheduler_router(
            lambda: scheduler,
            get_backend=(lambda: _Backend()) if with_backend else None,
        )
    )
    return TestClient(app)


def test_rest_contract_get_post_roundtrip():
    manager, _sink, _monitor = _manager()
    client = _api_client(manager)

    manager.observe("heater-1", "status", "ALARM")
    body = client.get("/api/v1/status-incidents").json()
    assert body["host_ready"] is True
    assert len(body["incidents"]) == 1
    assert len(body["holds"]) == 1
    incident = body["incidents"][0]
    hold = body["holds"][0]
    # 契约字段完整性（前端按此渲染）
    for key in (
        "incident_id",
        "policy_id",
        "device_id",
        "property_name",
        "observed_value",
        "when",
        "clear_when",
        "state",
        "scope",
        "mode",
        "hold",
        "hold_token",
        "message",
        "options",
        "retry",
        "decision_timeout_seconds",
        "default_on_timeout",
        "created_at",
        "updated_at",
        "expires_at",
        "require_confirmation",
    ):
        assert key in incident, key
    for key in (
        "hold_token",
        "incident_id",
        "policy_id",
        "device_id",
        "property_name",
        "scope",
        "reason",
        "created_at",
    ):
        assert key in hold, key

    # device_id 过滤
    assert (
        client.get("/api/v1/status-incidents", params={"device_id": "other"}).json()[
            "incidents"
        ]
        == []
    )

    # POST：非法动作 422（红线）
    resp = client.post(
        f"/api/v1/status-incidents/{incident['incident_id']}",
        json={"action": "restart_lab"},
    )
    assert resp.status_code == 422

    # POST：resume 成功受理
    resp = client.post(
        f"/api/v1/status-incidents/{incident['incident_id']}",
        json={"action": "resume", "reason": "ok"},
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "incident_id": incident["incident_id"],
        "status": "delivered",
        "state": "resolved",
    }

    # 终态后 → 404
    resp = client.post(
        f"/api/v1/status-incidents/{incident['incident_id']}",
        json={"action": "resume"},
    )
    assert resp.status_code == 404

    # include_terminal 返回终态环形缓冲
    body = client.get(
        "/api/v1/status-incidents", params={"include_terminal": True}
    ).json()
    assert body["incidents"][-1]["state"] == "resolved"


def test_rest_contract_conflict_and_unavailable_semantics():
    manager, _sink, _monitor = _manager()
    client = _api_client(manager)
    manager.observe("heater-1", "status", "ALARM")
    incident_id = manager.list_incidents()[0]["incident_id"]
    manager.resolve(incident_id, {"action": "execute_recovery"})

    # recovering 期间提交 → 409
    resp = client.post(
        f"/api/v1/status-incidents/{incident_id}", json={"action": "resume"}
    )
    assert resp.status_code == 409

    # Host 未就绪：GET 200 + host_ready:false + 空数组；POST 503
    not_ready = _api_client(manager, host_ready=False)
    body = not_ready.get("/api/v1/status-incidents").json()
    assert body == {"host_ready": False, "incidents": [], "holds": []}
    resp = not_ready.post(
        f"/api/v1/status-incidents/{incident_id}", json={"action": "resume"}
    )
    assert resp.status_code == 503

    # 微后端未装配：GET/POST 一致 503
    no_backend = _api_client(manager, with_backend=False)
    assert no_backend.get("/api/v1/status-incidents").status_code == 503
    assert (
        no_backend.post(
            f"/api/v1/status-incidents/{incident_id}", json={"action": "resume"}
        ).status_code
        == 503
    )


def test_monitor_snapshot_contains_frozen_keys_and_status_channel():
    from unilabos.app.scheduler.monitor import CHANNELS

    assert "status" in CHANNELS

    manager, _sink, _monitor = _manager()
    client = _api_client(manager)
    manager.observe("heater-1", "status", "ALARM")
    snap = client.get("/api/v1/monitor/snapshot").json()
    assert len(snap["active_status_incidents"]) == 1
    assert len(snap["scheduler_holds"]) == 1
    assert "status" in snap["recent"]


def test_device_state_report_feeds_status_policies():
    # REST 上报的属性同样参与联锁评估
    manager, _sink, _monitor = _manager()
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from unilabos.app.scheduler.api import create_scheduler_router
    from unilabos.app.scheduler.device_state import DeviceStateStore
    from unilabos.app.scheduler.service import EdgeScheduler

    store = DeviceStateStore(":memory:")

    class _Backend:
        status_incidents = manager
        device_state = store

        def host_ready(self):
            return True

        def list_error_decisions(self):
            return []

    app = FastAPI()
    app.include_router(
        create_scheduler_router(lambda: EdgeScheduler(), get_backend=lambda: _Backend())
    )
    client = TestClient(app)
    resp = client.post(
        "/api/v1/device-state/report",
        json={"device_id": "heater-1", "properties": {"status": "ALARM"}},
    )
    assert resp.status_code == 200
    assert len(manager.list_incidents()) == 1
    store.close()
