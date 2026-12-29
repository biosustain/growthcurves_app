import io
import zipfile

import pandas as pd

from growthcurve_app.session_state import (
    build_session_state_zip,
    restore_session_state_from_zip,
)


def _corrupt_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("metadata.json", "{}")
        zf.writestr("dataframes/df_bad.csv", b"\xff\xfe\x00")
        zf.writestr("dataframes/df_ok.csv", "a,b\n1,2\n")
    return buf.getvalue()


def test_invalid_zip_leaves_state_even_with_clear():
    state = {"custom_id": "old", "df": pd.DataFrame({"a": [1]})}
    restored, warnings = restore_session_state_from_zip(state, b"not a zip", clear=True)
    assert not restored and warnings
    assert state["custom_id"] == "old" and "df" in state


def test_failed_entry_leaves_state_unchanged():
    state = {"custom_id": "old"}
    restored, warnings = restore_session_state_from_zip(
        state, _corrupt_zip(), clear=True
    )
    assert not restored
    assert state == {"custom_id": "old"}
    assert any("unchanged" in w for w in warnings)


def test_success_clears_then_restores():
    saved = build_session_state_zip({"custom_id": "new", "x": 1})
    state = {"custom_id": "old", "stale": 1}
    assert restore_session_state_from_zip(state, saved, clear=True) == (True, [])
    assert state == {"custom_id": "new", "x": 1}


def test_without_clear_merges():
    saved = build_session_state_zip({"custom_id": "new"})
    state = {"custom_id": "old", "keep": 1}
    restore_session_state_from_zip(state, saved)
    assert state == {"custom_id": "new", "keep": 1}


def test_restored_data_does_not_keep_the_calibration_of_the_previous_run():
    """An older session holds calibrated data and no flag: with the table and flag
    of the previous run left in place it would be calibrated again."""
    saved = build_session_state_zip(
        {"df_rolling": pd.DataFrame({"r1": [1.0]}), "analysis_curves": {}}
    )
    state = {
        "df_rolling": pd.DataFrame({"r1": [2.0]}),
        "df_processed": pd.DataFrame({"r1": [2.0]}),
        "od_is_calibrated": False,
        "od_calibration_table": pd.DataFrame({"a": [1]}),
        "analysis_fits": {"c": "fit of the previous run"},
        "keep": 1,
    }
    assert restore_session_state_from_zip(state, saved) == (True, [])
    assert set(state) == {"df_rolling", "analysis_curves", "keep"}
    assert state["df_rolling"]["r1"].tolist() == [1.0]


def test_the_calibration_flag_is_restored_under_its_new_name():
    saved = build_session_state_zip(
        {"df_rolling": pd.DataFrame({"r1": [1.0]}), "df_processed_calibrated": False}
    )
    state = {}
    restore_session_state_from_zip(state, saved)
    assert state["od_is_calibrated"] is False
    assert "df_processed_calibrated" not in state
