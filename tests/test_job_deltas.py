from companion.store import Store
from companion.telemetry import Telemetry


def test_new_run_state_before_new_metadata_does_not_duplicate(tmp_path):
    store = Store(tmp_path/"test.sqlite3", "demo")
    t = Telemetry(store)
    t.ingest({"print":{"gcode_state":"RUNNING", "task_id":"1", "subtask_name":"Old"}})
    t.ingest({"print":{"gcode_state":"FINISH", "mc_percent":100}})
    t.ingest({"print":{"gcode_state":"RUNNING"}})
    assert t.snapshot()["telemetry"]["name"] is None
    assert t.snapshot()["telemetry"]["progress"] is None
    t.ingest({"print":{"task_id":"2", "subtask_name":"New", "mc_percent":10}})
    assert store.history()["total"] == 2
    assert store.history()["items"][0]["name"] == "New"
    assert store.history()["items"][0]["state"] == "RUNNING"


def test_local_filename_and_display_name_enrichment(tmp_path):
    store = Store(tmp_path/"test.sqlite3", "demo")
    t = Telemetry(store)
    t.ingest({"print":{"gcode_state":"RUNNING", "subtask_name":"Model"}})
    t.ingest({"print":{"gcode_file":"Model.gcode.3mf"}})
    t.ingest({"print":{"subtask_name":"Model, plate 1"}})
    t.ingest({"print":{"gcode_state":"FINISH"}})
    assert store.history()["total"] == 1
    assert store.history()["items"][0]["state"] == "FINISH"
