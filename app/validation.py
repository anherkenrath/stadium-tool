import re

from .model import COLUMNS, MANDATORY_COLUMNS

SERIAL_PATTERN = re.compile(r"[A-Za-z0-9-]{8,32}")
MAX_APS = 2000
CHANNEL_WIDTHS = {"1": {"20", "40", "80"}, "2": {"20", "40", "80"}, "3": {"20", "40", "80", "160"}}
MBR_VALUES = {"6", "12", "24"}
ANTENNA_TYPES = {"INTERNAL", "NO_ANTENNA", "INTERNAL_5G", "EXT_RBTES_AH_P23M_23DBI"}
ADMIN_MODE_VALUES = {"true", "false", "disable"}
ENVIRONMENTS = {"Indoor", "Outdoor"}
RADIOS = ("1", "2", "3")


def _is_int(value: str) -> bool:
    return value.lstrip("-").isdigit()


def _is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def _issue(line, column, message, severity="error"):
    return {"line": line, "column": column, "severity": severity, "message": message}


def _check_row(row: dict, known_sites: set[str]) -> list[dict]:
    line = row["_line"]
    issues = []

    for column in MANDATORY_COLUMNS:
        if not row.get(column):
            issues.append(_issue(line, column, f"Mandatory value missing: {column}"))

    serial = row.get("serial_number", "")
    if serial and not SERIAL_PATTERN.fullmatch(serial):
        issues.append(_issue(line, "serial_number", "Serial number must be 8-32 characters: letters, digits, hyphen"))

    country = row.get("country", "")
    if country and not (len(country) == 2 and country.isalpha()):
        issues.append(_issue(line, "country", "Country must be a 2-letter code"))

    site = row.get("site", "")
    if site and site not in known_sites:
        issues.append(_issue(line, "site", f"Site '{site}' does not exist and will be created", "warning"))

    environment = row.get("environment", "")
    if environment and environment not in ENVIRONMENTS:
        issues.append(_issue(line, "environment", "Environment must be Indoor or Outdoor"))

    height = row.get("height", "")
    if height and not _is_number(height):
        issues.append(_issue(line, "height", "Height must be a number"))

    antenna = row.get("AntennaType", "")
    if antenna and antenna not in ANTENNA_TYPES:
        issues.append(_issue(line, "AntennaType", f"Unknown antenna type '{antenna}'"))

    for radio in RADIOS:
        radio_value = row.get(f"radio_{radio}", "")
        tx = row.get(f"tx_max_power{radio}", "")
        width = row.get(f"n_chlwidth{radio}", "")
        admin = row.get(f"admin-mode{radio}", "")
        mbr = row.get(f"mbr{radio}", "")
        probe = row.get(f"probesupprssth{radio}", "")

        if radio_value and radio_value != "auto" and not _is_int(radio_value):
            issues.append(_issue(line, f"radio_{radio}", "Channel must be a number or 'auto'"))
        if tx and not _is_int(tx):
            issues.append(_issue(line, f"tx_max_power{radio}", "TX power must be an integer"))
        if width and width not in CHANNEL_WIDTHS[radio]:
            allowed = ", ".join(sorted(CHANNEL_WIDTHS[radio], key=int))
            issues.append(_issue(line, f"n_chlwidth{radio}", f"Channel width must be one of [{allowed}]"))
        if admin and admin.lower() not in ADMIN_MODE_VALUES:
            issues.append(_issue(line, f"admin-mode{radio}", "Admin mode must be true, false or disable"))
        if mbr and mbr not in MBR_VALUES:
            issues.append(_issue(line, f"mbr{radio}", "MBR must be one of [6, 12, 24]"))
        if probe and probe != "off" and not _is_int(probe):
            issues.append(_issue(line, f"probesupprssth{radio}", "Probe suppression threshold must be a number or 'off'"))

    if row.get("radio_3") and not row.get("region"):
        issues.append(_issue(line, "region", "Region is mandatory for APs using 6 GHz radio 3"))

    return issues


def validate_import(headers: list[str], rows: list[dict], known_sites: set[str], max_aps: int = MAX_APS) -> dict:
    issues: list[dict] = []

    missing = [c for c in MANDATORY_COLUMNS if c not in headers]
    for column in missing:
        issues.append(_issue(1, column, f"Mandatory header missing: {column}"))
    unknown = [h for h in headers if h and h not in COLUMNS]
    for column in unknown:
        issues.append(_issue(1, column, f"Unknown header ignored: {column}", "warning"))

    if len(rows) > max_aps:
        issues.append(_issue(1, "", f"AP count {len(rows)} exceeds controller limit of {max_aps}"))

    if not missing:
        for row in rows:
            issues.extend(_check_row(row, known_sites))
        issues.extend(_check_duplicates(rows))
        issues.extend(_check_group_overlap(rows))

    by_line: dict[int, list[dict]] = {}
    for issue in issues:
        by_line.setdefault(issue["line"], []).append(issue)

    table = []
    for row in rows:
        row_issues = by_line.get(row["_line"], [])
        status = "ok"
        if any(i["severity"] == "warning" for i in row_issues):
            status = "warning"
        if any(i["severity"] == "error" for i in row_issues):
            status = "error"
        table.append({
            "line": row["_line"],
            "status": status,
            "values": {c: row.get(c, "") for c in COLUMNS},
            "issues": row_issues,
        })

    errors = sum(1 for i in issues if i["severity"] == "error")
    warnings = len(issues) - errors
    return {
        "can_import": errors == 0 and not missing and len(rows) > 0,
        "summary": {"aps": len(rows), "errors": errors, "warnings": warnings},
        "issues": sorted(issues, key=lambda i: (i["line"], i["column"])),
        "rows": table,
    }


def _check_duplicates(rows: list[dict]) -> list[dict]:
    issues = []
    for field in ("serial_number", "name"):
        seen: dict[str, int] = {}
        for row in rows:
            value = row.get(field, "")
            if not value:
                continue
            if value in seen:
                issues.append(_issue(row["_line"], field, f"Duplicate {field} '{value}' (first in line {seen[value]})"))
            else:
                seen[value] = row["_line"]
    return issues


def _check_group_overlap(rows: list[dict]) -> list[dict]:
    issues = []
    models_by_group: dict[str, set[str]] = {}
    for row in rows:
        group = row.get("device-group", "")
        if group and row.get("model"):
            models_by_group.setdefault(group, set()).add(row["model"])
    for row in rows:
        group = row.get("device-group", "")
        if group and len(models_by_group.get(group, ())) > 1:
            issues.append(_issue(row["_line"], "device-group",
                                 f"Device group '{group}' is used by APs of different models", "warning"))
    return issues
