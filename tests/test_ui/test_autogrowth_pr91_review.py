"""Review comments of PR #91 on the Upload Data page (C4-C7, C10 in
pr91_review_plan.md)."""

import io
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from growthcurve_app.session_state import (
    build_session_state_zip,
    restore_session_state_from_zip,
)

REPO = Path(__file__).resolve().parents[2]
START = pd.Timestamp("2025-06-16 18:00:00")


def _csv(n=60, step_s=60.0, offset_s=1.4):
    """PioReactor export of reactors 1 and 2 (numeric names), read 0.5 s apart."""
    rows = []
    for i in range(n):
        for j, r in enumerate((1, 2)):
            t = START + pd.Timedelta(seconds=offset_s + i * step_s + 0.5 * j)
            rows.append((str(t), r, 0.1 + 0.01 * i))
    cols = ["timestamp_localtime", "pioreactor_unit", "od_reading"]
    return pd.DataFrame(rows, columns=cols).to_csv(index=False)


def _restored(monkeypatch, csv, **options):
    """App with a restored session of the uploaded csv (so without the file)."""
    monkeypatch.chdir(REPO)
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    import process_data

    state = {}
    monkeypatch.setattr(process_data.st, "session_state", state)
    raw, wide, msg = process_data.process_od_pioreactor(
        io.StringIO(csv), round_time=5, **options
    )
    monkeypatch.undo()
    monkeypatch.chdir(REPO)
    saved = build_session_state_zip(
        {
            "df_raw_od_data": raw,
            "df_wide_raw_od_data": wide,
            "start_time": state["start_time"],
            "reactor_type": "PioReactor",
            "upload_loading_summary_msg": msg,
        }
    )
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    restore_session_state_from_zip(app.session_state, saved)
    app.run()
    assert not app.exception
    return app


def _apply(app):
    next(
        b for b in app.button if b.label == "Apply options to uploaded data"
    ).click().run()
    assert not app.exception


def _slider(app, start):
    return next(s for s in app.slider if s.label.startswith(start))


def test_c5_exact_timestamps_apply_to_a_restored_session(monkeypatch):
    app = _restored(monkeypatch, _csv())
    assert len(app.session_state["df_wide_raw_od_data"]) == 60  # rounded together
    app.checkbox(key="opt_exact_timestamps").check().run()
    _apply(app)
    wide = app.session_state["df_wide_raw_od_data"]
    assert len(wide) == 120 and wide.notna().sum().tolist() == [60, 60]
    assert wide.index[0] == START + pd.Timedelta(seconds=1.4)
    assert app.session_state["df_rolling"].notna().sum().tolist() == [60, 60]

    # and back to rounded times
    app.checkbox(key="opt_exact_timestamps").uncheck().run()
    _apply(app)
    assert len(app.session_state["df_wide_raw_od_data"]) == 60


def test_c5_aggregated_reads_cannot_become_exact(monkeypatch):
    csv = _csv(n=200, step_s=5.0)
    app = _restored(monkeypatch, csv, aggregate_high_frequency_raw_data=True)
    before = app.session_state["df_wide_raw_od_data"]
    app.checkbox(key="opt_exact_timestamps").check().run()
    _apply(app)
    assert any("Upload the original OD file" in w.value for w in app.warning)
    pd.testing.assert_frame_equal(app.session_state["df_wide_raw_od_data"], before)


