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
    restored, warnings = restore_session_state_from_zip(
        state, b"not a zip", clear=True
    )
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
