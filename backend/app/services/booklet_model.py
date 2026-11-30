"""Preview source-linked inputs in the supported stability-booklet layout."""
import re
from itertools import pairwise
from math import isfinite

from app.services.hydrostatic_table_extractor import extract_hydrostatic_tables
from app.services.vessel_document_extractor import extract_principal_particulars

_NUMBER = r"[+-]?\d+(?:\.\d+)?"
_KN_TRIM = re.compile(rf"THE KN TABLE APPLIES FOR TRIM\s*=\s*({_NUMBER})\s*M", re.I)
_KN_ANGLES = re.compile(r"^\s*DISPL\s*\|\s*(.+)$", re.M | re.I)
_KN_ROW = re.compile(rf"^\s*({_NUMBER})\s*\|\s*(.+)$", re.M)
_LIGHTSHIP = re.compile(r"^\s*LIGHTSHIP\s+" + r"\s+".join([rf"({_NUMBER})"] * 7) + r"\s*$", re.M | re.I)


def _numbers(line):
    values = line.split()
    if not values or not all(re.fullmatch(_NUMBER, value) for value in values):
        raise ValueError("Числовой ряд неполный или имеет неоднозначный формат.")
    return [float(value) for value in values]


def _kn_table(page, text, trim):
    angle_line = _KN_ANGLES.search(text)
    if not angle_line:
        raise ValueError("В таблице KN отсутствуют углы крена.")
    angles = _numbers(angle_line[1])
    rows = [[float(row[1]), *_numbers(row[2])] for row in _KN_ROW.finditer(text)]
    if (
        any(not isfinite(angle) or not 0 <= angle <= 180 for angle in angles)
        or any(a >= b for a, b in pairwise(angles))
        or len(rows) < 2
        or any(len(row) != len(angles) + 1 for row in rows)
        or any(a[0] >= b[0] for a, b in pairwise(rows))
        or any(not isfinite(cell) for row in rows for cell in row)
        or rows[0][0] <= 0
        or not isfinite(trim)
    ):
        raise ValueError("Числа KN не образуют однозначную таблицу.")
    return {"page": page, "trim_m": trim, "angles_deg": angles, "rows": rows}


def build_booklet_model(pages):
    hydro = extract_hydrostatic_tables(pages)
    particulars = extract_principal_particulars(pages)
    lbps = [candidate for candidate in particulars if candidate["field"] == "lbp_m"]
    lbp = lbps[0] if len({row["value"] for row in lbps}) == 1 else None
    kn_tables = []
    kn_issues = []
    lightships = []
    virtual_kg_pages = []
    for page, text in pages:
        trim = _KN_TRIM.search(text)
        if trim:
            try:
                kn_tables.append(_kn_table(page, text, float(trim[1])))
            except ValueError as exc:
                kn_issues.append({"page": page, "reason": str(exc)})
        if "SUMMARY OF LIGHTSHIP WEIGHT" in text.upper():
            for match in _LIGHTSHIP.finditer(text):
                mass, lcg, _, tcg, _, kg, _ = map(float, match.groups())
                values = (mass, lcg, tcg, kg)
                if mass > 0 and all(map(isfinite, values)):
                    lightships.append({"page": page, "mass_t": mass, "x_m": lcg, "y_m": tcg, "z_m": kg})
        if re.search(r"GZ\s*=\s*KN\s*-\s*\(KG\s*\+\s*GGO\)", text, re.I):
            virtual_kg_pages.append(page)
    return {
        "lbp": lbp,
        "lightship": lightships[0] if len(lightships) == 1 else None,
        "hydrostatics": hydro,
        "kn_tables": kn_tables,
        "kn_issues": kn_issues,
        "virtual_kg_pages": virtual_kg_pages,
    }
