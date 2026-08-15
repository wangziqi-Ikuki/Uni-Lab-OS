"""帧与信封：NDJSON 编解码、超限与损坏帧防护、ROS message JSON 序列化。"""

import io
from array import array

import pytest

from unilabos.hostlink import protocol
from unilabos.hostlink.protocol import (
    LinkError,
    encode_frame,
    new_request,
    new_response,
    read_message,
)


def _reader(*frames: bytes) -> io.BufferedReader:
    return io.BufferedReader(io.BytesIO(b"".join(frames)))


class TestFraming:
    def test_round_trip(self):
        req = new_request("material", data={"uuid": "u-1"}, query_key="uuid", key="u-1")
        got = read_message(_reader(encode_frame(req)))
        assert got == req
        assert got["v"] == protocol.PROTOCOL_VERSION
        assert got["kind"] == "req"

    def test_response_shapes(self):
        ok = new_response("rid", True, data={"nodes": []})
        err = new_response("rid", False, error="boom")
        assert ok["ok"] and ok["data"] == {"nodes": []}
        assert not err["ok"] and err["error"] == "boom"

    def test_eof_returns_none(self):
        assert read_message(_reader()) is None

    def test_multiple_frames_in_stream(self):
        a = new_request("ping")
        b = new_request("ping")
        reader = _reader(encode_frame(a), encode_frame(b))
        assert read_message(reader)["id"] == a["id"]
        assert read_message(reader)["id"] == b["id"]

    def test_bad_json_raises(self):
        with pytest.raises(LinkError):
            read_message(_reader(b"{not json}\n"))

    def test_missing_kind_raises(self):
        with pytest.raises(LinkError):
            read_message(_reader(b'{"v":1}\n'))

    def test_truncated_frame_raises(self):
        with pytest.raises(LinkError):
            read_message(_reader(b'{"kind":"req"'))  # 无换行 = 残帧

    def test_oversize_frame_rejected_on_send(self, monkeypatch):
        monkeypatch.setattr(protocol, "MAX_FRAME_BYTES", 64)
        with pytest.raises(LinkError):
            encode_frame(new_request("material", data={"blob": "x" * 128}))


class RosPoint:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.x = x
        self.y = y
        self.z = z

    @staticmethod
    def get_fields_and_field_types() -> dict[str, str]:
        return {"x": "double", "y": "double", "z": "double"}


class RosPayload:
    def __init__(self) -> None:
        self.name = "中文设备"
        self.point = RosPoint(1.0, 2.0, 3.0)
        self.samples = array("f", [0.5, 1.5])

    @staticmethod
    def get_fields_and_field_types() -> dict[str, str]:
        return {
            "name": "string",
            "point": "geometry_msgs/Point",
            "samples": "sequence<float>",
        }


class TestRosMessageSerialization:
    """hostlink backend：ROS message/dataclass 参数按 JSON 编码传输。"""

    def test_ros_message_arguments_are_encoded_as_utf8_json(self):
        request = new_request(
            protocol.ActionType.DEVICE_CALL,
            {"arguments": {"payload": RosPayload()}},
        )

        decoded = read_message(_reader(encode_frame(request)))

        assert decoded["data"]["arguments"]["payload"] == {
            "name": "中文设备",
            "point": {"x": 1.0, "y": 2.0, "z": 3.0},
            "samples": pytest.approx([0.5, 1.5]),
        }
