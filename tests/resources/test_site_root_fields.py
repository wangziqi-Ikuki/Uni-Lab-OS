from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError
from pylabrobot.resources import Carrier, Coordinate, Resource, ResourceHolder

from unilabos.resources.extra_keys import EXTRA_SITES, EXTRA_TEMPLATE_NAME
from unilabos.resources.itemized_carrier import ItemizedCarrier
from unilabos.resources.resource_tracker import (
    ResourceDict,
    ResourceSite,
    ResourceTreeSet,
    apply_plr_site_metadata,
    extract_plr_sites,
    merge_resource_sites,
    set_plr_template_name,
    sites_for_plr_deserialization,
)


def _resource_payload(**overrides):
    payload = {
        "id": "carrier",
        "uuid": str(uuid4()),
        "name": "carrier",
        "type": "carrier",
        "class": "",
        "config": {"type": "StrictCarrier"},
        "data": {},
        "extra": {},
        "position": {"x": 1, "y": 2, "z": 3},
    }
    payload.update(overrides)
    return payload


def test_legacy_site_is_promoted_to_flat_root_fields():
    owner_uuid = str(uuid4())
    occupant_uuid = str(uuid4())
    resource = ResourceDict.model_validate(
        _resource_payload(
            uuid=owner_uuid,
            config={
                "type": "StrictCarrier",
                "sites": [
                    {
                        "label": "A1",
                        "occupied_by": occupant_uuid,
                        "position": {"x": 10, "y": 20, "z": 30},
                        "size": {"width": 40, "height": 50, "depth": 60},
                        "rotation": {"x": 1, "y": 2, "z": 3},
                        "content_type": ["plate", "plate"],
                        "vendor_extension": {"rack": 7},
                    }
                ],
            },
        )
    )

    dumped = resource.model_dump(by_alias=True)
    assert "sites" not in dumped["config"]
    assert dumped["config"]["type"] == "StrictCarrier"
    assert dumped["position"] == {"x": 1.0, "y": 2.0, "z": 3.0}
    site = dumped["sites"][0]
    assert site["template_name"] == "StrictCarrier"
    assert site["material_uuid"] == owner_uuid
    assert site["occupied_material_uuid"] == occupant_uuid
    assert (site["position_x"], site["position_y"], site["position_z"]) == (10.0, 20.0, 30.0)
    assert (site["width"], site["length"], site["depth"]) == (40.0, 50.0, 60.0)
    assert (site["rotation_x"], site["rotation_y"], site["rotation_z"]) == (1.0, 2.0, 3.0)
    assert site["content_type"] == ["plate"]
    assert site["meta_data"]["legacy_fields"]["vendor_extension"] == {"rack": 7}
    assert "position" not in site
    assert "size" not in site
    assert "rotation" not in site
    assert "occupied_by" not in site


def test_canonical_site_rejects_unknown_or_conflicting_fields():
    owner_uuid = str(uuid4())
    canonical = {
        "schema_version": 1,
        "uuid": str(uuid4()),
        "template_name": "StrictCarrier",
        "material_uuid": owner_uuid,
        "index": 0,
        "label": "A1",
    }
    with pytest.raises(ValidationError, match="extra_forbidden"):
        ResourceSite.model_validate({**canonical, "unexpected": True})

    with pytest.raises(ValidationError, match="material_uuid"):
        ResourceDict.model_validate(
            _resource_payload(
                uuid=owner_uuid,
                template_name="StrictCarrier",
                sites=[{**canonical, "material_uuid": str(uuid4())}],
            )
        )

    with pytest.raises(ValidationError, match="position.*冲突"):
        ResourceDict.model_validate(
            _resource_payload(
                pose={"position": {"x": 9, "y": 2, "z": 3}},
            )
        )


def test_legacy_occupied_name_is_resolved_and_checked_bidirectionally():
    owner_uuid = str(uuid4())
    occupant_uuid = str(uuid4())
    raw = [
        _resource_payload(
            uuid=owner_uuid,
            sites=[
                {
                    "uuid": str(uuid4()),
                    "label": "A1",
                    "occupied_by": "tube-1",
                }
            ],
        ),
        _resource_payload(
            id="tube-1",
            uuid=occupant_uuid,
            name="tube-1",
            type="tube",
            config={"type": "Tube"},
            parent_uuid=owner_uuid,
            position={"x": 0, "y": 0, "z": 0},
        ),
    ]
    tree = ResourceTreeSet.from_raw_dict_list(raw)
    assert tree.root_nodes[0].res_content.sites[0].occupied_material_uuid == occupant_uuid

    broken = deepcopy(raw)
    broken[1]["parent_uuid"] = str(uuid4())
    with pytest.raises(ValueError, match="不在物料树|不属于 owner"):
        ResourceTreeSet.from_raw_dict_list(broken)


