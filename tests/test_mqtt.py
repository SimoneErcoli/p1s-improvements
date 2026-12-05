import json
import ssl
from types import SimpleNamespace
from unittest.mock import Mock, patch

from companion.mqtt import PrinterConnection, PrinterTLSContext


def connection():
    # Exercise callbacks without opening sockets or needing printer credentials.
    c = PrinterConnection.__new__(PrinterConnection)
    c.settings = SimpleNamespace(serial="ABC123")
    c.telemetry = Mock()
    c.last_push = 0
    c.stopping = False
    return c


def test_subscribe_before_full_sync_and_throttle_reconnect():
    c = connection()
    client = Mock()
    success = SimpleNamespace(is_failure=False)
    c.on_connect(client, None, None, success, None)
    client.subscribe.assert_called_once_with("device/ABC123/report", qos=0)
    client.publish.assert_not_called()
    c.on_subscribe(client, None, 1, [success], None)
    topic, payload = client.publish.call_args.args
    assert topic == "device/ABC123/request"
    assert json.loads(payload)["pushing"]["command"] == "pushall"
    c.on_subscribe(client, None, 2, [success], None)
    assert client.publish.call_count == 1


def test_bad_credentials_or_subscription_report_failure():
    c = connection()
    client = Mock()
    failed = SimpleNamespace(is_failure=True)
    c.on_connect(client, None, None, failed, None)
    assert c.telemetry.connection.call_args.args[0] is False
    client.subscribe.assert_not_called()
    c.on_subscribe(client, None, 1, [failed], None)
    client.publish.assert_not_called()


def test_malformed_wrong_topic_and_retained_messages_ignored():
    c = connection()
    for topic, payload, retain in [("device/OTHER/report", b"{}", False), ("device/ABC123/report", b"{bad",False), ("device/ABC123/report", b"{}",True)]:
        c.on_message(None,None,SimpleNamespace(topic=topic,payload=payload,retain=retain))
    c.telemetry.ingest.assert_not_called()
    c.on_message(None,None,SimpleNamespace(topic="device/ABC123/report",payload=b'{"print":{"mc_percent":50}}',retain=False))
    c.telemetry.ingest.assert_called_once_with({"print":{"mc_percent":50}})


def test_tls_checks_printer_serial_instead_of_ip():
    context = PrinterTLSContext(ssl.PROTOCOL_TLS_CLIENT)
    context.serial = "ABC123"
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED
    with patch.object(ssl.SSLContext, "wrap_socket", return_value="wrapped") as wrap:
        assert context.wrap_socket("socket", server_hostname="192.168.1.20", do_handshake_on_connect=False) == "wrapped"
        assert wrap.call_args.kwargs["server_hostname"] == "ABC123"


def test_intentional_shutdown_does_not_report_lost_connection():
    c = connection()
    c.stopping = True
    c.on_disconnect(None,None,None,None,None)
    c.telemetry.connection.assert_called_once_with(False,notify=False)
