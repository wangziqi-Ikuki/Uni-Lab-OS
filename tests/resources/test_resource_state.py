from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from pylabrobot.resources import Container, Resource

from unilabos.resources.bioyond.state import get_bioyond_state
from unilabos.resources.resource_state import (
    load_all_state_with_unilabos,
    serialize_all_state_with_unilabos,
)
from unilabos.resources.extra_keys import EXTRA_RESOURCE_CLASS
from unilabos.resources.resource_tracker import ResourceDict, ResourceTreeSet
from unilabos.resources.state_keys import (
    LEGACY_EXTRA_BIOYOND_MATERIAL_ID,
    STATE_BIOYOND,
    STATE_BIOYOND_MATERIAL_ID,
    STATE_BIOYOND_MATERIAL_NAME,
)


def _resource_payload(**overrides):
    payload = {
        "id": "material",
        "uuid": str(uuid4()),
        "name": "material",
        "type": "container",
        "class": "",
        "config": {"type": "RegularContainer"},
        "data": {},
        "extra": {},
    }
    payload.update(overrides)
    return payload


def test_legacy_bioyond_extra_is_migrated_to_data():
    resource = ResourceDict.model_validate(
        _resource_payload(
            data={STATE_BIOYOND: {STATE_BIOYOND_MATERIAL_NAME: "MDA"}},
            extra={LEGACY_EXTRA_BIOYOND_MATERIAL_ID: "bioyond-id"},
        )
    )

    assert resource.data[STATE_BIOYOND] == {
        STATE_BIOYOND_MATERIAL_ID: "bioyond-id",
        STATE_BIOYOND_MATERIAL_NAME: "MDA",
    }
    assert LEGACY_EXTRA_BIOYOND_MATERIAL_ID not in resource.extra

    with pytest.raises(ValidationError, match="与旧 extra.*冲突"):
        ResourceDict.model_validate(
            _resource_payload(
                data={STATE_BIOYOND: {STATE_BIOYOND_MATERIAL_ID: "new-id"}},
                extra={LEGACY_EXTRA_BIOYOND_MATERIAL_ID: "old-id"},
            )
        )


def test_runtime_bioyond_state_migrates_old_extra_and_removes_it():
    resource = Resource("material", 1, 1, 1)
    resource.unilabos_extra = {
        LEGACY_EXTRA_BIOYOND_MATERIAL_ID: "bioyond-id",
        "communication_key": "kept",
    }

    state = get_bioyond_state(resource)
    assert state[STATE_BIOYOND_MATERIAL_ID] == "bioyond-id"
    assert resource.unilabos_extra == {"communication_key": "kept"}


def test_data_state_roundtrip_preserves_unilabos_state_and_native_state():
    resource = Container("material", 10, 10, 10)
    resource._unilabos_state = {
        "thing": "stale-value",
        STATE_BIOYOND: {STATE_BIOYOND_MATERIAL_ID: "bioyond-id"},
    }

    states = serialize_all_state_with_unilabos(resource)
    assert states[resource.name]["thing"] == "material_volume_tracker"
    assert states[resource.name][STATE_BIOYOND][STATE_BIOYOND_MATERIAL_ID] == "bioyond-id"

    restored = Container("material", 10, 10, 10)
    load_all_state_with_unilabos(restored, states)
    assert restored._unilabos_state == states[resource.name]
    assert serialize_all_state_with_unilabos(restored)[resource.name] == states[resource.name]


def test_plr_unilabos_state_is_written_to_resource_data():
    resource = Resource("material", 1, 1, 1)
    get_bioyond_state(resource)[STATE_BIOYOND_MATERIAL_ID] = "bioyond-id"

    tree = ResourceTreeSet.from_plr_resources([resource], known_newly_created=True)
    root = tree.root_nodes[0].res_content
    assert root.data[STATE_BIOYOND][STATE_BIOYOND_MATERIAL_ID] == "bioyond-id"
    assert root.extra == {}


def test_template_name_extra_is_promoted_to_root():
    resource = ResourceDict.model_validate(
        _resource_payload(
            **{
                "class": "IndependentMaterialClass",
                "extra": {EXTRA_RESOURCE_CLASS: "TubeTemplate"},
            }
        )
    )

    assert resource.template_name == "TubeTemplate"
    assert resource.klass == "IndependentMaterialClass"
    assert EXTRA_RESOURCE_CLASS not in resource.extra


def test_root_class_is_not_used_as_template_name():
    resource = ResourceDict.model_validate(
        _resource_payload(**{"class": "LegacyTemplate"})
    )

    assert resource.template_name == "RegularContainer"


def test_template_name_rejects_conflicting_extra():
    with pytest.raises(ValidationError, match="template_name.*extra.*冲突"):
        ResourceDict.model_validate(
            _resource_payload(
                template_name="CanonicalTemplate",
                extra={EXTRA_RESOURCE_CLASS: "LegacyTemplate"},
            )
        )


def test_ros_transport_uuid_is_promoted_once_and_removed_from_data():
    transport_uuid = str(uuid4())
    resource = ResourceDict.model_validate(
        _resource_payload(
            uuid="",
            data={"unilabos_uuid": transport_uuid, "runtime": "kept"},
        )
    )

    assert resource.uuid == transport_uuid
    assert resource.data == {"runtime": "kept"}
    assert ResourceDict.model_validate(resource.model_dump(by_alias=True)).uuid == transport_uuid


def test_ros_transport_uuid_rejects_conflicting_root_uuid():
    with pytest.raises(ValidationError, match="uuid.*data.unilabos_uuid.*冲突"):
        ResourceDict.model_validate(
            _resource_payload(
                uuid=str(uuid4()),
                data={"unilabos_uuid": str(uuid4())},
            )
        )


def test_resource_without_cloud_or_transport_uuid_gets_local_identity():
    resource = ResourceDict.model_validate(_resource_payload(uuid=""))

    assert resource.uuid
    UUID(resource.uuid)
