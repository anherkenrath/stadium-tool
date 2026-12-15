import copy

import httpx

from .controller import ControllerError

TOKEN_PATH = "management/v1/oauth2/token"
APS_PATH = "management/v1/aps"
PROFILES_PATH = "management/v3/profiles"
SITES_PATH = "management/v3/sites"
TRUE_VALUES = {"true", "on", "yes", "1"}
RF_BASES = ("tx_max_power", "radio_", "n_chlwidth", "admin-mode", "mbr", "probesupprssth", "channel_plan", "use_rfprofile")


class Catalog:
    def __init__(self, profiles: list[dict], sites: list[dict]):
        self._profile_names = {p["id"]: p["name"] for p in profiles}
        self._profile_ids = {p["name"].casefold(): p["id"] for p in profiles}
        self._sites = {s.get("siteName"): s for s in sites}

    def profile_name(self, profile_id: str) -> str:
        return self._profile_names.get(profile_id, profile_id)

    def profile_id(self, name: str) -> str:
        if name.casefold() not in self._profile_ids:
            raise ControllerError(f"Profile '{name}' not found on controller")
        return self._profile_ids[name.casefold()]

    def site(self, name: str) -> dict:
        if name not in self._sites:
            raise ControllerError(f"Site '{name}' not found on controller")
        return self._sites[name]

    def _groups(self, site: str) -> list[dict]:
        return (self._sites.get(site) or {}).get("deviceGroups") or []

    def device_group_name(self, site: str, serial: str) -> str:
        for group in self._groups(site):
            if serial in (group.get("apSerialNumbers") or []):
                return group["groupName"]
        return ""

    def device_group(self, site: str, name: str) -> dict:
        for group in self._groups(site):
            if group["groupName"].casefold() == name.casefold():
                return group
        raise ControllerError(f"Device group '{name}' not found in site '{site}'")


def _radio_to_row(radio: dict, r: int) -> dict:
    width = str(radio.get("channelwidth") or "")
    if width.startswith("Ch1Width_"):
        part = width.removeprefix("Ch1Width_")
        width_value = "auto" if part.lower() == "auto" else part.removesuffix("MHz")
    else:
        width_value = ""

    if not radio.get("adminStateOvr"):
        admin = "disable"
    else:
        admin = "true" if radio.get("adminState") else "false"

    if radio.get("probeSuppRssThOvr"):
        probe = str(radio.get("probeSuppRssTh", ""))
    elif radio.get("probeSuppOnLowRssOvr"):
        probe = "off"
    else:
        probe = "disable"

    channel = str(radio.get("channel") or "")
    return {
        f"tx_max_power{r}": str(radio.get("txMaxPower", "")),
        f"radio_{r}": "auto" if channel in ("", "0") else channel,
        f"n_chlwidth{r}": width_value,
        f"admin-mode{r}": admin,
        f"mbr{r}": str(radio.get("mbr", "")) if radio.get("mbrOvr") else "disable",
        f"probesupprssth{r}": probe,
        f"channel_plan{r}": ";".join(str(c) for c in radio.get("fallbackChannels") or []),
        f"use_rfprofile{r}": "true" if radio.get("useSmartRf") else "false",
    }


def from_controller_ap(item: dict, catalog: Catalog) -> dict:
    serial = item.get("serialNumber", "")
    site = item.get("hostSite", "")
    row = {
        "name": item.get("apName", ""),
        "serial_number": serial,
        "description": item.get("description", ""),
        "site": site,
        "country": "",
        "model": item.get("hardwareType", ""),
        "region": item.get("complianceRegion", ""),
        "device-group": catalog.device_group_name(site, serial),
        "profile": catalog.profile_name(item.get("profileId", "")),
        "environment": str(item.get("environment", "")).capitalize(),
    }
    for radio in item.get("radios") or []:
        r = radio.get("radioIndex")
        if r in (1, 2, 3):
            row.update(_radio_to_row(radio, r))
    return row


def _site_with_ap_in_group(site: dict, serial: str, group_name: str) -> dict:
    body = copy.deepcopy(site)
    for group in body["deviceGroups"]:
        members = [s for s in group.get("apSerialNumbers") or [] if s != serial]
        if group["groupName"] == group_name:
            members.append(serial)
        group["apSerialNumbers"] = members
    return body


