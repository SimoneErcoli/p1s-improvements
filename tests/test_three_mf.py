import io
import json
import stat
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from companion.app import create_app
from companion.config import Settings
from companion.three_mf import ThreeMFError, extract_plate, inspect_3mf, md5, replace_plate

GCODE = b"G21\nG90\nM83\nG92 X0 Y0 Z0 E0\nG1 X100 F6000\nG1 Y50 F6000\nG1 X110 E5 F12000\n"
MODEL = b'<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources/><build/></model>'


def package(plates=None, extra=None, compression=zipfile.ZIP_DEFLATED):
    plates = {1:GCODE} if plates is None else plates
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=compression) as archive:
        archive.comment=b"archive comment"
        archive.writestr("[Content_Types].xml",b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("_rels/.rels",b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        archive.writestr("3D/3dmodel.model",MODEL)
        archive.writestr("Metadata/project_settings.config",b'{"printer_model":"Bambu Lab P1S"}')
        archive.writestr("Metadata/slice_info.config",b'<config><metadata key="prediction" value="120"/></config>')
        archive.writestr("Metadata/plate_1.png",b"unchanged thumbnail")
        for number,data in plates.items():
            info=zipfile.ZipInfo(f"Metadata/plate_{number}.gcode",(2025,1,2,3,4,6))
            info.compress_type=compression
            info.external_attr=(stat.S_IFREG|0o644)<<16
            info.comment=b"plate comment"
            archive.writestr(info,data)
            archive.writestr(info.filename+".md5",md5(data).encode())
        for name,value in (extra or {}).items():
            archive.writestr(name,value)
    return stream.getvalue()


class Offline:
    def __init__(self,t): pass
    def start(self): pass
    def stop(self): pass


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path/"3mf.sqlite3"),Offline),base_url="http://localhost") as c:
        yield c


def test_multiplate_archive_download_preserves_other_members_and_updates_selected_md5(client):
    original=package({1:GCODE,2:GCODE+b"; second plate\n"})
    inventory=client.post("/api/gcode/plates?filename=part.gcode.3mf",content=original).json()
    assert [p["id"] for p in inventory["plates"]] == [1,2]
    assert client.post("/api/gcode/analyze?filename=part.3mf",content=original).status_code == 422
    response=client.post("/api/gcode/analyze?filename=part.gcode.3mf&plate_id=2&travel_speed=200",content=original)
    assert response.status_code == 200,response.text
    report=response.json()
    assert report["format"]=="3mf"
    assert report["archive"]["plate_id"]==2
    assert report["archive"]["md5_updated"]
    download=client.get(f"/api/gcode/{report['id']}/download")
    assert download.headers["content-type"]=="model/3mf"
    assert "p1s-optimized.gcode.3mf" in download.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(original)) as before,zipfile.ZipFile(io.BytesIO(download.content)) as after:
        assert before.namelist()==after.namelist()
        assert before.comment==after.comment
        assert after.testzip() is None
        changed={"Metadata/plate_2.gcode","Metadata/plate_2.gcode.md5"}
        for name in before.namelist():
            if name not in changed:
                assert before.read(name)==after.read(name),name
            assert before.getinfo(name).date_time==after.getinfo(name).date_time
            assert before.getinfo(name).comment==after.getinfo(name).comment
            assert before.getinfo(name).external_attr==after.getinfo(name).external_attr
        gcode=after.read("Metadata/plate_2.gcode")
        assert b"F12000" in gcode
        assert after.read("Metadata/plate_2.gcode.md5")==md5(gcode).encode()
    assert client.get(f"/api/gcode/{report['id']}/download?gcode_only=true").content==gcode
    assert client.get(f"/api/gcode/{report['id']}").json()["archive"]["plate_id"]==2
    client.app.state.runtime.store.scope="other"
    assert client.get(f"/api/gcode/{report['id']}/download").status_code==404


def test_single_plate_auto_selected_and_noop_is_byte_identical(client):
    original=package({4:b"\xef\xbb\xbf"+GCODE})
    response=client.post("/api/gcode/analyze?filename=single.3mf&cleanup=false&use_flow_limit=false",content=original)
    assert response.status_code==200,response.text
    report=response.json()
    assert report["archive"]["plate_id"]==4
    assert report["archive"]["modified_entries"]==[]
    assert client.get(f"/api/gcode/{report['id']}/download").content==original


