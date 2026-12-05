from fastapi.testclient import TestClient
import pytest

from companion.app import create_app
from companion.config import Settings


class StubConnection:
    def __init__(self, telemetry):
        self.telemetry = telemetry

    def start(self):
        self.telemetry.connection(True)
        self.telemetry.ingest({"print": {"gcode_state":"RUNNING", "task_id":"test", "subtask_name":"Fixture", "mc_percent":15}})

    def stop(self):
        pass


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(database=tmp_path / "api.sqlite3"), connection_factory=StubConnection)
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def test_dashboard_and_assets_are_served(client):
    assert "Ogni layer" in client.get("/").text
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert "frame-ancestors 'none'" in client.get("/").headers["content-security-policy"]


def test_api_health_status_history_samples(client):
    assert client.get("/api/health").json() == {"ok":True,"mode":"demo","connected":True,"stale":False}
    data = client.get("/api/status").json()
    assert data["telemetry"]["progress"] == 15
    assert data["stats"]["total"] == 1
    assert client.get("/api/jobs?state=FINISH").json()["items"] == []
    assert client.get("/api/jobs?limit=1").json()["items"][0]["name"] == "Fixture"
    assert len(client.get("/api/telemetry").json()["items"]) == 1


@pytest.mark.parametrize("url", ["/api/jobs?limit=101", "/api/jobs?offset=-1", "/api/jobs?state=INVALID", "/api/telemetry?minutes=999"])
def test_query_validation(client, url):
    assert client.get(url).status_code == 422


def test_read_only_api(client):
    assert client.post("/api/status", json={"command":"pause"}).status_code == 405


def test_live_settings_validation(tmp_path):
    with pytest.raises(ValueError, match="P1S_HOST"):
        Settings(mode="live")
    with pytest.raises(ValueError, match="P1S_CA_FILE"):
        Settings(mode="live", host="192.168.1.20", serial="ABC123", access_code="SECRET", ca_file="missing-cert.pem")
    assert "SECRET" not in repr(Settings(access_code="SECRET"))


def test_credentials_not_exposed_in_api(tmp_path):
    ca = tmp_path / "ca.pem"
    ca.touch()
    settings=Settings(mode="live", database=tmp_path/"secret.sqlite3", host="192.168.1.20", serial="ABC123", access_code="DO-NOT-LEAK", ca_file=str(ca))
    with TestClient(create_app(settings, StubConnection), base_url="http://localhost") as client:
        assert "DO-NOT-LEAK" not in client.get("/api/status").text
        assert "DO-NOT-LEAK" not in client.get("/openapi.json").text
