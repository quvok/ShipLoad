# ruff: noqa: I001

from io import BytesIO

from pypdf import PdfWriter

from test_vessels_api import Base, TestingSession, client, engine, vessel_payload
from app.models import SourceDocumentRecord


def setup_function():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def _blank_pdf() -> bytes:
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(output)
    return output.getvalue()


def test_upload_pdf_stores_hash_and_marks_scanned_document_for_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main._DOCUMENT_STORAGE", tmp_path)
    vessel_id = client.post("/api/v1/vessels", json=vessel_payload()).json()["id"]
    response = client.post(
        f"/api/v1/vessels/{vessel_id}/documents",
        data={"document_type": "stability_booklet"},
        files={"file": ("stability.pdf", _blank_pdf(), "application/pdf")},
    )
    assert response.status_code == 201
    document = response.json()
    assert document["original_filename"] == "stability.pdf"
    assert document["document_type"] == "stability_booklet"
    assert document["extraction_status"] == "OCR_REQUIRED"
    assert len(document["sha256"]) == 64

    listed = client.get(f"/api/v1/vessels/{vessel_id}/documents")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    original = client.get(f"/api/v1/documents/{document['id']}/file")
    assert original.status_code == 200
    assert original.content.startswith(b"%PDF-")

    candidates = client.get(f"/api/v1/documents/{document['id']}/candidates")
    assert candidates.status_code == 200
    assert candidates.json()["candidates"] == []


