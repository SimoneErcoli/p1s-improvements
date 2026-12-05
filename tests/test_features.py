import csv
import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from companion.app import create_app
from companion.config import Settings
from companion.store import Store
from companion.telemetry import Telemetry


class OfflineConnection:
    def __init__(self, telemetry):
        pass

    def start(self):
        pass

    def stop(self):
        pass


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path/"features.sqlite3"), OfflineConnection), base_url="http://localhost") as client:
        yield client


def add_job(store, name, started, state="FINISH", duration=60):
    job = store.start_job(name, name, "RUNNING", started, 0, 0)
    store.update_job(job, state, started+duration, 100 if state == "FINISH" else 40, 0, ended=True)
    return job


def test_filters_stats_and_csv_share_same_selection(client):
    store = client.app.state.runtime.store
    add_job(store, "Organizer A", 1000, duration=120)
    add_job(store, "Organizer B", 2000, "FAILED", duration=180)
    add_job(store, "Box", 3000, "UNKNOWN")
    query = "from_ts=1000&to_ts=3000&q=Organizer"
    assert client.get("/api/jobs?"+query).json()["total"] == 2
    stats = client.get("/api/stats?"+query).json()
    assert stats["total"] == 2
    assert stats["success_rate"] == 50
    assert stats["average_seconds"] == 120
    assert stats["observed_seconds"] == 300
    response = client.get("/api/jobs.csv?"+query)
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))
    assert len(rows) == 3
    assert [r[1] for r in rows[1:]] == ["Organizer B", "Organizer A"]
    assert "+00:00" in rows[1][3]
    assert client.get("/api/jobs?"+query+"&state=FINISH").json()["total"] == 1


def test_csv_escapes_formulas_and_quotes_without_losing_rows(client):
    store = client.app.state.runtime.store
    names = ['=1+1', '  @SUM(1)', '\t=1', '+2', '-3', 'Part; with "quotes"\nand newline']
    for i, name in enumerate(names):
        add_job(store, name, 1000+i*100)
    rows = list(csv.reader(io.StringIO(client.get("/api/jobs.csv").content.decode("utf-8-sig")), delimiter=";"))[1:]
    assert len(rows) == len(names)
    assert rows[0][1] == names[-1]
    assert all(row[1].startswith("'") for row in rows[1:])


def test_search_percent_underscore_are_literals(client):
    store = client.app.state.runtime.store
    add_job(store, "plate_50%", 1000)
    add_job(store, "plateX50Y", 2000)
    assert client.get("/api/jobs", params={"q":"_50%"}).json()["total"] == 1


@pytest.mark.parametrize("endpoint", ["/api/jobs", "/api/stats", "/api/jobs.csv"])
def test_invalid_date_ranges_rejected(client, endpoint):
    assert client.get(endpoint+"?from_ts=200&to_ts=100").status_code == 422
    assert client.get(endpoint+"?from_ts=nan").status_code == 422


def test_job_detail_summary_and_scope_isolation(client):
    store = client.app.state.runtime.store
    job = add_job(store, "Cube", 1000, duration=100)
    store.sample(999, {"nozzle":999,"bed":999})
    store.sample(1010, {"nozzle":210,"bed":50})
    store.sample(1090, {"nozzle":220,"bed":60})
    store.sample(1101, {"nozzle":999,"bed":999})
    detail = client.get(f"/api/jobs/{job}").json()
    assert detail["job"]["name"] == "Cube"
    assert detail["summary"]["sample_count"] == 2
    assert detail["summary"]["nozzle_average"] == 215
    assert detail["summary"]["bed_max"] == 60
    other = Store(store.path, "p1s:OTHER")
    private = add_job(other, "Other printer", 1000)
    assert client.get(f"/api/jobs/{private}").status_code == 404
    assert client.get("/api/jobs/999999").status_code == 404
    assert "Other printer" not in client.get("/api/jobs.csv").text


