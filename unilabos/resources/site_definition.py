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
    position_x: float = 0.0
    position_y: float = 0.0
    position_z: float = 0.0
    width: float = Field(default=0.0, ge=0.0)
    length: float = Field(default=0.0, ge=0.0)
    depth: float = Field(default=0.0, ge=0.0)
    rotation_x: float = 0.0
    rotation_y: float = 0.0
    rotation_z: float = 0.0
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

        site = copy.deepcopy(value)

        def promote_xyz(source_key: str, target_prefix: str) -> None:
            nested = site.pop(source_key, None)
            if nested is None:
                return
            if not isinstance(nested, dict):
                raise ValueError(f"Site.{source_key} 必须是对象")
            for axis in ("x", "y", "z"):
                if axis not in nested:
                    continue
                target = f"{target_prefix}{axis}"
                if target in site and float(site[target]) != float(nested[axis]):
                    raise ValueError(f"Site.{target} 与 {source_key}.{axis} 冲突")
                site.setdefault(target, nested[axis])

        promote_xyz("position", "position_")
        promote_xyz("rotation", "rotation_")

        size = site.pop("size", None)
        if size is not None:
            if not isinstance(size, dict):
                raise ValueError("Site.size 必须是对象")
            for old_key, target in (
                ("width", "width"),
                ("height", "length"),
                ("length", "length"),
                ("depth", "depth"),
            ):
                if old_key not in size:
                    continue
                if target in site and float(site[target]) != float(size[old_key]):
                    raise ValueError(f"Site.{target} 与 size.{old_key} 冲突")
                site.setdefault(target, size[old_key])
        return site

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
    """把装饰器/YAML 中的 ``available_sites`` 规范化为根级扁平字段。"""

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
    "normalize_available_sites",
    "sync_available_sites",
]