@pytest.mark.parametrize("capacity", [0, 1, 111, 384, 1024])
def test_site_model_preserves_large_root_lists(capacity):
    owner_uuid = str(uuid4())
    sites = [
        {
            "schema_version": 1,
            "uuid": str(uuid4()),
            "template_name": "LargeCarrier",
            "material_uuid": owner_uuid,
            "index": index,
            "label": f"S{index}",
            "position_x": float(index),
            "content_type": ["plate"],
            "meta_data": {"ordinal": index},
        }
        for index in range(capacity)
    ]
    resource = ResourceDict.model_validate(
        _resource_payload(
            uuid=owner_uuid,
            config={"type": "LargeCarrier"},
            template_name="LargeCarrier",
            sites=sites,
        )
    )
    restored = ResourceDict.model_validate(resource.model_dump(by_alias=True))
    assert restored.sites is not None
    assert len(restored.sites) == capacity
    if capacity:
        assert restored.sites[-1].position_x == float(capacity - 1)
        assert restored.sites[-1].meta_data == {"ordinal": capacity - 1}


def test_itemized_carrier_uses_native_sites_and_injected_extra_metadata():
    carrier = ItemizedCarrier(
        name="carrier",
        size_x=100,
        size_y=100,
        size_z=20,
        sites={"A1": None, "A2": None},
    )
    carrier.unilabos_uuid = str(uuid4())
    set_plr_template_name(carrier, "StrictCarrier")
    assert carrier.unilabos_extra[EXTRA_TEMPLATE_NAME] == "StrictCarrier"
    native = carrier.serialize()
    assert set(native["sites"][0]) == {
        "label",
        "visible",
        "occupied_by",
        "position",
        "size",
        "content_type",
    }

    extracted = extract_plr_sites(carrier, native)
    assert extracted is not None
    injected_site = extracted[0].model_copy(
        update={
            "content_type": ["plate"],
            "allowed_resource_template_uuids": ["template-1"],
            "parent_link": "deck/main",
            "meta_data": {"vendor": {"slot": "A1"}},
        }
    )
    apply_plr_site_metadata(carrier, {carrier.name: [injected_site, extracted[1]]})

    assert carrier.unilabos_extra[EXTRA_SITES]["A1"]["uuid"] == injected_site.uuid
    assert "uuid" not in carrier.serialize()["sites"][0]
    restored = extract_plr_sites(carrier, carrier.serialize())
    assert restored is not None
    assert restored[0].content_type == ["plate"]
    assert restored[0].allowed_resource_template_uuids == ["template-1"]
    assert restored[0].parent_link == "deck/main"
    assert restored[0].meta_data == {"vendor": {"slot": "A1"}}


def test_itemized_carrier_sidecar_cannot_hide_missing_native_site():
    carrier = ItemizedCarrier(
        name="carrier",
        size_x=100,
        size_y=100,
        size_z=20,
        sites={"A1": None},
    )
    carrier.unilabos_uuid = str(uuid4())
    set_plr_template_name(carrier, "StrictCarrier")
    carrier.unilabos_extra = {
        EXTRA_SITES: {
            "A2": {
                "schema_version": 1,
                "uuid": str(uuid4()),
                "template_name": "StrictCarrier",
                "material_uuid": carrier.unilabos_uuid,
                "index": 1,
                "label": "A2",
            }
        }
    }

    with pytest.raises(ValueError, match="缺少 sidecar"):
        extract_plr_sites(carrier, carrier.serialize())


def test_itemized_carrier_deserialization_adapter_uses_native_shape():
    owner_uuid = str(uuid4())
    occupant_uuid = str(uuid4())
    site = ResourceSite(
        uuid=str(uuid4()),
        template_name="StrictCarrier",
        material_uuid=owner_uuid,
        index=0,
        label="A1",
        occupied_material_uuid=occupant_uuid,
        position_x=1,
        position_y=2,
        position_z=3,
        width=4,
        length=5,
        depth=6,
        content_type=["tube"],
    )

    native = sites_for_plr_deserialization(
        ItemizedCarrier,
        [site],
        {occupant_uuid: "tube-1"},
    )
    assert native == [
        {
            "label": "A1",
            "visible": True,
            "occupied_by": "tube-1",
            "position": {"x": 1.0, "y": 2.0, "z": 3.0},
            "size": {"width": 4.0, "height": 5.0, "depth": 6.0},
            "content_type": ["tube"],
        }
    ]


