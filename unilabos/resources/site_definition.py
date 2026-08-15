"""Site 模板定义与实例 Site 之间的适配。

``available_sites`` 属于设备/资源模板，只描述 Site 的固定规格，不携带实例
``uuid/material_uuid/occupied_material_uuid``。实例化设备或物料时，再由这里补齐
身份字段；已经实例化的 Site 只允许更新占用关系，模板规格变化必须显式迁移。
"""

from __future__ import annotations

import copy
import uuid
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationInfo,
    field_validator,
    model_validator,
)

from unilabos.resources.resource_pose import ResourceDictPosition


def normalize_site_pose_payload(value: Dict[str, Any]) -> Dict[str, Any]:
    """把旧 Site 几何字段收敛到与物料共用的 ``pose`` 模型。"""

    site = copy.deepcopy(value)
    raw_pose = site.pop("pose", None)
    legacy_geometry_keys = {
        "position",
        "position3d",
        "rotation",
        "scale",
        "size",
        "position_x",
        "position_y",
        "position_z",
        "position3d_x",
        "position3d_y",
        "position3d_z",
        "rotation_x",
        "rotation_y",
        "rotation_z",
        "scale_x",
        "scale_y",
        "scale_z",
        "width",
        "length",
        "depth",
        "layout",
        "cross_section_type",
    }
    if isinstance(raw_pose, ResourceDictPosition) and legacy_geometry_keys.isdisjoint(site):
        # validate_assignment 会把当前模型重新送入 before validator；没有迁移字段时
        # 必须保留模型实例，避免未参与本次赋值的 pose 被降级成普通 dict。
        site["pose"] = raw_pose
        return site
    if isinstance(raw_pose, ResourceDictPosition):
        pose: Dict[str, Any] = raw_pose.model_dump()
    elif raw_pose is None:
        pose = {}
    elif isinstance(raw_pose, dict):
        pose = copy.deepcopy(raw_pose)
    else:
        raise ValueError("Site.pose 必须是对象")

    def merge_object(target: str, values: Dict[str, Any], mapping: Dict[str, str]) -> None:
        current = pose.get(target)
        if hasattr(current, "model_dump"):
            current = current.model_dump()
        if current is None:
            current = {}
        if not isinstance(current, dict):
            raise ValueError(f"Site.pose.{target} 必须是对象")
        current = copy.deepcopy(current)
        for source_key, target_key in mapping.items():
            if source_key not in values:
                continue
            incoming = values[source_key]
            if target_key in current and float(current[target_key]) != float(incoming):
                raise ValueError(f"Site.pose.{target}.{target_key} 与旧几何字段冲突")
            current.setdefault(target_key, incoming)
        pose[target] = current

    for source_key, target_key in (
        ("position", "position"),
        ("position3d", "position3d"),
        ("rotation", "rotation"),
        ("scale", "scale"),
    ):
        nested = site.pop(source_key, None)
        if nested is None:
            continue
        if not isinstance(nested, dict):
            raise ValueError(f"Site.{source_key} 必须是对象")
        merge_object(target_key, nested, {"x": "x", "y": "y", "z": "z"})

    size = site.pop("size", None)
    if size is not None:
        if not isinstance(size, dict):
            raise ValueError("Site.size 必须是对象")
        if "height" in size and "length" in size and float(size["height"]) != float(size["length"]):
            raise ValueError("Site.size.height 与 Site.size.length 冲突")
        merge_object(
            "size",
            size,
            {"width": "width", "height": "height", "length": "height", "depth": "depth"},
        )

    flat_groups = {
        "position": {"position_x": "x", "position_y": "y", "position_z": "z"},
        "position3d": {"position3d_x": "x", "position3d_y": "y", "position3d_z": "z"},
        "rotation": {"rotation_x": "x", "rotation_y": "y", "rotation_z": "z"},
        "scale": {"scale_x": "x", "scale_y": "y", "scale_z": "z"},
        "size": {"width": "width", "length": "height", "depth": "depth"},
    }
    for target, mapping in flat_groups.items():
        values = {key: site.pop(key) for key in mapping if key in site}
        if values:
            merge_object(target, values, mapping)

    for field_name in ("layout", "cross_section_type"):
        if field_name not in site:
            continue
        incoming = site.pop(field_name)
        if field_name in pose and pose[field_name] != incoming:
            raise ValueError(f"Site.pose.{field_name} 与旧字段 {field_name} 冲突")
        pose.setdefault(field_name, incoming)

    # 旧协议只有一个三维 position；迁移时同时初始化 2D/3D 描述。新协议若同时
    # 提供二者则完整保留，后续各消费者按自身用途读取。
    if "position" in pose and "position3d" not in pose:
        pose["position3d"] = copy.deepcopy(pose["position"])
    elif "position3d" in pose and "position" not in pose:
        pose["position"] = copy.deepcopy(pose["position3d"])

    if pose:
        site["pose"] = pose
    return site


