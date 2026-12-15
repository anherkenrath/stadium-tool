import logging

from .controller import ControllerError
from .model import COLUMNS

RF_FIELD_BASES = ["tx_max_power", "n_chlwidth", "radio_", "admin-mode", "mbr", "probesupprssth", "channel_plan"]
RF_FIELDS = [f"{base}{radio}" for base in RF_FIELD_BASES for radio in "123"]


def _same(expected: str, actual: str) -> bool:
    return str(expected).strip().lower() == str(actual).strip().lower()


def apply_import(controller, rows: list[dict], logger: logging.Logger) -> dict:
    results = []
    rf_mismatches = []
    for row in rows:
        record = {column: row.get(column, "") for column in COLUMNS}
        serial = record["serial_number"]
        try:
            readback = controller.upsert_ap(record)
        except ControllerError as exc:
            logger.error("AP %s (line %s) failed: %s", serial, row["_line"], exc)
            results.append({"line": row["_line"], "serial_number": serial, "status": "error", "message": str(exc)})
            continue

        row_mismatches = [
            {"line": row["_line"], "serial_number": serial, "field": field,
             "input": record[field], "set": readback.get(field, "")}
            for field in RF_FIELDS
            if record.get(field) and not _same(record[field], readback.get(field, ""))
        ]
        rf_mismatches.extend(row_mismatches)
        status = "rf_mismatch" if row_mismatches else "ok"
        logger.info("Imported AP %s (line %s): %s", serial, row["_line"], status)
        results.append({"line": row["_line"], "serial_number": serial, "status": status})

    failed = sum(1 for r in results if r["status"] == "error")
    logger.info("Import finished: %d APs, %d failed, %d RF mismatches", len(rows), failed, len(rf_mismatches))
    return {"applied": len(rows) - failed, "results": results, "rf_mismatches": rf_mismatches}
