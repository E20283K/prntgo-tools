"""FastAPI Backend & Web UI Server for PrintHub."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import mimetypes
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.auth import (
    clear_session_cookie,
    is_auth_enabled,
    require_auth,
    set_session_cookie,
    verify_password,
    verify_session_token,
)
from app.config import JOB_CLEANUP_INTERVAL_MINUTES, SESSION_COOKIE_NAME, VECTORCRAFT_WEB_DIR
from app.corel_converter import (
    COREL_VERSIONS,
    DEFAULT_COREL_VERSION,
    build_cdr_bundle_zip,
    build_standalone_converter_zip,
)
from app.jobs import cleanup_old_jobs, delete_job, get_job_output_file, list_recent_jobs
from app import telegram_bridge
from app.services import (
    bleed_dieline_service,
    claude_design_service,
    claude_terminal_service,
    color_studio_service,
    extractor_service,
    folder_service,
    label_imp_service,
    pdf_prep_service,
    print_imp_service,
    proof_service,
    resizer_service,
    sela_service,
    vdp_service,
)

# Ensure WebAssembly & Font MIME types are registered for VectorCraft Web
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/ttf", ".ttf")

logger = logging.getLogger("printhub.api")
STATIC_DIR = Path(__file__).resolve().parent / "static"
VECTORCRAFT_WEB_DIR.mkdir(parents=True, exist_ok=True)


async def _periodic_job_cleanup() -> None:
    interval_sec = max(60, JOB_CLEANUP_INTERVAL_MINUTES * 60)
    while True:
        try:
            claude_terminal_service.PTY_MANAGER.check_idle_cleanup()
            removed = await asyncio.to_thread(cleanup_old_jobs)
            await asyncio.to_thread(telegram_bridge.cleanup_old_bridge_files)
            if removed > 0:
                logger.info("Avto-tozalash: %d ta eski job papkasi o'chirildi.", removed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Avto-tozalashda xato: %s", exc)
        await asyncio.sleep(interval_sec)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    claude_design_service.start_background_tools_bootstrap()
    task = asyncio.create_task(_periodic_job_cleanup())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="PrintHub — Poligrafiya & Etiketka Platformasi",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

if VECTORCRAFT_WEB_DIR.is_dir():
    app.mount("/vectorcraft", StaticFiles(directory=str(VECTORCRAFT_WEB_DIR), html=True), name="vectorcraft")


# ---------------------------------------------------------------------------
# Health & Root Web UI
# ---------------------------------------------------------------------------
@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    idx = STATIC_DIR / "index.html"
    if not idx.is_file():
        return HTMLResponse("<h1>PrintHub API ishlamoqda</h1>")
    return HTMLResponse(idx.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Authentication (PIN / Password)
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    password: str


@app.get("/api/auth/status")
def auth_status(request: Request) -> Dict[str, bool]:
    enabled = is_auth_enabled()
    token = request.cookies.get(SESSION_COOKIE_NAME)
    authenticated = (not enabled) or verify_session_token(token)
    return {"auth_enabled": enabled, "authenticated": authenticated}


@app.post("/api/auth/login")
def auth_login(body: LoginRequest, response: Response) -> Dict[str, Any]:
    if not verify_password(body.password):
        raise HTTPException(status_code=401, detail="Parol yoki PIN noto'g'ri.")
    set_session_cookie(response)
    return {"ok": True}


@app.post("/api/auth/logout")
def auth_logout(response: Response) -> Dict[str, Any]:
    clear_session_cookie(response)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Shared Job File Download / Preview & Universal PDF-to-PNG Renderer
# ---------------------------------------------------------------------------
def _render_pdf_bytes_to_png_response(
    pdf_bytes: bytes,
    filename: str = "document.pdf",
    page: int = 0,
    dpi: int = 180,
) -> Response:
    import fitz

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        total_pages = doc.page_count
        if total_pages < 1:
            raise ValueError("PDF sahifalari topilmadi.")
        idx = max(0, min(page, total_pages - 1))
        pix = doc[idx].get_pixmap(dpi=dpi, alpha=False)
        png_bytes = pix.tobytes("png")
    finally:
        doc.close()

    safe_stem = Path(filename).stem
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            # filename* keeps non-Latin names (HTTP headers are Latin-1 only)
            "Content-Disposition": f"inline; filename*=utf-8''{quote(safe_stem)}_p{idx + 1}.png",
            "X-Page-Count": str(total_pages),
            "X-Page-Index": str(idx),
            "Access-Control-Expose-Headers": "X-Page-Count, X-Page-Index",
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/pdf/render-page", dependencies=[Depends(require_auth)])
async def render_pdf_page_endpoint(
    file: UploadFile = File(...),
    page: int = Query(0, ge=0),
    dpi: int = Query(180, ge=72, le=300),
) -> Response:
    try:
        raw = await file.read()
        return await asyncio.to_thread(
            _render_pdf_bytes_to_png_response,
            raw,
            file.filename or "preview.pdf",
            page,
            dpi,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/jobs/recent", dependencies=[Depends(require_auth)])
def get_recent_jobs(limit: int = Query(30, ge=1, le=100)) -> Dict[str, Any]:
    return {"jobs": list_recent_jobs(limit=limit)}


@app.delete("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
def remove_job(job_id: str) -> Dict[str, Any]:
    try:
        delete_job(job_id)
        return {"deleted": job_id}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/jobs/{job_id}/files/{filename}", dependencies=[Depends(require_auth)])
def download_job_file(
    job_id: str,
    filename: str,
    inline: bool = Query(False),
    format: Optional[str] = Query(None),
    page: int = Query(0, ge=0),
    dpi: int = Query(180, ge=72, le=300),
) -> Response:
    try:
        path = get_job_output_file(job_id, filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    ext = path.suffix.lower()
    if format and format.lower() == "png" and ext == ".pdf":
        try:
            return _render_pdf_bytes_to_png_response(path.read_bytes(), path.name, page=page, dpi=dpi)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    media_map = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".svg": "image/svg+xml",
        ".eps": "application/postscript",
        ".zip": "application/zip",
        ".vectorcraft": "application/octet-stream",
    }
    media_type = media_map.get(ext, "application/octet-stream")
    if inline or ext == ".png":
        return FileResponse(
            str(path), media_type=media_type, filename=path.name, content_disposition_type="inline"
        )
    return FileResponse(str(path), media_type=media_type, filename=path.name)


# ---------------------------------------------------------------------------
# CorelDRAW (.cdr) Auto-Converter & Bundle Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/corel/versions", dependencies=[Depends(require_auth)])
def corel_versions() -> Dict[str, Any]:
    return {
        "default_version": DEFAULT_COREL_VERSION,
        "versions": COREL_VERSIONS,
    }


@app.get("/api/jobs/{job_id}/cdr-bundle", dependencies=[Depends(require_auth)])
def download_job_cdr_bundle(
    job_id: str,
    filename: Optional[str] = Query(None),
    version: int = Query(DEFAULT_COREL_VERSION, ge=12, le=26),
    ask: bool = Query(False),
) -> Response:
    try:
        zip_bytes, zip_name = build_cdr_bundle_zip(
            job_id=job_id,
            filename=filename,
            target_version=version,
            ask_version=ask,
            keep_open_in_corel=True,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


@app.get("/api/corel/standalone-converter", dependencies=[Depends(require_auth)])
def download_standalone_cdr_converter(
    version: int = Query(DEFAULT_COREL_VERSION, ge=12, le=26),
    ask: bool = Query(False),
) -> Response:
    zip_bytes, zip_name = build_standalone_converter_zip(
        target_version=version,
        ask_version=ask,
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


# ---------------------------------------------------------------------------
# Telegram Bot Bridge (Web -> Telegram Delivery & Recipients)
# ---------------------------------------------------------------------------
class TelegramSendJobRequest(BaseModel):
    job_id: str
    chat_id: int
    filenames: Optional[List[str]] = None
    note: str = ""
    include_cdr: bool = False
    cdr_version: int = DEFAULT_COREL_VERSION
    title: str = ""


class TelegramSendTerminalRequest(BaseModel):
    filename: str
    chat_id: int
    note: str = ""
    include_cdr: bool = False
    cdr_version: int = DEFAULT_COREL_VERSION


def _parse_optional_chat_id(raw: Optional[str]) -> Optional[int]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.lstrip("-").isdigit():
        return int(s)
    raise ValueError("Noto'g'ri Telegram chat_id qiymati.")


@app.get("/api/telegram/status", dependencies=[Depends(require_auth)])
def telegram_bridge_status() -> Dict[str, Any]:
    st = telegram_bridge.get_bot_status()
    return {
        **st,
        "recipients": telegram_bridge.list_recipients(),
    }


@app.post("/api/telegram/link-token", dependencies=[Depends(require_auth)])
def telegram_create_link_token() -> Dict[str, Any]:
    return telegram_bridge.create_link_token()


@app.get("/api/telegram/link-token/{token}", dependencies=[Depends(require_auth)])
def telegram_check_link_token(token: str) -> Dict[str, Any]:
    return telegram_bridge.check_link_token(token)


@app.post("/api/telegram/send-job", dependencies=[Depends(require_auth)])
def telegram_send_job(body: TelegramSendJobRequest) -> Dict[str, Any]:
    try:
        return telegram_bridge.enqueue_job_delivery(
            job_id=body.job_id,
            chat_id=body.chat_id,
            filenames=body.filenames,
            note=body.note,
            include_cdr=body.include_cdr,
            cdr_version=body.cdr_version,
            source="web_manual",
            title=body.title,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/telegram/send-terminal-output", dependencies=[Depends(require_auth)])
async def telegram_send_terminal_output(body: TelegramSendTerminalRequest) -> Dict[str, Any]:
    try:
        if not telegram_bridge.is_valid_recipient(body.chat_id):
            raise ValueError(
                "Tanlangan Telegram qabul qiluvchi topilmadi. Avval botga /start yuboring."
            )
        promoted = await asyncio.to_thread(
            claude_design_service.promote_terminal_output_to_job,
            body.filename,
        )
        return telegram_bridge.enqueue_job_delivery(
            job_id=promoted["job_id"],
            chat_id=body.chat_id,
            note=body.note,
            include_cdr=body.include_cdr,
            cdr_version=body.cdr_version,
            source="web_manual",
            title="AI Terminal",
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/telegram/deliveries/{delivery_id}", dependencies=[Depends(require_auth)])
def telegram_delivery_status(delivery_id: str) -> Dict[str, Any]:
    data = telegram_bridge.get_delivery_status(delivery_id)
    if not data:
        raise HTTPException(status_code=404, detail="Yetkazish holati topilmadi.")
    return data


# ---------------------------------------------------------------------------
# 1. SELA GENERATOR ENDPOINTS
# ---------------------------------------------------------------------------
@app.get("/api/sela/config", dependencies=[Depends(require_auth)])
def sela_config() -> Dict[str, Any]:
    return {
        "templates": sela_service.list_templates(),
        "set_catalog": sela_service.list_set_catalog(),
    }


@app.post("/api/sela/template", dependencies=[Depends(require_auth)])
async def sela_upload_template(file: UploadFile = File(...)) -> Dict[str, Any]:
    try:
        raw = await file.read()
        return await asyncio.to_thread(
            sela_service.save_uploaded_template,
            file.filename or "template.pdf",
            raw,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/sela/preview", dependencies=[Depends(require_auth)])
def sela_preview(
    artikul: str = Query("SI7804050205"),
    colour: str = Query("33"),
    size: str = Query("104/ 4-5 YEARS"),
    barcode: str = Query("4620544686957"),
    template_name: Optional[str] = Query(None),
) -> Response:
    try:
        pdf_bytes = sela_service.preview_label_pdf(
            artikul=artikul,
            colour=colour,
            size=size,
            barcode=barcode,
            template_name=template_name,
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": 'inline; filename="sela_preview.pdf"'},
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/sela/set-preview/{filename}", dependencies=[Depends(require_auth)])
def sela_set_preview(
    filename: str,
    format: str = Query("pdf"),
    dpi: int = Query(150, ge=72, le=300),
) -> Response:
    try:
        safe_stem = Path(filename).stem
        if format.lower() == "png":
            png_bytes = sela_service.preview_static_set_png(filename, dpi=dpi)
            return Response(
                content=png_bytes,
                media_type="image/png",
                headers={
                    "Content-Disposition": f'inline; filename="{safe_stem}.png"',
                    "Cache-Control": "private, max-age=86400",
                },
            )
        pdf_bytes = sela_service.preview_static_set_pdf(filename)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{safe_stem}.pdf"',
                "Cache-Control": "private, max-age=3600",
            },
        )
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/sela/generate", dependencies=[Depends(require_auth)])
async def sela_generate(
    items_json: Optional[str] = Form(None),
    template_name: Optional[str] = Form(None),
    orientation: str = Form("portrait"),
    margin_mm: float = Form(5.0),
    gap_mm: float = Form(2.0),
    general_sets_json: Optional[str] = Form(None),
    sostav_key: Optional[str] = Form(None),
    set_mode: str = Form("end"),
    csv_file: Optional[UploadFile] = File(None),
    template_file: Optional[UploadFile] = File(None),
) -> Dict[str, Any]:
    try:
        items_payload = json.loads(items_json) if items_json else None
        general_sets = json.loads(general_sets_json) if general_sets_json else []
        csv_bytes = await csv_file.read() if csv_file else None
        tpl_bytes = await template_file.read() if template_file else None

        return await asyncio.to_thread(
            sela_service.generate_sela_job,
            items_payload=items_payload,
            csv_bytes=csv_bytes,
            csv_filename=csv_file.filename if csv_file else None,
            template_name=template_name or None,
            template_bytes=tpl_bytes,
            template_upload_name=template_file.filename if template_file else None,
            orientation=orientation,
            margin_mm=margin_mm,
            gap_mm=gap_mm,
            general_sets=general_sets,
            sostav_key=sostav_key or None,
            set_mode=set_mode,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 2. LABEL IMPOSITION (FLEXO / GEAR) ENDPOINTS
# ---------------------------------------------------------------------------
class GearToggleRequest(BaseModel):
    available: bool


class GearUpsertRequest(BaseModel):
    gear: int
    pitch_diameter: float
    plate_thickness: float = 1.7
    cylinder_diameter: float
    film_length: float
    printing_length: float
    available: bool = True


@app.get("/api/label-imp/gears", dependencies=[Depends(require_auth)])
def label_imp_gears() -> Dict[str, Any]:
    return label_imp_service.list_gears()


@app.post("/api/label-imp/gears", dependencies=[Depends(require_auth)])
def label_imp_upsert_gear(body: GearUpsertRequest) -> Dict[str, Any]:
    try:
        return label_imp_service.upsert_gear(body.model_dump())
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/api/label-imp/gears/{gear_num}", dependencies=[Depends(require_auth)])
def label_imp_toggle_gear(gear_num: int, body: GearToggleRequest) -> Dict[str, Any]:
    try:
        return label_imp_service.toggle_gear(gear_num, body.available)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.delete("/api/label-imp/gears/{gear_num}", dependencies=[Depends(require_auth)])
def label_imp_delete_gear(gear_num: int) -> Dict[str, Any]:
    try:
        return label_imp_service.delete_gear(gear_num)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/label-imp/inspect", dependencies=[Depends(require_auth)])
async def label_imp_inspect(
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
    rotation_mode: str = Form("auto"),
    custom_gear: Optional[str] = Form(None),
    custom_copies: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        if file and file.filename:
            uploaded.append((file.filename, await file.read()))
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))

        gear_val = int(custom_gear) if (custom_gear and custom_gear.strip().isdigit()) else None
        copies_val = int(custom_copies) if (custom_copies and custom_copies.strip().isdigit()) else None
        handoff_names = json.loads(from_filenames_json) if (from_filenames_json and from_filenames_json.strip()) else None

        return await asyncio.to_thread(
            label_imp_service.inspect_pdf_sources,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            from_filenames=handoff_names,
            rotation_mode=rotation_mode,
            custom_gear=gear_val,
            custom_copies=copies_val,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/label-imp/preview", dependencies=[Depends(require_auth)])
async def label_imp_preview(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
    custom_gear: Optional[str] = Form(None),
    custom_copies: Optional[str] = Form(None),
    rotation_mode: str = Form("auto"),
    combine_same_gear: bool = Form(True),
    separate_by_file: bool = Form(False),
    separate_colors: bool = Form(True),
    color_output_mode: str = Form("side_by_side"),
    remove_outer_border: bool = Form(True),
    regmark_enabled: bool = Form(True),
    regmark_stroke_mm: float = Form(0.2),
    regmark_tick_mm: float = Form(0.7),
    regmark_custom_width_mm: Optional[str] = Form(None),
    column_gap_mm: float = Form(5.0),
    max_cylinder_width_mm: float = Form(0.0),
    design_index: Optional[str] = Form(None),
    selected_indices_json: Optional[str] = Form(None),
    convert_to_curves: bool = Form(False),
    fix_hairlines: bool = Form(False),
    min_line_mm: float = Form(0.15),
    strip_redundant_clips: bool = Form(False),
) -> Response:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))

        gear_val = int(custom_gear) if (custom_gear and custom_gear.strip().isdigit()) else None
        copies_val = int(custom_copies) if (custom_copies and custom_copies.strip().isdigit()) else None
        rm_w = float(regmark_custom_width_mm) if (regmark_custom_width_mm and regmark_custom_width_mm.strip()) else None
        d_idx = int(design_index) if (design_index is not None and design_index.strip().isdigit()) else None
        sel_indices = [int(x) for x in json.loads(selected_indices_json)] if (selected_indices_json and selected_indices_json.strip()) else None
        handoff_names = json.loads(from_filenames_json) if (from_filenames_json and from_filenames_json.strip()) else None

        pdf_bytes, page_count = await asyncio.to_thread(
            label_imp_service.preview_label_imposition_pdf,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            from_filenames=handoff_names,
            custom_gear=gear_val,
            custom_copies=copies_val,
            rotation_mode=rotation_mode,
            combine_same_gear=combine_same_gear,
            separate_by_file=separate_by_file,
            separate_colors=separate_colors,
            color_output_mode=color_output_mode,
            remove_outer_border=remove_outer_border,
            regmark_enabled=regmark_enabled,
            regmark_stroke_mm=regmark_stroke_mm,
            regmark_tick_mm=regmark_tick_mm,
            regmark_custom_width_mm=rm_w,
            column_gap_mm=column_gap_mm,
            max_cylinder_width_mm=max_cylinder_width_mm,
            design_index=d_idx,
            selected_indices=sel_indices,
            convert_to_curves=convert_to_curves,
            fix_hairlines=fix_hairlines,
            min_line_mm=min_line_mm,
            strip_redundant_clips=strip_redundant_clips,
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="label_imp_preview.pdf"',
                "X-Preview-Pages": str(page_count),
            },
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/label-imp/run", dependencies=[Depends(require_auth)])
async def label_imp_run(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
    custom_gear: Optional[str] = Form(None),
    custom_copies: Optional[str] = Form(None),
    rotation_mode: str = Form("auto"),
    combine_same_gear: bool = Form(True),
    separate_by_file: bool = Form(False),
    separate_colors: bool = Form(True),
    color_output_mode: str = Form("side_by_side"),
    remove_outer_border: bool = Form(True),
    regmark_enabled: bool = Form(True),
    regmark_stroke_mm: float = Form(0.2),
    regmark_tick_mm: float = Form(0.7),
    regmark_custom_width_mm: Optional[str] = Form(None),
    column_gap_mm: float = Form(5.0),
    max_cylinder_width_mm: float = Form(0.0),
    export_svg: bool = Form(False),
    export_eps: bool = Form(False),
    selected_indices_json: Optional[str] = Form(None),
    convert_to_curves: bool = Form(False),
    fix_hairlines: bool = Form(False),
    min_line_mm: float = Form(0.15),
    strip_redundant_clips: bool = Form(False),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))

        gear_val = int(custom_gear) if (custom_gear and custom_gear.strip().isdigit()) else None
        copies_val = int(custom_copies) if (custom_copies and custom_copies.strip().isdigit()) else None
        rm_w = float(regmark_custom_width_mm) if (regmark_custom_width_mm and regmark_custom_width_mm.strip()) else None
        sel_indices = [int(x) for x in json.loads(selected_indices_json)] if (selected_indices_json and selected_indices_json.strip()) else None
        handoff_names = json.loads(from_filenames_json) if (from_filenames_json and from_filenames_json.strip()) else None

        return await asyncio.to_thread(
            label_imp_service.run_label_imposition_job,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            from_filenames=handoff_names,
            custom_gear=gear_val,
            custom_copies=copies_val,
            rotation_mode=rotation_mode,
            combine_same_gear=combine_same_gear,
            separate_by_file=separate_by_file,
            separate_colors=separate_colors,
            color_output_mode=color_output_mode,
            remove_outer_border=remove_outer_border,
            regmark_enabled=regmark_enabled,
            regmark_stroke_mm=regmark_stroke_mm,
            regmark_tick_mm=regmark_tick_mm,
            regmark_custom_width_mm=rm_w,
            column_gap_mm=column_gap_mm,
            max_cylinder_width_mm=max_cylinder_width_mm,
            export_svg=export_svg,
            export_eps=export_eps,
            selected_indices=sel_indices,
            convert_to_curves=convert_to_curves,
            fix_hairlines=fix_hairlines,
            min_line_mm=min_line_mm,
            strip_redundant_clips=strip_redundant_clips,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/label-imp/run/start", dependencies=[Depends(require_auth)])
async def label_imp_run_start(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
    custom_gear: Optional[str] = Form(None),
    custom_copies: Optional[str] = Form(None),
    rotation_mode: str = Form("auto"),
    combine_same_gear: bool = Form(True),
    separate_by_file: bool = Form(False),
    separate_colors: bool = Form(True),
    color_output_mode: str = Form("side_by_side"),
    remove_outer_border: bool = Form(True),
    regmark_enabled: bool = Form(True),
    regmark_stroke_mm: float = Form(0.2),
    regmark_tick_mm: float = Form(0.7),
    regmark_custom_width_mm: Optional[str] = Form(None),
    column_gap_mm: float = Form(5.0),
    max_cylinder_width_mm: float = Form(0.0),
    export_svg: bool = Form(False),
    export_eps: bool = Form(False),
    selected_indices_json: Optional[str] = Form(None),
    convert_to_curves: bool = Form(False),
    fix_hairlines: bool = Form(False),
    min_line_mm: float = Form(0.15),
    strip_redundant_clips: bool = Form(False),
    notify_telegram_chat_id: Optional[str] = Form(None),
    notify_note: str = Form(""),
) -> Dict[str, Any]:
    """Start label imposition in background; poll /api/label-imp/runs/{run_id} for live progress."""
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))

        gear_val = int(custom_gear) if (custom_gear and custom_gear.strip().isdigit()) else None
        copies_val = int(custom_copies) if (custom_copies and custom_copies.strip().isdigit()) else None
        rm_w = float(regmark_custom_width_mm) if (regmark_custom_width_mm and regmark_custom_width_mm.strip()) else None
        sel_indices = [int(x) for x in json.loads(selected_indices_json)] if (selected_indices_json and selected_indices_json.strip()) else None
        handoff_names = json.loads(from_filenames_json) if (from_filenames_json and from_filenames_json.strip()) else None
        tg_chat_id = _parse_optional_chat_id(notify_telegram_chat_id)

        return label_imp_service.start_label_imposition_run(
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            from_filenames=handoff_names,
            custom_gear=gear_val,
            custom_copies=copies_val,
            rotation_mode=rotation_mode,
            combine_same_gear=combine_same_gear,
            separate_by_file=separate_by_file,
            separate_colors=separate_colors,
            color_output_mode=color_output_mode,
            remove_outer_border=remove_outer_border,
            regmark_enabled=regmark_enabled,
            regmark_stroke_mm=regmark_stroke_mm,
            regmark_tick_mm=regmark_tick_mm,
            regmark_custom_width_mm=rm_w,
            column_gap_mm=column_gap_mm,
            max_cylinder_width_mm=max_cylinder_width_mm,
            export_svg=export_svg,
            export_eps=export_eps,
            selected_indices=sel_indices,
            convert_to_curves=convert_to_curves,
            fix_hairlines=fix_hairlines,
            min_line_mm=min_line_mm,
            strip_redundant_clips=strip_redundant_clips,
            notify_telegram_chat_id=tg_chat_id,
            notify_note=notify_note,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/label-imp/runs/{run_id}", dependencies=[Depends(require_auth)])
def label_imp_run_status(run_id: str) -> Dict[str, Any]:
    try:
        return label_imp_service.get_label_imposition_run(run_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'\""))


# ---------------------------------------------------------------------------
# 3. PRINT IMPOSITION (OFFSET / DIGITAL SHEET) ENDPOINTS
# ---------------------------------------------------------------------------
@app.get("/api/print-imp/presets", dependencies=[Depends(require_auth)])
def print_imp_presets() -> Dict[str, Any]:
    return {
        "presets": print_imp_service.PRESETS,
        "ghostscript": print_imp_service.get_ghostscript_info(),
    }


@app.post("/api/print-imp/preflight", dependencies=[Depends(require_auth)])
async def print_imp_preflight(
    front_files: Optional[List[UploadFile]] = File(None),
    dieline_file: Optional[UploadFile] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_front_filenames_json: Optional[str] = Form(None),
    from_dieline_filename: Optional[str] = Form(None),
    trim_w_mm: Optional[str] = Form(None),
    trim_h_mm: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        fronts: List[tuple[str, bytes]] = []
        if from_job_id and from_front_filenames_json:
            fnames = json.loads(from_front_filenames_json)
            for fn in fnames:
                p = get_job_output_file(from_job_id, fn)
                fronts.append((p.name, p.read_bytes()))
        for f in (front_files or []):
            if f.filename:
                fronts.append((f.filename, await f.read()))
        if not fronts:
            raise ValueError("Kamida bitta Oldi (Front) PDF fayl tanlang.")

        dieline = None
        if dieline_file and dieline_file.filename:
            dieline = (dieline_file.filename, await dieline_file.read())
        elif from_job_id and from_dieline_filename:
            dp = get_job_output_file(from_job_id, from_dieline_filename)
            dieline = (dp.name, dp.read_bytes())

        expected = None
        if trim_w_mm and trim_h_mm and trim_w_mm.strip() and trim_h_mm.strip():
            expected = (float(trim_w_mm), float(trim_h_mm))
        return await asyncio.to_thread(
            print_imp_service.run_preflight_analysis, fronts, dieline, expected
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/print-imp/run", dependencies=[Depends(require_auth)])
async def print_imp_run(
    front_files: Optional[List[UploadFile]] = File(None),
    back_file: Optional[UploadFile] = File(None),
    dieline_file: Optional[UploadFile] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_front_filenames_json: Optional[str] = Form(None),
    from_dieline_filename: Optional[str] = Form(None),
    sheet_w_mm: float = Form(500.0),
    sheet_h_mm: float = Form(350.0),
    trim_w_mm: Optional[str] = Form(None),
    trim_h_mm: Optional[str] = Form(None),
    bleed_mm: float = Form(1.5),
    inner_bleed_mm: float = Form(1.5),
    outer_bleed_mm: float = Form(3.0),
    gutter_mm: float = Form(3.0),
    gripper_mm: float = Form(15.0),
    crop_gap_mm: float = Form(1.0),
    mode: str = Form("single"),
    style: str = Form("offset_standard"),
    category: str = Form("guillotine"),
    cut_style: str = Form("double"),
    alignment: str = Form("center"),
    order_number: str = Form("№1001"),
    job_name: Optional[str] = Form(None),
    order_quantity: int = Form(1000),
    waste_sheets: int = Form(0),
    separate_files: bool = Form(False),
    multi_mode: str = Form("pages"),
    quantities_csv: Optional[str] = Form(None),
    strategy: str = Form("smart"),
    max_overprint_pct: float = Form(10.0),
    fill_dir: str = Form("col"),
    convert_to_curves: bool = Form(False),
    force_pure_black_k100: bool = Form(False),
    fix_hairlines: bool = Form(False),
    min_line_mm: float = Form(0.15),
    strip_redundant_clips: bool = Form(False),
) -> Dict[str, Any]:
    try:
        fronts: List[tuple[str, bytes]] = []
        if from_job_id and from_front_filenames_json:
            fnames = json.loads(from_front_filenames_json)
            for fn in fnames:
                p = get_job_output_file(from_job_id, fn)
                fronts.append((p.name, p.read_bytes()))
        for f in (front_files or []):
            if f.filename:
                fronts.append((f.filename, await f.read()))
        if not fronts:
            raise ValueError("Kamida bitta Oldi (Front) PDF fayl tanlang.")

        back = (back_file.filename or "back.pdf", await back_file.read()) if (back_file and back_file.filename) else None
        dieline = None
        if dieline_file and dieline_file.filename:
            dieline = (dieline_file.filename, await dieline_file.read())
        elif from_job_id and from_dieline_filename:
            dp = get_job_output_file(from_job_id, from_dieline_filename)
            dieline = (dp.name, dp.read_bytes())

        tw = float(trim_w_mm) if (trim_w_mm and trim_w_mm.strip()) else None
        th = float(trim_h_mm) if (trim_h_mm and trim_h_mm.strip()) else None
        qtys = None
        if quantities_csv and quantities_csv.strip():
            qtys = [int(x.strip()) for x in quantities_csv.split(",") if x.strip().isdigit()]

        return await asyncio.to_thread(
            print_imp_service.run_print_imposition_job,
            front_files=fronts,
            back_file=back,
            dieline_file=dieline,
            sheet_w_mm=sheet_w_mm,
            sheet_h_mm=sheet_h_mm,
            trim_w_mm=tw,
            trim_h_mm=th,
            bleed_mm=bleed_mm,
            inner_bleed_mm=inner_bleed_mm,
            outer_bleed_mm=outer_bleed_mm,
            gutter_mm=gutter_mm,
            gripper_mm=gripper_mm,
            crop_gap_mm=crop_gap_mm,
            mode=mode,
            style=style,
            category=category,
            cut_style=cut_style,
            alignment=alignment,
            order_number=order_number,
            job_name=job_name or None,
            order_quantity=order_quantity,
            waste_sheets=waste_sheets,
            separate_files=separate_files,
            multi_mode=multi_mode,
            quantities=qtys,
            strategy=strategy,
            max_overprint_pct=max_overprint_pct,
            fill_dir=fill_dir,
            convert_to_curves=convert_to_curves,
            force_pure_black_k100=force_pure_black_k100,
            fix_hairlines=fix_hairlines,
            min_line_mm=min_line_mm,
            strip_redundant_clips=strip_redundant_clips,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4. DESIGN & DIELINE EXTRACTOR ENDPOINTS
# ---------------------------------------------------------------------------
class ExtractorSearchSizeRequest(BaseModel):
    source_job_id: str
    width_mm: float
    height_mm: float
    tolerance_mm: float = 3.0
    page_index: Optional[int] = None


class ExtractorRunRequest(BaseModel):
    source_job_id: str
    items: List[Dict[str, Any]]
    remove_border: bool = False
    remove_hole: bool = False
    bleed_mm: float = 0.0
    rotation_deg: int = 0


@app.post("/api/extractor/inspect", dependencies=[Depends(require_auth)])
async def extractor_inspect(
    file: Optional[UploadFile] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    target_w_mm: Optional[str] = Form(None),
    target_h_mm: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        raw = await file.read() if (file and file.filename) else None
        tw = float(target_w_mm) if (target_w_mm and target_w_mm.strip()) else None
        th = float(target_h_mm) if (target_h_mm and target_h_mm.strip()) else None
        return await asyncio.to_thread(
            extractor_service.inspect_pdf_for_extraction,
            filename=(file.filename if file and file.filename else None),
            raw_bytes=raw,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            target_w_mm=tw,
            target_h_mm=th,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/extractor/search-size", dependencies=[Depends(require_auth)])
async def extractor_search_size(body: ExtractorSearchSizeRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            extractor_service.search_pdf_by_dimensions,
            source_job_id=body.source_job_id,
            width_mm=body.width_mm,
            height_mm=body.height_mm,
            tolerance_mm=body.tolerance_mm,
            page_index=body.page_index,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/extractor/run", dependencies=[Depends(require_auth)])
async def extractor_run(body: ExtractorRunRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            extractor_service.run_extraction_job,
            source_job_id=body.source_job_id,
            items=body.items,
            remove_border=body.remove_border,
            remove_hole=body.remove_hole,
            bleed_mm=body.bleed_mm,
            rotation_deg=body.rotation_deg,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4B. LABEL FRAME RESIZER & SEWING ALLOWANCE ENDPOINTS
# ---------------------------------------------------------------------------
class ResizerRunRequest(BaseModel):
    source_job_id: str
    items: List[Dict[str, Any]]
    mode: str = "exact"
    target_w_mm: Optional[float] = None
    target_h_mm: Optional[float] = None
    delta_w_mm: float = 0.0
    delta_h_mm: float = 0.0
    anchor: str = "bottom-center"
    border_mode: str = "auto"
    border_width_mm: Optional[float] = None
    extend_background: bool = True
    stitch_mark_enabled: bool = False
    stitch_mark_style: str = "dashed"


@app.post("/api/resizer/inspect", dependencies=[Depends(require_auth)])
async def resizer_inspect(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))
        handoff_names = json.loads(from_filenames_json) if from_filenames_json else None
        return await asyncio.to_thread(
            resizer_service.inspect_pdfs_for_resize,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filenames=handoff_names,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/resizer/run", dependencies=[Depends(require_auth)])
async def resizer_run(body: ResizerRunRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            resizer_service.run_resize_job,
            source_job_id=body.source_job_id,
            items=body.items,
            mode=body.mode,
            target_w_mm=body.target_w_mm,
            target_h_mm=body.target_h_mm,
            delta_w_mm=body.delta_w_mm,
            delta_h_mm=body.delta_h_mm,
            anchor=body.anchor,
            border_mode=body.border_mode,
            border_width_mm=body.border_width_mm,
            extend_background=body.extend_background,
            stitch_mark_enabled=body.stitch_mark_enabled,
            stitch_mark_style=body.stitch_mark_style,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4C. FOLDED LABEL BUILDER (1A — BUKLAMA ETIKETKA) ENDPOINTS
# ---------------------------------------------------------------------------
class FolderRunRequest(BaseModel):
    source_job_id: str
    pairs: List[Dict[str, Any]]
    preset: str = "vertical-bottom-fold"
    sew_start_mm: float = 10.0
    sew_end_mm: float = 10.0
    fold_gap_mm: float = 0.0
    front_rotation: Optional[int] = None
    back_rotation: Optional[int] = None
    end_fold_axis: str = "horizontal"
    strip_inner_borders: bool = True
    border_mode: str = "auto"
    border_width_mm: Optional[float] = None
    extend_background: bool = True
    fold_mark_style: str = "dashed"
    sew_mark_style: str = "none"


@app.post("/api/folder/inspect", dependencies=[Depends(require_auth)])
async def folder_inspect(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))
        handoff_names = json.loads(from_filenames_json) if from_filenames_json else None
        return await asyncio.to_thread(
            folder_service.inspect_pdfs_for_fold,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filenames=handoff_names,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/folder/run", dependencies=[Depends(require_auth)])
async def folder_run(body: FolderRunRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            folder_service.run_fold_job,
            source_job_id=body.source_job_id,
            pairs=body.pairs,
            preset=body.preset,
            sew_start_mm=body.sew_start_mm,
            sew_end_mm=body.sew_end_mm,
            fold_gap_mm=body.fold_gap_mm,
            front_rotation=body.front_rotation,
            back_rotation=body.back_rotation,
            end_fold_axis=body.end_fold_axis,
            strip_inner_borders=body.strip_inner_borders,
            border_mode=body.border_mode,
            border_width_mm=body.border_width_mm,
            extend_background=body.extend_background,
            fold_mark_style=body.fold_mark_style,
            sew_mark_style=body.sew_mark_style,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4D. PDF USTASI (1B PAGE ORGANIZER & 1C PREPRESS FIXER) ENDPOINTS
# ---------------------------------------------------------------------------
class PdfPrepOrganizeRequest(BaseModel):
    source_job_id: str
    items: List[Dict[str, Any]]
    output_mode: str = "merged"
    output_name: Optional[str] = None


class PdfPrepFixRequest(BaseModel):
    source_job_id: str
    file_indices: Optional[List[int]] = None
    convert_to_curves: bool = True
    color_mode: str = "keep"
    preserve_spot_colors: bool = True
    force_pure_black_k100: bool = True
    black_overprint: bool = False
    fix_hairlines: bool = True
    min_line_mm: float = 0.15
    strip_redundant_clips: bool = True
    notify_telegram_chat_id: Optional[int] = None
    notify_note: str = ""


@app.post("/api/pdf-prep/inspect", dependencies=[Depends(require_auth)])
async def pdf_prep_inspect(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))
        handoff_names = json.loads(from_filenames_json) if from_filenames_json else None
        return await asyncio.to_thread(
            pdf_prep_service.inspect_pdfs_for_prep,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filenames=handoff_names,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/pdf-prep/organize", dependencies=[Depends(require_auth)])
async def pdf_prep_organize(body: PdfPrepOrganizeRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            pdf_prep_service.run_organize_job,
            source_job_id=body.source_job_id,
            items=body.items,
            output_mode=body.output_mode,
            output_name=body.output_name,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/pdf-prep/fix", dependencies=[Depends(require_auth)])
async def pdf_prep_fix(body: PdfPrepFixRequest) -> Dict[str, Any]:
    if body.notify_telegram_chat_id is not None and not telegram_bridge.is_valid_recipient(body.notify_telegram_chat_id):
        raise HTTPException(
            status_code=400,
            detail="Tanlangan Telegram qabul qiluvchi topilmadi. Avval botga /start yuboring.",
        )
    try:
        res = await asyncio.to_thread(
            pdf_prep_service.run_fix_job,
            source_job_id=body.source_job_id,
            file_indices=body.file_indices,
            convert_to_curves=body.convert_to_curves,
            color_mode=body.color_mode,
            preserve_spot_colors=body.preserve_spot_colors,
            force_pure_black_k100=body.force_pure_black_k100,
            black_overprint=body.black_overprint,
            fix_hairlines=body.fix_hairlines,
            min_line_mm=body.min_line_mm,
            strip_redundant_clips=body.strip_redundant_clips,
        )
        if body.notify_telegram_chat_id is not None and res.get("job_id"):
            delivery = telegram_bridge.enqueue_job_delivery(
                res["job_id"],
                body.notify_telegram_chat_id,
                note=body.notify_note,
                source="web_async",
                title="PDF Ustasi (Krivoy)",
            )
            res["telegram_delivery_id"] = delivery["delivery_id"]
        return res
    except Exception as e:
        if body.notify_telegram_chat_id is not None:
            telegram_bridge.enqueue_error_notice(
                body.notify_telegram_chat_id,
                title="PDF Ustasi (Krivoy)",
                error=str(e),
                note=body.notify_note,
                source="web_async",
            )
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4E. UNIVERSAL VDP (1D — SIZES, ARTICLES, BARCODES, QR, DATAMATRIX) ENDPOINTS
# ---------------------------------------------------------------------------
class VdpSampleXlsxRequest(BaseModel):
    columns: List[str] = ["SIZE", "ART", "EAN13", "QTY"]


class VdpPreviewRowRequest(BaseModel):
    source_job_id: str
    fields: List[Dict[str, Any]]
    row: Dict[str, Any]
    row_index: int = 0
    page_index: Optional[int] = None


class VdpRunRequest(BaseModel):
    source_job_id: str
    fields: List[Dict[str, Any]]
    rows: List[Dict[str, Any]]
    page_index: Optional[int] = None
    output_mode: str = "unique"
    qty_column: Optional[str] = None
    name_column: Optional[str] = None
    convert_to_curves: bool = False
    notify_telegram_chat_id: Optional[int] = None
    notify_note: str = ""


@app.get("/api/vdp/fonts", dependencies=[Depends(require_auth)])
def vdp_list_fonts() -> Dict[str, Any]:
    return {"fonts": vdp_service.get_vdp_fonts()}


@app.post("/api/vdp/fonts/upload", dependencies=[Depends(require_auth)])
async def vdp_upload_font(file: UploadFile = File(...)) -> Dict[str, Any]:
    try:
        raw = await file.read()
        return await asyncio.to_thread(vdp_service.upload_vdp_font, file.filename or "font.ttf", raw)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vdp/inspect-template", dependencies=[Depends(require_auth)])
async def vdp_inspect_template(
    file: Optional[UploadFile] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    page_index: int = Form(0),
) -> Dict[str, Any]:
    try:
        uploaded = None
        if file and file.filename:
            uploaded = (file.filename, await file.read())
        return await asyncio.to_thread(
            vdp_service.inspect_template_for_vdp,
            uploaded_file=uploaded,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            page_index=page_index,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vdp/parse-data", dependencies=[Depends(require_auth)])
async def vdp_parse_data(file: UploadFile = File(...)) -> Dict[str, Any]:
    try:
        raw = await file.read()
        return await asyncio.to_thread(vdp_service.parse_vdp_data_upload, file.filename or "data.csv", raw)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vdp/export-sample-xlsx", dependencies=[Depends(require_auth)])
async def vdp_export_sample_xlsx(body: VdpSampleXlsxRequest) -> Response:
    try:
        xlsx_bytes = await asyncio.to_thread(vdp_service.export_vdp_sample_xlsx, body.columns)
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="printgoo_vdp_shablon.xlsx"'},
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vdp/preview-row", dependencies=[Depends(require_auth)])
async def vdp_preview_row(body: VdpPreviewRowRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            vdp_service.render_vdp_preview_row,
            source_job_id=body.source_job_id,
            fields=body.fields,
            row=body.row,
            row_index=body.row_index,
            page_index=body.page_index,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vdp/run", dependencies=[Depends(require_auth)])
async def vdp_run(body: VdpRunRequest) -> Dict[str, Any]:
    if body.notify_telegram_chat_id is not None and not telegram_bridge.is_valid_recipient(body.notify_telegram_chat_id):
        raise HTTPException(
            status_code=400,
            detail="Tanlangan Telegram qabul qiluvchi topilmadi. Avval botga /start yuboring.",
        )
    try:
        res = await asyncio.to_thread(
            vdp_service.run_vdp_job,
            source_job_id=body.source_job_id,
            fields=body.fields,
            rows=body.rows,
            page_index=body.page_index,
            output_mode=body.output_mode,
            qty_column=body.qty_column,
            name_column=body.name_column,
            convert_to_curves=body.convert_to_curves,
        )
        if body.notify_telegram_chat_id is not None and res.get("job_id"):
            delivery = telegram_bridge.enqueue_job_delivery(
                res["job_id"],
                body.notify_telegram_chat_id,
                note=body.notify_note,
                source="web_async",
                title="Razmer & Shtrixkod (VDP)",
            )
            res["telegram_delivery_id"] = delivery["delivery_id"]
        return res
    except Exception as e:
        if body.notify_telegram_chat_id is not None:
            telegram_bridge.enqueue_error_notice(
                body.notify_telegram_chat_id,
                title="Razmer & Shtrixkod (VDP)",
                error=str(e),
                note=body.notify_note,
                source="web_async",
            )
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4F. RANG USTASI (2A — COLOR INSPECTOR, MERGE/REPLACE & PLATES) ENDPOINTS
# ---------------------------------------------------------------------------
class ColorStudioReinspectRequest(BaseModel):
    source_job_id: str
    tolerance: float = 0.04


class ColorStudioRunRequest(BaseModel):
    source_job_id: str
    actions: List[Dict[str, Any]]
    export_plates: bool = True
    mirror_x: bool = False
    negative: bool = False
    trapping_mm: float = 0.0
    registration_marks: bool = False
    tolerance: Optional[float] = None


@app.post("/api/color-studio/inspect", dependencies=[Depends(require_auth)])
async def color_studio_inspect(
    file: Optional[UploadFile] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filename: Optional[str] = Form(None),
    tolerance: float = Form(0.04),
) -> Dict[str, Any]:
    try:
        uploaded = None
        if file and file.filename:
            uploaded = (file.filename, await file.read())
        return await asyncio.to_thread(
            color_studio_service.inspect_pdf_for_colors,
            uploaded_file=uploaded,
            from_job_id=from_job_id or None,
            from_filename=from_filename or None,
            tolerance=tolerance,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/color-studio/reinspect", dependencies=[Depends(require_auth)])
async def color_studio_reinspect(body: ColorStudioReinspectRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            color_studio_service.reinspect_colors_in_job,
            source_job_id=body.source_job_id,
            tolerance=body.tolerance,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/color-studio/run", dependencies=[Depends(require_auth)])
async def color_studio_run(body: ColorStudioRunRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            color_studio_service.run_color_studio_job,
            source_job_id=body.source_job_id,
            actions=body.actions,
            export_plates=body.export_plates,
            mirror_x=body.mirror_x,
            negative=body.negative,
            trapping_mm=body.trapping_mm,
            registration_marks=body.registration_marks,
            tolerance=body.tolerance,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4G. BLEED & PICHOQ (2B — AUTO-BLEED, CUTCONTOUR, CREASE, HOLE) ENDPOINTS
# ---------------------------------------------------------------------------
class BleedDielineRunRequest(BaseModel):
    source_job_id: str
    item_ids: Optional[List[str]] = None
    bleed_mode: str = "edge_clamp"
    bleed_top_mm: float = 2.0
    bleed_bottom_mm: float = 2.0
    bleed_left_mm: float = 2.0
    bleed_right_mm: float = 2.0
    solid_color_hex: str = "auto"
    cut_enabled: bool = True
    cut_spot_name: str = "CutContour"
    cut_shape: str = "rect"
    corner_radius_mm: float = 0.0
    cut_inset_mm: float = 0.0
    cut_stroke_pt: float = 0.25
    include_cutcontour_on_design: bool = True
    export_separate_dieline: bool = True
    hole_enabled: bool = False
    hole_diameter_mm: float = 4.0
    hole_position: str = "top-center"
    hole_offset_mm: float = 7.0
    hole_custom_x_mm: Optional[float] = None
    hole_custom_y_mm: Optional[float] = None
    crease_enabled: bool = False
    crease_axis: str = "horizontal"
    crease_position_mm: Optional[float] = None


@app.post("/api/bleed-dieline/inspect", dependencies=[Depends(require_auth)])
async def bleed_dieline_inspect(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))
        handoff_names = json.loads(from_filenames_json) if from_filenames_json else None
        return await asyncio.to_thread(
            bleed_dieline_service.inspect_pdfs_for_bleed,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filenames=handoff_names,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/bleed-dieline/run", dependencies=[Depends(require_auth)])
async def bleed_dieline_run(body: BleedDielineRunRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            bleed_dieline_service.run_bleed_dieline_job,
            source_job_id=body.source_job_id,
            item_ids=body.item_ids,
            bleed_mode=body.bleed_mode,
            bleed_top_mm=body.bleed_top_mm,
            bleed_bottom_mm=body.bleed_bottom_mm,
            bleed_left_mm=body.bleed_left_mm,
            bleed_right_mm=body.bleed_right_mm,
            solid_color_hex=body.solid_color_hex,
            cut_enabled=body.cut_enabled,
            cut_spot_name=body.cut_spot_name,
            cut_shape=body.cut_shape,
            corner_radius_mm=body.corner_radius_mm,
            cut_inset_mm=body.cut_inset_mm,
            cut_stroke_pt=body.cut_stroke_pt,
            include_cutcontour_on_design=body.include_cutcontour_on_design,
            export_separate_dieline=body.export_separate_dieline,
            hole_enabled=body.hole_enabled,
            hole_diameter_mm=body.hole_diameter_mm,
            hole_position=body.hole_position,
            hole_offset_mm=body.hole_offset_mm,
            hole_custom_x_mm=body.hole_custom_x_mm,
            hole_custom_y_mm=body.hole_custom_y_mm,
            crease_enabled=body.crease_enabled,
            crease_axis=body.crease_axis,
            crease_position_mm=body.crease_position_mm,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 4H. TASDIQLASH BLANKASI (2C — CLIENT PROOF SHEET GENERATOR) ENDPOINTS
# ---------------------------------------------------------------------------
class ProofRunRequest(BaseModel):
    source_job_id: str
    page_ids: Optional[List[str]] = None
    language: str = "uz"
    orientation: str = "landscape"
    order_number: str = "№ 2026-001"
    revision: str = "v1"
    date_str: str = ""
    client_name: str = ""
    product_name: str = ""
    material: str = "Satin / Neylon"
    quantity: str = ""
    finishing: str = ""
    notes: str = ""
    contact_footer: str = "PrintGoo  •  @printgoo  •  Toshkent"
    pair_front_back: bool = True
    show_trimbox: bool = True
    sew_top_mm: float = 0.0
    sew_bottom_mm: float = 0.0
    sew_left_mm: float = 0.0
    sew_right_mm: float = 0.0
    fold_axis: str = "none"
    colors: Optional[List[Dict[str, Any]]] = None


@app.post("/api/proof/inspect", dependencies=[Depends(require_auth)])
async def proof_inspect(
    files: Optional[List[UploadFile]] = File(None),
    from_job_id: Optional[str] = Form(None),
    from_filenames_json: Optional[str] = Form(None),
) -> Dict[str, Any]:
    try:
        uploaded: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded.append((f.filename, await f.read()))
        handoff_names = json.loads(from_filenames_json) if from_filenames_json else None
        return await asyncio.to_thread(
            proof_service.inspect_pdfs_for_proof,
            uploaded_files=uploaded,
            from_job_id=from_job_id or None,
            from_filenames=handoff_names,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/proof/run", dependencies=[Depends(require_auth)])
async def proof_run(body: ProofRunRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            proof_service.run_proof_job,
            source_job_id=body.source_job_id,
            page_ids=body.page_ids,
            language=body.language,
            orientation=body.orientation,
            order_number=body.order_number,
            revision=body.revision,
            date_str=body.date_str,
            client_name=body.client_name,
            product_name=body.product_name,
            material=body.material,
            quantity=body.quantity,
            finishing=body.finishing,
            notes=body.notes,
            contact_footer=body.contact_footer,
            pair_front_back=body.pair_front_back,
            show_trimbox=body.show_trimbox,
            sew_top_mm=body.sew_top_mm,
            sew_bottom_mm=body.sew_bottom_mm,
            sew_left_mm=body.sew_left_mm,
            sew_right_mm=body.sew_right_mm,
            fold_axis=body.fold_axis,
            colors=body.colors,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 5. AI DESIGN STUDIO (CLAUDE CODE + VECTORCRAFT MCP + SKILLS & ASSETS)
# ---------------------------------------------------------------------------
class ClaudeAuthTokenRequest(BaseModel):
    oauth_token: Optional[str] = None
    api_key: Optional[str] = None


class ClaudeLoginCodeRequest(BaseModel):
    code: str


class SkillSaveRequest(BaseModel):
    slug: Optional[str] = None
    name: str
    description: str = ""
    content: str


class WorkspaceConfigSaveRequest(BaseModel):
    mcp_json: Optional[str] = None
    claude_md: Optional[str] = None


@app.get("/api/ai-design/status", dependencies=[Depends(require_auth)])
async def ai_design_status() -> Dict[str, Any]:
    return await asyncio.to_thread(claude_design_service.get_system_status)


@app.post("/api/ai-design/auth/token", dependencies=[Depends(require_auth)])
async def ai_design_save_token(body: ClaudeAuthTokenRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            claude_design_service.save_auth_env,
            oauth_token=body.oauth_token,
            api_key=body.api_key,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai-design/auth/login/start", dependencies=[Depends(require_auth)])
async def ai_design_start_login() -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(claude_design_service.start_claude_login)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai-design/auth/login/code", dependencies=[Depends(require_auth)])
async def ai_design_submit_login_code(body: ClaudeLoginCodeRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(claude_design_service.submit_claude_login_code, body.code)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ai-design/auth/login/state", dependencies=[Depends(require_auth)])
def ai_design_login_state() -> Dict[str, Any]:
    return claude_design_service.get_login_session_state()


@app.get("/api/ai-design/skills", dependencies=[Depends(require_auth)])
def ai_design_list_skills() -> Dict[str, Any]:
    return {"skills": claude_design_service.list_skills()}


@app.get("/api/ai-design/skills/{slug}", dependencies=[Depends(require_auth)])
def ai_design_get_skill(slug: str) -> Dict[str, Any]:
    try:
        return claude_design_service.get_skill(slug)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/ai-design/skills", dependencies=[Depends(require_auth)])
def ai_design_save_skill(body: SkillSaveRequest) -> Dict[str, Any]:
    try:
        return claude_design_service.save_skill(
            name=body.name,
            description=body.description,
            content=body.content,
            slug=body.slug,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/ai-design/skills/{slug}", dependencies=[Depends(require_auth)])
def ai_design_delete_skill(slug: str) -> Dict[str, Any]:
    try:
        return claude_design_service.delete_skill(slug)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/ai-design/skills/{slug}/files", dependencies=[Depends(require_auth)])
async def ai_design_upload_skill_file(slug: str, file: UploadFile = File(...)) -> Dict[str, Any]:
    try:
        raw = await file.read()
        return await asyncio.to_thread(
            claude_design_service.upload_skill_file,
            slug=slug,
            filename=file.filename or "resource.bin",
            raw_bytes=raw,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/ai-design/skills/{slug}/files/{filename}", dependencies=[Depends(require_auth)])
def ai_design_delete_skill_file(slug: str, filename: str) -> Dict[str, Any]:
    try:
        return claude_design_service.delete_skill_file(slug, filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/ai-design/assets", dependencies=[Depends(require_auth)])
def ai_design_list_assets() -> Dict[str, Any]:
    return {"assets": claude_design_service.list_assets()}


@app.post("/api/ai-design/assets", dependencies=[Depends(require_auth)])
async def ai_design_upload_assets(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
    try:
        uploaded = []
        for f in files:
            if f.filename:
                raw = await f.read()
                item = await asyncio.to_thread(claude_design_service.save_asset, f.filename, raw)
                uploaded.append(item)
        return {"uploaded": uploaded, "assets": claude_design_service.list_assets()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ai-design/assets/{filename}", dependencies=[Depends(require_auth)])
def ai_design_download_asset(filename: str) -> FileResponse:
    try:
        path = claude_design_service.get_asset_path(filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return FileResponse(str(path), filename=path.name)


@app.delete("/api/ai-design/assets/{filename}", dependencies=[Depends(require_auth)])
def ai_design_delete_asset(filename: str) -> Dict[str, Any]:
    try:
        return claude_design_service.delete_asset(filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/ai-design/workspace-config", dependencies=[Depends(require_auth)])
def ai_design_get_workspace_config() -> Dict[str, Any]:
    return claude_design_service.get_workspace_config()


@app.post("/api/ai-design/workspace-config", dependencies=[Depends(require_auth)])
def ai_design_save_workspace_config(body: WorkspaceConfigSaveRequest) -> Dict[str, Any]:
    try:
        return claude_design_service.save_workspace_config(
            mcp_json=body.mcp_json,
            claude_md=body.claude_md,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ai-design/fonts", dependencies=[Depends(require_auth)])
def ai_design_list_fonts(refresh: bool = Query(False)) -> Dict[str, Any]:
    return claude_design_service.get_fonts_catalog(force_refresh=refresh)


@app.post("/api/ai-design/generate", dependencies=[Depends(require_auth)])
async def ai_design_generate(
    prompt: str = Form(...),
    skill_slugs_json: Optional[str] = Form(None),
    asset_names_json: Optional[str] = Form(None),
    width_mm: Optional[str] = Form(None),
    height_mm: Optional[str] = Form(None),
    output_basename: str = Form("design"),
    source_job_id: Optional[str] = Form(None),
    source_filename: Optional[str] = Form(None),
    model: Optional[str] = Form(None),
    auto_route_skills: bool = Form(True),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    try:
        skill_slugs = json.loads(skill_slugs_json) if skill_slugs_json else None
        asset_names = json.loads(asset_names_json) if asset_names_json else []
        w_mm = float(width_mm) if (width_mm and width_mm.strip()) else None
        h_mm = float(height_mm) if (height_mm and height_mm.strip()) else None

        uploaded_files: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded_files.append((f.filename, await f.read()))

        return await asyncio.to_thread(
            claude_design_service.run_ai_design_job,
            prompt=prompt,
            skill_slugs=skill_slugs,
            asset_names=asset_names,
            width_mm=w_mm,
            height_mm=h_mm,
            output_basename=output_basename,
            uploaded_files=uploaded_files,
            source_job_id=source_job_id,
            source_filename=source_filename,
            model=model,
            auto_route_skills=auto_route_skills,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai-design/generate/start", dependencies=[Depends(require_auth)])
async def ai_design_generate_start(
    prompt: str = Form(...),
    skill_slugs_json: Optional[str] = Form(None),
    asset_names_json: Optional[str] = Form(None),
    width_mm: Optional[str] = Form(None),
    height_mm: Optional[str] = Form(None),
    output_basename: str = Form("design"),
    source_job_id: Optional[str] = Form(None),
    source_filename: Optional[str] = Form(None),
    model: Optional[str] = Form(None),
    auto_route_skills: bool = Form(True),
    notify_telegram_chat_id: Optional[str] = Form(None),
    notify_note: str = Form(""),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """Start generation in the background; poll /generate/runs/{run_id} for live logs."""
    try:
        if not prompt.strip():
            raise ValueError("Dizayn topshirig'ini (prompt) kiriting.")
        tg_chat_id = _parse_optional_chat_id(notify_telegram_chat_id)
        uploaded_files: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded_files.append((f.filename, await f.read()))
        return claude_design_service.start_ai_design_run(
            prompt=prompt,
            skill_slugs=json.loads(skill_slugs_json) if skill_slugs_json else None,
            asset_names=json.loads(asset_names_json) if asset_names_json else [],
            width_mm=float(width_mm) if (width_mm and width_mm.strip()) else None,
            height_mm=float(height_mm) if (height_mm and height_mm.strip()) else None,
            output_basename=output_basename,
            uploaded_files=uploaded_files,
            source_job_id=source_job_id,
            source_filename=source_filename,
            model=model,
            auto_route_skills=auto_route_skills,
            notify_telegram_chat_id=tg_chat_id,
            notify_note=notify_note,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai-design/jobs/{job_id}/refine/start", dependencies=[Depends(require_auth)])
async def ai_design_refine_start(
    job_id: str,
    prompt: str = Form(...),
    model: Optional[str] = Form(None),
    notify_telegram_chat_id: Optional[str] = Form(None),
    notify_note: str = Form(""),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """Follow-up change to a finished design; poll it through /generate/runs/{run_id}."""
    try:
        if not prompt.strip():
            raise ValueError("Qanday o'zgartirish kerakligini yozing.")
        tg_chat_id = _parse_optional_chat_id(notify_telegram_chat_id)
        uploaded_files: List[tuple[str, bytes]] = []
        for f in (files or []):
            if f.filename:
                uploaded_files.append((f.filename, await f.read()))
        return claude_design_service.start_ai_design_run(
            job_fn=claude_design_service.run_ai_design_refine,
            parent_job_id=job_id,
            prompt=prompt,
            model=model,
            uploaded_files=uploaded_files,
            notify_telegram_chat_id=tg_chat_id,
            notify_note=notify_note,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ai-design/generate/runs/{run_id}", dependencies=[Depends(require_auth)])
def ai_design_generate_status(run_id: str, since: int = Query(0, ge=0)) -> Dict[str, Any]:
    try:
        return claude_design_service.get_ai_design_run(run_id, since)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'\""))


@app.post("/api/ai-design/generate/runs/{run_id}/cancel", dependencies=[Depends(require_auth)])
def ai_design_generate_cancel(run_id: str) -> Dict[str, Any]:
    try:
        return claude_design_service.cancel_ai_design_run(run_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'\""))


@app.post("/api/ai-design/editor-export", dependencies=[Depends(require_auth)])
async def ai_design_editor_export(
    file: UploadFile = File(...),
    save_to_assets: bool = Form(False),
) -> Dict[str, Any]:
    try:
        raw = await file.read()
        return await asyncio.to_thread(
            claude_design_service.export_vectorcraft_document,
            filename=file.filename or "design.vectorcraft",
            raw_bytes=raw,
            save_to_assets=save_to_assets,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai-design/jobs/{job_id}/save-asset", dependencies=[Depends(require_auth)])
async def ai_design_save_job_asset(job_id: str, filename: str = Form(...)) -> Dict[str, Any]:
    try:
        item = await asyncio.to_thread(claude_design_service.save_job_file_to_assets, job_id, filename)
        return {"saved": item, "assets": claude_design_service.list_assets()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai-design/install-vectorcraft-web", dependencies=[Depends(require_auth)])
async def ai_design_install_vectorcraft_web() -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(claude_design_service.install_vectorcraft_web_bundle)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# 6. INTERACTIVE CLAUDE CODE WEB TERMINAL (PTY + WebSocket + Uploads/Outputs)
# ---------------------------------------------------------------------------
class TerminalRestartRequest(BaseModel):
    mode: str = "claude"  # "claude" | "bash"
    cols: int = 120
    rows: int = 34


@app.post("/api/ai-design/terminal/restart", dependencies=[Depends(require_auth)])
async def ai_design_terminal_restart(body: TerminalRestartRequest) -> Dict[str, Any]:
    await asyncio.to_thread(
        claude_terminal_service.PTY_MANAGER.ensure_started,
        mode=body.mode,
        cols=body.cols,
        rows=body.rows,
        force_restart=True,
    )
    return {"ok": True, "mode": body.mode}


@app.post("/api/ai-design/terminal/upload", dependencies=[Depends(require_auth)])
async def ai_design_terminal_upload(file: UploadFile = File(...)) -> Dict[str, Any]:
    try:
        raw = await file.read()
        return await asyncio.to_thread(
            claude_design_service.save_terminal_upload,
            filename=file.filename or "screenshot.png",
            raw_bytes=raw,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ai-design/terminal/uploads", dependencies=[Depends(require_auth)])
def ai_design_terminal_list_uploads() -> Dict[str, Any]:
    return {"uploads": claude_design_service.list_terminal_uploads()}


@app.get("/api/ai-design/terminal/outputs", dependencies=[Depends(require_auth)])
async def ai_design_terminal_list_outputs(sync: bool = Query(False)) -> Dict[str, Any]:
    return await asyncio.to_thread(claude_design_service.list_terminal_outputs, sync_dual=sync)


@app.get("/api/ai-design/terminal/outputs/{filename:path}", dependencies=[Depends(require_auth)])
def ai_design_terminal_download_output(
    filename: str,
    inline: bool = Query(False),
    format: Optional[str] = Query(None),
    page: int = Query(0, ge=0),
    dpi: int = Query(180, ge=72, le=300),
) -> Response:
    try:
        path = claude_design_service.get_terminal_output_path(filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    ext = path.suffix.lower()
    if format and format.lower() == "png" and ext == ".pdf":
        try:
            return _render_pdf_bytes_to_png_response(path.read_bytes(), path.name, page=page, dpi=dpi)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))
    media_map = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".svg": "image/svg+xml",
        ".vectorcraft": "application/octet-stream",
    }
    media_type = media_map.get(ext, "application/octet-stream")
    if inline or ext == ".png":
        return FileResponse(
            str(path), media_type=media_type, filename=path.name, content_disposition_type="inline"
        )
    return FileResponse(str(path), media_type=media_type, filename=path.name)


@app.delete("/api/ai-design/terminal/outputs/{filename:path}", dependencies=[Depends(require_auth)])
def ai_design_terminal_delete_output(filename: str) -> Dict[str, Any]:
    return claude_design_service.delete_terminal_output(filename)


@app.post("/api/ai-design/terminal/outputs/{filename:path}/to-job", dependencies=[Depends(require_auth)])
async def ai_design_terminal_output_to_job(filename: str) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(claude_design_service.promote_terminal_output_to_job, filename)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.websocket("/api/ai-design/terminal/ws")
async def ai_design_terminal_ws(
    websocket: WebSocket,
    mode: str = Query("claude"),
    cols: int = Query(120),
    rows: int = Query(34),
) -> None:
    if is_auth_enabled():
        token = websocket.cookies.get(SESSION_COOKIE_NAME)
        if not verify_session_token(token):
            await websocket.close(code=4401)
            return

    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue()

    await asyncio.to_thread(
        claude_terminal_service.PTY_MANAGER.ensure_started,
        mode=mode,
        cols=cols,
        rows=rows,
        force_restart=False,
    )

    # Send scrollback buffer immediately so the user sees the current screen
    scrollback = claude_terminal_service.PTY_MANAGER.get_scrollback()
    if scrollback:
        await websocket.send_bytes(scrollback)

    def _on_pty_output(chunk: bytes) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, chunk)

    claude_terminal_service.PTY_MANAGER.add_listener(_on_pty_output)

    async def _sender() -> None:
        while True:
            chunk = await queue.get()
            await websocket.send_bytes(chunk)

    sender_task = asyncio.create_task(_sender())
    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if "bytes" in msg and msg["bytes"] is not None:
                await asyncio.to_thread(
                    claude_terminal_service.PTY_MANAGER.write_input,
                    msg["bytes"],
                )
            elif "text" in msg and msg["text"] is not None:
                txt = msg["text"]
                if txt.startswith("{") and '"type"' in txt:
                    try:
                        ctrl = json.loads(txt)
                        if ctrl.get("type") == "resize":
                            c = int(ctrl.get("cols", 120))
                            r = int(ctrl.get("rows", 34))
                            await asyncio.to_thread(
                                claude_terminal_service.PTY_MANAGER.resize, c, r
                            )
                            continue
                        if ctrl.get("type") == "input":
                            raw_in = str(ctrl.get("data", "")).encode("utf-8")
                            await asyncio.to_thread(
                                claude_terminal_service.PTY_MANAGER.write_input,
                                raw_in,
                            )
                            continue
                    except Exception:
                        pass
                await asyncio.to_thread(
                    claude_terminal_service.PTY_MANAGER.write_input,
                    txt.encode("utf-8"),
                )
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("Terminal WS closed: %s", exc)
    finally:
        claude_terminal_service.PTY_MANAGER.remove_listener(_on_pty_output)
        sender_task.cancel()
        try:
            await sender_task
        except asyncio.CancelledError:
            pass



