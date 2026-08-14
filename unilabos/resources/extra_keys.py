"""UniLab 通信层和转换层使用的 ``unilabos_extra`` 字段名。

业务开发不得用 extra 保存资源状态；持久化状态必须写入 ``data``，并通过
``_unilabos_state`` 在 PLR 运行时访问。新增通信字段必须先在这里定义常量。
"""

from typing import Final


__all__ = (
    "EXTRA_RESOURCE_CLASS",
    "FRONTEND_POSE_EXTRA",
    "EXTRA_SAMPLE_UUID",
    "EXTRA_UNILABOS_SAMPLE_UUID",
    "EXTRA_SITES",
    "EXTRA_UPDATE_RESOURCE_SITE",
    "UNILABOS_EXTRA_SYSTEM_KEYS",
)


EXTRA_RESOURCE_CLASS: Final[str] = "unilabos_resource_class"
FRONTEND_POSE_EXTRA: Final[str] = "unilabos_frontend_pose_extra"
EXTRA_SAMPLE_UUID: Final[str] = "sample_uuid"
EXTRA_UNILABOS_SAMPLE_UUID: Final[str] = "unilabos_sample_uuid"
EXTRA_SITES: Final[str] = "sites"
EXTRA_UPDATE_RESOURCE_SITE: Final[str] = "update_resource_site"


UNILABOS_EXTRA_SYSTEM_KEYS: Final[frozenset[str]] = frozenset(
    {
        EXTRA_RESOURCE_CLASS,
        FRONTEND_POSE_EXTRA,
        EXTRA_SAMPLE_UUID,
        EXTRA_UNILABOS_SAMPLE_UUID,
        EXTRA_SITES,
        EXTRA_UPDATE_RESOURCE_SITE,
    }
)
