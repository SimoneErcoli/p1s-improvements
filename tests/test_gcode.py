import math
import re

import pytest
from fastapi.testclient import TestClient

from companion.app import create_app
from companion.config import Settings
from companion.gcode import optimize_gcode

SETUP = "G21\nG90\nM83\nG92 X0 Y0 Z0 E0\n"


def test_cleanup_preserves_commands_comments_and_reuses_modal_feedrate():
    original=SETUP+"M104 S220\nM106 S120\nG1 X10 F6000 ; outer wall\nG1 Y10 F6000 ; preserve label\nG1 Y20 E1 F3000\nM400\n"
    report,output=optimize_gcode(original)
    assert "M104 S220\nM106 S120" in output
    assert "G1 Y10  ; preserve label" in output
    assert "G1 Y20 E1 F3000" in output
    assert report["metrics"]["redundant_feedrates"] == 1
    assert report["metrics"]["motion_seconds_before"] == report["metrics"]["motion_seconds_after"]


def test_travel_speed_is_optional_and_extrusion_feed_is_restored():
    original=SETUP+"G1 X100 F6000\nG1 X120 E2\n"
    report,output=optimize_gcode(original,travel_speed=200)
    assert "G1 X100 F12000" in output
    assert "G1 X120 E2 F6000" in output
    assert report["metrics"]["travel_changes"] == 1
    assert report["metrics"]["feed_restorations"] == 1
    assert report["metrics"]["motion_seconds_after"] < report["metrics"]["motion_seconds_before"]
    _,unchanged=optimize_gcode(original,cleanup=False)
    assert unchanged == original


def test_restore_before_opaque_command_and_preserve_fan_temperature_acceleration():
    original=SETUP+"G1 X100 F6000\nM1002 gcode_claim_action : 0\nM204 S5000\nM109 S220\n"
    report,output=optimize_gcode(original,travel_speed=200)
    assert "G1 F6000\nM1002" in output
    assert "M204 S5000\nM109 S220" in output
    assert any("opachi" in w for w in report["warnings"])


@pytest.mark.parametrize("mode,first,second",[("M83","E5","E5"),("M82","E5","E10")])
def test_flow_cap_with_relative_and_absolute_extrusion(mode,first,second):
    original=f"G21\nG90\n{mode}\nG92 X0 Y0 Z0 E0\nG1 X10 {first} F12000\nG1 X20 {second}\nG1 E-1\n"
    report,output=optimize_gcode(original,max_flow=10)
    assert report["metrics"]["flow_caps"] == 2
    assert report["metrics"]["peak_flow_before"] > 10
    assert report["metrics"]["peak_flow_after"] <= 10
    assert "G1 E-1 F12000" in output
    assert first in output and second in output


def test_multipliers_axis_limit_and_g92_are_respected():
    original=SETUP+"M220 S200\nM221 S120\nM203 X150 Y170\nG1 X100 F6000\nG1 X110 E5\nG92 E0\nG1 X120 E5\n"
    report,output=optimize_gcode(original,travel_speed=500,max_flow=12)
    assert "G1 X100 F4500" in output  # 150 mm/s effective at M220=200%.
    assert report["metrics"]["flow_caps"] == 2
    assert report["metrics"]["peak_flow_after"] <= 12
    assert "G92 E0" in output


def test_unsupported_units_or_arcs_disable_speed_edits():
    for unsupported in ["G20", "M200 D1.75", "G2 X30 Y30 I10 J0"]:
        original=SETUP+unsupported+"\nG90\nM83\nG92 X0 Y0 Z0 E0\nG1 X100 F6000\n"
        report,output=optimize_gcode(original,travel_speed=200)
        assert not report["performance_edits_enabled"]
        assert "G1 X100 F6000" in output
        if unsupported.startswith(("G20","M200")):
            assert report["metrics"]["analyzed_moves"] == 0


def test_conditionals_are_preserved_and_modes_need_reestablishing():
    original=SETUP+"G1 X100 F6000\nM622 J1\nG1 Y100 F5000\nM623\nG1 X20 F6000\n"
    report,output=optimize_gcode(original,travel_speed=200)
    assert "G1 F6000\nM622 J1\nG1 Y100 F5000\nM623\nG1 X20 F6000" in output
    assert report["metrics"]["travel_changes"] == 1
    report,output=optimize_gcode(SETUP+"M622 J1\nG1 X10 F3000\n",travel_speed=200)
    assert output is None and not report["download_available"]


