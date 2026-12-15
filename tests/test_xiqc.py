import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.controller import ControllerError
from app.main import create_app
from app.xiqc_connector import Catalog, XiqcConnector, from_controller_ap

BASE = "https://xiqc.test:5825/"
PROFILES = [{"id": "profile-id", "name": "AP560h-G-Wifi"}, {"id": "profile-2", "name": "AP510i-Default"}]
SITES = [{"id": "site-north", "siteName": "Stadium_North", "deviceGroups": [
    {"groupName": "DG-North", "profileId": "profile-id", "apSerialNumbers": ["1637Y-1002800101"]},
    {"groupName": "DG-Spare", "profileId": "profile-2", "apSerialNumbers": []},
]}]


def _radio(index=1, channel="6", width="Ch1Width_20MHz", tx=20):
    return {
        "radioIndex": index, "channel": channel, "channelwidth": width, "txMaxPower": tx,
        "useSmartRf": True, "adminStateOvr": False, "adminState": False,
        "mbrOvr": False, "mbr": 12, "probeSuppRssThOvr": False,
        "probeSuppRssTh": -90, "probeSuppOnLowRssOvr": False, "fallbackChannels": [],
    }


class FakeXiqc:
    """Simulates the XIQ-C 10 gateway endpoints used by the connector."""

    def __init__(self, aps=None, valid_password="pw", profiles=PROFILES, sites=SITES):
        self.aps = {ap["serialNumber"]: ap for ap in (aps or [])}
        self.valid_password = valid_password
        self.profiles = copy.deepcopy(profiles)
        self.sites = copy.deepcopy(sites)
        self.site_puts = []
        self.puts = []
        self.token_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.lstrip("/")
        if request.url.path.endswith("management/v1/oauth2/token"):
            self.token_calls += 1
            body = json.loads(request.content)
            if body.get("password") != self.valid_password:
                return httpx.Response(401, json={"error": "invalid"})
            return httpx.Response(200, json={"access_token": f"token-{self.token_calls}"})
        if request.headers.get("Authorization") != f"Bearer token-{self.token_calls}":
            return httpx.Response(401)
        if request.method == "GET" and path == "management/v1/aps":
            return httpx.Response(200, json=[{"serialNumber": s, "canEdit": True} for s in self.aps])
        if request.method == "GET" and path == "management/v3/profiles":
            return httpx.Response(200, json=self.profiles)
        if request.method == "GET" and path == "management/v3/sites":
            return httpx.Response(200, json=self.sites)
        if request.method == "PUT" and path.startswith("management/v3/sites/"):
            body = json.loads(request.content)
            self.site_puts.append(body)
            self.sites = [body]
            return httpx.Response(200, json=body)
        serial = path.removeprefix("management/v1/aps/")
        if serial not in self.aps:
            return httpx.Response(404)
        if request.method == "GET":
            return httpx.Response(200, json=self.aps[serial])
        if request.method == "PUT":
            payload = json.loads(request.content)
            self.puts.append(payload)
            self.aps[serial] = payload
            return httpx.Response(200, json=payload)
        return httpx.Response(405)


def _ap(serial="1637Y-1002800101", site="Stadium_North", radios=None):
    return {
        "apName": "Gate-A-01", "serialNumber": serial, "description": "", "hostSite": site,
        "hardwareType": "AP560h-FCC", "complianceRegion": "FCC", "environment": "outdoor",
        "rfMgmtPolicyId": "rf-policy-id", "profileId": "profile-id",
        "radios": radios if radios is not None else [
            _radio(1), _radio(2, "44", "Ch1Width_80MHz"), _radio(3, "37", "Ch1Width_160MHz", 20)],
    }


def _connector(fake, password="pw"):
    return XiqcConnector(BASE, "admin", password, transport=httpx.MockTransport(fake))


def test_test_connection_reports_login_failure():
    result = _connector(FakeXiqc(), password="wrong").test_connection()
    assert result == {"ok": False, "mode": "xiqc", "message": "Login failed with HTTP 401"}


