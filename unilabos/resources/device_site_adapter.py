"""设备注册表 ``available_sites`` 与实例根字段 ``sites`` 的适配。"""

from __future__ import annotations

from typing import Any, Dict

from unilabos.resources.resource_tracker import ResourceDict, ResourceDictInstance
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

    definitions = normalize_available_sites(registry_entry.get("available_sites"))
    registry_entry["available_sites"] = definitions

    resource = device_config.res_content
    generic_template_names = {"", "device", str(resource.type)}
    if not definitions:
        # 评审遗留②：没有 available_sites 的设备此前完全绕过 Adapter，
        # template_name 停留在 "device" 等通用占位值。这里同样升级为真实
        # 注册表名，保证所有设备节点 template_name 语义一致。
        if (
            resource.type == "device"
            and registry_name
            and resource.template_name in generic_template_names
        ):
            payload = resource.model_dump(by_alias=True)
            payload["template_name"] = registry_name
            device_config.res_content = ResourceDict.model_validate(payload)
        return

    if resource.type != "device":
        raise ValueError(
            f"available_sites 只能应用于设备，{resource.id} 的 type={resource.type!r}"
        )

    current_template_name = resource.template_name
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
    current_sites = None
    if resource.sites is not None:
        current_sites = [site.model_dump() for site in resource.sites]
        for site in current_sites:
            # 旧图在设备注册表解析前只能得到 ``device`` 这一通用模板名。
            # 这里仅升级通用占位值；明确指向其他模板的值交给同步校验报错。
            if str(site.get("template_name") or "") in generic_template_names:
                site["template_name"] = registry_name
    payload["sites"] = sync_available_sites(
        definitions,
        owner_uuid=resource.uuid,
        template_name=registry_name,
        current_sites=current_sites,
    )
    device_config.res_content = ResourceDict.model_validate(payload)


__all__ = ["apply_device_available_sites"]
