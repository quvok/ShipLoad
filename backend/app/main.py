import csv
import hashlib
import logging
import math
import uuid
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.calculations.stability import corrected_gm, estimate_drafts, estimate_gz
from app.db import get_session
from app.models import (
    DocumentCandidateDecisionRecord,
    LoadingConditionRecord,
    LoadingItemRecord,
    SourceDocumentRecord,
    TankRecord,
    VesselDataRevisionRecord,
    VesselRecord,
)
from app.schemas.loading import LoadingConditionCreate
from app.schemas.tank import TankCreate, TankRead
from app.schemas.vessel import VesselCreate, VesselRead, VesselType
from app.services.booklet_model import build_booklet_model
from app.services.hydrostatic_table_extractor import extract_hydrostatic_tables
from app.services.pdf_table_extractor import extract_pdf_tables
from app.services.tank_calibration import read_calibration, resolve_sounding
from app.services.vessel_document_extractor import (
    build_extraction_report,
    extract_principal_particulars,
)
from app.services.weight_summary import summarize_weights

logger = logging.getLogger(__name__)

app = FastAPI(
    title="ShipLoad API",
    version="0.3.0",
    description=(
        "Development API for vessel data and loading-condition workflows. "
        "Not approved for operational loading or stability decisions."
    ),
)

# Local-only development bridge for the GitHub Pages UI.
# Keep Uvicorn bound to 127.0.0.1; this is not production authentication.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://quvok.github.io",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type"],
)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "shipload-api"}


@app.get("/api/v1/status", tags=["system"])
def status_endpoint() -> dict[str, str]:
    return {
        "project": "ShipLoad",
        "stage": "loading_condition_storage",
        "calculation_engine": "not_implemented",
        "weight_summary": "draft",
        "operational_approval": "not_approved",
    }


