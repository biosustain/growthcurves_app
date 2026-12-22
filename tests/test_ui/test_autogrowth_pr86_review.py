"""Review comments of PR #86 (R1-R6 in feedback_plan.md)."""

from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from growthcurve_app import pipeline
from growthcurve_app.session_state import (
    build_session_state_zip,
    restore_session_state_from_zip,
)

REPO = Path(__file__).resolve().parents[2]
START = pd.Timestamp("2025-06-16 18:00:00")


def _logistic(t, r=0.8, k=1.0, n0=0.02):
    return k / (1 + (k / n0 - 1) * np.exp(-r * t))


def _hours_data(reactors=("r1", "r2")):
    t = np.linspace(0, 20, 241)
    return pd.DataFrame(
        {r: _logistic(t, r=0.5 + 0.1 * i) for i, r in enumerate(reactors)}, index=t
    )


def _analysed_app(monkeypatch):
    monkeypatch.chdir(REPO)
    app = AppTest.from_file(
        str(REPO / "AutoGrowth/1_growth_analysis.py"), default_timeout=60
    )
    app.session_state["df_rolling"] = _hours_data()
    app.run()
    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert not app.exception
    return app


def _upload_app(monkeypatch):
    """Upload page (via app.py) with PioReactor data loaded and processed."""
    monkeypatch.chdir(REPO)
    index = pd.date_range(START, periods=241, freq="300s")
    wide = _hours_data().set_axis(index)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.session_state["df_raw_od_data"] = wide.reset_index()
    app.session_state["df_wide_raw_od_data"] = wide
    app.session_state["start_time"] = START
    app.session_state["reactor_type"] = "PioReactor"
    app.run()
    assert not app.exception
    next(
        b for b in app.button if b.label == "Apply options to uploaded data"
    ).click().run()
    assert not app.exception
    return app


def test_r1_curves_are_refitted_when_their_readings_change(monkeypatch):
    app = _analysed_app(monkeypatch)
    curves = app.session_state["analysis_curves"]
    r1 = next(k for k, c in curves.items() if c["reactor"] == "r1")
    before = dict(curves[r1]["stats"])

    df = app.session_state["df_rolling"].copy()
    t = df.index
    df.loc[(t < 2) | (t > 12), "r1"] = np.nan  # time window trimmed
    app.session_state["df_rolling"] = df
    app.run()

    assert not app.exception
    curves = app.session_state["analysis_curves"]
    assert r1 not in curves  # bounds follow the trimmed reads: new id
    r1 = next(k for k, c in curves.items() if c["reactor"] == "r1")
    reads = df["r1"].dropna()
    assert (curves[r1]["start"], curves[r1]["end"]) == (
        float(reads.index[0]),
        float(reads.index[-1]),
    )
    assert curves[r1]["stats"]["fit_t_min"] >= 2
    assert curves[r1]["stats"] != before
    assert curves[r1]["signature"] == pipeline.signature(
        pipeline.curve_reads(df, curves[r1])
    )
    assert any("Refitted" in w.value and "r1" in w.value for w in app.warning)
    assert not any("r2" in w.value for w in app.warning)


def test_r2_switching_reactor_type_clears_the_loaded_data(monkeypatch):
    app = _upload_app(monkeypatch)
    choice = next(
        g for g in app.button_group if g.label == "Choose a supported reactor type"
    )
    choice.set_value("Chi.Bio").run()

    assert not app.exception
    assert app.session_state["df_wide_raw_od_data"] is None
    assert app.session_state["df_rolling"] is None


def test_r3_restored_session_refits_all_curves_of_the_reactor(monkeypatch):
    app = _analysed_app(monkeypatch)
    options = app.session_state["analysis_options"]
    df = app.session_state["df_rolling"]
    dilutions = {"r1": [(7.0, 7.1), (14.0, 14.1)], "r2": []}
    curves, fits = pipeline.analyse(df, options, dilutions)
    fitted = {k for k, f in fits.items() if f is not None}
    r1 = [k for k in curves if curves[k]["reactor"] == "r1"]
    assert len(r1) == 3 and set(r1) & fitted

    # a restored session: no fits saved (a fresh app, so no widget values replayed)
    app = AppTest.from_file(
        str(REPO / "AutoGrowth/1_growth_analysis.py"), default_timeout=60
    )
    app.session_state["df_rolling"] = df
    app.session_state["analysis_options"] = options
    app.session_state["analysis_dilution_mode"] = "auto"
    app.session_state["analysis_curves"] = curves
    app.session_state["analysis_fits"] = {}
    app.session_state["analysis_dilutions"] = dilutions
    app.session_state["analysis_curve"] = r1[0]
    app.run()

    assert not app.exception
    assert set(r1) & fitted <= set(app.session_state["analysis_fits"])


def test_r4_unrestricted_reactor_follows_a_widened_global_window(monkeypatch):
    app = _upload_app(monkeypatch)
    glob = next(s for s in app.slider if s.label == "Global time window (hours)")
    full = glob.value
    glob.set_value((5.0, 15.0)).run()
    assert not app.exception
    next(s for s in app.slider if s.label == "Global time window (hours)").set_value(
        full
    ).run()

    assert not app.exception
    assert app.session_state["dashboard_time_ranges"] == {}
    reactor = next(s for s in app.slider if s.label.startswith("Time window for"))
    assert reactor.value == full


def test_r4_narrowed_reactor_window_is_kept(monkeypatch):
    app = _upload_app(monkeypatch)
    reactor = next(s for s in app.slider if s.label.startswith("Time window for"))
    reactor.set_value((3.0, 10.0)).run()
    glob = next(s for s in app.slider if s.label == "Global time window (hours)")
    full = glob.value
    glob.set_value((5.0, 15.0)).run()
    next(s for s in app.slider if s.label == "Global time window (hours)").set_value(
        full
    ).run()

    assert not app.exception
    assert app.session_state["dashboard_time_ranges"] == {"r1": (3.0, 10.0)}


def test_r6_restoring_a_session_without_df_processed_shows_the_review(monkeypatch):
    monkeypatch.chdir(REPO)
    index = pd.date_range(START, periods=241, freq="300s")
    wide = _hours_data().set_axis(index)
    rolling = _hours_data()
    rolling.index.name = "Elapsed time (hours)"
    saved = build_session_state_zip(
        {
            "df_wide_raw_od_data": wide,
            "df_rolling": rolling,
            "start_time": START,
            "reactor_type": "PioReactor",
        }
    )
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.run()  # first, empty render
    assert app.session_state["df_processed"] is None
    restore_session_state_from_zip(app.session_state, saved)
    app.run()

    assert not app.exception
    assert app.session_state["df_processed"] is not None
    assert any(h.value == "Step 3. Review Data" for h in app.header)


def test_r5_derivative_plots_use_only_the_selected_reads(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    import check_fit_plots

    t = np.arange(0, 4, 30 / 3600)  # a read every 30 s
    y = _logistic(t)
    selected = t[40:200:2]  # every other read: neighbours 0.0083 h away
    plate = check_fit_plots.as_plate(
        "r1", t, y, stats={}, fit_result=None, window_points=5, used_fit_times=selected
    )
    gs = plate["growth_stats"]["r1"]
    fig = check_fit_plots.plot_derivative_metric(
        plate, "r1", metric="mu", gs=gs, window_h=None
    )
    data_x = np.asarray(fig.data[0].x, dtype=float)
    assert len(data_x) == len(selected)
    np.testing.assert_allclose(data_x, selected)
