"""Read explicitly labelled, transposed hydrostatic tables from a PDF text layer."""
import re
from collections.abc import Iterable
from itertools import pairwise
from math import isfinite

_FIELDS = {
    "DRAFT(MOULDED)(M)": ("moulded_draft_m", "Теоретическая осадка, м"),
    "DRAFT(EXTREME)(M)": ("extreme_draft_m", "Габаритная осадка, м"),
    "VOLUME(MOULDED)(M3)": ("moulded_volume_m3", "Теоретический объём, м³"),
    "DISPL.INS.W.(TON)": ("displacement_sw_t", "Водоизмещение S.W., т"),
    "DISPL.INF.W.(TON)": ("displacement_fw_t", "Водоизмещение F.W., т"),
    "L.C.FFROMAP(M)": ("lcf_from_ap_m", "LCF от AP, м"),
    "L.C.BFROMAP(M)": ("lcb_from_ap_m", "LCB от AP, м"),
    "V.C.BABOVEB.L.(M)": ("vcb_above_bl_m", "VCB над BL, м"),
    "T.P.C.(TON/1CM)": ("tpc_t_per_cm", "TPC, т/см"),
    "M.T.C.(TON-M/1CM)": ("mtc_tm_per_cm", "MTC, т·м/см"),
    "K.M.T.(M)": ("kmt_m", "KMT, м"),
}
_REQUIRED_LABELS = {"DRAFT(MOULDED)(M)", "DRAFT(EXTREME)(M)", "DISPL.INS.W.(TON)"}
_ASCENDING = _REQUIRED_LABELS | {"DISPL.INF.W.(TON)", "VOLUME(MOULDED)(M3)"}
_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _parse_page(text: str) -> tuple[dict[str, list[float]], str | None]:
    fields: dict[str, list[float]] = {}
    malformed = set()
    for line in text.splitlines():
        label, delimiter, values = line.partition(":")
        key = "".join(label.upper().split())
        if not delimiter or key not in _FIELDS:
            continue
        parts = values.split()
        if key in fields or not parts or not all(_NUMBER.fullmatch(part) for part in parts):
            malformed.add(key)
        else:
            fields[key] = [float(part) for part in parts]

    observed = fields.keys() | malformed
    if not (_REQUIRED_LABELS <= observed or len(observed & _REQUIRED_LABELS) >= 2 and len(observed) >= 4):
        return {}, None
    if malformed or not _REQUIRED_LABELS <= fields.keys():
        return {}, "Есть пропущенные, повторяющиеся или нечитаемые ряды."

    size = len(fields["DRAFT(MOULDED)(M)"])
    if any(len(values) != size or not all(isfinite(value) for value in values) for values in fields.values()):
        return {}, "Ряды содержат разное число значений или некорректные числа."
    if any(
        values[0] <= 0 or any(left >= right for left, right in pairwise(values))
        for key, values in fields.items() if key in _ASCENDING
    ):
        return {}, "Осадки, объёмы и водоизмещения должны возрастать внутри фрагмента."
    return fields, None


def extract_hydrostatic_tables(pages: Iterable[tuple[int, str]]) -> dict:
    """Preserve page and printed units. Reject ambiguous row alignment."""
    tables = []
    issues = []
    for page, text in pages:
        fields, reason = _parse_page(text)
        if reason:
            issues.append({"page": page, "reason": reason})
        if not fields:
            continue
        keys = [key for key in _FIELDS if key in fields]
        tables.append({
            "page": page,
            "columns": [{"key": _FIELDS[key][0], "label": _FIELDS[key][1]} for key in keys],
            "rows": list(zip(*(fields[key] for key in keys), strict=True)),
        })

    return {
        "tables": tables,
        "issues": issues,
        "row_count": sum(len(table["rows"]) for table in tables),
    }