def test_document_upload_rejects_non_pdf_and_duplicate(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main._DOCUMENT_STORAGE", tmp_path)
    vessel_id = client.post("/api/v1/vessels", json=vessel_payload()).json()["id"]
    url = f"/api/v1/vessels/{vessel_id}/documents"
    assert client.post(url, files={"file": ("notes.txt", b"not pdf", "text/plain")}).status_code == 415
    payload = _blank_pdf()
    first = client.post(url, files={"file": ("one.pdf", payload, "application/pdf")})
    assert first.status_code == 201
    duplicate = client.post(url, files={"file": ("copy.pdf", payload, "application/pdf")})
    assert duplicate.status_code == 409



def _seed_document_with_candidates(vessel_id: str) -> str:
    document_id = "00000000-0000-0000-0000-000000000123"
    session = TestingSession()
    try:
        session.add(SourceDocumentRecord(
            id=document_id,
            vessel_id=vessel_id,
            original_filename="particulars.pdf",
            stored_filename="particulars-review.pdf",
            media_type="application/pdf",
            size_bytes=100,
            sha256="a" * 64,
            document_type="ship_particulars",
            extraction_status="TEXT_EXTRACTED",
            extracted_candidates=[
                {
                    "field": "loa_m",
                    "value": 123.4,
                    "unit": "m",
                    "page": 2,
                    "matched_text": "LOA 123.4 m",
                    "status": "EXTRACTED",
                },
                {
                    "field": "lbp_m",
                    "value": 111.0,
                    "unit": "m",
                    "page": 2,
                    "matched_text": "LBP 111.0 m",
                    "status": "EXTRACTED",
                },
            ],
        ))
        session.commit()
    finally:
        session.close()
    return document_id


def test_candidate_approval_creates_immutable_revision_and_audit_record():
    vessel_id = client.post(
        "/api/v1/vessels",
        json={"name": "Review vessel", "vessel_type": "general_cargo"},
    ).json()["id"]
    document_id = _seed_document_with_candidates(vessel_id)

    pending = client.get(f"/api/v1/documents/{document_id}/candidates").json()
    assert pending["candidates"][0]["review_status"] == "PENDING"

    approved = client.post(
        f"/api/v1/documents/{document_id}/candidates/0/decision",
        json={
            "decision": "APPROVE",
            "reviewer_label": "Старший помощник",
            "approved_value": 124.0,
            "comment": "Исправлено после сверки с титульной таблицей.",
        },
    )
    assert approved.status_code == 201
    assert approved.json()["revision_number"] == 1

    revisions = client.get(f"/api/v1/vessels/{vessel_id}/data-revisions")
    assert revisions.status_code == 200
    assert len(revisions.json()) == 1
    revision = revisions.json()[0]
    assert revision["values"]["loa_m"] == 124.0
    assert revision["source_references"]["loa_m"]["page"] == 2
    assert revision["source_references"]["loa_m"]["proposed_value"] == 123.4
    assert revision["created_by"] == "Старший помощник"

    reviewed = client.get(f"/api/v1/documents/{document_id}/candidates").json()
    assert reviewed["candidates"][0]["review_status"] == "APPROVE"
    assert reviewed["candidates"][0]["decision"]["revision_number"] == 1

    second = client.post(
        f"/api/v1/documents/{document_id}/candidates/1/decision",
        json={"decision": "APPROVE", "reviewer_label": "Старший помощник"},
    )
    assert second.status_code == 201
    after_second = client.get(f"/api/v1/documents/{document_id}/candidates").json()
    assert after_second["candidates"][0]["decision"]["revision_number"] == 1
    assert after_second["candidates"][1]["decision"]["revision_number"] == 2

    duplicate = client.post(
        f"/api/v1/documents/{document_id}/candidates/0/decision",
        json={"decision": "REJECT", "reviewer_label": "Старший помощник"},
    )
    assert duplicate.status_code == 409


def test_candidate_rejection_does_not_create_vessel_revision():
    vessel_id = client.post(
        "/api/v1/vessels",
        json={"name": "Review vessel", "vessel_type": "general_cargo"},
    ).json()["id"]
    document_id = _seed_document_with_candidates(vessel_id)

    response = client.post(
        f"/api/v1/documents/{document_id}/candidates/1/decision",
        json={
            "decision": "REJECT",
            "reviewer_label": "Проверяющий",
            "comment": "Значение относится к другой системе измерений.",
        },
    )
    assert response.status_code == 201
    assert response.json()["revision_number"] is None
    assert client.get(f"/api/v1/vessels/{vessel_id}/data-revisions").json() == []


def test_candidate_approval_rejects_out_of_range_corrected_value():
    vessel_id = client.post(
        "/api/v1/vessels",
        json={"name": "Review vessel", "vessel_type": "general_cargo"},
    ).json()["id"]
    document_id = _seed_document_with_candidates(vessel_id)
    response = client.post(
        f"/api/v1/documents/{document_id}/candidates/0/decision",
        json={
            "decision": "APPROVE",
            "reviewer_label": "Проверяющий",
            "approved_value": 1500,
        },
    )
    assert response.status_code == 422



def test_candidate_review_rejects_inconsistent_dimensions_in_new_revision():
    vessel_id = client.post(
        "/api/v1/vessels",
        json={"name": "Review vessel", "vessel_type": "general_cargo"},
    ).json()["id"]
    document_id = _seed_document_with_candidates(vessel_id)

    first = client.post(
        f"/api/v1/documents/{document_id}/candidates/0/decision",
        json={
            "decision": "APPROVE",
            "reviewer_label": "Проверяющий",
            "approved_value": 100,
        },
    )
    assert first.status_code == 201

    inconsistent = client.post(
        f"/api/v1/documents/{document_id}/candidates/1/decision",
        json={
            "decision": "APPROVE",
            "reviewer_label": "Проверяющий",
            "approved_value": 111,
        },
    )
    assert inconsistent.status_code == 422


def test_candidate_review_rejects_blank_reviewer_label():
    vessel_id = client.post(
        "/api/v1/vessels",
        json={"name": "Review vessel", "vessel_type": "general_cargo"},
    ).json()["id"]
    document_id = _seed_document_with_candidates(vessel_id)
    response = client.post(
        f"/api/v1/documents/{document_id}/candidates/0/decision",
        json={"decision": "APPROVE", "reviewer_label": "   "},
    )
    assert response.status_code == 422


def test_document_first_import_is_atomic_and_creates_draft(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main._DOCUMENT_STORAGE", tmp_path)
    route = "/api/v1/imports"
    failed = client.post(route, files={"file": ("broken.pdf", b"%PDF-broken", "application/pdf")})
    assert failed.status_code == 422
    assert client.get("/api/v1/vessels").json() == []
    assert list(tmp_path.iterdir()) == []

    valid = client.post(
        route,
        data={"vessel_type": "tanker"},
        files={"file": ("Test Tanker.pdf", _blank_pdf(), "application/pdf")},
    )
    assert valid.status_code == 201
    vessel, document = valid.json()["vessel"], valid.json()["document"]
    assert vessel["name"] == "Test Tanker"
    assert vessel["data_status"] == "DRAFT"
    assert vessel["loa_m"] is None
    assert document["vessel_id"] == vessel["id"]
    assert client.get(f"/api/v1/documents/{document['id']}/file").content == _blank_pdf()


def test_stability_estimate_requires_reviewed_source_and_matches_reference(tmp_path, monkeypatch):
    from test_stability import _HYDRO, _KN, _LIGHTSHIP

    monkeypatch.setattr("app.main._DOCUMENT_STORAGE", tmp_path)
    created = client.post("/api/v1/vessels", json=vessel_payload())
    assert created.status_code == 201
    vessel_id = created.json()["id"]
    uploaded = client.post(
        f"/api/v1/vessels/{vessel_id}/documents",
        files={"file": ("tanker.pdf", _blank_pdf(), "application/pdf")},
        data={"document_type": "stability_booklet"},
    )
    assert uploaded.status_code == 201
    document = uploaded.json()
    monkeypatch.setattr("app.main._read_booklet_pages", lambda _: [
        (2, "Length Between Perpendiculars : 283.100 m"), (88, _HYDRO),
        (115, _KN), (165, _LIGHTSHIP), (154, "GZ = KN - (KG + GGo) x sin A"),
    ])
    reference = client.get(f"/api/v1/documents/{document['id']}/booklet-model")
    assert reference.status_code == 200
    assert reference.json()["model"]["lightship"]["page"] == 165
    condition = client.post("/api/v1/loading-conditions", json={
        "vessel_id": vessel_id, "name": "Контрольное условие", "vessel_data_revision": "draft",
        "items": [{
            "item_id": "load", "description": "Суммарная загрузка", "kind": "cargo", "mass_kg": 77506100,
            "source_reference": "Booklet p. 149",
            "position": {
                "x_m": 156.799, "y_m": 0, "z_m": 17, "position_source": "Booklet p. 149 + test assumptions",
            },
        }],
    })
    assert condition.status_code == 201
    url = f"/api/v1/loading-conditions/{condition.json()['id']}/stability-estimate"
    payload = {
        "document_id": document["id"], "reviewed_sha256": "0" * 64,
        "confirm_coordinate_reference": True, "include_booklet_lightship": True,
        "booklet_tcg_positive": "port", "water": "sea",
    }
    assert client.post(url, json=payload).status_code == 409
    payload["reviewed_sha256"] = document["sha256"]
    result = client.post(url, json=payload)
    assert result.status_code == 200, result.text
    summary = result.json()
    assert abs(summary["displacement_t"] - 124593.3) < 0.001
    assert abs(summary["drafts"]["fore_extreme_m"] - 11.575) < 0.001
    assert abs(summary["drafts"]["aft_extreme_m"] - 11.576) < 0.001
    assert summary["center_m"]["y_m"] > 0
    assert summary["gz"] is None and summary["gz_issue"]