@app.post(
    "/api/v1/vessels",
    response_model=VesselRead,
    status_code=status.HTTP_201_CREATED,
    tags=["vessels"],
)
def create_vessel(
    vessel: VesselCreate,
    session: Annotated[Session, Depends(get_session)],
) -> VesselRecord:
    record = VesselRecord(
        name=vessel.name,
        vessel_type=vessel.vessel_type.value,
        loa_m=vessel.loa_m,
        lbp_m=vessel.lbp_m,
        moulded_breadth_m=vessel.moulded_breadth_m,
        moulded_depth_m=vessel.moulded_depth_m,
        coordinate_convention=(
            vessel.coordinate_convention.model_dump(mode="json")
            if vessel.coordinate_convention is not None else None
        ),
        data_status="DRAFT",
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return record


@app.get("/api/v1/vessels", response_model=list[VesselRead], tags=["vessels"])
def list_vessels(session: Annotated[Session, Depends(get_session)]) -> list[VesselRecord]:
    return list(session.scalars(select(VesselRecord).order_by(VesselRecord.created_at.desc())))


@app.get("/api/v1/vessels/{vessel_id}", response_model=VesselRead, tags=["vessels"])
def get_vessel(vessel_id: str, session: Annotated[Session, Depends(get_session)]) -> VesselRecord:
    record = session.get(VesselRecord, vessel_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    return record


_DOCUMENT_STORAGE = Path(__file__).resolve().parents[1] / "data" / "documents"
_MAX_DOCUMENT_BYTES = 25 * 1024 * 1024
_ALLOWED_DOCUMENT_TYPES = {"ship_particulars", "stability_booklet", "general_arrangement", "lines_plan", "other"}


@app.post("/api/v1/imports", status_code=status.HTTP_201_CREATED, tags=["documents"])
async def import_vessel_from_document(
    session: Annotated[Session, Depends(get_session)],
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(max_length=120)] = "",
    vessel_type: Annotated[VesselType, Form()] = VesselType.OTHER,
) -> dict[str, object]:
    """Create a vessel draft and its first source document in one transaction."""
    draft_name = name.strip() or Path(file.filename or "").stem.strip()[:120] or "Новое судно"
    vessel = VesselRecord(
        id=str(uuid.uuid4()),
        name=draft_name,
        vessel_type=vessel_type.value,
        data_status="DRAFT",
    )
    document = await _store_vessel_document(
        vessel.id, session, file, "stability_booklet", new_vessel=vessel,
    )
    return {"vessel": VesselRead.model_validate(vessel), "document": document}


@app.post(
    "/api/v1/vessels/{vessel_id}/documents",
    status_code=status.HTTP_201_CREATED,
    tags=["documents"],
)
async def upload_vessel_document(
    vessel_id: str,
    session: Annotated[Session, Depends(get_session)],
    file: Annotated[UploadFile, File()],
    document_type: Annotated[str, Form()] = "other",
) -> dict[str, object]:
    """Store an immutable PDF and extract traceable review candidates only."""
    if session.get(VesselRecord, vessel_id) is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    return await _store_vessel_document(vessel_id, session, file, document_type)


async def _store_vessel_document(
    vessel_id: str,
    session: Session,
    file: UploadFile,
    document_type: str,
    *,
    new_vessel: VesselRecord | None = None,
) -> dict[str, object]:
    if document_type not in _ALLOWED_DOCUMENT_TYPES:
        raise HTTPException(status_code=422, detail="Неизвестный тип документа")
    original_name = Path(file.filename or "document.pdf").name[:255]
    if Path(original_name).suffix.lower() != ".pdf":
        raise HTTPException(status_code=415, detail="Пока поддерживаются только PDF-документы")
    content = await file.read(_MAX_DOCUMENT_BYTES + 1)
    if len(content) > _MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=413, detail="Размер файла превышает 25 МБ")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Файл не прошёл проверку сигнатуры PDF")
    digest = hashlib.sha256(content).hexdigest()
    duplicate = session.scalar(
        select(SourceDocumentRecord).where(
            SourceDocumentRecord.vessel_id == vessel_id,
            SourceDocumentRecord.sha256 == digest,
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="Этот файл уже загружен для данного судна")
    document_id = str(uuid.uuid4())
    stored_name = f"{document_id}.pdf"
    _DOCUMENT_STORAGE.mkdir(parents=True, exist_ok=True)
    storage_path = _DOCUMENT_STORAGE / stored_name
    try:
        # Many otherwise valid PDFs contain minor structural deviations.
        # Non-strict parsing tolerates these without changing the source bytes.
        reader = PdfReader(BytesIO(content), strict=False)
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except (ValueError, TypeError, NotImplementedError):
                decrypted = 0
            if not decrypted:
                raise HTTPException(
                    status_code=422,
                    detail="PDF защищён паролем. Снимите защиту и загрузите документ повторно.",
                )
        # Some ship stability PDFs contain unusually complex vector content streams.
        # Raise only the per-stream parsing-work budget, keeping it finite.
        with apply_configuration(stream_parsing_work_maximum_count=10_000_000):
            pages = [
                (index + 1, page.extract_text() or "")
                for index, page in enumerate(reader.pages)
            ]
        if not pages:
            raise HTTPException(status_code=422, detail="PDF не содержит страниц")
    except HTTPException:
        raise
    except LimitReachedError as exc:
        logger.exception("PDF parser limit reached for uploaded file %s", original_name)
        reason = str(exc).strip() or "достигнут внутренний лимит парсера"
        raise HTTPException(
            status_code=422,
            detail=(
                "Парсер PDF остановил обработку из-за ограничения безопасности: "
                f"{reason}. Не отключайте ограничения; проверьте PDF и передайте "
                "эту причину для диагностики."
            ),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to parse uploaded PDF %s", original_name)
        raise HTTPException(
            status_code=422,
            detail=(
                f"Не удалось обработать структуру PDF ({type(exc).__name__}: {exc}). "
                "Проверьте файл или пересохраните его в PDF."
            ),
        ) from exc

    candidates = extract_principal_particulars(pages)
    has_text = any(text.strip() for _, text in pages)
    extraction_status = "TEXT_EXTRACTED" if has_text else "OCR_REQUIRED"
    record = SourceDocumentRecord(
        id=document_id,
        vessel_id=vessel_id,
        original_filename=original_name,
        stored_filename=stored_name,
        media_type="application/pdf",
        size_bytes=len(content),
        sha256=digest,
        document_type=document_type,
        extraction_status=extraction_status,
        extracted_candidates=candidates,
    )
    try:
        storage_path.write_bytes(content)
        if new_vessel is not None:
            session.add(new_vessel)
            session.flush()
        session.add(record)
        session.flush()
        summary = _document_summary(record)
        session.commit()
    except Exception:
        session.rollback()
        storage_path.unlink(missing_ok=True)
        raise
    return summary


def _document_summary(record: SourceDocumentRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "vessel_id": record.vessel_id,
        "original_filename": record.original_filename,
        "media_type": record.media_type,
        "size_bytes": record.size_bytes,
        "sha256": record.sha256,
        "document_type": record.document_type,
        "extraction_status": record.extraction_status,
        "candidate_count": len(record.extracted_candidates),
        "uploaded_at": record.uploaded_at.isoformat(),
    }


@app.get(
    "/api/v1/vessels/{vessel_id}/documents",
    tags=["documents"],
)
def list_vessel_documents(
    vessel_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> list[dict[str, object]]:
    if session.get(VesselRecord, vessel_id) is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    records = session.scalars(
        select(SourceDocumentRecord)
        .where(SourceDocumentRecord.vessel_id == vessel_id)
        .order_by(SourceDocumentRecord.uploaded_at.desc())
    ).all()
    return [_document_summary(record) for record in records]


@app.get(
    "/api/v1/documents/{document_id}/file",
    tags=["documents"],
)
def download_source_document(
    document_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> FileResponse:
    record = session.get(SourceDocumentRecord, document_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    storage_path = (_DOCUMENT_STORAGE / record.stored_filename).resolve()
    if storage_path.parent != _DOCUMENT_STORAGE.resolve() or not storage_path.is_file():
        raise HTTPException(status_code=404, detail="Оригинал документа недоступен")
    return FileResponse(
        storage_path,
        media_type=record.media_type,
        filename=record.original_filename,
        content_disposition_type="inline",
    )


@app.get(
    "/api/v1/documents/{document_id}/report",
    tags=["documents"],
)
def get_document_extraction_report(
    document_id: str,
    session: Annotated[Session, Depends(get_session)],
    table_offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, object]:
    """Rebuild the full-document evidence inventory from the immutable PDF original."""
    record = session.get(SourceDocumentRecord, document_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    storage_path = (_DOCUMENT_STORAGE / record.stored_filename).resolve()
    if storage_path.parent != _DOCUMENT_STORAGE.resolve() or not storage_path.is_file():
        raise HTTPException(status_code=404, detail="Оригинал документа недоступен")
    try:
        pages = _read_booklet_pages(storage_path)
        report = build_extraction_report(pages)
        report["hydrostatic_tables"] = extract_hydrostatic_tables(pages)
        report["table_analysis"] = extract_pdf_tables(storage_path, pages, candidate_offset=table_offset)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to build extraction report for document %s", document_id)
        raise HTTPException(
            status_code=422,
            detail=f"Не удалось повторно проанализировать PDF ({type(exc).__name__}: {exc}).",
        ) from exc
    return {
        "document_id": record.id,
        "filename": record.original_filename,
        "sha256": record.sha256,
        "report": report,
    }


def _read_booklet_pages(storage_path: Path) -> list[tuple[int, str]]:
    reader = PdfReader(str(storage_path), strict=False)
    if reader.is_encrypted:
        try:
            decrypted = reader.decrypt("")
        except (ValueError, TypeError, NotImplementedError):
            decrypted = 0
        if not decrypted:
            raise HTTPException(status_code=422, detail="PDF защищён паролем")
    with apply_configuration(stream_parsing_work_maximum_count=10_000_000):
        return [
            (index + 1, page.extract_text() or "")
            for index, page in enumerate(reader.pages)
        ]


def _get_booklet_model(record: SourceDocumentRecord) -> dict:
    path = (_DOCUMENT_STORAGE / record.stored_filename).resolve()
    if path.parent != _DOCUMENT_STORAGE.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Оригинал документа недоступен")
    try:
        return build_booklet_model(_read_booklet_pages(path))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to read booklet model for %s", record.id)
        raise HTTPException(status_code=422, detail="Не удалось прочитать расчётные таблицы PDF") from exc


@app.get("/api/v1/documents/{document_id}/booklet-model", tags=["documents"])
def get_booklet_model(
    document_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    document = session.get(SourceDocumentRecord, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    return {"sha256": document.sha256, "model": _get_booklet_model(document)}


class StabilityEstimateRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=80)
    reviewed_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirm_coordinate_reference: Literal[True]
    include_booklet_lightship: bool = False
    booklet_tcg_positive: Literal["port", "starboard"] | None = None
    water: Literal["sea", "fresh"] = "sea"
    free_surface_moment_tm: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    free_surface_source: str | None = Field(default=None, min_length=3, max_length=500)


@app.post("/api/v1/loading-conditions/{condition_id}/stability-estimate", tags=["loading"])
def get_stability_estimate(
    condition_id: str,
    request: StabilityEstimateRequest,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    condition = session.get(LoadingConditionRecord, condition_id)
    document = session.get(SourceDocumentRecord, request.document_id)
    if condition is None or document is None or document.vessel_id != condition.vessel_id:
        raise HTTPException(status_code=404, detail="Условие или судовой документ не найден")
    if document.sha256 != request.reviewed_sha256:
        raise HTTPException(status_code=409, detail="Сверьте актуальную версию судового документа.")
    axes = condition.coordinate_convention or {}
    if tuple(axes.get(f"{axis}_axis_direction") for axis in ("x", "y", "z")) != (
        "positive_forward", "positive_starboard", "positive_up",
    ):
        raise HTTPException(status_code=422, detail="Укажите координаты: X в нос от AP, Y вправо, Z вверх от BL.")
    missing = [item.item_id for item in condition.items if not item.position]
    if missing:
        raise HTTPException(status_code=422, detail="Нет координат нагрузок: " + ", ".join(missing))
    lightships = [item for item in condition.items if item.kind == "lightship"]
    if len(lightships) != (0 if request.include_booklet_lightship else 1):
        raise HTTPException(status_code=422, detail="Укажите ровно один источник массы порожнего судна.")
    declared_tanks = [item for item in condition.items if item.tank_id]
    snapshots = [item.sounding_snapshot for item in declared_tanks if item.sounding_snapshot]
    needs_manual_fsm = len(snapshots) != len(declared_tanks)
    if (needs_manual_fsm or request.free_surface_moment_tm is not None) and (
        request.free_surface_moment_tm is None or not (request.free_surface_source or "").strip()
    ):
        raise HTTPException(status_code=422, detail="Укажите момент свободных поверхностей для позиций без калибровки и его источник.")

    model = _get_booklet_model(document)
    if model["lbp"] is None or not model["hydrostatics"]["tables"] or model["hydrostatics"]["issues"]:
        raise HTTPException(status_code=422, detail="Нужны однозначные LBP и полные ряды гидростатики.")
    positions = [(item.mass_kg / 1000, item.position) for item in condition.items]
    if request.include_booklet_lightship:
        lightship = model["lightship"]
        if request.booklet_tcg_positive is None:
            raise HTTPException(status_code=422, detail="Укажите положительный борт для TCG в судовой книге.")
        if lightship is None:
            raise HTTPException(status_code=422, detail="Однозначную массу порожнего судна найти не удалось.")
        sign = -1 if request.booklet_tcg_positive == "port" else 1
        positions.append((lightship["mass_t"], {**lightship, "y_m": sign * lightship["y_m"]}))
    displacement = math.fsum(mass for mass, _ in positions)
    center = {
        axis: math.fsum(mass * position[axis] for mass, position in positions) / displacement
        for axis in ("x_m", "y_m", "z_m")
    }
    hydrostatics = [
        dict(zip((column["key"] for column in table["columns"]), row, strict=True))
        for table in model["hydrostatics"]["tables"]
        for row in table["rows"]
    ]
    try:
        drafts = estimate_drafts(
            hydrostatics, displacement_t=displacement, lcg_m=center["x_m"],
            lbp_m=model["lbp"]["value"], water=request.water,
        )
        gm = corrected_gm(
            displacement_t=displacement, kg_m=center["z_m"], kmt_m=drafts["kmt_m"],
            free_surface_moments_tm=[request.free_surface_moment_tm or 0, *(item["fsm_tm"] for item in snapshots)],
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Не удалось рассчитать осадки и GM: {exc}") from exc
    gz = None
    gz_issue = None
    curves = model["kn_tables"]
    if request.water != "sea" or not model["virtual_kg_pages"] or not curves or model["kn_issues"]:
        gz_issue = "Для GZ нужны таблицы KN, их расчётная вода и метод поправки из судовой книги."
    else:
        try:
            gz = estimate_gz(
                curves, displacement_t=displacement, trim_m=drafts["trim_by_stern_m"],
                kg_m=center["z_m"], tcg_m=center["y_m"], corrections_m={
                    angle: gm["fsc_m"] * math.sin(math.radians(angle)) for angle in curves[0]["angles_deg"]
                },
            )
        except ValueError as exc:
            gz_issue = str(exc)
    return {
        "status": "PRELIMINARY",
        "document_id": document.id,
        "source_sha256": document.sha256,
        "displacement_t": displacement,
        "center_m": center,
        "drafts": drafts,
        "gm": gm,
        "gz": gz,
        "gz_issue": gz_issue,
        "free_surface_source": request.free_surface_source,
    }


class CandidateDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    reviewer_label: str = Field(min_length=2, max_length=80)
    approved_value: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    comment: str | None = Field(default=None, max_length=2000)


@app.get(
    "/api/v1/documents/{document_id}/candidates",
    tags=["documents"],
)
def get_document_candidates(
    document_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    record = session.get(SourceDocumentRecord, document_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    decisions = {
        item.candidate_index: item
        for item in session.scalars(
            select(DocumentCandidateDecisionRecord).where(
                DocumentCandidateDecisionRecord.document_id == document_id
            )
        )
    }
    candidates = []
    for index, candidate in enumerate(record.extracted_candidates):
        decision = decisions.get(index)
        candidates.append({
            **candidate,
            "candidate_index": index,
            "review_status": decision.decision if decision else "PENDING",
            "decision": (
                {
                    "reviewer_label": decision.reviewer_label,
                    "decided_at": decision.decided_at.isoformat(),
                    "comment": decision.comment,
                    "approved_value": decision.approved_value,
                    "revision_number": decision.revision_number,
                } if decision else None
            ),
        })
    return {
        "document_id": record.id,
        "filename": record.original_filename,
        "extraction_status": record.extraction_status,
        "candidates": candidates,
        "message": "Кандидаты не утверждаются автоматически. Решения сохраняются в журнале.",
    }


@app.post(
    "/api/v1/documents/{document_id}/candidates/{candidate_index}/decision",
    status_code=status.HTTP_201_CREATED,
    tags=["documents"],
)
def decide_document_candidate(
    document_id: str,
    candidate_index: int,
    request: CandidateDecisionRequest,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    document = session.get(SourceDocumentRecord, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    if candidate_index < 0 or candidate_index >= len(document.extracted_candidates):
        raise HTTPException(status_code=404, detail="Кандидат не найден")
    existing = session.scalar(
        select(DocumentCandidateDecisionRecord).where(
            DocumentCandidateDecisionRecord.document_id == document_id,
            DocumentCandidateDecisionRecord.candidate_index == candidate_index,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Решение по кандидату уже зафиксировано")
    reviewer_label = request.reviewer_label.strip()
    if len(reviewer_label) < 2:
        raise HTTPException(status_code=422, detail="Укажите имя или должность проверяющего")
    candidate = document.extracted_candidates[candidate_index]
    field = candidate.get("field")
    allowed_limits = {
        "loa_m": 1000.0,
        "lbp_m": 1000.0,
        "moulded_breadth_m": 250.0,
        "moulded_depth_m": 150.0,
    }
    if field not in allowed_limits or candidate.get("unit") != "m":
        raise HTTPException(status_code=422, detail="Этот тип кандидата пока нельзя утвердить")
    proposed_value = float(candidate.get("value", 0))
    approved_value = request.approved_value if request.approved_value is not None else proposed_value
    if request.decision == "APPROVE":
        if not math.isfinite(approved_value) or not 0 < approved_value <= allowed_limits[field]:
            raise HTTPException(status_code=422, detail="Проверенное значение вне допустимого диапазона")
    elif request.approved_value is not None:
        raise HTTPException(status_code=422, detail="Для отклонения значение указывать нельзя")

    decision = DocumentCandidateDecisionRecord(
        id=str(uuid.uuid4()),
        document_id=document_id,
        candidate_index=candidate_index,
        field=field,
        proposed_value=proposed_value,
        approved_value=approved_value if request.decision == "APPROVE" else None,
        unit="m",
        page=int(candidate["page"]),
        matched_text=str(candidate["matched_text"]),
        decision=request.decision,
        reviewer_label=reviewer_label,
        comment=request.comment.strip() if request.comment else None,
    )
    session.add(decision)

    revision_number = None
    if request.decision == "APPROVE":
        latest = session.scalar(
            select(VesselDataRevisionRecord)
            .where(VesselDataRevisionRecord.vessel_id == document.vessel_id)
            .order_by(VesselDataRevisionRecord.revision_number.desc())
            .limit(1)
        )
        values = dict(latest.values) if latest else {}
        sources = dict(latest.source_references) if latest else {}
        values[field] = approved_value
        if values.get("lbp_m") is not None and values.get("loa_m") is not None and values["lbp_m"] > values["loa_m"]:
            raise HTTPException(status_code=422, detail="LBP не может превышать LOA в одной ревизии")
        if values.get("moulded_breadth_m") is not None and values.get("loa_m") is not None and values["moulded_breadth_m"] > values["loa_m"]:
            raise HTTPException(status_code=422, detail="Ширина B не может превышать LOA в одной ревизии")
        sources[field] = {
            "document_id": document.id,
            "filename": document.original_filename,
            "page": int(candidate["page"]),
            "matched_text": str(candidate["matched_text"]),
            "proposed_value": proposed_value,
            "approved_value": approved_value,
            "unit": "m",
            "decision_id": decision.id,
            "reviewer_label": decision.reviewer_label,
            "decided_at": datetime.now(UTC).isoformat(),
        }
        revision_number = (latest.revision_number if latest else 0) + 1
        decision.revision_number = revision_number
        session.add(VesselDataRevisionRecord(
            vessel_id=document.vessel_id,
            revision_number=revision_number,
            values=values,
            source_references=sources,
            created_by=decision.reviewer_label,
            change_summary=f"Подтверждено {field} из документа {document.original_filename}, стр. {candidate['page']}",
        ))
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    return {
        "decision": request.decision,
        "candidate_index": candidate_index,
        "reviewer_label": decision.reviewer_label,
        "revision_number": revision_number,
        "message": (
            "Кандидат утверждён и включён в новую неизменяемую ревизию исходных данных."
            if request.decision == "APPROVE"
            else "Кандидат отклонён. Исходные данные судна не изменены."
        ),
    }


@app.get(
    "/api/v1/vessels/{vessel_id}/data-revisions",
    tags=["vessels"],
)
def list_vessel_data_revisions(
    vessel_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> list[dict[str, object]]:
    if session.get(VesselRecord, vessel_id) is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    revisions = session.scalars(
        select(VesselDataRevisionRecord)
        .where(VesselDataRevisionRecord.vessel_id == vessel_id)
        .order_by(VesselDataRevisionRecord.revision_number)
    ).all()
    return [
        {
            "id": item.id,
            "revision_number": item.revision_number,
            "values": item.values,
            "source_references": item.source_references,
            "created_by": item.created_by,
            "change_summary": item.change_summary,
            "created_at": item.created_at.isoformat(),
        }
        for item in revisions
    ]


@app.post(
    "/api/v1/vessels/{vessel_id}/tanks",
    response_model=TankRead,
    status_code=status.HTTP_201_CREATED,
    tags=["tanks"],
)
def create_tank(
    vessel_id: str,
    tank: TankCreate,
    session: Annotated[Session, Depends(get_session)],
) -> TankRecord:
    vessel = session.get(VesselRecord, vessel_id)
    if vessel is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    duplicate = session.scalar(
        select(TankRecord).where(
            TankRecord.vessel_id == vessel_id,
            TankRecord.tank_code == tank.tank_code,
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="Такой идентификатор танка уже зарегистрирован")
    record = TankRecord(
        vessel_id=vessel_id,
        tank_code=tank.tank_code,
        name=tank.name,
        tank_type=tank.tank_type.value,
        nominal_capacity_m3=tank.nominal_capacity_m3,
        arrangement_source_reference=tank.arrangement_source_reference,
        capacity_source_reference=tank.capacity_source_reference,
        data_status="REVIEW_REQUIRED",
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return record


@app.get(
    "/api/v1/vessels/{vessel_id}/tanks",
    response_model=list[TankRead],
    tags=["tanks"],
)
def list_tanks(
    vessel_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> list[TankRecord]:
    if session.get(VesselRecord, vessel_id) is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    return list(
        session.scalars(
            select(TankRecord)
            .where(TankRecord.vessel_id == vessel_id)
            .order_by(TankRecord.tank_code)
        )
    )


class TankCalibrationRequest(BaseModel):
    csv_text: str = Field(min_length=1, max_length=250_000)
    source: str = Field(min_length=3, max_length=500)
    reference_density: float = Field(gt=0, le=3, allow_inf_nan=False)
    trim_m: float = Field(ge=-20, le=20, allow_inf_nan=False)
    confirmed_coordinates: Literal[True]


def _vessel_tank(session: Session, vessel_id: str, tank_id: str) -> TankRecord:
    tank = session.get(TankRecord, tank_id)
    if tank is None or tank.vessel_id != vessel_id:
        raise HTTPException(status_code=404, detail="Танк судна не найден.")
    return tank


@app.get("/api/v1/vessels/{vessel_id}/tanks/{tank_id}/calibration", tags=["tanks"])
def get_tank_calibration(
    vessel_id: str,
    tank_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    tank = _vessel_tank(session, vessel_id, tank_id)
    return {"calibration": tank.calibration}


@app.put("/api/v1/vessels/{vessel_id}/tanks/{tank_id}/calibration", tags=["tanks"])
def update_tank_calibration(
    vessel_id: str,
    tank_id: str,
    request: TankCalibrationRequest,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    tank = _vessel_tank(session, vessel_id, tank_id)
    try:
        table = read_calibration(
            request.csv_text, source=request.source.strip(), reference_density=request.reference_density,
            trim_m=request.trim_m,
        )
    except (ValueError, csv.Error) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if len(table["source"]) < 3:
        raise HTTPException(status_code=422, detail="Укажите источник калибровки.")
    if tank.nominal_capacity_m3 is not None and table["rows"][-1][1] > tank.nominal_capacity_m3:
        raise HTTPException(status_code=422, detail="Объём в таблице превышает вместимость в реестре.")
    tank.calibration = table
    session.commit()
    return {"calibration": table}


def _condition_summary(record: LoadingConditionRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "vessel_id": record.vessel_id,
        "name": record.name,
        "vessel_data_revision": record.vessel_data_revision,
        "status": record.status,
        "item_count": len(record.items),
        "created_at": record.created_at.isoformat(),
    }


@app.post("/api/v1/loading-conditions", status_code=status.HTTP_201_CREATED, tags=["loading"])
def create_loading_condition(
    condition: LoadingConditionCreate,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    """Persist declared inputs only. This endpoint performs no naval calculations."""
    vessel = session.get(VesselRecord, condition.vessel_id)
    if vessel is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")

    tank_type_by_item_kind = {
        "ballast": "ballast",
        "fuel_oil": "fuel_oil",
        "diesel_oil": "diesel_oil",
        "fresh_water": "fresh_water",
        "lubricating_oil": "lubricating_oil",
    }
    convention = condition.coordinate_convention or vessel.coordinate_convention
    if any(item.sounding is not None for item in condition.items):
        axes = convention.model_dump(mode="json") if condition.coordinate_convention else convention or {}
        if tuple(axes.get(f"{axis}_axis_direction") for axis in ("x", "y", "z")) != (
            "positive_forward", "positive_starboard", "positive_up",
        ):
            raise HTTPException(status_code=422, detail="Для замера используйте координаты AP / правый борт / BL.")
    snapshots = {}
    tank_ids = [item.tank_id for item in condition.items if item.tank_id is not None]
    for item in condition.items:
        if item.tank_id is None:
            continue
        tank = session.get(TankRecord, item.tank_id)
        if tank is None or tank.vessel_id != condition.vessel_id:
            raise HTTPException(
                status_code=422,
                detail=f"Танк для нагрузки {item.item_id} не найден в выбранном судне",
            )
        expected_tank_type = tank_type_by_item_kind.get(item.kind.value)
        if expected_tank_type is not None and tank.tank_type != expected_tank_type:
            raise HTTPException(
                status_code=422,
                detail=f"Тип танка не соответствует типу нагрузки {item.item_id}",
            )

        if item.sounding is not None:
            if tank_ids.count(item.tank_id) != 1 or not tank.calibration:
                raise HTTPException(status_code=422, detail="Для замера нужна калибровка и одна позиция на танк.")
            try:
                snapshots[item.item_id] = resolve_sounding(tank.calibration, **item.sounding.model_dump())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"Танк {tank.tank_code}: {exc}") from exc

    record = LoadingConditionRecord(
        vessel_id=condition.vessel_id,
        name=condition.name,
        vessel_data_revision=condition.vessel_data_revision,
        coordinate_convention=(
            condition.coordinate_convention.model_dump(mode="json")
            if condition.coordinate_convention is not None else vessel.coordinate_convention
        ),
        notes=condition.notes,
        status="REVIEW_REQUIRED",
    )
    record.items = [
        LoadingItemRecord(
            item_id=item.item_id,
            description=item.description,
            kind=item.kind.value,
            mass_kg=snapshot["mass_kg"] if snapshot else item.mass_kg,
            position=snapshot["position"] if snapshot else item.position.model_dump(mode="json") if item.position else None,
            tank_id=item.tank_id,
            source_reference=item.source_reference,
            sounding_snapshot=snapshot,
        )
        for item in condition.items
        for snapshot in [snapshots.get(item.item_id)]
    ]
    session.add(record)
    session.commit()
    session.refresh(record)
    result = _condition_summary(record)
    result["message"] = (
        "Данные сохранены. Расчёт водоизмещения, дифферента и остойчивости не выполнялся."
    )
    return result


@app.get("/api/v1/vessels/{vessel_id}/loading-conditions", tags=["loading"])
def list_loading_conditions(
    vessel_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> list[dict[str, object]]:
    if session.get(VesselRecord, vessel_id) is None:
        raise HTTPException(status_code=404, detail="Судно не найдено")
    records = session.scalars(
        select(LoadingConditionRecord)
        .where(LoadingConditionRecord.vessel_id == vessel_id)
        .order_by(LoadingConditionRecord.created_at.desc())
    ).all()
    return [_condition_summary(record) for record in records]


@app.get("/api/v1/loading-conditions/{condition_id}", tags=["loading"])
def get_loading_condition(
    condition_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    record = session.get(LoadingConditionRecord, condition_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Загрузочное условие не найдено")
    result = _condition_summary(record)
    result["notes"] = record.notes
    result["coordinate_convention"] = record.coordinate_convention
    result["items"] = [
        {
            "item_id": item.item_id,
            "description": item.description,
            "kind": item.kind,
            "mass_kg": item.mass_kg,
            "position": item.position,
            "tank_id": item.tank_id,
            "sounding_snapshot": item.sounding_snapshot,
            "source_reference": item.source_reference,
        }
        for item in record.items
    ]
    return result


@app.get("/api/v1/loading-conditions/{condition_id}/weight-summary", tags=["loading"])
def get_weight_summary(
    condition_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    condition = session.get(LoadingConditionRecord, condition_id)
    if condition is None:
        raise HTTPException(status_code=404, detail="Загрузочное условие не найдено")
    return summarize_weights(condition.items, bool(condition.coordinate_convention))


@app.post("/api/v1/validation/loading-condition", tags=["validation"])
def validate_loading_condition(
    condition: LoadingConditionCreate,
) -> dict[str, object]:
    """Validate input structure only; this endpoint performs no naval calculations."""
    return {
        "status": "REVIEW_REQUIRED",
        "vessel_id": condition.vessel_id,
        "condition_name": condition.name,
        "vessel_data_revision": condition.vessel_data_revision,
        "item_count": len(condition.items),
        "message": (
            "Структура входных данных корректна. Исходные документы и технические "
            "значения требуют проверки человеком. Расчёт водоизмещения, дифферента "
            "и остойчивости не выполнялся."
        ),
    }


_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _FRONTEND_DIST.is_dir():
    app.mount("/ShipLoad", StaticFiles(directory=_FRONTEND_DIST, html=True), name="shipload")

    @app.get("/", include_in_schema=False)
    def frontend_redirect() -> RedirectResponse:
        return RedirectResponse("/ShipLoad/")
