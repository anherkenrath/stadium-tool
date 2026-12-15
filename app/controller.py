import copy
from typing import Protocol

RF_MAX_TX_DBM = {"1": 23, "2": 23, "3": 20}


class ControllerError(Exception):
    pass


def _ap(serial, name, site, model, device_group, profile, radio_1, radio_2,
        tx1, tx2, width1, width2, admin1, admin2, description="", radio_3="",
        tx3="", width3="", region="WW"):
    return {
        "name": name,
        "serial_number": serial,
        "description": description,
        "site": site,
        "country": "US",
        "model": model,
        "region": region,
        "device-group": device_group,
        "profile": profile,
        "environment": "Indoor",
        "height": "",
        "AntennaType": "",
        "tx_max_power1": tx1,
        "tx_max_power2": tx2,
        "tx_max_power3": tx3,
        "n_chlwidth1": width1,
        "n_chlwidth2": width2,
        "n_chlwidth3": width3,
        "radio_1": radio_1,
        "radio_2": radio_2,
        "radio_3": radio_3,
        "admin-mode1": admin1,
        "admin-mode2": admin2,
        "admin-mode3": "",
        "mbr1": "",
        "mbr2": "",
        "mbr3": "",
        "probesupprssth1": "",
        "probesupprssth2": "",
        "probesupprssth3": "",
        "channel_plan1": "",
        "channel_plan2": "",
        "channel_plan3": "",
        "use_rfprofile1": "",
        "use_rfprofile2": "",
        "use_rfprofile3": "",
    }


SEED_APS = [
    _ap("1631Y-1263200033", "101U-C1-R2-H-17", "Tennessee", "AP560h-FCC", "DG-101-560h",
        "AP560h-G-Wifi", "11", "36", "23", "23", "20", "20", "false", "false", "testing1"),
    _ap("1631Y-1291300033", "201U-C1-R2-G-20", "Tennessee", "AP510i-FCC", "DG-201-510i",
        "AP510i-G-Wifi", "6", "40", "8", "8", "20", "20", "false", "false", "testing2"),
    _ap("1631Y-1923300033", "331u-c1-r1-a-6", "Tennessee", "AP560i-FCC", "DG-331-560i",
        "AP560i-G-Wifi", "1", "44", "10", "10", "20", "20", "false", "true", "testing3"),
    _ap("1637Y-1002800001", "Sib_Test1", "Sib_Test", "AP510i-FCC", "DG-Floor1",
        "AP510-default", "auto", "auto", "18", "18", "20", "20", "true", "true"),
    _ap("1637Y-1002800002", "Sib_Test2", "Sib_Test", "AP510i-FCC", "DG-Floor1",
        "AP510-default", "auto", "auto", "18", "18", "20", "20", "true", "true", "Lab6 AP2"),
    _ap("1637Y-1002800003", "Sib_Test3", "Sib_Test", "AP510i-FCC", "DG-Floor1",
        "AP510-default", "auto", "auto", "18", "18", "20", "20", "true", "true"),
    _ap("1637Y-1002800004", "Sib_Test4", "Sib_Test", "AP410C-FCC", "DG-Floor2",
        "AP410C-default", "6", "44", "20", "20", "20", "80", "false", "false"),
]


class ControllerClient(Protocol):
    def test_connection(self) -> dict: ...
    def list_sites(self) -> list[str]: ...
    def list_aps(self) -> list[dict]: ...
    def upsert_ap(self, record: dict) -> dict: ...


class MockController:
    """In-memory stand-in for the XCC REST API. Replace with a real connector later."""

    def __init__(self, aps: list[dict] | None = None):
        source = aps if aps is not None else SEED_APS
        self._aps = {ap["serial_number"]: copy.deepcopy(ap) for ap in source}
        self._sites = {ap["site"] for ap in self._aps.values()}

    def test_connection(self) -> dict:
        return {"ok": True, "mode": "mock", "message": "Mock-Controller aktiv, keine echte Verbindung"}

    def list_sites(self) -> list[str]:
        return sorted(self._sites)

    def list_aps(self) -> list[dict]:
        return [copy.deepcopy(ap) for ap in self._aps.values()]

    def upsert_ap(self, record: dict) -> dict:
        serial = record["serial_number"]
        stored = copy.deepcopy(self._aps.get(serial, {}))
        stored.update(copy.deepcopy(record))
        for radio, limit in RF_MAX_TX_DBM.items():
            value = stored.get(f"tx_max_power{radio}", "")
            if value.isdigit() and int(value) > limit:
                stored[f"tx_max_power{radio}"] = str(limit)
        self._aps[serial] = stored
        self._sites.add(stored["site"])
        return copy.deepcopy(stored)
