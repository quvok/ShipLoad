import pytest

from app.calculations.interpolation import TableRangeError
from app.services.tank_calibration import read_calibration, resolve_sounding

_CSV = ("sounding_m,volume_m3,lcg_m,tcg_m,vcg_m,fsm_tm\n"
        "0.5,20,45,2,1,12\n"
        "1.5,60,46,2,1.5,24\n")


def test_sounding_interpolates_and_scales_fsm_by_density():
    table = read_calibration(_CSV, source="Tank book p. 38", reference_density=1.0, trim_m=0)
    result = resolve_sounding(table, sounding_m=1, density=1.025, trim_m=0, revision=table["revision"])
    assert result["mass_kg"] == pytest.approx(41000)
    assert result["position"]["x_m"] == pytest.approx(45.5)
    assert result["position"]["z_m"] == pytest.approx(1.25)
    assert result["fsm_tm"] == pytest.approx(18.45)
    assert result["revision"] == table["revision"]


def test_sounding_rejects_out_of_range_or_changed_table():
    table = read_calibration(_CSV, source="Tank book p. 38", reference_density=1.0, trim_m=0)
    with pytest.raises(TableRangeError):
        resolve_sounding(table, sounding_m=2, density=1, trim_m=0, revision=table["revision"])
    with pytest.raises(ValueError, match="дифферента"):
        resolve_sounding(table, sounding_m=1, density=1, trim_m=0.5, revision=table["revision"])
    with pytest.raises(ValueError, match="изменилась"):
        resolve_sounding(table, sounding_m=1, density=1, trim_m=0, revision="0" * 64)


@pytest.mark.parametrize("invalid", [
    _CSV.replace("1.5,60", "0.5,60"),
    _CSV.replace("1.5,60", "1.5,10"),
    _CSV.replace("1.5,60", "1.5,nan"),
])
def test_invalid_calibration_is_rejected(invalid):
    with pytest.raises(ValueError):
        read_calibration(invalid, source="Tank book", reference_density=1.0, trim_m=0)
