"""Host action listing must include devices hosted by a Slave process."""

from __future__ import annotations

from typing import Any

from unilabos.app.web.controller import get_device_actions
from unilabos.ros.nodes.presets.host_node import HostNode


class _RemoteHost:
    devices_names = {"RemotePump": "/devices/RemotePump"}
    _device_action_status: dict[str, Any] = {}
    _action_value_mappings = {
        "RemotePump": {
            "set_position": {"type": "SetPumpPosition"},
            "auto-aspirate": {"type": "UniLabJsonCommand"},
        }
    }
    _action_clients = {
        "/devices/RemotePump/set_position": object(),
        "/devices/RemotePump/_execute_driver_command": object(),
    }


def test_get_device_actions_uses_host_directed_clients_for_remote_device(
    monkeypatch,
):
    import unilabos.app.web.utils.action_utils as action_utils
    import unilabos.ros.nodes.base_device_node as base_device_node

    monkeypatch.setattr(base_device_node, "registered_devices", {})
    monkeypatch.setattr(
        HostNode,
        "get_instance",
        classmethod(lambda cls, timeout=None: _RemoteHost()),
    )
    monkeypatch.setattr(
        action_utils,
        "get_action_info",
        lambda _endpoint, name=None, full_name=None: {
            "type_name": "test.Action",
            "type_name_convert": "test/Action",
            "action_path": full_name or f"/devices/RemotePump/{name}",
            "goal_info": "{}",
        },
    )

    ok, result = get_device_actions("RemotePump")

    assert ok is True
    assert result["action_count"] == 2
    assert result["actions"]["set_position"]["action_path"] == (
        "/devices/RemotePump/set_position"
    )
    assert result["actions"]["auto-aspirate"]["action_path"] == (
        "/devices/RemotePump/_execute_driver_command"
    )
