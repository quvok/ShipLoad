import pytest

from app.calculations.interpolation import TableRangeError
from app.calculations.stability import corrected_gm, estimate_drafts, estimate_gz
from app.services.booklet_model import build_booklet_model

# The bracketing values on physical page 88 of the Tanker B booklet.
_HYDRO = """DRAFT (MOULDED) (m): 11.525 11.575
DRAFT (EXTREME) (m): 11.550 11.600
DISPL. IN S.W. (ton): 124262 124914
DISPL. IN F.W. (ton): 121231 121867
L.C.F FROM AP (m): 131.75 131.62
L.C.B FROM AP (m): 142.64 142.58
M.T.C. (ton-m/1cm): 2556.4 2568.1
K.M.T. (m): 26.33 26.28
"""
_KN = """THE KN TABLE APPLIES FOR TRIM = 0.000 M IN UPRIGHT CONDITION
DISPL | 0.1 30.0
120000 | 0.050 13.0
130000 | 0.051 13.5
"""
_LIGHTSHIP = """2.10 SUMMARY OF LIGHTSHIP WEIGHT
LIGHTSHIP 47087.2 119.245 5614901 -0.106 -5004 16.538 778717
"""


def model_fixture():
    return build_booklet_model([
        (2, "Length Between Perpendiculars : 283.100 m"),
        (88, _HYDRO), (115, _KN), (165, _LIGHTSHIP),
        (154, "GZ = KN - (KG + GGo) x sin A"),
    ])


def test_tanker_reference_matches_printed_drafts_within_one_mm():
    model = model_fixture()
    table = model["hydrostatics"]["tables"][0]
    keys = [column["key"] for column in table["columns"]]
    hydrostatics = [dict(zip(keys, row, strict=True)) for row in table["rows"]]
    result = estimate_drafts(hydrostatics, displacement_t=124593.3, lcg_m=142.606, lbp_m=283.1)
    # Booklet physical page 149 gives extreme FP 11.575, AP 11.576 m.
    assert result["fore_extreme_m"] == pytest.approx(11.575, abs=0.001)
    assert result["aft_extreme_m"] == pytest.approx(11.576, abs=0.001)
    assert result["fore_moulded_m"] == pytest.approx(result["fore_extreme_m"] - 0.025)
    with pytest.raises(TableRangeError):
        estimate_drafts(hydrostatics, displacement_t=110000, lcg_m=143, lbp_m=283.1)


def test_booklet_sources_and_invalid_kn_rows():
    model = model_fixture()
    assert model["lbp"]["value"] == 283.1
    assert model["lightship"] == {"page": 165, "mass_t": 47087.2, "x_m": 119.245, "y_m": -0.106, "z_m": 16.538}
    assert model["kn_tables"][0]["angles_deg"] == [0.1, 30.0]
    assert model["virtual_kg_pages"] == [154]
    partial = build_booklet_model([(115, _KN.replace("0.051 13.5", "0.051"))])
    assert partial["kn_issues"][0]["page"] == 115
    assert partial["kn_tables"] == []


def test_gm_gz_with_documented_free_surfaces_and_no_extrapolation():
    gm = corrected_gm(displacement_t=125000, kg_m=16, kmt_m=26, free_surface_moments_tm=[25000, 100000])
    assert gm["gm_corrected_m"] == pytest.approx(9)
    curves = model_fixture()["kn_tables"]
    gz = estimate_gz(curves, displacement_t=125000, trim_m=0, kg_m=16, tcg_m=0,
                     corrections_m={0.1: 0.001745328, 30.0: 0.5})
    assert gz[1]["gz_starboard_m"] == pytest.approx(13.25 - 8 - 0.5)
    assert gz[1]["gz_starboard_m"] == gz[1]["gz_port_m"]
    with pytest.raises(ValueError, match="Дифферент"):
        estimate_gz(curves, displacement_t=125000, trim_m=1, kg_m=16, tcg_m=0,
                    corrections_m={0.1: 0, 30.0: 0})


def test_nominal_ballast_tank_candidate_keeps_original_tcg_sign():
    text = """WATER BALLAST TANKS (S.G=1.025)
FWD DEEP W.B.TK(P) 137 - 161 2127.1 2180.3 263.115 8.473 14.471 5448
FWD DEEP W.B.TK(S) 137 - 161 2133.0 2186.3 263.090 -8.458 14.439 5448
TOTAL - 71510.8 73298.3 162.150 -0.004 10.668 332788
"""
    tanks = build_booklet_model([(10, text)])["tanks"]
    assert len(tanks) == 2
    assert tanks[0]["kind"] == "ballast" and tanks[0]["nominal_capacity_m3"] == 2127.1
    assert [row["full_y_in_book_m"] for row in tanks] == [8.473, -8.458]