def test_list_aps_maps_detail_and_radio_values():
    connector = _connector(FakeXiqc([_ap()]))
    aps = connector.list_aps()
    assert aps[0]["name"] == "Gate-A-01"
    assert aps[0]["site"] == "Stadium_North"
    assert aps[0]["model"] == "AP560h-FCC"
    assert aps[0]["environment"] == "Outdoor"
    assert aps[0]["radio_1"] == "6"
    assert aps[0]["n_chlwidth2"] == "80"
    assert aps[0]["n_chlwidth3"] == "160"
    assert aps[0]["admin-mode1"] == "disable"
    assert aps[0]["tx_max_power3"] == "20"
    assert aps[0]["device-group"] == "DG-North"
    assert aps[0]["profile"] == "AP560h-G-Wifi"
    assert connector.list_sites() == ["Stadium_North"]


def test_unknown_profile_id_and_unassigned_ap_export_without_names():
    ap = _ap(serial="1637Y-1002800999", site="Stadium_North")
    ap["profileId"] = "unknown-profile"
    row = from_controller_ap(ap, Catalog(PROFILES, SITES))
    assert row["profile"] == "unknown-profile"
    assert row["device-group"] == ""


def test_auto_channel_and_auto_width_map_to_csv_values():
    row = from_controller_ap(_ap(radios=[_radio(1, channel="0", width="Ch1Width_Auto")]), Catalog([], []))
    assert row["radio_1"] == "auto"
    assert row["n_chlwidth1"] == "auto"


def test_upsert_writes_radio_payload_in_controller_format():
    fake = FakeXiqc([_ap()])
    connector = _connector(fake)
    record = {
        "serial_number": "1637Y-1002800101", "name": "Gate-A-01",
        "tx_max_power1": "18", "radio_1": "auto", "n_chlwidth1": "20",
        "admin-mode1": "true", "mbr1": "24", "probesupprssth1": "off",
        "channel_plan1": "36;40", "use_rfprofile1": "",
        "radio_2": "44", "n_chlwidth2": "80", "admin-mode2": "disable",
        "probesupprssth2": "-75",
    }
    result = connector.upsert_ap(record)

    radios = fake.puts[0]["radios"]
    assert radios[0]["txMaxPower"] == 18
    assert radios[0]["channel"] == "0"
    assert radios[0]["channelwidth"] == "Ch1Width_20MHz"
    assert radios[0]["adminStateOvr"] is True and radios[0]["adminState"] is True
    assert radios[0]["mbr"] == 24 and radios[0]["mbrOvr"] is True
    assert radios[0]["probeSuppRssTh"] == -90 and radios[0]["probeSuppOnLowRssOvr"] is True
    assert radios[0]["fallbackChannels"] == ["36", "40"]
    assert radios[0]["useSmartRf"] is True
    assert radios[1]["adminStateOvr"] is False
    assert radios[1]["probeSuppRssTh"] == -75 and radios[1]["probeSuppRssThOvr"] is True
    assert result["radio_1"] == "auto"
    assert result["channel_plan1"] == "36;40"


def test_channel_none_when_smart_rf_is_active():
    row = from_controller_ap(_ap(radios=[{**_radio(1), "channel": None, "useSmartRf": True}]), Catalog([], []))
    assert row["radio_1"] == "auto"
    assert row["use_rfprofile1"] == "true"


def test_upsert_resolves_profile_name_to_id():
    fake = FakeXiqc([_ap()])
    _connector(fake).upsert_ap({"serial_number": "1637Y-1002800101", "profile": "ap510i-default"})
    assert fake.puts[0]["profileId"] == "profile-2"


def test_upsert_unknown_profile_name_is_an_error():
    fake = FakeXiqc([_ap()])
    with pytest.raises(ControllerError, match="Profile 'Nope' not found"):
        _connector(fake).upsert_ap({"serial_number": "1637Y-1002800101", "profile": "Nope"})
    assert fake.puts == []


