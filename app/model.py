import csv
import io

MANDATORY_COLUMNS = ["name", "serial_number", "site", "country", "model", "device-group", "profile"]

OPTIONAL_COLUMNS = [
    "region", "environment", "height", "AntennaType",
    "tx_max_power1", "tx_max_power2", "tx_max_power3",
    "n_chlwidth1", "n_chlwidth2", "n_chlwidth3",
    "radio_1", "radio_2", "radio_3",
    "admin-mode1", "admin-mode2", "admin-mode3",
    "mbr1", "mbr2", "mbr3",
    "probesupprssth1", "probesupprssth2", "probesupprssth3",
    "channel_plan1", "channel_plan2", "channel_plan3",
    "use_rfprofile1", "use_rfprofile2", "use_rfprofile3",
]

COLUMNS = MANDATORY_COLUMNS[:2] + ["description"] + MANDATORY_COLUMNS[2:] + OPTIONAL_COLUMNS

WIFI_GENERATIONS = (
    ("wifi7", ("AP3000", "AP5010", "AP5050")),
    ("wifi6", ("AP31", "AP40", "AP41", "AP46", "AP505", "AP51", "AP56")),
    ("wifi5", ("AP38", "AP39", "AP302W", "AP305C")),
)
TRUE_VALUES = {"true", "on"}


def _wifi_generation(model: str) -> str | None:
    for key, prefixes in WIFI_GENERATIONS:
        if model.startswith(prefixes):
            return key
    return None


def _wifi_count(aps: list[dict], key: str) -> int:
    return sum(1 for ap in aps if _wifi_generation(ap["model"]) == key)


def filter_sites(aps: list[dict], site: str) -> list[dict]:
    if site == "all":
        return aps
    if site in ("", "None"):
        return []
    return [ap for ap in aps if ap["site"] == site]


def compute_kpis(aps: list[dict]) -> dict:
    return {
        "sites": len({ap["site"] for ap in aps}),
        "device_groups": len({ap["device-group"] for ap in aps}),
        "admin_override_r1": sum(1 for ap in aps if ap.get("admin-mode1", "").lower() in TRUE_VALUES),
        "admin_override_r2": sum(1 for ap in aps if ap.get("admin-mode2", "").lower() in TRUE_VALUES),
        "admin_override_r3": sum(1 for ap in aps if ap.get("admin-mode3", "").lower() in TRUE_VALUES),
        "models": len({ap["model"] for ap in aps}),
        "wifi7": _wifi_count(aps, "wifi7"),
        "wifi6": _wifi_count(aps, "wifi6"),
        "wifi5": _wifi_count(aps, "wifi5"),
        "aps": len(aps),
    }


def to_csv(rows: list[dict], columns: list[str] = COLUMNS) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({col: row.get(col, "") for col in columns})
    return buffer.getvalue()


def parse_csv(raw: bytes) -> tuple[list[str], list[dict]]:
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    rows = []
    for line_no, raw_row in enumerate(reader, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items() if k is not None}
        row["_line"] = line_no
        rows.append(row)
    return headers, rows
