import json
import stat

import pytest
from fastapi.testclient import TestClient

from companion.app import create_app
from companion.config import BUNDLED_CA, Settings
from companion.mqtt import tls_context


class StubConnection:
    instances = []

    def __init__(self, telemetry):
        self.telemetry = telemetry
        self.stopped = False
        self.instances.append(self)

    def start(self):
        self.telemetry.connection(True)
        self.telemetry.ingest({"print": {"gcode_state":"IDLE", "nozzle_temper":25}})

    def stop(self):
        self.stopped = True


@pytest.fixture
def settings(tmp_path):
    return Settings(database=tmp_path / "companion.sqlite3")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, StubConnection), base_url="http://localhost") as client:
        yield client


PRINTER = {"host":"192.168.1.100", "serial":"ABC123456", "access_code":"12345678"}


def test_save_connect_demo_restart_and_secret_storage(settings):
    with TestClient(create_app(settings, StubConnection), base_url="http://localhost") as client:
        original = StubConnection.instances[-1]
        response = client.post("/api/connection", json=PRINTER)
        assert response.status_code == 200
        assert response.json()["mode"] == "live"
        assert original.stopped
        assert PRINTER["access_code"] not in response.text
        assert client.get("/api/status").json()["printer"]["host"] == PRINTER["host"]
        assert client.get("/api/connection").json()["has_access_code"]
        path = settings.database.with_name("connection.json")
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert json.loads(path.read_text())["printer"]["access_code"] == PRINTER["access_code"]
    with TestClient(create_app(settings, StubConnection), base_url="http://localhost") as client:
        assert client.get("/api/health").json()["mode"] == "live"
        assert client.post("/api/connection/demo").status_code == 200
        assert client.get("/api/health").json()["mode"] == "demo"
        assert client.get("/api/connection").json()["has_access_code"]
    with TestClient(create_app(settings, StubConnection), base_url="http://localhost") as client:
        assert client.get("/api/health").json()["mode"] == "demo"
        assert client.get("/api/connection").json()["host"] == PRINTER["host"]


def test_blank_code_reuses_only_same_serial(client):
    assert client.post("/api/connection", json=PRINTER).status_code == 200
    assert client.post("/api/connection", json={**PRINTER, "access_code":"", "host":"192.168.1.101"}).status_code == 200
    response = client.post("/api/connection", json={**PRINTER, "access_code":"", "serial":"DIFFERENT"})
    assert response.status_code == 422
    assert client.get("/api/connection").json()["serial"] == PRINTER["serial"]


@pytest.mark.parametrize("host", ["not-an-ip", "8.8.8.8", "127.0.0.1", "0.0.0.0", "224.0.0.1"])
def test_non_lan_destinations_rejected(client, host):
    response = client.post("/api/connection", json={**PRINTER, "host":host})
    assert response.status_code == 422
    assert PRINTER["access_code"] not in response.text
    assert client.get("/api/health").json()["mode"] == "demo"


def test_validation_never_echoes_invalid_secrets(client):
    for data in [{**PRINTER, "access_code":"BAD SECRET!"}, {**PRINTER, "unexpected":"SECRET"}, {**PRINTER, "serial":"bad/topic"}]:
        response = client.post("/api/connection", json=data)
        assert response.status_code == 422
        assert "BAD SECRET!" not in response.text
        assert PRINTER["access_code"] not in response.text
        assert "input" not in response.json()["detail"][0]


def test_cross_origin_and_rebound_host_rejected(client):
    for path in ["/api/connection", "/api/connection/demo"]:
        assert client.post(path, json=PRINTER, headers={"Origin":"https://evil.example"}).status_code == 403
        assert client.post(path, json=PRINTER, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    assert client.get("/api/connection", headers={"Host":"evil.example"}).status_code == 400
    assert client.post("/api/connection", json=PRINTER, headers={"Origin":"http://localhost"}).status_code == 200


def test_disk_failure_keeps_existing_connection(client, monkeypatch):
    runtime = client.app.state.runtime
    original = runtime.connection
    def fail(*args):
        raise OSError("private info must not be echoed")
    monkeypatch.setattr(runtime, "_persist", fail)
    response = client.post("/api/connection", json=PRINTER)
    assert response.status_code == 503
    assert "private info" not in response.text
    assert not original.stopped
    assert runtime.settings.mode == "demo"


def test_connection_start_failure_restores_previous_configuration(client, monkeypatch):
    runtime = client.app.state.runtime
    activate = runtime._activate
    def fail_live(settings):
        if settings.mode == "live":
            raise OSError("start failed")
        activate(settings)
    monkeypatch.setattr(runtime, "_activate", fail_live)
    assert client.post("/api/connection", json=PRINTER).status_code == 503
    assert client.get("/api/health").json()["mode"] == "demo"
    assert json.loads(runtime.config_path.read_text())["mode"] == "demo"


def test_bundled_ca_loads_and_identity_checks_remain_enabled():
    settings = Settings(mode="live", **PRINTER)
    assert BUNDLED_CA.is_file()
    context = tls_context(settings)
    assert context.cert_store_stats()["x509_ca"] >= 3
    assert context.check_hostname
