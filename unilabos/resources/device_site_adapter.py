"""设备注册表 ``available_sites`` 与实例根字段 ``sites`` 的适配。"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from unilabos.resources.resource_tracker import (
    ResourceDict,
    ResourceDictInstance,
    ResourceTreeSet,
)
from unilabos.resources.site_definition import (
    normalize_available_sites,
    sync_available_sites,
)


def apply_device_available_sites(
    device_config: ResourceDictInstance,
    registry_entry: Dict[str, Any],
    registry_name: str,
) -> None:
    """用设备模板 Site 定义初始化或核验设备实例 Site。

    注册表中的 ``available_sites`` 没有实例 UUID。设备第一次创建时生成 UUID；
    已持久化的 ``device_config.sites`` 再次加载时保留原 UUID 和占用关系，并校验
    固定规格没有被注册表更新静默覆盖。
    """

    resource = device_config.res_content
    if resource.type != "device":
        raise ValueError(
            f"available_sites 只能应用于设备，{resource.id} 的 type={resource.type!r}"
        )

    definitions = normalize_available_sites(registry_entry.get("available_sites"))
    registry_entry["available_sites"] = definitions

    current_template_name = resource.template_name
    generic_template_names = {"", "device", str(resource.type)}
    if (
        current_template_name not in generic_template_names
        and current_template_name != registry_name
    ):
        raise ValueError(
            f"设备 {resource.id} 的 template_name={current_template_name!r} "
            f"与注册表 {registry_name!r} 冲突"
        )

    payload = resource.model_dump(by_alias=True)
    payload["template_name"] = registry_name
    payload["available_sites"] = definitions
    payload["sites_initialized"] = True
    current_sites = None
    if resource.sites is not None:
        current_sites = [site.model_dump() for site in resource.sites]
        for site in current_sites:
            # 旧图在设备注册表解析前只能得到 ``device`` 这一通用模板名。
            # 这里仅升级通用占位值；明确指向其他模板的值交给同步校验报错。
            if str(site.get("template_name") or "") in generic_template_names:
                site["template_name"] = registry_name
    if not definitions:
        # 没有 Site 定义不代表跳过设备预备；sites_initialized 记录已经检查过。
        payload["sites"] = current_sites
        device_config.res_content = ResourceDict.model_validate(payload)
        return

    payload["sites"] = sync_available_sites(
        definitions,
        owner_uuid=resource.uuid,
        template_name=registry_name,
        current_sites=current_sites,
    )
    device_config.res_content = ResourceDict.model_validate(payload)


def prepare_devices_for_report(
    resources: ResourceTreeSet,
    device_registry: Optional[Mapping[str, Dict[str, Any]]] = None,
) -> int:
    """在设备首次上报前创建位置快照并实例化注册表 Site 定义。

    该入口只负责创建期预备：根据 ``available_sites`` 生成的 ``sites`` 在这里获得
    稳定 UUID、owner UUID 和初始空占用关系；后续重复调用只做一致性校验并保留实例身份。
    """

    if device_registry is None:
        from unilabos.registry.registry import lab_registry

        device_registry = lab_registry.device_type_registry

    prepared = 0
    for node in resources.all_nodes:
        resource = node.res_content
        if resource.type != "device":
            continue
        registry_name = resource.klass
        if not isinstance(registry_name, str) or not registry_name:
            raise ValueError(f"设备 {resource.id} 的 class 不能为空")
        registry_entry = device_registry.get(registry_name)
        if registry_entry is None:
            raise ValueError(f"设备 {resource.id} 的 class={registry_name!r} 不在注册表中")
        apply_device_available_sites(node, registry_entry, registry_name)
        # apply_device_available_sites 会重新校验 ResourceDict，因此 position/pose
        # 也在同一个创建边界内形成规范快照。
        prepared += 1
    return prepared


__all__ = ["apply_device_available_sites", "prepare_devices_for_report"]
