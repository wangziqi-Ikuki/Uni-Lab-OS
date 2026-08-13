from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from unilabos.registry.ast_registry_scanner import _parse_file
from unilabos.registry.decorators import device, get_device_meta
from unilabos.devices.virtual.workbench import VirtualWorkbench
from unilabos.resources.device_site_adapter import apply_device_available_sites
from unilabos.resources.resource_tracker import ResourceDict, ResourceDictInstance
from unilabos.resources.site_definition import normalize_available_sites


AVAILABLE_SITES = [
    {
        "index": "A1",
        "label": "A1",
        "position": {"x": 1, "y": 2, "z": 3},
        "size": {"width": 10, "height": 20, "depth": 30},
        "rotation": {"x": 0, "y": 0, "z": 90},
        "content_type": ["plate", "plate"],
        "allowed_resource_template_uuids": ["template-1"],
    }
]


def _device_resource(**overrides) -> ResourceDictInstance:
    payload = {
        "id": "device-1",
        "uuid": str(uuid4()),
        "name": "device-1",
        "type": "device",
        "class": "available_sites_test_device",
        "config": {},
        "data": {},
        "extra": {},
    }
    payload.update(overrides)
    return ResourceDictInstance(ResourceDict.model_validate(payload))


def test_device_decorator_emits_root_available_sites_without_instance_identity():
    @device(
        id="available_sites_test_device",
        category=["test"],
        available_sites=AVAILABLE_SITES,
    )
    class AvailableSitesDevice:
        pass

    meta = get_device_meta(AvailableSitesDevice, "available_sites_test_device")
    assert meta is not None
    site = meta["available_sites"][0]
    assert site["position_x"] == 1
    assert site["length"] == 20
    assert site["rotation_z"] == 90
    assert site["content_type"] == ["plate"]
    assert {"uuid", "material_uuid", "occupied_material_uuid", "template_name"}.isdisjoint(site)


def test_virtual_workbench_available_sites_initialize_device_root_sites():
    meta = get_device_meta(VirtualWorkbench, "virtual_workbench")
    assert meta is not None
    assert [site["label"] for site in meta["available_sites"]] == [
        "heating_station_1",
        "heating_station_2",
        "heating_station_3",
    ]
    assert all(
        {"uuid", "material_uuid", "occupied_material_uuid", "template_name"}.isdisjoint(site)
        for site in meta["available_sites"]
    )

    device_config = _device_resource(**{"class": "virtual_workbench"})
    apply_device_available_sites(device_config, meta, "virtual_workbench")

    sites = device_config.res_content.sites
    assert sites is not None
    assert [site.label for site in sites] == [
        "heating_station_1",
        "heating_station_2",
        "heating_station_3",
    ]
    assert all(site.material_uuid == device_config.res_content.uuid for site in sites)


def test_ast_scanner_parses_available_sites(tmp_path):
    source = tmp_path / "device_fixture.py"
    source.write_text(
        "\n".join(
            [
                "from unilabos.registry.decorators import device",
                "",
                "DEVICE_SITES = [{",
                "    'label': 'slot-1',",
                "    'position': {'x': 4, 'y': 5, 'z': 6},",
                "    'size': {'width': 7, 'height': 8, 'depth': 9},",
                "}]",
                "",
                "@device(",
                "    id='ast_available_sites_device',",
                "    category=['test'],",
                "    available_sites=DEVICE_SITES,",
                ")",
                "class AstAvailableSitesDevice:",
                "    pass",
            ]
        ),
        encoding="utf-8",
    )

    devices, _ = _parse_file(source, tmp_path)
    assert len(devices) == 1
    site = devices[0]["available_sites"][0]
    assert site["index"] == 0
    assert site["label"] == "slot-1"
    assert (site["position_x"], site["position_y"], site["position_z"]) == (4, 5, 6)
    assert (site["width"], site["length"], site["depth"]) == (7, 8, 9)


