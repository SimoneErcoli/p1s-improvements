import json

import pytest

from companion.store import Store
from companion.telemetry import Telemetry


@pytest.fixture
def engine(tmp_path):
    clock = [1_800_000_000.0]
    store = Store(tmp_path / "test.sqlite3", "demo")
    t = Telemetry(store, clock=lambda: clock[0])
    t.connection(True)
    return t, store, clock


def send(t, **data):
    t.ingest({"print": data})


def test_partial_packets_keep_temperatures_and_nested_values(engine):
    t, store, clock = engine
    send(t, nozzle_temper=220.5, bed_temper=55, ams={"tray_now":"1", "version":4})
    clock[0] += 11
    send(t, mc_percent=25, ams={"tray_now":"2"})
    assert t.snapshot()["telemetry"]["nozzle"] == 220.5
    assert t.raw["ams"] == {"tray_now":"2", "version":4}
    assert len(store.samples(0)) == 2
    assert store.history()["total"] == 0


def test_complete_job_pause_and_repeated_finish_do_not_duplicate(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", subtask_name="Test", task_id="42", mc_percent=10)
    clock[0] += 60
    send(t, gcode_state="PAUSE", mc_percent=50)
    clock[0] += 60
    send(t, gcode_state="RUNNING")
    clock[0] += 60
    send(t, gcode_state="FINISH", mc_percent=100)
    send(t, gcode_state="FINISH")
    send(t, nozzle_temper=40)
    jobs = store.history()
    assert jobs["total"] == 1
    job = jobs["items"][0]
    assert job["state"] == "FINISH"
    assert job["ended_at"] - job["started_at"] == 180
    assert store.stats()["completed"] == 1


def test_restart_resumes_persisted_active_job(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", task_id="42", subtask_id="1", mc_percent=30)
    replacement = Telemetry(store, clock=lambda: clock[0])
    replacement.connection(True)
    clock[0] += 120
    send(replacement, gcode_state="FINISH", task_id="42", subtask_id="1", mc_percent=100)
    assert store.history()["total"] == 1
    assert store.history()["items"][0]["state"] == "FINISH"


def test_disconnect_resets_live_values_but_preserves_job(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", task_id="42", nozzle_temper=220)
    t.connection(False, "Offline")
    assert t.snapshot()["stale"]
    assert t.snapshot()["telemetry"]["nozzle"] is None
    assert store.open_job() is not None
    t.connection(True)
    send(t, gcode_state="RUNNING", task_id="42")
    assert store.history()["total"] == 1


def test_missed_finish_is_unknown_not_failed(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", task_id="1", mc_percent=20)
    last_observed = clock[0]
    clock[0] += 600
    send(t, gcode_state="IDLE")
    job = store.history()["items"][0]
    assert job["state"] == "UNKNOWN"
    assert job["ended_at"] == last_observed
    assert store.stats()["failed"] == 0


def test_new_identity_closes_old_job_as_unknown(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", task_id="1", subtask_name="First")
    clock[0] += 60
    send(t, gcode_state="RUNNING", task_id="2", subtask_name="Second")
    assert [j["state"] for j in store.history()["items"]] == ["RUNNING", "UNKNOWN"]


def test_partial_identity_enrichment_does_not_create_new_job(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", subtask_name="First")
    send(t, task_id="42")
    send(t, subtask_id="7")
    send(t, gcode_state="FINISH")
    assert store.history()["total"] == 1
    assert store.history()["items"][0]["state"] == "FINISH"


def test_local_jobs_same_filename_are_separate_after_finish(engine):
    t, store, clock = engine
    for i in range(2):
        send(t, gcode_state="RUNNING", task_id="0", subtask_id="0", gcode_file="same.3mf", mc_percent=0)
        clock[0] += 60
        send(t, gcode_state="FINISH", mc_percent=100)
    assert store.history()["total"] == 2


def test_initial_terminal_packet_does_not_invent_a_job(engine):
    t, store, clock = engine
    send(t, gcode_state="FINISH", task_id="42", mc_percent=100)
    assert store.history()["total"] == 0


def test_invalid_packets_and_nan_are_safe(engine):
    t, store, clock = engine
    for payload in [None, [], {"print": []}, {"print": None}, {"info": {}}]:
        t.ingest(payload)
    send(t, nozzle_temper="NaN", bed_temper="invalid", mc_percent=float("inf"))
    assert t.snapshot()["telemetry"]["nozzle"] is None
    assert t.snapshot()["telemetry"]["progress"] is None
    json.dumps(t.snapshot(), allow_nan=False)


def test_staleness_and_sample_retention(engine):
    t, store, clock = engine
    send(t, nozzle_temper=220)
    clock[0] += 46
    assert t.snapshot()["stale"]
    clock[0] += 31 * 86400
    send(t, nozzle_temper=221)
    assert len(store.samples(0)) == 1


def test_real_and_demo_and_printer_data_are_isolated(engine):
    t, store, clock = engine
    send(t, gcode_state="RUNNING", task_id="42", nozzle_temper=220)
    for scope in ["p1s:ABC", "p1s:DEF"]:
        other = Store(store.path, scope)
        assert other.history()["total"] == 0
        assert other.samples(0) == []
        assert other.open_job() is None
