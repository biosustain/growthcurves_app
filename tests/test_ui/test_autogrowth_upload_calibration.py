from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from growthcurve_app.session_state import (
    build_session_state_zip,
    restore_session_state_from_zip,
)


def test_apply_uses_saved_od_calibration_when_adjustment_is_pending(monkeypatch):
    repo = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(repo)
    start_time = pd.Timestamp("2025-06-16 18:00:00")
    timestamps = pd.date_range(start_time, periods=4, freq="5s")
    readings = [1.0, 2.0, 3.0, 4.0]
    session = {
        "df_raw_od_data": pd.DataFrame(
            {"timestamp_rounded": timestamps, "reactor": "r1", "od_reading": readings}
        ),
        "df_wide_raw_od_data": pd.DataFrame({"r1": readings}, index=timestamps),
        "start_time": start_time,
        "df_od_adjustment": pd.DataFrame({"reactor": ["r1", "r1"], "od": [0.03, 0.75]}),
        "od_adjustment_upload_name": "calibration.csv",
        "is_df_rolling_adjusted": False,
    }
    saved_session = build_session_state_zip(session)

    app = AppTest.from_file(str(repo / "AutoGrowth/app.py"), default_timeout=30)
    assert restore_session_state_from_zip(app.session_state, saved_session) == (
        True,
        [],
    )
    app.run()
    assert not app.exception
    assert app.session_state["is_df_rolling_adjusted"] is False

    next(
        button
        for button in app.button
        if button.label == "Apply options to uploaded data"
    ).click().run()

    assert not app.exception
    assert app.session_state["is_df_rolling_adjusted"] is True
    assert app.session_state["df_rolling"]["r1"].iloc[[0, -1]].tolist() == [0.03, 0.75]