@pytest.mark.parametrize("line",["N1 G1 X10 F1000*20", "N1G1 X10 F1000", "G1 X{travel_x} F6000"])
def test_checksum_and_unresolved_templates_block_export(line):
    report,output=optimize_gcode(SETUP+line+"\n")
    assert output is None
    assert not report["download_available"]


def test_large_unknown_number_does_not_overflow_and_comments_crlf_preserved():
    original="G21\r\nG90\r\nM83\r\nG92 X0 Y0 Z0 E0\r\nG1 X10 F6000 ; keep\r\nG1 X20 F6000 ; keep 2\r\n"
    _,output=optimize_gcode(original)
    assert output.count("\r\n") == original.count("\r\n")
    report,_=optimize_gcode(SETUP+"G1 X"+"9"*400+" F6000\n")
    assert math.isfinite(report["metrics"]["distance_mm"])


class Offline:
    def __init__(self, t): pass
    def start(self): pass
    def stop(self): pass


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path/"optimizer.sqlite3"),Offline),base_url="http://localhost") as c:
        yield c


def test_api_report_and_download_persist_and_scope(client):
    response=client.post("/api/gcode/analyze?filename=test.gcode&travel_speed=200",content=(SETUP+"G1 X100 F6000\nG1 X110 E1\n").encode())
    assert response.status_code == 200,response.text
    report=response.json()
    assert len(report["input_sha256"]) == 64
    assert client.get(f"/api/gcode/{report['id']}/download").text.startswith(SETUP)
    assert "F12000" in client.get(f"/api/gcode/{report['id']}/download").text
    assert client.get("/api/gcode").json()["items"][0]["id"] == report["id"]
    assert client.get(f"/api/gcode/{report['id']}").json()["change_count"] >= 1
    client.app.state.runtime.store.scope="other"
    assert client.get(f"/api/gcode/{report['id']}/download").status_code == 404


def test_upload_limits_binary_archives_checksums_and_cross_origin(client):
    assert client.post("/api/gcode/analyze?filename=file.3mf",content=b"PK").status_code == 422
    assert client.post("/api/gcode/analyze?filename=file.gcode",content=b"\0binary").status_code == 415
    assert client.post("/api/gcode/analyze?filename=file.gcode",content=b"x"*(8*1024*1024+1)).status_code == 422
    assert client.post("/api/gcode/analyze?filename=file.gcode&travel_speed=501",content=SETUP).status_code == 422
    assert client.post("/api/gcode/analyze?filename=file.gcode",content=SETUP,headers={"Origin":"https://elsewhere.example"}).status_code == 403
    response=client.post("/api/gcode/analyze?filename=file.gcode",content=SETUP+"N1 G1 X10*5\n")
    assert response.status_code == 200
    assert client.get(f"/api/gcode/{response.json()['id']}/download").status_code == 409


def test_optimizer_uses_profile_flow_limit_and_example_cannot_be_downloaded(client):
    profile=client.post("/api/filaments",json={"name":"PLA", "temperature_min":200,"temperature_max":230,
                                            "nozzle_temperature":220,"max_volumetric_speed":10}).json()
    response=client.post(f"/api/gcode/analyze?filename=test.gcode&profile_id={profile['id']}",content=SETUP+"G1 X10 E5 F12000\n")
    assert response.status_code == 200
    report=response.json()
    assert report["metrics"]["peak_flow_after"] <= 10
    assert report["profile"]["revision"] == 1
    assert report["options"]["max_volumetric_speed"] == 10
    example=client.post("/api/gcode/analyze?filename=example.gcode&analysis_only=true",content=SETUP+"G1 X10 F6000\n").json()
    assert not example["download_available"]
    assert client.get(f"/api/gcode/{example['id']}/download").status_code == 409


def test_relative_xy_and_z_hop_preserve_original_feeds_after_travel():
    original=SETUP+"G91\nG1 X10 F6000\nG1 Z1\nG1 X10 Z1\n"
    report,output=optimize_gcode(original,travel_speed=200)
    assert "G1 X10 F12000" in output
    assert "G1 Z1 F6000" in output
    assert "G1 X10 Z1" in output
    assert report["metrics"]["travel_changes"] == 1
