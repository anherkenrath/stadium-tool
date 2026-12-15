import os
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .controller import ControllerError, MockController
from .importer import apply_import
from .logs import buffer, logger, setup_logging
from .model import COLUMNS, compute_kpis, filter_sites, parse_csv, to_csv
from .validation import MAX_APS, validate_import
from .xiqc_connector import XiqcConnector

STATIC_DIR = Path(__file__).parent / "static"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


class Settings(BaseModel):
    url: str = "https://172.17.0.1:5825/"
    user: str = "admin"
    password: str = ""
    verify_tls: bool = True


def default_connector(settings: Settings) -> XiqcConnector:
    return XiqcConnector(settings.url, settings.user, settings.password, verify_tls=settings.verify_tls)


def create_app(controller=None, connector_factory=None, mode: str | None = None) -> FastAPI:
    setup_logging()
    mode = mode or os.getenv("STADIUM_CONTROLLER", "mock")
    factory = connector_factory or default_connector

    app = FastAPI(title="Stadium Tool Prototype", version="0.2.0")
    app.state.mode = mode
    app.state.connector_factory = factory
    app.state.settings = Settings()
    if controller is None:
        controller = MockController() if mode == "mock" else factory(app.state.settings)
    app.state.controller = controller
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.exception_handler(ControllerError)
    async def controller_error(_: Request, exc: ControllerError):
        logger.error("Controller error: %s", exc)
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    async def read_upload(file: UploadFile) -> tuple[list[str], list[dict]]:
        raw = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="CSV file exceeds 5 MB")
        try:
            return parse_csv(raw)
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded")

    def known_sites() -> set[str]:
        return set(app.state.controller.list_sites())

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "controller": app.state.controller.test_connection()}

    @app.get("/api/sites")
    def sites():
        return {"sites": app.state.controller.list_sites()}

    @app.get("/api/export")
    def export(site: str = Query("all")):
        aps = filter_sites(app.state.controller.list_aps(), site)
        logger.info("Export requested for site '%s': %d APs", site, len(aps))
        return {"site": site, "kpis": compute_kpis(aps), "columns": COLUMNS, "rows": aps}

    @app.get("/api/export.csv")
    def export_csv(site: str = Query("all")):
        aps = filter_sites(app.state.controller.list_aps(), site)
        logger.info("CSV export for site '%s': %d APs", site, len(aps))
        return PlainTextResponse(
            to_csv(aps),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="aps_{site}.csv"'},
        )

    @app.post("/api/import/validate")
    async def import_validate(file: UploadFile = File(...)):
        headers, rows = await read_upload(file)
        result = validate_import(headers, rows, known_sites(), MAX_APS)
        logger.info("Validated %s: %d APs, %d errors, %d warnings",
                    file.filename, result["summary"]["aps"],
                    result["summary"]["errors"], result["summary"]["warnings"])
        return result

    @app.post("/api/import/apply")
    async def import_apply(file: UploadFile = File(...)):
        headers, rows = await read_upload(file)
        validation = validate_import(headers, rows, known_sites(), MAX_APS)
        if not validation["can_import"]:
            raise HTTPException(status_code=409, detail={"message": "Validation failed", "validation": validation})
        result = apply_import(app.state.controller, rows, logger)
        return {"validation": validation["summary"], **result}

    @app.get("/api/settings")
    def get_settings():
        current = app.state.settings
        return {"url": current.url, "user": current.user, "verify_tls": current.verify_tls,
                "password_set": bool(current.password), "mode": app.state.mode}

    @app.put("/api/settings")
    def put_settings(body: Settings):
        app.state.settings = body
        if app.state.mode == "xiqc":
            old = app.state.controller
            app.state.controller = app.state.connector_factory(body)
            if hasattr(old, "close"):
                old.close()
        logger.info("Settings saved for %s (password kept in memory only)", body.url)
        return get_settings()

    @app.post("/api/settings/test")
    def test_settings():
        return app.state.controller.test_connection()

    @app.get("/api/logs")
    def get_logs(lines: int = Query(200, ge=1, le=5000)):
        return {"lines": lines, "entries": buffer.tail(lines)}

    @app.post("/api/logs/clear")
    def clear_logs():
        buffer.clear()
        return {"cleared": True}

    return app


app = create_app()