def test_device_site_adapter_generates_identity_once_and_preserves_occupancy():
    device_config = _device_resource(sites=[])
    registry_entry = {"available_sites": AVAILABLE_SITES}

    apply_device_available_sites(
        device_config,
        registry_entry,
        "available_sites_test_device",
    )
    resource = device_config.res_content
    assert resource.template_name == "available_sites_test_device"
    assert resource.sites is not None
    assert len(resource.sites) == 1
    site_uuid = resource.sites[0].uuid
    UUID(site_uuid)
    assert resource.sites[0].material_uuid == resource.uuid
    assert resource.sites[0].occupied_material_uuid is None
    assert {"uuid", "material_uuid", "occupied_material_uuid", "template_name"}.isdisjoint(
        registry_entry["available_sites"][0]
    )

    occupant_uuid = str(uuid4())
    resource.sites[0].occupied_material_uuid = occupant_uuid
    apply_device_available_sites(
        device_config,
        registry_entry,
        "available_sites_test_device",
    )
    restored_site = device_config.res_content.sites[0]
    assert restored_site.uuid == site_uuid
    assert restored_site.occupied_material_uuid == occupant_uuid


def test_device_site_adapter_upgrades_generic_device_template_name():
    device_config = _device_resource(
        sites=normalize_available_sites(AVAILABLE_SITES),
    )
    original_uuid = device_config.res_content.sites[0].uuid
    assert device_config.res_content.sites[0].template_name == "device"

    apply_device_available_sites(
        device_config,
        {"available_sites": AVAILABLE_SITES},
        "available_sites_test_device",
    )

    site = device_config.res_content.sites[0]
    assert site.uuid == original_uuid
    assert site.template_name == "available_sites_test_device"


def test_device_without_available_sites_still_gets_real_template_name():
    """评审遗留②：无 available_sites 的设备也要升级通用 template_name。"""
    device_config = _device_resource(sites=None)
    assert device_config.res_content.template_name == "device"

    apply_device_available_sites(
        device_config,
        {},  # 注册表没有 available_sites
        "plain_registry_device",
    )

    resource = device_config.res_content
    assert resource.template_name == "plain_registry_device"
    assert resource.sites is None


def test_device_without_available_sites_keeps_explicit_template_name():
    """已明确指向其他模板的 template_name 不被覆盖。"""
    device_config = _device_resource(sites=None)
    payload = device_config.res_content.model_dump(by_alias=True)
    payload["template_name"] = "custom_template"
    device_config.res_content = ResourceDict.model_validate(payload)

    apply_device_available_sites(device_config, {}, "plain_registry_device")

    assert device_config.res_content.template_name == "custom_template"


def test_device_site_adapter_rejects_fixed_definition_changes():
    device_config = _device_resource()
    registry_entry = {"available_sites": AVAILABLE_SITES}
    apply_device_available_sites(
        device_config,
        registry_entry,
        "available_sites_test_device",
    )

    changed = normalize_available_sites(AVAILABLE_SITES)
    changed[0]["width"] = 999
    with pytest.raises(ValueError, match="固定定义.*冲突"):
        apply_device_available_sites(
            device_config,
            {"available_sites": changed},
            "available_sites_test_device",
        )


def test_material_sites_can_be_initialized_without_instance_identity():
    material_uuid = str(uuid4())
    resource = ResourceDict.model_validate(
        {
            "id": "carrier",
            "uuid": material_uuid,
            "name": "carrier",
            "type": "carrier",
            "class": "",
            "template_name": "CarrierTemplate",
            "config": {},
            "data": {},
            "extra": {},
            "sites": normalize_available_sites(AVAILABLE_SITES),
        }
    )

    assert resource.sites is not None
    UUID(resource.sites[0].uuid)
    assert resource.sites[0].material_uuid == material_uuid
    assert resource.sites[0].template_name == "CarrierTemplate"
