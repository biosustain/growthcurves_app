"""Accessibility of the plate painter (C8, C9, C13 in pr91_review_plan.md). The
keyboard and the grid roles are in the component's JavaScript, not covered here."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_both_plate_painters_are_in_sync():
    auto = (REPO / "AutoGrowth/plate_painter.py").read_text(encoding="utf-8")
    micro = REPO / "MicroGrowth/src/ui_functions/plate_painter.py"
    note = (
        "Copied unchanged from MicroGrowth/src/ui_functions/plate_painter.py. "
        "Keep in sync.\n\n"
    )
    assert auto.count(note) == 1
    assert auto.replace(note, "") == micro.read_text(encoding="utf-8")


def test_wells_are_named_with_their_group_and_blank_state(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "MicroGrowth"))
    from src.functions.constants import PLATE_FORMATS
    from src.ui_functions.blank_grouping_ui import _painter_cells

    fmt = next(f for f in PLATE_FORMATS.values() if len(f.cols) == 12)
    groups = [["Group 1"] * len(fmt.cols) for _ in fmt.rows]
    groups[0][1] = "Group 2"
    a = [fmt.well(0, x) for x in range(5)]
    cells = _painter_cells(
        groups,
        {},
        fmt,
        name_by_well={a[0]: "WT", a[1]: "WT", a[2]: "BLANK", a[3]: "WT"},
        present_wells=set(a),
        remove_wells=[a[3]],
        painted_blanks={a[1]},
    )
    assert [c["description"] for c in cells[0][:5]] == [
        f"{a[0]} · WT · Group 1",
        f"{a[1]} · WT · Group 2 · blank",
        f"{a[2]} · BLANK · Group 1 · blank",
        f"{a[3]} · WT · not included",
        f"{a[4]} · not included",
    ]
    assert cells[0][0]["tooltip"] == "WT"  # hover: still just the sample