class SiteDefinition(BaseModel):
    """不含实例身份的 Site 初始化定义。"""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
        validate_default=True,
        allow_inf_nan=False,
    )

    schema_version: Literal[1] = 1
    index: Union[int, str]
    label: str
    visible: bool = True
    pose: ResourceDictPosition = Field(default_factory=ResourceDictPosition)
    content_type: List[str] = Field(default_factory=list)
    allowed_resource_template_uuids: List[str] = Field(default_factory=list)
    parent_link: str = ""
    description: str = ""
    meta_data: Dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _migrate_nested_geometry(cls, value: Any):
        if isinstance(value, cls):
            return value
        if not isinstance(value, dict):
            raise ValueError("Site 初始化定义必须是对象")

        return normalize_site_pose_payload(value)

    @field_validator("label")
    @classmethod
    def _require_label(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Site.label 不能为空")
        return value.strip()

    @field_validator("index")
    @classmethod
    def _validate_index(cls, value: Union[int, str]) -> Union[int, str]:
        if isinstance(value, bool):
            raise ValueError("Site.index 不能是布尔值")
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("Site.index 不能为空")
        return value

    @field_validator("content_type", "allowed_resource_template_uuids")
    @classmethod
    def _normalize_string_list(cls, values: List[str], info: ValidationInfo) -> List[str]:
        result: List[str] = []
        seen: set[str] = set()
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Site.{info.field_name} 只能包含非空字符串")
            normalized = value.strip()
            key = normalized.casefold()
            if key not in seen:
                result.append(normalized)
                seen.add(key)
        return result


SITE_DEFINITION_FIELDS: tuple[str, ...] = tuple(SiteDefinition.model_fields)


def normalize_available_sites(value: Optional[List[Any]]) -> List[Dict[str, Any]]:
    """把装饰器/YAML 中的 ``available_sites`` 规范化为共用 pose 模型。"""

    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("available_sites 必须是数组")

    result: List[Dict[str, Any]] = []
    seen_indexes: set[tuple[str, Union[int, str]]] = set()
    seen_labels: set[str] = set()
    for ordinal, raw_site in enumerate(value):
        if isinstance(raw_site, SiteDefinition):
            site = raw_site
        else:
            if not isinstance(raw_site, dict):
                raise ValueError(f"available_sites[{ordinal}] 必须是对象")
            payload = copy.deepcopy(raw_site)
            payload.setdefault("index", ordinal)
            payload.setdefault("label", str(payload["index"]))
            site = SiteDefinition.model_validate(payload)

        index_key = (type(site.index).__name__, site.index)
        if index_key in seen_indexes:
            raise ValueError(f"available_sites 中存在重复 index: {site.index}")
        label_key = site.label.casefold()
        if label_key in seen_labels:
            raise ValueError(f"available_sites 中存在重复 label: {site.label}")
        seen_indexes.add(index_key)
        seen_labels.add(label_key)
        result.append(site.model_dump())
    return result


def _site_payload(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return copy.deepcopy(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, dict):
            return dumped
    raise ValueError("实例 Site 必须是对象")


def _definition_from_instance(value: Any) -> Dict[str, Any]:
    payload = _site_payload(value)
    return SiteDefinition.model_validate(
        {key: payload[key] for key in SITE_DEFINITION_FIELDS if key in payload}
    ).model_dump()


def sync_available_sites(
    definitions: Optional[List[Any]],
    *,
    owner_uuid: str,
    template_name: str,
    current_sites: Optional[List[Any]] = None,
) -> List[Dict[str, Any]]:
    """将模板 Site 定义实例化，或检查并复用现有实例 Site。

    定义本身不含 UUID。首次实例化会生成 Site UUID；再次同步按 label/index
    匹配并保留 UUID 与 ``occupied_material_uuid``。除占用关系之外的字段发生
    变化时直接报错，避免注册表更新静默改写已经创建的 Site。
    """

    normalized = normalize_available_sites(definitions)
    if not normalized:
        return [_site_payload(site) for site in (current_sites or [])]
    if not owner_uuid:
        raise ValueError("实例化 available_sites 时 owner_uuid 不能为空")
    if not template_name:
        raise ValueError("实例化 available_sites 时 template_name 不能为空")

    existing_payloads = [_site_payload(site) for site in (current_sites or [])]
    # ``None`` 和空数组都表示尚未初始化；只有已经存在部分/全部 Site 时，
    # 才把缺项视为损坏的持久化快照。
    has_existing_snapshot = bool(existing_payloads)
    existing_by_label = {
        str(site.get("label", "")).casefold(): site
        for site in existing_payloads
        if site.get("label")
    }
    existing_by_index = {
        (type(site.get("index")).__name__, site.get("index")): site
        for site in existing_payloads
        if site.get("index") is not None
    }
    used_site_ids: set[int] = set()
    result: List[Dict[str, Any]] = []

    for definition in normalized:
        existing = existing_by_label.get(str(definition["label"]).casefold())
        if existing is None:
            existing = existing_by_index.get(
                (type(definition["index"]).__name__, definition["index"])
            )

        if existing is None:
            if has_existing_snapshot:
                raise ValueError(
                    f"设备 {owner_uuid} 的已有 Site 快照缺少 available_sites 定义 {definition['label']}"
                )
            result.append(
                {
                    **copy.deepcopy(definition),
                    "uuid": str(uuid.uuid4()),
                    "template_name": template_name,
                    "material_uuid": owner_uuid,
                    "occupied_material_uuid": None,
                }
            )
            continue

        used_site_ids.add(id(existing))
        existing_definition = _definition_from_instance(existing)
        if existing_definition != definition:
            raise ValueError(
                f"设备 {owner_uuid} 的 Site {definition['label']} 固定定义与 available_sites 冲突"
            )
        existing_owner = existing.get("material_uuid")
        if existing_owner not in (None, "", owner_uuid):
            raise ValueError(
                f"Site {definition['label']} 的 material_uuid={existing_owner!r} 与 owner={owner_uuid!r} 冲突"
            )
        existing_template = existing.get("template_name")
        if existing_template not in (None, "", template_name):
            raise ValueError(
                f"Site {definition['label']} 的 template_name={existing_template!r} "
                f"与设备模板 {template_name!r} 冲突"
            )
        result.append(
            {
                **copy.deepcopy(existing),
                **copy.deepcopy(definition),
                "uuid": str(existing.get("uuid") or uuid.uuid4()),
                "template_name": template_name,
                "material_uuid": owner_uuid,
                "occupied_material_uuid": existing.get("occupied_material_uuid"),
            }
        )

    unused = [site for site in existing_payloads if id(site) not in used_site_ids]
    if unused:
        labels = [site.get("label", site.get("index")) for site in unused]
        raise ValueError(f"设备 {owner_uuid} 存在 available_sites 未声明的实例 Site: {labels}")
    return result


__all__ = [
    "SITE_DEFINITION_FIELDS",
    "SiteDefinition",
    "normalize_site_pose_payload",
    "normalize_available_sites",
    "sync_available_sites",
]
