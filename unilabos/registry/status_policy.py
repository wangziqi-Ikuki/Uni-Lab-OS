"""设备状态联锁策略（status_policy）的注册表层定义与归一化。

与 ``action_policy``（动作异常决策）平行的独立机制：设备经 ``@topic_config``
声明某个状态属性的告警条件；Host/微后端据此创建 StatusIncident、对调度器加
hold（暂停新任务下发）、执行白名单恢复动作。对外契约见
``CONTRACT-status-incidents.md``。

结构（冻结）::

    @topic_config(status_policy={
        "policy_id": "over_temperature",
        "when": {"eq": "ALARM"},
        "clear_when": {"eq": "OK"},          # 缺省 = when 的否定
        "debounce_seconds": 2.0,             # 缺省 0
        "cooldown_seconds": 30.0,            # 终态后再次触发的冷却期，缺省 60
        "scope": "device",                   # device / global
        "mode": "interlock",                 # interlock / notify
        "hold": {"new_dispatch": True, "running": "continue"},
        "recovery_action": {"device_id": "...", "action": "...", "params": {}},
        "retry": {"max_attempts": 3, "backoff_seconds": 5.0},
        "decision_timeout_seconds": 300.0,
        "default_on_timeout": "hold",        # 冻结仅允许 "hold"
    })
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Dict, Mapping, Optional

CONDITION_OPERATORS = ("eq", "ne", "in", "gt", "gte", "lt", "lte")

_NEGATED_OPERATOR = {
    "eq": "ne",
    "ne": "eq",
    "gt": "lte",
    "gte": "lt",
    "lt": "gte",
    "lte": "gt",
}

STATUS_HOLD_SCOPES = ("device", "global")
STATUS_POLICY_MODES = ("interlock", "notify")


def normalize_condition(condition: Any, field_name: str) -> Dict[str, Any]:
    """校验并复制单键条件对象 ``{"eq": ...}``。"""
    if not isinstance(condition, Mapping) or len(condition) != 1:
        raise ValueError(f"{field_name} 必须是单键条件对象，如 {{'eq': 'ALARM'}}")
    operator, operand = next(iter(condition.items()))
    if operator not in CONDITION_OPERATORS:
        raise ValueError(
            f"{field_name} 不支持运算符 {operator!r}（可用 {CONDITION_OPERATORS}）"
        )
    if operator == "in":
        if not isinstance(operand, (list, tuple)) or not operand:
            raise ValueError(f"{field_name}.in 需要非空列表")
        operand = list(operand)
    elif operator in ("gt", "gte", "lt", "lte"):
        if isinstance(operand, bool) or not isinstance(operand, (int, float)):
            raise ValueError(f"{field_name}.{operator} 需要数值")
    return {operator: operand}


def negate_condition(condition: Mapping[str, Any]) -> Dict[str, Any]:
    """clear_when 缺省时取 when 的否定。"""
    operator, operand = next(iter(condition.items()))
    if operator == "in":
        # not-in 没有独立运算符；用哨兵键，evaluate_condition 专门处理
        return {"__not_in__": list(operand)}
    return {_NEGATED_OPERATOR[operator]: operand}


def evaluate_condition(condition: Mapping[str, Any], value: Any) -> bool:
    operator, operand = next(iter(condition.items()))
    try:
        if operator == "eq":
            return value == operand
        if operator == "ne":
            return value != operand
        if operator == "in":
            return value in operand
        if operator == "__not_in__":
            return value not in operand
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if operator == "gt":
            return value > operand
        if operator == "gte":
            return value >= operand
        if operator == "lt":
            return value < operand
        if operator == "lte":
            return value <= operand
    except TypeError:
        return False
    return False


def normalize_status_policy(policy: Any) -> Dict[str, Any]:
    """校验并归一化 ``status_policy`` 声明；非法声明在注册期直接失败。"""
    if not isinstance(policy, Mapping):
        raise ValueError("status_policy 必须是 dict")

    allowed_keys = {
        "policy_id",
        "when",
        "clear_when",
        "debounce_seconds",
        "cooldown_seconds",
        "scope",
        "mode",
        "hold",
        "recovery_action",
        "retry",
        "decision_timeout_seconds",
        "default_on_timeout",
    }
    unknown = set(policy.keys()) - allowed_keys
    if unknown:
        raise ValueError(f"status_policy 含未知字段: {sorted(unknown)}")

    policy_id = str(policy.get("policy_id") or "").strip()
    if not policy_id:
        raise ValueError("status_policy.policy_id 不能为空")

    when = normalize_condition(policy.get("when"), "status_policy.when")
    clear_when_raw = policy.get("clear_when")
    if clear_when_raw is None:
        clear_when = negate_condition(when)
    else:
        clear_when = normalize_condition(clear_when_raw, "status_policy.clear_when")

    debounce_seconds = float(policy.get("debounce_seconds", 0.0))
    if debounce_seconds < 0:
        raise ValueError("status_policy.debounce_seconds 不能为负")
    cooldown_seconds = float(policy.get("cooldown_seconds", 60.0))
    if cooldown_seconds < 0:
        raise ValueError("status_policy.cooldown_seconds 不能为负")

    scope = str(policy.get("scope", "device"))
    if scope not in STATUS_HOLD_SCOPES:
        raise ValueError(f"status_policy.scope 仅支持 {STATUS_HOLD_SCOPES}")
    mode = str(policy.get("mode", "interlock"))
    if mode not in STATUS_POLICY_MODES:
        raise ValueError(f"status_policy.mode 仅支持 {STATUS_POLICY_MODES}")

    hold_raw = policy.get("hold") or {}
    if not isinstance(hold_raw, Mapping):
        raise ValueError("status_policy.hold 必须是 dict")
    hold_running = str(hold_raw.get("running", "continue"))
    if hold_running != "continue":
        # 冻结语义：hold 只暂停新下发，不打断在跑动作
        raise ValueError('status_policy.hold.running 仅支持 "continue"')
    hold = {
        "new_dispatch": bool(hold_raw.get("new_dispatch", True)),
        "running": "continue",
    }

    recovery_action: Optional[Dict[str, Any]] = None
    recovery_raw = policy.get("recovery_action")
    if recovery_raw is not None:
        if not isinstance(recovery_raw, Mapping):
            raise ValueError("status_policy.recovery_action 必须是 dict")
        action_name = str(recovery_raw.get("action") or recovery_raw.get("action_name") or "")
        if not action_name:
            raise ValueError("status_policy.recovery_action.action 不能为空")
        params = recovery_raw.get("params") or {}
        if not isinstance(params, Mapping):
            raise ValueError("status_policy.recovery_action.params 必须是 dict")
        recovery_action = {
            # device_id 缺省 = 告警设备自身（注册期无法预知实例 id）
            "device_id": str(recovery_raw.get("device_id") or ""),
            "action_name": action_name,
            "params": dict(params),
        }

    retry_raw = policy.get("retry") or {}
    if not isinstance(retry_raw, Mapping):
        raise ValueError("status_policy.retry 必须是 dict")
    max_attempts = int(retry_raw.get("max_attempts", 3))
    backoff_seconds = float(retry_raw.get("backoff_seconds", 5.0))
    if max_attempts < 0 or backoff_seconds < 0:
        raise ValueError("status_policy.retry 参数不能为负")

    decision_timeout_seconds = float(policy.get("decision_timeout_seconds", 300.0))
    if decision_timeout_seconds <= 0:
        raise ValueError("status_policy.decision_timeout_seconds 必须为正")
    default_on_timeout = str(policy.get("default_on_timeout", "hold"))
    if default_on_timeout != "hold":
        # 设计红线：状态告警的决策超时绝不默认继续/自动放行
        raise ValueError('status_policy.default_on_timeout 冻结仅允许 "hold"')

    return {
        "policy_id": policy_id,
        "when": when,
        "clear_when": clear_when,
        "debounce_seconds": debounce_seconds,
        "cooldown_seconds": cooldown_seconds,
        "scope": scope,
        "mode": mode,
        "hold": hold,
        "recovery_action": recovery_action,
        "retry": {"max_attempts": max_attempts, "backoff_seconds": backoff_seconds},
        "decision_timeout_seconds": decision_timeout_seconds,
        "default_on_timeout": "hold",
    }


def collect_status_policies(driver_cls: type) -> Dict[str, Dict[str, Any]]:
    """扫描设备驱动类，收集属性/方法上声明的 status_policy。

    Returns:
        {status_name -> normalized policy}；status_name 与 ROS topic 发布名
        一致（``@topic_config(name=...)`` 优先，其次方法名去 ``get_`` 前缀 /
        property 名）。
    """
    policies: Dict[str, Dict[str, Any]] = {}
    for attr_name in dir(driver_cls):
        try:
            member = inspect.getattr_static(driver_cls, attr_name)
        except AttributeError:
            continue
        func: Optional[Callable[..., Any]]
        if isinstance(member, property):
            func = member.fget
        elif callable(member):
            func = member
        else:
            continue
        if func is None or not getattr(func, "_has_topic_config", False):
            continue
        policy = getattr(func, "_topic_status_policy", None)
        if policy is None:
            continue
        custom_name = getattr(func, "_topic_name", None)
        if custom_name:
            status_name = str(custom_name)
        elif attr_name.startswith("get_"):
            status_name = attr_name[4:]
        else:
            status_name = attr_name
        policies[status_name] = policy
    return policies


__all__ = [
    "CONDITION_OPERATORS",
    "STATUS_HOLD_SCOPES",
    "STATUS_POLICY_MODES",
    "collect_status_policies",
    "evaluate_condition",
    "negate_condition",
    "normalize_condition",
    "normalize_status_policy",
]
