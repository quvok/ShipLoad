"""Read a reviewed tank sounding table without extrapolation."""
import csv
import hashlib
import io
import json
from itertools import pairwise
from math import isfinite

from app.calculations.interpolation import linear_interpolate

COLUMNS = ("sounding_m", "volume_m3", "lcg_m", "tcg_m", "vcg_m", "fsm_tm")


def read_calibration(text, *, source, reference_density, trim_m):
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    if tuple(cell.strip().lower() for cell in next(reader, [])) != COLUMNS:
        raise ValueError("Столбцы CSV: " + ",".join(COLUMNS))
    rows = []
    for line, fields in enumerate(reader, start=2):
        if not any(cell.strip() for cell in fields):
            continue
        try:
            row = [float(cell) for cell in fields]
        except ValueError as exc:
            raise ValueError(f"Строка {line}: ожидаются числа с десятичной точкой.") from exc
        if len(row) != len(COLUMNS) or not all(isfinite(value) for value in row):
            raise ValueError(f"Строка {line}: проверьте число столбцов и значения.")
        sounding, volume, lcg, tcg, vcg, moment = row
        if not (0 <= sounding <= 150 and 0 <= volume <= 1_000_000 and moment >= 0):
            raise ValueError(f"Строка {line}: замер, объём или FSM вне допустимого диапазона.")
        if max(abs(lcg), abs(tcg), abs(vcg)) > 1000 or moment > 1e9:
            raise ValueError(f"Строка {line}: координаты или FSM вне допустимого диапазона.")
        rows.append(row)
    if len(rows) < 2 or any(a[0] >= b[0] or a[1] > b[1] for a, b in pairwise(rows)):
        raise ValueError("Нужны минимум две строки со строго возрастающими замерами и неубывающими объёмами.")
    table = {"source": source, "reference_density": reference_density, "trim_m": trim_m, "rows": rows}
    table["revision"] = hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()
    return table


def resolve_sounding(table, *, sounding_m, density, trim_m, revision):
    if revision != table["revision"]:
        raise ValueError("Калибровка изменилась. Откройте текущую таблицу и повторите ввод замера.")
    if abs(trim_m - table["trim_m"]) > 1e-6:
        raise ValueError("Таблица не применима для указанного дифферента.")
    rows = table["rows"]
    values = [
        linear_interpolate(sounding_m, [(row[0], row[index]) for row in rows])
        for index in range(1, len(COLUMNS))
    ]
    volume, lcg, tcg, vcg, moment = values
    if volume <= 0:
        raise ValueError("При данном замере танк пуст. Уберите эту позицию из загрузки.")
    return {
        "mass_kg": volume * density * 1000,
        "position": {"x_m": lcg, "y_m": tcg, "z_m": vcg, "position_source": table["source"]},
        "fsm_tm": moment * density / table["reference_density"],
        "source": table["source"],
        "revision": revision,
        "sounding_m": sounding_m,
        "density": density,
        "trim_m": trim_m,
    }
