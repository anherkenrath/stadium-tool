from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.model import COLUMNS

SAMPLE = Path(__file__).resolve().parent.parent / "sample"


@pytest.fixture()
def client():
    return TestClient(create_app())


def _upload(client, path_or_bytes, endpoint):
    content = path_or_bytes.read_bytes() if isinstance(path_or_bytes, Path) else path_or_bytes
    return client.post(endpoint, files={"file": ("import.csv", content, "text/csv")})


def test_export_all_returns_seed_aps_and_kpis(client):
    body = client.get("/api/export", params={"site": "all"}).json()
    assert body["kpis"]["aps"] == 7
    assert body["kpis"]["sites"] == 2
    assert body["kpis"]["wifi6"] == 7
    assert body["kpis"]["wifi5"] == 0
    assert body["kpis"]["wifi7"] == 0
    assert body["kpis"]["admin_override_r3"] == 0
    assert body["columns"] == COLUMNS


def test_export_site_filter_and_none(client):
    tennessee = client.get("/api/export", params={"site": "Tennessee"}).json()
    assert tennessee["kpis"]["aps"] == 3
    assert client.get("/api/export", params={"site": "None"}).json()["kpis"]["aps"] == 0


def test_export_csv_has_header_and_rows(client):
    response = client.get("/api/export.csv", params={"site": "Sib_Test"})
    assert response.status_code == 200
    lines = response.text.strip().splitlines()
    assert lines[0].split(",") == COLUMNS
    assert len(lines) == 1 + 4


def test_valid_example_passes_validation(client):
    result = _upload(client, SAMPLE / "import_example.csv", "/api/import/validate").json()
    assert result["can_import"] is True
    assert result["summary"]["errors"] == 0
    assert result["summary"]["aps"] == 3
    assert result["summary"]["warnings"] == 3  # Stadium_North does not exist yet, once per row


def test_invalid_example_reports_errors(client):
    result = _upload(client, SAMPLE / "import_invalid.csv", "/api/import/validate").json()
    assert result["can_import"] is False
    messages = {(i["line"], i["column"]) for i in result["issues"] if i["severity"] == "error"}
    assert (3, "serial_number") in messages
    assert (2, "serial_number") not in messages
    assert (3, "tx_max_power2") in messages
    assert (2, "n_chlwidth1") in messages
    assert (4, "admin-mode1") in messages
    assert (4, "profile") in messages
    assert (2, "name") not in messages
    assert any(i["column"] == "name" and "Duplicate" in i["message"] for i in result["issues"])
    statuses = {row["line"]: row["status"] for row in result["rows"]}
    assert statuses[2] == "error"


def test_serial_rule_accepts_hyphenated_lab_serial(client):
    csv_bytes = (
        "name,serial_number,site,country,model,region,device-group,profile\n"
        "Lab-01,HA012326Y-13541,Stadium_North,US,AP560h-FCC,FCC,DG-North,AP560h-G-Wifi\n"
    ).encode()
    result = _upload(client, csv_bytes, "/api/import/validate").json()
    assert not [i for i in result["issues"] if i["column"] == "serial_number"]


def test_missing_mandatory_header_blocks_import(client):
    csv_bytes = b"name,serial_number,site\nAP1,1637Y-1002800999,Tennessee\n"
    result = _upload(client, csv_bytes, "/api/import/validate").json()
    assert result["can_import"] is False
    assert any(i["column"] == "country" and i["line"] == 1 for i in result["issues"])


def test_apply_valid_import_adds_aps(client):
    response = _upload(client, SAMPLE / "import_example.csv", "/api/import/apply")
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] == 3
    assert body["rf_mismatches"] == []
    exported = client.get("/api/export", params={"site": "Stadium_North"}).json()
    assert exported["kpis"]["aps"] == 3
    assert "Stadium_North" in client.get("/api/sites").json()["sites"]


def test_apply_invalid_import_is_rejected(client):
    response = _upload(client, SAMPLE / "import_invalid.csv", "/api/import/apply")
    assert response.status_code == 409
    assert client.get("/api/export").json()["kpis"]["aps"] == 7


def test_apply_reports_rf_mismatch_when_controller_clamps_power(client):
    csv_bytes = (
        "name,serial_number,site,country,model,region,device-group,profile,radio_3,tx_max_power3\n"
        "Gate-C-01,1637Y-1002800301,Stadium_East,US,AP5010-FCC,WW,DG-East,AP5010-default,37,23\n"
    ).encode()
    body = _upload(client, csv_bytes, "/api/import/apply").json()
    assert body["applied"] == 1
    assert body["rf_mismatches"] == [{
        "line": 2, "serial_number": "1637Y-1002800301", "field": "tx_max_power3",
        "input": "23", "set": "20",
    }]
    assert body["results"][0]["status"] == "rf_mismatch"


def test_settings_roundtrip_does_not_return_password(client):
    payload = {"url": "https://10.0.0.5:5825/", "user": "ops", "password": "secret"}
    saved = client.put("/api/settings", json=payload).json()
    assert saved == {"url": "https://10.0.0.5:5825/", "user": "ops", "verify_tls": True,
                     "password_set": True, "mode": "mock"}
    assert "secret" not in client.get("/api/settings").text


def test_logs_capture_actions_and_clear(client):
    client.get("/api/export")
    entries = client.get("/api/logs").json()["entries"]
    assert any("Export requested" in e["message"] for e in entries)
    client.post("/api/logs/clear")
    assert client.get("/api/logs").json()["entries"] == []


def test_index_and_static_served(client):
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
