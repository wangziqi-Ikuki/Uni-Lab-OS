"""StatusIncident 管理器：设备状态联锁（status error handling）的权威状态机。

信息流（对外契约冻结于 ``CONTRACT-status-incidents.md``）::

    设备上报 status ──▶ observe()（edge trigger + debounce + 去重 + cooldown）
        │ 命中 when
        ▼
    StatusIncident(awaiting_decision) ──▶ 调度器 add_dispatch_hold（暂停新下发）
        │                                └▶ SSE status_incident_required
        ├─ 前端 POST execute_recovery ──▶ recovering ──恢复动作+状态复核──▶ resolved
        ├─ 前端 POST resume ──▶ resolved（强制放行）
        └─ status 自行满足 clear_when ──▶ cleared
    终态（resolved/cleared）同一时刻 release_dispatch_hold

关键语义：

- 「暂停新任务下发」≠「停止在跑动作」：hold 只作用于调度器新下发；
- 多告警各持一个 hold token，全部释放调度才完全恢复；
- 持续处于告警值不会循环创建 incident（按 key 去重 + 终态后 cooldown）；
- 自动恢复动作只能执行注册表 ``status_policy.recovery_action`` 白名单声明；
- 决策超时冻结为 hold（保持暂停 + 周期重发提醒），绝不自动放行。

线程模型：observe 来自微后端 worker 线程，resolve 来自 API 线程，
debounce/提醒/退避来自 Timer 线程——全部经 ``self._lock`` 串行化，
锁内不做网络/设备调用（恢复动作执行经 executor 异步）。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from unilabos.registry.status_policy import evaluate_condition

logger = logging.getLogger(__name__)

# 非终态
STATE_AWAITING_DECISION = "awaiting_decision"
STATE_RECOVERING = "recovering"
# 终态
STATE_RESOLVED = "resolved"
STATE_CLEARED = "cleared"

TERMINAL_STATES = (STATE_RESOLVED, STATE_CLEARED)

# resolve() 返回码（API 层映射 HTTP 状态码）
RESOLVE_OK = "ok"
RESOLVE_NOT_FOUND = "not_found"          # 不存在 / 已终态 → 404
RESOLVE_CONFLICT = "conflict"            # recovering 决策已在执行 → 409
RESOLVE_INVALID_ACTION = "invalid_action"  # action 不在 options → 422

# policy_resolver(device_id, property_name) -> Optional[normalized status_policy]
PolicyResolver = Callable[[str, str], Optional[Dict[str, Any]]]
# recovery_executor(incident_id, device_id, action_name, params) -> job_id
RecoveryExecutor = Callable[[str, str, str, Dict[str, Any]], str]


class StatusIncidentManager:
    def __init__(
        self,
        policy_resolver: PolicyResolver,
        hold_sink: Any = None,
        monitor: Any = None,
        recovery_executor: Optional[RecoveryExecutor] = None,
        clock: Callable[[], float] = time.time,
        enable_timers: bool = True,
        terminal_capacity: int = 100,
    ):
        """
        Args:
            policy_resolver: (device_id, property_name) -> normalized policy | None
            hold_sink: duck-typed 调度器（add_dispatch_hold / release_dispatch_hold）
            monitor: MonitorBus（emit("status", type, data)）；None = 不发事件
            recovery_executor: 执行一次白名单恢复动作，返回 job_id；
                None = execute_recovery 选项不出现
            clock: 时间源（测试注入）
            enable_timers: False 时关闭 debounce/提醒/退避的后台 Timer
                （纯逻辑测试用同步路径驱动）
        """
        self._policy_resolver = policy_resolver
        self._hold_sink = hold_sink
        self._monitor = monitor
        self._recovery_executor = recovery_executor
        self._clock = clock
        self._enable_timers = enable_timers

        self._lock = threading.RLock()
        # incident_id -> incident dict（非终态）
        self._active: Dict[str, Dict[str, Any]] = {}
        # (policy_id, device_id, property_name) -> incident_id（去重键）
        self._active_by_key: Dict[Tuple[str, str, str], str] = {}
        # 终态环形缓冲（新 → 旧）
        self._terminal: Deque[Dict[str, Any]] = deque(maxlen=terminal_capacity)
        # 去抖计时：key -> Timer；冷却：key -> 截止时间戳
        self._debounce_timers: Dict[Tuple[str, str, str], threading.Timer] = {}
        self._cooldown_until: Dict[Tuple[str, str, str], float] = {}
        # 决策提醒 timer：incident_id -> Timer
        self._reminder_timers: Dict[str, threading.Timer] = {}
        # 最近观测值：(device_id, property_name) -> value
        self._last_values: Dict[Tuple[str, str], Any] = {}
        # 恢复动作 job 关联：job_id -> incident_id
        self._recovery_jobs: Dict[str, str] = {}
        self._closed = False

    # ── 观测入口（设备状态上报） ─────────────────────────────

    def observe(self, device_id: str, property_name: str, value: Any) -> None:
        """设备状态值到达：评估触发/恢复。监控链路故障不得抛出。"""
        try:
            self._observe(device_id, property_name, value)
        except Exception:  # noqa: BLE001 - 联锁评估不能拖垮状态写入链路
            logger.exception(
                "[StatusIncidents] observe failed for %s.%s", device_id, property_name
            )

    def _observe(self, device_id: str, property_name: str, value: Any) -> None:
        policy = self._policy_resolver(device_id, property_name)
        with self._lock:
            if self._closed:
                return
            self._last_values[(device_id, property_name)] = value
            if policy is None:
                return
            key = (str(policy["policy_id"]), device_id, property_name)
            incident_id = self._active_by_key.get(key)
            if incident_id is not None:
                incident = self._active.get(incident_id)
                if incident is not None and evaluate_condition(
                    incident["clear_when"], value
                ):
                    self._close_incident_locked(incident, observed_value=value)
                return  # 已有活跃 incident：不重复触发（edge trigger + 去重）

            if not evaluate_condition(policy["when"], value):
                # 值恢复正常：撤销进行中的 debounce
                timer = self._debounce_timers.pop(key, None)
                if timer is not None:
                    timer.cancel()
                return

            now = self._clock()
            if now < self._cooldown_until.get(key, 0.0):
                return  # 终态后的冷却期内不重复告警

            debounce = float(policy.get("debounce_seconds", 0.0))
            if debounce > 0 and self._enable_timers:
                if key in self._debounce_timers:
                    return  # 去抖已在计时
                timer = threading.Timer(
                    debounce, self._debounce_fired, args=(key, device_id, property_name)
                )
                timer.daemon = True
                self._debounce_timers[key] = timer
                timer.start()
                return
            self._trigger_locked(policy, device_id, property_name, value)

    def _debounce_fired(self, key: Tuple[str, str, str], device_id: str, property_name: str) -> None:
        with self._lock:
            self._debounce_timers.pop(key, None)
            if self._closed or key in self._active_by_key:
                return
            policy = self._policy_resolver(device_id, property_name)
            if policy is None:
                return
            value = self._last_values.get((device_id, property_name))
            if not evaluate_condition(policy["when"], value):
                return  # 去抖窗口内已恢复
            if self._clock() < self._cooldown_until.get(key, 0.0):
                return
            self._trigger_locked(policy, device_id, property_name, value)

    # ── incident 创建 / hold ─────────────────────────────────

    def _trigger_locked(
        self, policy: Dict[str, Any], device_id: str, property_name: str, value: Any
    ) -> None:
        now = self._clock()
        incident_id = str(uuid.uuid4())
        policy_id = str(policy["policy_id"])
        key = (policy_id, device_id, property_name)
        mode = str(policy.get("mode", "interlock"))
        scope = str(policy.get("scope", "device"))
        message = f"{device_id}.{property_name} = {value!r} (policy {policy_id})"

        hold_token = ""
        if mode == "interlock":
            hold_token = str(uuid.uuid4())

        incident: Dict[str, Any] = {
            "incident_id": incident_id,
            "policy_id": policy_id,
            "device_id": device_id,
            "property_name": property_name,
            "observed_value": value,
            "when": dict(policy["when"]),
            "clear_when": dict(policy["clear_when"]),
            "state": STATE_AWAITING_DECISION,
            "scope": scope,
            "mode": mode,
            "hold": dict(policy.get("hold") or {"new_dispatch": True, "running": "continue"}),
            "hold_token": hold_token,
            "message": message,
            "options": [],
            "retry": {
                "max_attempts": int(policy["retry"]["max_attempts"]),
                "backoff_seconds": float(policy["retry"]["backoff_seconds"]),
                "attempts_used": 0,
            },
            "decision_timeout_seconds": float(policy["decision_timeout_seconds"]),
            "default_on_timeout": "hold",
            "created_at": now,
            "updated_at": now,
            "expires_at": None,
            "require_confirmation": True,
            # 内部字段（对外序列化时剔除）
            "_recovery_action": policy.get("recovery_action"),
            "_recovery_succeeded": False,
        }
        incident["options"] = self._build_options(incident)

        self._active[incident_id] = incident
        self._active_by_key[key] = incident_id

        if hold_token:
            self._apply_hold(incident)
        self._emit_required(incident)
        self._schedule_reminder(incident)
        logger.warning("[StatusIncidents] incident created: %s", message)

    def _build_options(self, incident: Dict[str, Any]) -> List[Dict[str, Any]]:
        options: List[Dict[str, Any]] = []
        recovery = incident.get("_recovery_action")
        attempts_used = int(incident["retry"]["attempts_used"])
        max_attempts = int(incident["retry"]["max_attempts"])
        if (
            recovery is not None
            and self._recovery_executor is not None
            and attempts_used < max_attempts
        ):
            options.append(
                {
                    "action": "execute_recovery",
                    "label": "执行恢复动作",
                    "description": "由 Host 执行注册表声明的白名单恢复动作，并确认状态恢复",
                    "recovery_action": {
                        "device_id": str(recovery.get("device_id") or incident["device_id"]),
                        "action_name": str(recovery["action_name"]),
                        "params": dict(recovery.get("params") or {}),
                    },
                }
            )
        options.append(
            {
                "action": "resume",
                "label": "人工确认并恢复调度",
                "description": "现场已处理，直接释放 hold；status 仍告警时会按冷却期重新触发",
            }
        )
        return options

    def _apply_hold(self, incident: Dict[str, Any]) -> None:
        if self._hold_sink is None or not incident["hold_token"]:
            return
        try:
            self._hold_sink.add_dispatch_hold(
                incident["hold_token"],
                scope=incident["scope"],
                device_id=incident["device_id"],
                reason=incident["message"],
            )
        except Exception:  # noqa: BLE001 - hold 施加失败要显式暴露
            logger.exception(
                "[StatusIncidents] add_dispatch_hold failed for %s",
                incident["incident_id"][:8],
            )

    def _release_hold(self, incident: Dict[str, Any]) -> None:
        if self._hold_sink is None or not incident["hold_token"]:
            return
        try:
            self._hold_sink.release_dispatch_hold(incident["hold_token"])
        except Exception:  # noqa: BLE001
            logger.exception(
                "[StatusIncidents] release_dispatch_hold failed for %s",
                incident["incident_id"][:8],
            )

    # ── 决策入口（REST POST） ─────────────────────────────────

    def resolve(
        self, incident_id: str, decision: Dict[str, Any]
    ) -> Tuple[str, Optional[str]]:
        """处理前端决策。

        Returns:
            (返回码, 受理后状态)：RESOLVE_OK 时第二项为 recovering/resolved。
        """
        option_body = decision.get("option")
        action = str(
            decision.get("action")
            or (option_body.get("action") if isinstance(option_body, dict) else "")
            or ""
        )
        reason = str(decision.get("reason") or "")
        if not action:
            return RESOLVE_INVALID_ACTION, None

        with self._lock:
            incident = self._active.get(incident_id)
            if incident is None:
                return RESOLVE_NOT_FOUND, None
            if incident["state"] == STATE_RECOVERING:
                return RESOLVE_CONFLICT, None
            allowed = {str(option["action"]) for option in incident["options"]}
            if action not in allowed:
                # 红线：前端只能选 Host 返回的 options
                return RESOLVE_INVALID_ACTION, None

            if action == "resume":
                incident["_resolution"] = {"selected_action": "resume", "reason": reason}
                self._finish_incident_locked(incident, STATE_RESOLVED)
                return RESOLVE_OK, STATE_RESOLVED

            # execute_recovery
            incident["state"] = STATE_RECOVERING
            incident["updated_at"] = self._clock()
            incident["_resolution"] = {
                "selected_action": "execute_recovery",
                "reason": reason,
            }
            self._cancel_reminder(incident_id)
            recovery = incident["_recovery_action"] or {}
            target_device = str(recovery.get("device_id") or incident["device_id"])
            action_name = str(recovery.get("action_name") or "")
            params = dict(recovery.get("params") or {})

        # 锁外发起恢复动作（executor 内部只入队，不阻塞）
        try:
            job_id = self._recovery_executor(  # type: ignore[misc]
                incident_id, target_device, action_name, params
            )
        except Exception:  # noqa: BLE001 - 发起失败按一次失败尝试处理
            logger.exception(
                "[StatusIncidents] recovery dispatch failed for %s", incident_id[:8]
            )
            self._recovery_attempt_failed(incident_id)
            return RESOLVE_OK, STATE_RECOVERING
        with self._lock:
            if incident_id in self._active:
                self._recovery_jobs[str(job_id)] = incident_id
        return RESOLVE_OK, STATE_RECOVERING

    # ── 恢复动作完成回调（backend listener 接线） ─────────────

    def on_recovery_job_finished(self, job_id: str, success: bool, *_args: Any) -> None:
        with self._lock:
            incident_id = self._recovery_jobs.pop(str(job_id), None)
            if incident_id is None:
                return
            incident = self._active.get(incident_id)
            if incident is None or incident["state"] != STATE_RECOVERING:
                return  # 已被 clear 等终态处理
            if success:
                # 恢复动作成功 ≠ 状态已恢复：以最近观测值复核 clear_when
                last_value = self._last_values.get(
                    (incident["device_id"], incident["property_name"])
                )
                incident["_recovery_succeeded"] = True
                if evaluate_condition(incident["clear_when"], last_value):
                    self._finish_incident_locked(incident, STATE_RESOLVED)
                    return
                logger.warning(
                    "[StatusIncidents] recovery action succeeded but %s.%s still alarming",
                    incident["device_id"],
                    incident["property_name"],
                )
        # 动作失败，或成功但状态未恢复 → 按一次失败尝试回到等待决策
        self._recovery_attempt_failed(incident_id)

    def _recovery_attempt_failed(self, incident_id: str) -> None:
        with self._lock:
            incident = self._active.get(incident_id)
            if incident is None or incident["state"] != STATE_RECOVERING:
                return
            incident["retry"]["attempts_used"] = int(incident["retry"]["attempts_used"]) + 1
            incident["state"] = STATE_AWAITING_DECISION
            incident["_recovery_succeeded"] = False
            incident["updated_at"] = self._clock()
            incident["options"] = self._build_options(incident)
            backoff = float(incident["retry"]["backoff_seconds"])

            def _notify() -> None:
                with self._lock:
                    current = self._active.get(incident_id)
                    if current is None or current["state"] != STATE_AWAITING_DECISION:
                        return
                    self._emit_required(current)
                    self._schedule_reminder(current)

            if backoff > 0 and self._enable_timers:
                timer = threading.Timer(backoff, _notify)
                timer.daemon = True
                timer.start()
            else:
                _notify()

    # ── 终态处理 ─────────────────────────────────────────────

    def _close_incident_locked(self, incident: Dict[str, Any], observed_value: Any) -> None:
        """status 满足 clear_when：resolved（恢复动作已成功）或 cleared（自行恢复）。"""
        incident["observed_value"] = observed_value
        if incident["state"] == STATE_RECOVERING and incident.get("_recovery_succeeded"):
            self._finish_incident_locked(incident, STATE_RESOLVED)
        else:
            self._finish_incident_locked(incident, STATE_CLEARED)

    def _finish_incident_locked(self, incident: Dict[str, Any], final_state: str) -> None:
        incident_id = incident["incident_id"]
        key = (incident["policy_id"], incident["device_id"], incident["property_name"])
        now = self._clock()
        incident["state"] = final_state
        incident["updated_at"] = now

        self._active.pop(incident_id, None)
        if self._active_by_key.get(key) == incident_id:
            self._active_by_key.pop(key, None)
        self._cancel_reminder(incident_id)
        # 遗留的恢复 job 关联失效（动作还在跑也不再影响 incident）
        for job_id in [j for j, i in self._recovery_jobs.items() if i == incident_id]:
            self._recovery_jobs.pop(job_id, None)

        policy = self._policy_resolver(incident["device_id"], incident["property_name"])
        cooldown = float((policy or {}).get("cooldown_seconds", 60.0))
        self._cooldown_until[key] = now + cooldown

        self._release_hold(incident)
        self._terminal.appendleft(incident)

        if final_state == STATE_RESOLVED:
            resolution = incident.get("_resolution") or {}
            self._emit(
                "status_incident_resolved",
                {
                    "incident_id": incident_id,
                    "policy_id": incident["policy_id"],
                    "device_id": incident["device_id"],
                    "property_name": incident["property_name"],
                    "state": STATE_RESOLVED,
                    "selected_action": str(resolution.get("selected_action") or ""),
                    "reason": str(resolution.get("reason") or ""),
                    "hold_token": incident["hold_token"],
                    "resolved_at": now,
                },
            )
        else:
            self._emit(
                "status_incident_cleared",
                {
                    "incident_id": incident_id,
                    "policy_id": incident["policy_id"],
                    "device_id": incident["device_id"],
                    "property_name": incident["property_name"],
                    "state": STATE_CLEARED,
                    "observed_value": incident["observed_value"],
                    "hold_token": incident["hold_token"],
                    "cleared_at": now,
                },
            )
        logger.info(
            "[StatusIncidents] incident %s -> %s", incident_id[:8], final_state
        )

    # ── 决策超时提醒（default_on_timeout=hold：只提醒不动作） ──

    def _schedule_reminder(self, incident: Dict[str, Any]) -> None:
        if not self._enable_timers:
            return
        incident_id = incident["incident_id"]
        self._cancel_reminder(incident_id)
        timer = threading.Timer(
            float(incident["decision_timeout_seconds"]),
            self._reminder_fired,
            args=(incident_id,),
        )
        timer.daemon = True
        self._reminder_timers[incident_id] = timer
        timer.start()

    def _reminder_fired(self, incident_id: str) -> None:
        with self._lock:
            self._reminder_timers.pop(incident_id, None)
            incident = self._active.get(incident_id)
            if incident is None or incident["state"] != STATE_AWAITING_DECISION:
                return
            incident["updated_at"] = self._clock()
            self._emit_required(incident)
            self._schedule_reminder(incident)

    def _cancel_reminder(self, incident_id: str) -> None:
        timer = self._reminder_timers.pop(incident_id, None)
        if timer is not None:
            timer.cancel()

    # ── 查询（REST / snapshot） ──────────────────────────────

    @staticmethod
    def _public(incident: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in incident.items() if not k.startswith("_")}

    def list_incidents(
        self, device_id: str = "", include_terminal: bool = False
    ) -> List[Dict[str, Any]]:
        with self._lock:
            incidents = [
                self._public(incident)
                for incident in self._active.values()
                if not device_id or incident["device_id"] == device_id
            ]
            incidents.sort(key=lambda item: item["created_at"])
            if include_terminal:
                incidents.extend(
                    self._public(incident)
                    for incident in self._terminal
                    if not device_id or incident["device_id"] == device_id
                )
            return incidents

    def scheduler_holds(self) -> List[Dict[str, Any]]:
        with self._lock:
            holds = [
                {
                    "hold_token": incident["hold_token"],
                    "incident_id": incident["incident_id"],
                    "policy_id": incident["policy_id"],
                    "device_id": incident["device_id"],
                    "property_name": incident["property_name"],
                    "scope": incident["scope"],
                    "reason": incident["message"],
                    "created_at": incident["created_at"],
                }
                for incident in self._active.values()
                if incident["hold_token"]
            ]
            holds.sort(key=lambda item: item["created_at"])
            return holds

    # ── 生命周期 ─────────────────────────────────────────────

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for timer in self._debounce_timers.values():
                timer.cancel()
            self._debounce_timers.clear()
            for timer in self._reminder_timers.values():
                timer.cancel()
            self._reminder_timers.clear()

    # ── 事件发射 ─────────────────────────────────────────────

    def _emit_required(self, incident: Dict[str, Any]) -> None:
        self._emit("status_incident_required", self._public(incident))

    def _emit(self, event_type: str, data: Dict[str, Any]) -> None:
        if self._monitor is None:
            return
        try:
            self._monitor.emit("status", event_type, data)
        except Exception:  # noqa: BLE001 - 观测链路 fail-open
            pass


__all__ = [
    "RESOLVE_CONFLICT",
    "RESOLVE_INVALID_ACTION",
    "RESOLVE_NOT_FOUND",
    "RESOLVE_OK",
    "STATE_AWAITING_DECISION",
    "STATE_CLEARED",
    "STATE_RECOVERING",
    "STATE_RESOLVED",
    "TERMINAL_STATES",
    "StatusIncidentManager",
]
