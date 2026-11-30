"""Preview source-linked inputs in the supported stability-booklet layout."""
import re
from itertools import pairwise
from math import isfinite

from app.services.hydrostatic_table_extractor import extract_hydrostatic_tables
from app.services.vessel_document_extractor import extract_principal_particulars

_NUMBER = r"[+-]?\d+(?:\.\d+)?"
_KN_TRIM = re.compile(rf"THE KN TABLE APPLIES FOR TRIM\s*=\s*({_NUMBER})\s*M", re.IGNORECASE)
_KN_ANGLES = re.compile(r"^\s*DISPL\s*\|\s*(.+)$", re.MULTILINE | re.IGNORECASE)
_KN_ROW = re.compile(rf"^\s*({_NUMBER})\s*\|\s*(.+)$", re.MULTILINE)
_LIGHTSHIP = re.compile(r"^\s*LIGHTSHIP\s+" + r"\s+".join([rf"({_NUMBER})"] * 7) + r"\s*$", re.MULTILINE | re.IGNORECASE)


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


_TANK_SECTIONS = {
    "WATER BALLAST TANKS": "ballast",
    "FRESH WATER TANKS": "fresh_water",
    "HEAVY FUEL OIL TANKS": "fuel_oil",
    "DIESEL OIL TANKS": "diesel_oil",
    "MARINE DIESEL OIL TANKS": "diesel_oil",
    "LUBRICATING OIL TANKS": "lubricating_oil",
}
_TANK_LINE = re.compile(
    r"^(.+?)\s+(-?\d+)\s+-\s+(-?\d+)\s+"
    + r"\s+".join([rf"({_NUMBER})"] * 6)
    + r"\s*$"
)


def _tank_candidates(page, text):
    candidates = []
    kind = None
    for line in text.splitlines():
        value = line.strip()
        uppercase = value.upper()
        if "TANKS" in uppercase and not _TANK_LINE.fullmatch(value):
            kind = next((kind for label, kind in _TANK_SECTIONS.items() if uppercase.startswith(label)), None)
        match = _TANK_LINE.fullmatch(value) if kind else None
        if match:
            name, _, _, volume, _, lcg, tcg, vcg, inertia = match.groups()
            numbers = tuple(map(float, (volume, lcg, tcg, vcg, inertia)))
            if len(name) <= 80 and numbers[0] > 0 and numbers[4] >= 0 and all(map(isfinite, numbers)):
                candidates.append({
                    "page": page, "name": name, "kind": kind, "nominal_capacity_m3": numbers[0],
                    "full_x_m": numbers[1], "full_y_in_book_m": numbers[2], "full_z_m": numbers[3],
                    "max_inertia_m4": numbers[4],
                })
    return candidates


def build_booklet_model(pages):
    hydro = extract_hydrostatic_tables(pages)
    particulars = extract_principal_particulars(pages)
    lbps = [candidate for candidate in particulars if candidate["field"] == "lbp_m"]
    lbp = lbps[0] if len({row["value"] for row in lbps}) == 1 else None
    kn_tables = []
    kn_issues = []
    lightships = []
    virtual_kg_pages = []
    tanks = []
    for page, text in pages:
        tanks.extend(_tank_candidates(page, text))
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
        if re.search(r"GZ\s*=\s*KN\s*-\s*\(KG\s*\+\s*GGO\)", text, re.IGNORECASE):
            virtual_kg_pages.append(page)
    return {
        "lbp": lbp,
        "lightship": lightships[0] if len(lightships) == 1 else None,
        "hydrostatics": hydro,
        "kn_tables": kn_tables,
        "kn_issues": kn_issues,
        "tanks": tanks,
        "virtual_kg_pages": virtual_kg_pages,
    }