def test_detail_downsamples_entire_job_and_retains_last_sample(client):
    store = client.app.state.runtime.store
    job = add_job(store, "Long print", 1000, duration=1500)
    with store.connect() as db:
        db.executemany("INSERT INTO samples(scope,timestamp,payload) VALUES(?,?,?)",
                       [(store.scope,1000+i,json.dumps({"nozzle":200+i/100})) for i in range(1501)])
    detail = client.get(f"/api/jobs/{job}").json()
    assert detail["summary"]["sample_count"] == 1501
    assert len(detail["samples"]) <= 721
    assert detail["samples"][0]["timestamp"] == 1000
    assert detail["samples"][-1]["timestamp"] == 2500


def test_events_are_deduplicated_persistent_and_scoped(client):
    runtime = client.app.state.runtime
    t = runtime.telemetry
    t.connection(True)
    for packet in [
        {"gcode_state":"RUNNING","task_id":"1","subtask_name":"Cube"},
        {"gcode_state":"PAUSE"},{"gcode_state":"PAUSE"},
        {"print_error":123},{"print_error":123},{"print_error":0},
        {"gcode_state":"FINISH"},{"gcode_state":"FINISH"},
    ]:
        t.ingest({"print":packet})
    events = client.get("/api/events").json()
    kinds = [e["kind"] for e in events["items"]]
    assert kinds.count("print_finished") == 1
    assert kinds.count("print_paused") == 1
    assert kinds.count("printer_error") == 1
    assert events["unread"] == len(events["items"])
    through = events["items"][0]["id"]
    client.post("/api/events/read", json={"through_id":through})
    assert client.get("/api/events?unread_only=true").json() == {"unread":0,"items":[]}
    reopened = Store(runtime.store.path, runtime.store.scope)
    assert reopened.events()["unread"] == 0
    assert len(reopened.events()["items"]) == len(events["items"])
    assert Store(runtime.store.path, "other").events() == {"unread":0,"items":[]}
    runtime.store.event(time.time(), "new", "Un nuovo evento")
    assert client.get("/api/events").json()["unread"] == 1


def test_stale_and_disconnect_notifications_are_transitions(client):
    store = client.app.state.runtime.store
    now = [1000]
    t = Telemetry(store, clock=lambda:now[0])
    t.connection(True)
    t.ingest({"print":{"gcode_state":"IDLE"}})
    now[0] += 46
    t.snapshot()
    t.snapshot()
    t.ingest({"print":{"nozzle_temper":25}})
    t.connection(False,"Disconnected")
    t.connection(False,"Disconnected")
    kinds = [e["kind"] for e in store.events()["items"]]
    assert kinds.count("telemetry_stale") == 1
    assert kinds.count("telemetry_restored") == 1
    assert kinds.count("disconnected") == 1


def test_demo_camera_requires_start_and_does_not_open_network(client):
    assert client.get("/api/camera/stream").status_code == 409
    assert client.get("/api/camera/status").json()["enabled"] is False
    assert client.get("/api/camera/frame").status_code == 503
    assert client.post("/api/camera/start").json()["connected"] is True
    frame = client.get("/api/camera/frame")
    assert frame.headers["content-type"].startswith("image/svg+xml")
    assert frame.headers["cross-origin-resource-policy"] == "same-origin"
    assert "Nessuna immagine reale" in frame.text
    assert client.post("/api/camera/stop").json()["enabled"] is False
    assert client.get("/api/camera/frame").status_code == 503


def test_live_mjpeg_route_frames_and_headers(client):
    from companion.camera import CameraPreview
    camera = CameraPreview(Settings(mode="live", host="192.168.1.20", serial="SERIAL123", access_code="12345678"))
    client.app.state.runtime.camera = camera
    assert client.get("/api/camera/stream").status_code == 409
    camera.enabled = True
    def one_frame(*args):
        camera.enabled = False
        return 1, b"\xff\xd8test frame\xff\xd9"
    camera.next_frame = one_frame
    response = client.get("/api/camera/stream")
    assert response.status_code == 200
    assert response.headers["content-type"] == "multipart/x-mixed-replace; boundary=p1sframe"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert b"test frame" in response.content


@pytest.mark.parametrize("path,body", [("/api/camera/start",None),("/api/camera/stop",None),("/api/events/read",{"through_id":100})])
def test_feature_mutations_reject_cross_site_requests(client, path, body):
    assert client.post(path, json=body, headers={"Origin":"https://other.example"}).status_code == 403
