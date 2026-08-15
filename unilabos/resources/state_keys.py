"""资源 ``data`` / ``_unilabos_state`` 中的系统状态字段名。"""

from typing import Final


__all__ = (
    "STATE_BIOYOND",
    "STATE_BIOYOND_MATERIAL_ID",
    "STATE_BIOYOND_MATERIAL_NAME",
    "STATE_BIOYOND_MATERIAL_TYPE",
    "LEGACY_EXTRA_BIOYOND_MATERIAL_ID",
    "LEGACY_EXTRA_BIOYOND_MATERIAL_NAME",
    "LEGACY_EXTRA_BIOYOND_MATERIAL_TYPE",
)


STATE_BIOYOND: Final[str] = "bioyond"
STATE_BIOYOND_MATERIAL_ID: Final[str] = "material_id"
STATE_BIOYOND_MATERIAL_NAME: Final[str] = "material_name"
STATE_BIOYOND_MATERIAL_TYPE: Final[str] = "material_type"

# 仅用于读取并迁移旧快照，禁止新代码向 extra 写入这些字段。
LEGACY_EXTRA_BIOYOND_MATERIAL_ID: Final[str] = "material_bioyond_id"
LEGACY_EXTRA_BIOYOND_MATERIAL_NAME: Final[str] = "material_bioyond_name"
LEGACY_EXTRA_BIOYOND_MATERIAL_TYPE: Final[str] = "material_bioyond_type"
