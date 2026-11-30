"""Booklet-based, small-trim stability estimates with bounded interpolation."""
from math import cos, fsum, isfinite, radians, sin

from app.calculations.interpolation import linear_interpolate


def estimate_drafts(hydrostatics, *, displacement_t, lcg_m, lbp_m, water="sea"):
    """Return moulded and extreme drafts at AP/FP, positive trim by stern."""
    if water not in {"sea", "fresh"} or not all(map(isfinite, (displacement_t, lcg_m, lbp_m))):
        raise ValueError("Некорректные параметры расчёта осадки.")
    if lbp_m <= 0 or displacement_t <= 0:
        raise ValueError("Водоизмещение и LBP должны быть положительными.")
    mass_field = "displacement_sw_t" if water == "sea" else "displacement_fw_t"
    required_fields = (
        "moulded_draft_m", "extreme_draft_m", "lcf_from_ap_m",
        "lcb_from_ap_m", "mtc_tm_per_cm", "kmt_m",
    )
    at_mass = {
        field: linear_interpolate(displacement_t, [(row[mass_field], row[field]) for row in hydrostatics])
        for field in required_fields
    }
    if at_mass["mtc_tm_per_cm"] <= 0 or not 0 <= at_mass["lcf_from_ap_m"] <= lbp_m:
        raise ValueError("MTC или положение LCF вне области расчёта.")
    trim_m = displacement_t * (at_mass["lcb_from_ap_m"] - lcg_m) / (100 * at_mass["mtc_tm_per_cm"])
    # Bound the small-angle approximation used by this preliminary model.
    if abs(trim_m) > 0.01 * lbp_m:
        raise ValueError("Для этого дифферента требуется гидростатика с учётом наклонной ватерлинии.")
    aft_shift = at_mass["lcf_from_ap_m"] * trim_m / lbp_m
    forward_shift = aft_shift - trim_m
    return {
        "trim_by_stern_m": trim_m,
        "equivalent_moulded_m": at_mass["moulded_draft_m"],
        "equivalent_extreme_m": at_mass["extreme_draft_m"],
        "fore_moulded_m": at_mass["moulded_draft_m"] + forward_shift,
        "aft_moulded_m": at_mass["moulded_draft_m"] + aft_shift,
        "fore_extreme_m": at_mass["extreme_draft_m"] + forward_shift,
        "aft_extreme_m": at_mass["extreme_draft_m"] + aft_shift,
        "lcf_from_ap_m": at_mass["lcf_from_ap_m"],
        "lcb_from_ap_m": at_mass["lcb_from_ap_m"],
        "mtc_tm_per_cm": at_mass["mtc_tm_per_cm"],
        "kmt_m": at_mass["kmt_m"],
    }


def corrected_gm(*, displacement_t, kg_m, kmt_m, free_surface_moments_tm):
    if not isfinite(displacement_t) or displacement_t <= 0:
        raise ValueError("Водоизмещение должно быть положительным.")
    if any(not isfinite(moment) or moment < 0 for moment in free_surface_moments_tm):
        raise ValueError("Моменты свободной поверхности должны быть конечными и неотрицательными.")
    if not all(map(isfinite, (kg_m, kmt_m))):
        raise ValueError("KG и KM должны быть конечными.")
    fsc_m = fsum(free_surface_moments_tm) / displacement_t
    return {"kg_m": kg_m, "fsc_m": fsc_m, "gm_uncorrected_m": kmt_m - kg_m, "gm_corrected_m": kmt_m - kg_m - fsc_m}


def estimate_gz(curves, *, displacement_t, trim_m, kg_m, tcg_m, corrections_m):
    """Interpolate KN by displacement and tabulated trim, then subtract corrections by angle."""
    if not all(map(isfinite, (displacement_t, trim_m, kg_m, tcg_m))) or displacement_t <= 0:
        raise ValueError("Некорректные исходные данные для диаграммы GZ.")
    if len({curve['trim_m'] for curve in curves}) != len(curves):
        raise ValueError("Повторяющиеся таблицы KN для одного дифферента.")
    if not curves:
        raise ValueError("Не удалось извлечь таблицы KN.")
    by_trim = sorted(curves, key=lambda curve: curve["trim_m"])
    if not by_trim[0]["trim_m"] <= trim_m <= by_trim[-1]["trim_m"]:
        raise ValueError("Дифферент выходит за пределы таблиц KN.")
    closest_lower = max((curve for curve in by_trim if curve["trim_m"] <= trim_m), key=lambda curve: curve["trim_m"])
    closest_upper = min((curve for curve in by_trim if curve["trim_m"] >= trim_m), key=lambda curve: curve["trim_m"])
    bracketing = [closest_lower] if closest_lower is closest_upper else [closest_lower, closest_upper]
    angles = closest_lower["angles_deg"]
    if any(curve["angles_deg"] != angles for curve in bracketing):
        raise ValueError("Углы крена в смежных таблицах KN различаются.")
    if set(corrections_m) != set(angles) or any(not isfinite(value) or value < 0 for value in corrections_m.values()):
        raise ValueError("Нужна поправка свободной поверхности в метрах для каждого угла KN.")
    points = []
    for index, angle in enumerate(angles):
        kn_by_trim = [
            (curve["trim_m"], linear_interpolate(displacement_t, [(row[0], row[index + 1]) for row in curve["rows"]]))
            for curve in bracketing
        ]
        kn = kn_by_trim[0][1] if len(kn_by_trim) == 1 else linear_interpolate(trim_m, kn_by_trim)
        theta = radians(angle)
        common = kn - kg_m * sin(theta) - corrections_m[angle]
        # Curves describe heel to each side relative to upright, not displacement at equilibrium list.
        offset = tcg_m * cos(theta)
        points.append({"angle_deg": angle, "kn_m": kn, "gz_starboard_m": common - offset, "gz_port_m": common + offset})
    return points
