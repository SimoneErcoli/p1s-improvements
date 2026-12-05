import pytest
from fastapi.testclient import TestClient

from companion.app import create_app
from companion.config import Settings
from companion.store import Store
from companion.calibration import CalibrationStore


class Offline:
    def __init__(self, telemetry): pass
    def start(self): pass
    def stop(self): pass


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path/"lab.sqlite3"), Offline),base_url="http://localhost") as c:
        yield c


PROFILE = {"name":"PLA test", "brand":"Maker", "material":"PLA", "temperature_min":200,
           "temperature_max":230, "nozzle_temperature":220, "flow_ratio":0.98}


def create(client):
    response = client.post("/api/filaments",json=PROFILE)
    assert response.status_code == 200
    return response.json()


def plan(client,profile,kind,**options):
    response = client.post(f"/api/filaments/{profile['id']}/calibrations",json={"kind":kind,**options})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("method,selected,expected",[("yolo",0.02,1.0),("pass1",5,1.029),("pass2",-3,0.9506)])
def test_flow_formulas_review_then_apply_persistently(client,method,selected,expected):
    profile=create(client)
    run=plan(client,profile,"flow",method=method)
    result=client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":selected}).json()
    assert result["result"]["recommendation"]["value"] == expected
    assert client.get(f"/api/filaments/{profile['id']}").json()["profile"]["flow_ratio"] == 0.98
    response=client.post(f"/api/calibrations/{run['id']}/apply")
    assert response.status_code == 200
    assert response.json()["flow_ratio"] == expected
    assert response.json()["revision"] == 2
    assert client.post(f"/api/calibrations/{run['id']}/apply").status_code == 409
    repo=CalibrationStore(Store(client.app.state.runtime.store.path,"demo"))
    assert repo.get(profile["id"])["flow_ratio"] == expected


def test_volume_margin_and_failed_test_does_not_change_profile(client):
    profile=create(client)
    run=plan(client,profile,"volumetric",start=5,end=20,step=1,margin_percent=10)
    response=client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":20})
    assert response.json()["result"]["recommendation"]["value"] == 18
    client.post(f"/api/calibrations/{run['id']}/apply")
    new=client.get(f"/api/filaments/{profile['id']}").json()["profile"]
    assert new["max_volumetric_speed"] == 18
    failed=plan(client,new,"temperature")
    assert client.post(f"/api/calibrations/{failed['id']}/result",json={"outcome":"failed","notes":"Test non leggibile"}).status_code == 200
    assert client.post(f"/api/calibrations/{failed['id']}/apply").status_code == 409


def test_manufacturer_range_candidate_and_machine_limits(client):
    for update in [{"temperature_max":190},{"nozzle_temperature":310},{"bed_temperature":110},{"flow_ratio":2},{"nozzle_diameter":1.0}]:
        assert client.post("/api/filaments",json={**PROFILE,**update}).status_code == 422
    profile=create(client)
    assert client.post(f"/api/filaments/{profile['id']}/calibrations",json={"kind":"temperature","start":190}).status_code == 422
    assert client.post(f"/api/filaments/{profile['id']}/calibrations",json={"kind":"pressure_advance","step":0.000001}).status_code == 422
    run=plan(client,profile,"temperature")
    assert client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":201}).status_code == 422
    assert client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":220}).status_code == 200
    assert client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":225}).status_code == 422


def test_stale_revision_blocks_applying_old_conditions(client):
    profile=create(client)
    run=plan(client,profile,"temperature")
    client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":225})
    assert client.put(f"/api/filaments/{profile['id']}",json={**PROFILE,"revision":1,"nozzle_diameter":0.6}).status_code == 200
    assert client.post(f"/api/calibrations/{run['id']}/apply").status_code == 409
    assert client.put(f"/api/filaments/{profile['id']}",json={**PROFILE,"revision":1}).status_code == 409


def test_scope_and_associated_job_validation_and_export(client):
    profile=create(client)
    run=plan(client,profile,"pressure_advance")
    assert client.post(f"/api/calibrations/{run['id']}/result",json={"outcome":"passed","selected_value":0.02,"job_id":99999}).status_code == 422
    response=client.get(f"/api/filaments/{profile['id']}/export")
    assert response.json()["format"] == "p1s-companion-filament-v1"
    assert "attachment" in response.headers["content-disposition"]
    other=CalibrationStore(Store(client.app.state.runtime.store.path,"other"))
    assert other.profiles() == []
    assert other.run(run["id"]) is None
    assert client.post("/api/filaments",json=PROFILE,headers={"Origin":"https://elsewhere.example"}).status_code == 403
