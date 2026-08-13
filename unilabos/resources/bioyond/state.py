"""Bioyond 物料状态访问及旧 extra 迁移。"""

from typing import Any, Dict

from unilabos.resources.resource_state import get_unilabos_state
from unilabos.resources.state_keys import (
    LEGACY_EXTRA_BIOYOND_MATERIAL_ID,
    LEGACY_EXTRA_BIOYOND_MATERIAL_NAME,
    LEGACY_EXTRA_BIOYOND_MATERIAL_TYPE,
    STATE_BIOYOND,
    STATE_BIOYOND_MATERIAL_ID,
    STATE_BIOYOND_MATERIAL_NAME,
    STATE_BIOYOND_MATERIAL_TYPE,
)


LEGACY_EXTRA_TO_STATE = {
    LEGACY_EXTRA_BIOYOND_MATERIAL_ID: STATE_BIOYOND_MATERIAL_ID,
    LEGACY_EXTRA_BIOYOND_MATERIAL_NAME: STATE_BIOYOND_MATERIAL_NAME,
    LEGACY_EXTRA_BIOYOND_MATERIAL_TYPE: STATE_BIOYOND_MATERIAL_TYPE,
}


def migrate_bioyond_extra_to_data(data: Dict[str, Any], extra: Dict[str, Any]) -> None:
    """把旧 extra 中的 Bioyond 字段迁移到 ``data.bioyond``。"""

    raw_bioyond = data.get(STATE_BIOYOND)
    if raw_bioyond is None:
        bioyond_state: Dict[str, Any] = {}
    elif isinstance(raw_bioyond, dict):
        bioyond_state = raw_bioyond
    else:
        raise ValueError(f"data.{STATE_BIOYOND} 必须是对象")

    migrated = False
    for legacy_key, state_key in LEGACY_EXTRA_TO_STATE.items():
        if legacy_key not in extra:
            continue
        legacy_value = extra.pop(legacy_key)
        if state_key in bioyond_state and bioyond_state[state_key] != legacy_value:
            raise ValueError(f"data.{STATE_BIOYOND}.{state_key} 与旧 extra.{legacy_key} 冲突")
        bioyond_state.setdefault(state_key, legacy_value)
        migrated = True
    if migrated or raw_bioyond is not None:
        data[STATE_BIOYOND] = bioyond_state


def get_bioyond_state(resource: Any) -> Dict[str, Any]:
    """从运行时 state 获取 Bioyond 状态，并单向迁移旧 extra。"""

    state = get_unilabos_state(resource)
    extra = getattr(resource, "unilabos_extra", {}) or {}
    if not isinstance(extra, dict):
        raise ValueError(f"资源 {getattr(resource, 'name', resource)} 的 unilabos_extra 必须是对象")
    migrate_bioyond_extra_to_data(state, extra)
    resource.unilabos_extra = extra

    bioyond_state = state.get(STATE_BIOYOND)
    if bioyond_state is None:
        bioyond_state = {}
        state[STATE_BIOYOND] = bioyond_state
    if not isinstance(bioyond_state, dict):
        raise ValueError(f"资源 {getattr(resource, 'name', resource)} 的 state.{STATE_BIOYOND} 必须是对象")
    return bioyond_state
