import socket
import ssl
import struct
from unittest.mock import Mock, patch

import pytest

from companion.camera import CameraPreview, MAX_FRAME, auth_packet, read_exact, read_frame, mjpeg_frames
from companion.config import Settings


class FragmentedSocket:
    def __init__(self, data, fragment=3):
        self.data, self.fragment = data, fragment

    def recv(self, size):
        end = min(size, self.fragment)
        data, self.data = self.data[:end], self.data[end:]
        return data


def test_camera_auth_packet_matches_p1_protocol():
    payload = auth_packet("12345678")
    assert len(payload) == 80
    length, kind, flags, reserved, username, password = struct.unpack("<IIII32s32s", payload)
    assert (length,kind,flags,reserved) == (0x40,0x3000,0,0)
    assert username.rstrip(b"\0") == b"bblp"
    assert password.rstrip(b"\0") == b"12345678"
    with pytest.raises(ValueError):
        auth_packet("a"*33)


def test_frame_assembled_across_fragmented_reads():
    jpeg = b"\xff\xd8example jpeg payload\xff\xd9"
    header = struct.pack("<IIII", len(jpeg),0,1,0)
    assert read_frame(FragmentedSocket(header+jpeg)) == jpeg


@pytest.mark.parametrize("length",[0,3,MAX_FRAME+1])
def test_frame_size_checked_before_reading_payload(length):
    with pytest.raises(ValueError):
        read_frame(FragmentedSocket(struct.pack("<IIII",length,0,1,0)))


def test_invalid_jpeg_and_truncated_stream_rejected():
    with pytest.raises(ValueError):
        read_frame(FragmentedSocket(struct.pack("<IIII",4,0,1,0)+b"oops"))
    with pytest.raises(ConnectionError):
        read_exact(FragmentedSocket(b"short"), 100)


def test_tls_failure_does_not_send_credentials_or_disable_verification():
    camera = CameraPreview(Settings(mode="live", host="192.168.1.20", serial="SERIAL123", access_code="12345678"))
    raw, context = Mock(), Mock()
    def rejected(*args,**kwargs):
        camera.stop_event.set()
        raise ssl.SSLCertVerificationError("mismatch")
    context.wrap_socket.side_effect = rejected
    with patch("companion.camera.tls_context",return_value=context),patch("companion.camera.socket.create_connection",return_value=raw):
        camera.run()
    context.wrap_socket.assert_called_once_with(raw,server_hostname="SERIAL123")
    raw.sendall.assert_not_called()
    assert "Certificato" in camera.status()["error"]


def test_socket_timeout_is_reported_without_leaking_code():
    camera = CameraPreview(Settings(mode="live", host="192.168.1.20", serial="SERIAL123", access_code="12345678"))
    def unavailable(*args,**kwargs):
        camera.stop_event.set()
        raise socket.timeout("private token 12345678")
    with patch("companion.camera.socket.create_connection",side_effect=unavailable):
        camera.run()
    assert "12345678" not in camera.status()["error"]
    assert camera.frame() is None


def streaming_camera():
    camera = CameraPreview(Settings(mode="live", host="192.168.1.20", serial="SERIAL123", access_code="12345678"))
    camera.enabled = True  # Simulate the transport without opening a network connection.
    return camera


def test_stream_sends_newest_frame_without_backlog_and_stops_cleanly():
    camera = streaming_camera()
    camera.publish_frame(b"\xff\xd8first\xff\xd9")
    stream = mjpeg_frames(camera)
    assert b"first" in next(stream)
    camera.publish_frame(b"\xff\xd8skipped\xff\xd9")
    camera.publish_frame(b"\xff\xd8latest\xff\xd9")
    part = next(stream)
    assert b"latest" in part and b"skipped" not in part
    assert b"Content-Type: image/jpeg\r\n" in part
    assert camera.next_frame(camera.sequence, camera.session, timeout=0) is None
    camera.stop()
    assert next(stream) == b"--p1sframe--\r\n"
    with pytest.raises(StopIteration):
        next(stream)


def test_fps_measures_source_and_no_frames_are_duplicated():
    camera = streaming_camera()
    with patch("companion.camera.time.monotonic",side_effect=[100,102,104]):
        for _ in range(3):
            camera.publish_frame(b"\xff\xd8image\xff\xd9")
    status = camera.status()
    assert status["received_fps"] == 0.5
    assert status["frames_received"] == 3
    assert camera.next_frame(3, camera.session, timeout=0) is None


def test_disconnected_stream_waits_for_a_new_frame_and_session_change_exits():
    camera = streaming_camera()
    camera.sequence = 12
    with patch.object(camera.condition,"wait_for",return_value=False) as wait:
        assert camera.next_frame(0, camera.session) is None
        # A nonzero counter without an image must not make the generator spin.
        assert wait.call_args.args[0]() is False
    old_session = camera.session
    camera.session += 1
    assert camera.next_frame(0, old_session, timeout=0) is None
