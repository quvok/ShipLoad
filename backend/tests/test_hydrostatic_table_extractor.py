from app.services.hydrostatic_table_extractor import extract_hydrostatic_tables


def test_transposes_rows_and_preserves_draft_types_and_printed_units():
    text = """DRAFT (MOULDED) (m): 3.975 4.025
DRAFT (EXTREME) (m): 4.000 4.050
DISPL. IN S.W. (ton): 37509 38024
L.C.F FROM AP (m): 146.01 145.99
M.T.C. (ton-m/1cm): 1307.5 1311.9"""
    result = extract_hydrostatic_tables([(1, "Draft (m): 10"), (73, text), (74, text)])
    assert not result["issues"]
    assert result["row_count"] == 4
    assert [table["page"] for table in result["tables"]] == [73, 74]
    first = result["tables"][0]
    assert [column["key"] for column in first["columns"]] == [
        "moulded_draft_m", "extreme_draft_m", "displacement_sw_t", "lcf_from_ap_m",
        "mtc_tm_per_cm",
    ]
    assert first["rows"] == [(3.975, 4.0, 37509.0, 146.01, 1307.5), (4.025, 4.05, 38024.0, 145.99, 1311.9)]


def test_rejects_missing_cells_and_reversed_draft_without_shifting_values():
    text = """DRAFT (MOULDED) (m): 4.025 3.975
DRAFT (EXTREME) (m): 4.000 4.050
DISPL. IN S.W. (ton): 37509 38024"""
    result = extract_hydrostatic_tables([
        (73, text),
        (74, text.replace("37509 38024", "37509")),
    ])
    assert result["row_count"] == 0
    assert [issue["page"] for issue in result["issues"]] == [73, 74]