def test_standard_plr_carrier_site_roundtrip_preserves_identity_and_metadata():
    holder = ResourceHolder(
        "slot-A",
        size_x=10,
        size_y=20,
        size_z=5,
        child_location=Coordinate.zero(),
    )
    holder.location = Coordinate(1, 2, 3)
    carrier = Carrier("carrier", 100, 100, 20, sites={7: holder}, model="carrier-model")
    occupant = Resource("tube", 1, 1, 1)
    holder.assign_child_resource(occupant, location=Coordinate.zero())

    tree = ResourceTreeSet.from_plr_resources([carrier], known_newly_created=True)
    site = tree.root_nodes[0].res_content.sites[0]
    assert site.template_name == "carrier-model"
    assert site.index == 7
    assert site.label == "slot-A"
    assert site.material_uuid == carrier.unilabos_uuid
    assert site.occupied_material_uuid == occupant.unilabos_uuid
    loaded = ResourceTreeSet.load(tree.dump())
    assert loaded.root_nodes[0].res_content.sites[0] == site

    payload = site.model_copy(
        update={
            "content_type": ["tube"],
            "allowed_resource_template_uuids": ["tube-template"],
            "meta_data": {"vendor": {"slot": 7}},
        }
    )
    apply_plr_site_metadata(carrier, {carrier.name: [payload]})
    extracted = extract_plr_sites(carrier, carrier.serialize())
    assert extracted is not None
    assert extracted[0].uuid == site.uuid
    assert extracted[0].content_type == ["tube"]
    assert extracted[0].allowed_resource_template_uuids == ["tube-template"]
    assert extracted[0].meta_data == {"vendor": {"slot": 7}}


def test_site_snapshot_merge_is_uuid_based_and_never_deletes_missing_sites():
    owner_uuid = str(uuid4())
    first_uuid = str(uuid4())
    second_uuid = str(uuid4())
    current = [
        {
            "schema_version": 1,
            "uuid": first_uuid,
            "template_name": "StrictCarrier",
            "material_uuid": owner_uuid,
            "index": 0,
            "label": "A1",
            "visible": True,
            "occupied_material_uuid": None,
            "meta_data": {"vendor": {"stable": 1, "old": 2}},
        },
        {
            "schema_version": 1,
            "uuid": second_uuid,
            "template_name": "StrictCarrier",
            "material_uuid": owner_uuid,
            "index": 1,
            "label": "A2",
            "visible": True,
            "occupied_material_uuid": None,
            "meta_data": {},
        },
    ]
    incoming = [
        {
            **current[0],
            "visible": False,
            "meta_data": {"vendor": {"stable": 9}},
        }
    ]

    merged = merge_resource_sites(current, incoming)
    assert merged is not None
    assert [site["uuid"] for site in merged] == [first_uuid, second_uuid]
    assert merged[0]["visible"] is False
    assert merged[0]["meta_data"] == {"vendor": {"stable": 9, "old": 2}}

    conflicting = [{**incoming[0], "uuid": str(uuid4())}]
    with pytest.raises(ValueError, match="身份冲突"):
        merge_resource_sites(current, conflicting)


def test_graphio_keeps_protocol_fields_at_resource_root():
    graphio = pytest.importorskip(
        "unilabos.resources.graphio",
        reason="GraphIO 依赖 ROS Jazzy 生成的 unilabos_msgs",
        exc_type=ImportError,
    )
    node = _resource_payload(
        template_name="StrictCarrier",
        sites=[{"label": "A1", "position": {"x": 4, "y": 5, "z": 6}}],
        vendor_config="driver-only",
    )
    tree = graphio.canonicalize_nodes_data([node])
    dumped = tree.dump()[0][0]

    assert dumped["template_name"] == "StrictCarrier"
    assert dumped["position"] == {"x": 1.0, "y": 2.0, "z": 3.0}
    assert dumped["sites"][0]["position_x"] == 4.0
    assert dumped["config"]["vendor_config"] == "driver-only"
    assert "sites" not in dumped["config"]
    assert "template_name" not in dumped["config"]