def _apply_radio(radio: dict, row: dict, r: int) -> None:
    def value(base: str) -> str:
        return str(row.get(f"{base}{r}") or "").strip()

    smart_rf = value("use_rfprofile").lower()
    if smart_rf:
        radio["useSmartRf"] = smart_rf in TRUE_VALUES

    if value("tx_max_power"):
        radio["txMaxPower"] = int(value("tx_max_power"))

    channel = value("radio_")
    if channel:
        radio["channel"] = "0" if channel.lower() == "auto" else channel

    admin = value("admin-mode").lower()
    if admin == "disable":
        radio["adminStateOvr"] = False
    elif admin:
        radio["adminStateOvr"] = True
        radio["adminState"] = admin in TRUE_VALUES

    width = value("n_chlwidth")
    if width:
        radio["channelwidth"] = "Ch1Width_Auto" if width.lower() == "auto" else f"Ch1Width_{width}MHz"

    mbr = value("mbr")
    if mbr.lower() == "disable":
        radio["mbrOvr"] = False
    elif mbr:
        radio["mbr"] = int(mbr)
        radio["mbrOvr"] = True

    probe = value("probesupprssth").lower()
    if probe == "disable":
        radio.update(probeSuppRssThOvr=False, probeSuppOnLowRss=False, probeSuppOnLowRssOvr=False)
    elif probe == "off":
        radio.update(probeSuppRssTh=-90, probeSuppRssThOvr=False, probeSuppOnLowRss=False, probeSuppOnLowRssOvr=True)
    elif probe:
        radio.update(probeSuppRssTh=int(float(probe)), probeSuppRssThOvr=True,
                     probeSuppOnLowRss=True, probeSuppOnLowRssOvr=True)

    plan = value("channel_plan")
    if plan and plan != "None":
        radio["fallbackChannels"] = [str(int(float(c))) for c in plan.split(";") if c]


class XiqcConnector:
    def __init__(self, base_url: str, user: str, password: str, verify_tls: bool = True,
                 transport: httpx.BaseTransport | None = None):
        self._user = user
        self._password = password
        self._token: str | None = None
        self._client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            verify=verify_tls,
            timeout=30,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _login(self) -> None:
        response = self._client.post(TOKEN_PATH, json={
            "grantType": "password",
            "userId": self._user,
            "password": self._password,
            "scope": "myScope",
        })
        if response.status_code != 200:
            raise ControllerError(f"Login failed with HTTP {response.status_code}")
        self._token = response.json()["access_token"]

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        if self._token is None:
            self._login()
        response = self._client.request(method, path, headers={"Authorization": f"Bearer {self._token}"}, **kwargs)
        if response.status_code == 401:
            self._login()
            response = self._client.request(method, path, headers={"Authorization": f"Bearer {self._token}"}, **kwargs)
        if response.status_code >= 400:
            raise ControllerError(f"{method} {path} failed with HTTP {response.status_code}: {response.text[:300]}")
        return response

    def test_connection(self) -> dict:
        try:
            self._login()
        except (ControllerError, httpx.HTTPError) as exc:
            return {"ok": False, "mode": "xiqc", "message": str(exc)}
        return {"ok": True, "mode": "xiqc", "message": "Login am Controller erfolgreich"}

    def _ap_detail(self, serial: str) -> dict:
        return self._send("GET", f"{APS_PATH}/{serial}").json()

    def _catalog(self) -> Catalog:
        profiles = self._send("GET", PROFILES_PATH).json()
        sites = self._send("GET", SITES_PATH).json()
        return Catalog(profiles, sites)

    def list_aps(self) -> list[dict]:
        inventory = self._send("GET", APS_PATH, params={"inventory": "true"}).json()
        catalog = self._catalog()
        return [from_controller_ap(self._ap_detail(item["serialNumber"]), catalog) for item in inventory]

    def list_sites(self) -> list[str]:
        return sorted({ap["site"] for ap in self.list_aps() if ap["site"]})

    def upsert_ap(self, record: dict) -> dict:
        serial = record["serial_number"]
        path = f"{APS_PATH}/{serial}"
        try:
            current = self._send("GET", path).json()
        except ControllerError as exc:
            raise ControllerError(f"AP {serial} not found on controller; creating APs is not implemented yet") from exc

        profile_id = None
        if record.get("profile") or record.get("device-group"):
            catalog = self._catalog()
            if record.get("profile"):
                profile_id = catalog.profile_id(record["profile"])
            if record.get("device-group"):
                site_name = current.get("hostSite", "")
                group = catalog.device_group(site_name, record["device-group"])
                if group["groupName"] != catalog.device_group_name(site_name, serial):
                    self._send("PUT", f"{SITES_PATH}/{catalog.site(site_name)['id']}",
                               json=_site_with_ap_in_group(catalog.site(site_name), serial, group["groupName"]))
                    current = self._send("GET", path).json()

        if profile_id:
            current["profileId"] = profile_id

        radios_by_index = {radio.get("radioIndex"): radio for radio in current.get("radios") or []}
        for r in (1, 2, 3):
            if not any(record.get(f"{base}{r}") for base in RF_BASES):
                continue
            if r not in radios_by_index:
                raise ControllerError(f"AP {serial} has no radio {r}")
            _apply_radio(radios_by_index[r], record, r)

        self._send("PUT", path, json=current)
        return from_controller_ap(self._ap_detail(serial), self._catalog())