def test_c5_chibio_reads_are_processed_again(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    import process_data

    files = []
    for name in ("M0.csv", "M1.csv"):
        f = io.StringIO("exp_time,od_measured\n0.2,0.1\n60.4,0.2\n")
        f.name = name
        files.append(f)
    raw, _, _ = process_data.process_chibio_data(files, round_time=5)
    raw = pd.read_csv(io.StringIO(raw.to_csv()), index_col=0)
    reads = process_data.stored_raw_reads(raw, "Chi.Bio")
    _, wide, _ = process_data.process_chibio_data(reads, exact_timestamps=True)
    assert wide.index.tolist() == [0.2, 60.4]
    assert list(wide.columns) == ["M0.csv", "M1.csv"]
    assert process_data.stored_raw_reads(raw[["exp_time"]], "Chi.Bio") is None


def test_c10_exact_timestamps_are_not_aggregated(monkeypatch):
    csv = _csv(n=20, step_s=5.0)
    app = _restored(
        monkeypatch, csv, aggregate_high_frequency_raw_data=True, exact_timestamps=True
    )
    assert len(app.session_state["df_wide_raw_od_data"]) == 40
    assert "Aggregated" not in app.session_state["upload_loading_summary_msg"]


def test_c4_reactor_type_change_clears_the_dilution_events(monkeypatch):
    app = _restored(monkeypatch, _csv())
    for key, value in {
        "turbidostat_meta_upload_bytes": b"x",
        "turbidostat_meta_upload_name": "events.csv",
        "analysis_events_seen": "x",
        "analysis_dilution_mode": "events",
        "analysis_curves": {"c": {}},
        "batch_min_fold": 1.1,
        "analysis_saved_options": {"batch": {"batch_min_fold": 1.8}},
    }.items():
        app.session_state[key] = value
    next(
        g for g in app.button_group if g.label == "Choose a supported reactor type"
    ).set_value("Chi.Bio").run()
    assert not app.exception
    for key in (
        "turbidostat_meta_upload_bytes",
        "turbidostat_meta_upload_name",
        "analysis_dilution_mode",
        "analysis_curves",
    ):
        assert key not in app.session_state, key
    assert app.session_state["batch_min_fold"] == 1.8


def test_c6_a_reactor_window_outside_the_global_window_is_kept(monkeypatch):
    app = _restored(monkeypatch, _csv(n=241, step_s=300.0))  # 20 h
    _apply(app)
    full = _slider(app, "Global").value
    _slider(app, "Time window for 1").set_value((3.0, 10.0)).run()
    _slider(app, "Global").set_value((12.0, 18.0)).run()
    assert not app.exception
    assert app.session_state["dashboard_time_ranges"] == {"1": (3.0, 10.0)}
    df = app.session_state["df_rolling"]
    assert df["1"].notna().sum() == 0 and df["2"].notna().sum() > 0
    assert any("outside the global time window: 1 (" in w.value for w in app.warning)

    # the analysis runs on the other reactor
    app.switch_page("1_growth_analysis.py").run()
    for mode in ("none", "auto"):
        app.pills(key="analysis_dilution_mode").set_value(mode).run()
        next(b for b in app.button if b.label == "Run Analysis").click().run()
        assert not app.exception
        curves = app.session_state["analysis_curves"].values()
        assert {c["reactor"] for c in curves} == {"2"}
    app.switch_page("0_upload_data.py").run()

    # widened again: the reactor's window applies again
    _slider(app, "Global").set_value(full).run()
    assert not app.exception
    t = app.session_state["df_rolling"]["1"].dropna().index
    assert t.min() >= 3.0 and t.max() <= 10.0

    _slider(app, "Global").set_value((12.0, 18.0)).run()
    app.button(key="reset_reactor_window").click().run()
    assert not app.exception
    assert app.session_state["dashboard_time_ranges"] == {}
    assert app.session_state["df_rolling"]["1"].notna().sum() > 0


def test_c7_negative_reads_at_the_ends_are_imputed(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    from process_data import own_reads_rolling_mean

    s = pd.Series([-1.0, np.nan, 0.2, np.nan, 0.4, np.nan, -1.0], index=range(7))
    mean = own_reads_rolling_mean(s, window=3)
    assert mean[0] == pytest.approx(0.2) and mean[6] == pytest.approx(0.4)
    assert mean[[1, 3, 5]].isna().all()  # other reactors' read times
    # a stretch of negatives longer than the window is interpolated inside
    s = pd.Series([0.1] + [-1.0] * 5 + [0.3])
    assert own_reads_rolling_mean(s, window=3).between(0.1, 0.3).all()