def test_unsliced_malformed_and_wrong_plate_produce_actionable_errors(client):
    response=client.post("/api/gcode/plates?filename=model.3mf",content=package({}))
    assert response.status_code==422 and "slicing" in response.json()["detail"]
    assert client.post("/api/gcode/analyze?filename=bad.3mf",content=b"PKbad").status_code==422
    assert client.post("/api/gcode/analyze?filename=part.3mf&plate_id=8",content=package()).status_code==422
    assert client.post("/api/gcode/plates?filename=part.3mf",content=package(),headers={"Origin":"https://elsewhere.example"}).status_code==403


@pytest.mark.parametrize("name",["../escape", "/absolute", "Metadata/../escape", "Metadata\\escape", "C:/escape", "Metadata//escape", "metadata/PLATE_1.gcode", "_xmlsignatures/sig1.xml"])
def test_ambiguous_paths_duplicates_and_signatures_rejected(name):
    with pytest.raises(ThreeMFError):
        inspect_3mf(package(extra={name:b"invalid"}))


def test_md5_corruption_and_untouched_member_crc_corruption_are_not_repaired():
    archive=package()
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,"w") as target:
            for name in source.namelist():
                target.writestr(name,b"0"*32 if name.endswith(".md5") else source.read(name))
    with pytest.raises(ThreeMFError,match="checksum"):
        inspect_3mf(stream.getvalue())
    broken=bytearray(package(compression=zipfile.ZIP_STORED))
    index=broken.index(b"unchanged thumbnail")
    broken[index]=ord("X")
    with pytest.raises(ThreeMFError,match="CRC"):
        replace_plate(bytes(broken),1,GCODE+b"; changed\n")


def test_archive_without_md5_is_not_given_new_members():
    archive=package()
    stream=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(archive)) as source,zipfile.ZipFile(stream,"w") as target:
        for name in source.namelist():
            if not name.endswith(".md5"):
                target.writestr(name,source.read(name))
    output,modified=replace_plate(stream.getvalue(),1,GCODE+b"; change\n")
    with zipfile.ZipFile(io.BytesIO(output)) as after:
        assert not any(name.endswith(".md5") for name in after.namelist())
    assert modified==["Metadata/plate_1.gcode"]


def test_analysis_only_and_checksum_gcode_block_package_download(client):
    for data,options in [(GCODE,"&analysis_only=true"),(GCODE+b"N1 G1 X1*12\n","")]:
        report=client.post("/api/gcode/analyze?filename=part.3mf"+options,content=package({1:data})).json()
        assert not report["download_available"]
        assert client.get(f"/api/gcode/{report['id']}/download").status_code==409


def test_gcode_larger_than_eight_mib_is_accepted_in_both_formats(client):
    large=b";"+b"x"*(8*1024*1024+100)+b"\n"+GCODE
    assert client.get("/api/gcode/limits").json()["text_max_bytes"] is None
    for filename,data in [("large.gcode",large),("large.3mf",package({1:large}))]:
        response=client.post("/api/gcode/analyze",params={"filename":filename},content=data)
        assert response.status_code==200,response.text[:300]
        assert response.json()["download_available"]


def test_archive_larger_than_thirty_two_mib_is_accepted(client):
    large_model=b"<model><!--"+b" "*(33*1024*1024)+b"--></model>"
    archive=package(extra={"3D/large.model":large_model},compression=zipfile.ZIP_STORED)
    assert len(archive)>32*1024*1024
    assert client.get("/api/gcode/limits").json()["archive_max_bytes"] is None
    assert client.post("/api/gcode/plates?filename=large.3mf",content=archive).status_code==200
    response=client.post("/api/gcode/analyze?filename=large.3mf",content=archive)
    assert response.status_code==200,response.text[:300]
    assert response.json()["download_available"]


def test_optional_operator_limit_applies_equally_to_both_formats(client):
    runtime=client.app.state.runtime
    runtime.settings=replace(runtime.settings,gcode_max_upload_mib=1)
    assert client.get("/api/gcode/limits").json()["archive_max_bytes"]==1024*1024
    for name in ["large.gcode","large.3mf"]:
        assert client.post(f"/api/gcode/analyze?filename={name}",content=b"x"*(1024*1024+1)).status_code==413