def test_upsert_unknown_device_group_is_an_error():
    fake = FakeXiqc([_ap()])
    with pytest.raises(ControllerError, match="Device group 'DG-Missing' not found in site 'Stadium_North'"):
        _connector(fake).upsert_ap({"serial_number": "1637Y-1002800101", "device-group": "DG-Missing"})
    assert fake.puts == []


def test_upsert_moves_ap_to_other_device_group_via_site_put():
    fake = FakeXiqc([_ap()])
    result = _connector(fake).upsert_ap({"serial_number": "1637Y-1002800101", "device-group": "dg-spare"})
    groups = {g["groupName"]: g["apSerialNumbers"] for g in fake.site_puts[0]["deviceGroups"]}
    assert groups == {"DG-North": [], "DG-Spare": ["1637Y-1002800101"]}
    assert result["device-group"] == "DG-Spare"
    assert len(fake.puts) == 1


def test_upsert_same_device_group_is_accepted():
    fake = FakeXiqc([_ap()])
    result = _connector(fake).upsert_ap({"serial_number": "1637Y-1002800101", "device-group": "dg-north"})
    assert result["device-group"] == "DG-North"
    assert len(fake.puts) == 1


def test_upsert_radio_three_without_radio_is_an_error():
    connector = _connector(FakeXiqc([_ap(radios=[_radio(1), _radio(2)])]))
    with pytest.raises(ControllerError, match="has no radio 3"):
        connector.upsert_ap({"serial_number": "1637Y-1002800101", "radio_3": "37"})


def test_upsert_unknown_ap_raises_controller_error():
    connector = _connector(FakeXiqc([]))
    with pytest.raises(ControllerError, match="not found on controller"):
        connector.upsert_ap({"serial_number": "1637Y-1002899999", "radio_1": "6"})


def test_token_is_refreshed_after_401():
    fake = FakeXiqc([_ap()])
    connector = _connector(fake)
    connector.list_aps()
    fake.valid_password = "pw"
    connector._token = "expired"
    connector.list_aps()
    assert fake.token_calls == 2


def test_api_uses_xiqc_connector_after_settings_save():
    fake = FakeXiqc([_ap()])
    client = TestClient(create_app(
        mode="xiqc",
        connector_factory=lambda s: _connector(fake, password=s.password),
    ))
    client.put("/api/settings", json={"url": BASE, "user": "admin", "password": "pw", "verify_tls": True})
    body = client.get("/api/export", params={"site": "all"}).json()
    assert body["kpis"]["aps"] == 1
    assert body["rows"][0]["serial_number"] == "1637Y-1002800101"


def test_api_import_reports_controller_error_per_row_and_continues():
    fake = FakeXiqc([_ap()])
    client = TestClient(create_app(mode="xiqc", connector_factory=lambda s: _connector(fake)))
    csv_bytes = (
        "name,serial_number,site,country,model,region,device-group,profile,radio_1\n"
        "Gate-A-01,1637Y-1002800101,Stadium_North,US,AP560h-FCC,FCC,DG-North,AP560h-G-Wifi,6\n"
        "Gate-Z-99,1637Y-1002899999,Stadium_North,US,AP560h-FCC,FCC,DG-North,AP560h-G-Wifi,6\n"
    ).encode()
    body = client.post("/api/import/apply", files={"file": ("i.csv", csv_bytes, "text/csv")}).json()
    statuses = {r["serial_number"]: r["status"] for r in body["results"]}
    assert statuses == {"1637Y-1002800101": "ok", "1637Y-1002899999": "error"}
    assert body["applied"] == 1


def test_controller_error_on_export_returns_502():
    client = TestClient(create_app(mode="xiqc", connector_factory=lambda s: _connector(FakeXiqc(), password="bad")))
    response = client.get("/api/export")
    assert response.status_code == 502
    assert "Login failed" in response.json()["detail"]
