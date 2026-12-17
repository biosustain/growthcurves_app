"""User feedback items (letters as in feedback_plan.md)."""

from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

REPO = Path(__file__).resolve().parents[2]
START = pd.Timestamp("2025-06-16 18:00:00")


def _logistic(t, r=0.8, k=1.0, n0=0.02):
    return k / (1 + (k / n0 - 1) * np.exp(-r * t))


def _sawtooth(t, period=2.0, lo=0.3, mu=0.35):
    """Turbidostat-like reads: exponential growth from lo, diluted back every
    ``period`` hours (a read or two on the way down)."""
    phase = np.mod(t, period)
    return lo * np.exp(mu * phase)


def _page(monkeypatch, df):
    monkeypatch.chdir(REPO)
    app = AppTest.from_file(
        str(REPO / "AutoGrowth/1_growth_analysis.py"), default_timeout=90
    )
    app.session_state["df_rolling"] = df
    app.run()
    assert not app.exception
    return app


def _run(app):
    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert not app.exception
    return app


def _turbidostat_df():
    t = np.arange(0, 12, 2 / 60)  # a read every 2 min, 6 windows
    return pd.DataFrame({"r1": _sawtooth(t), "r2": _sawtooth(t, mu=0.3)}, index=t)


def test_h_iqr_outlier_removal_is_the_default(monkeypatch):
    monkeypatch.chdir(REPO)
    index = pd.date_range(START, periods=241, freq="300s")
    t = np.linspace(0, 20, 241)
    wide = pd.DataFrame({"r1": _logistic(t)}, index=index)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.session_state["df_raw_od_data"] = wide.reset_index()
    app.session_state["df_wide_raw_od_data"] = wide
    app.session_state["start_time"] = START
    app.session_state["reactor_type"] = "PioReactor"
    app.run()
    assert not app.exception
    method = next(s for s in app.selectbox if s.label == "Outlier detection method")
    assert method.value == "IQR"


def test_f_skip_first_and_last_window(monkeypatch):
    app = _page(monkeypatch, _turbidostat_df())
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    _run(app)
    all_curves = app.session_state["analysis_curves"]
    n = sum(c["reactor"] == "r1" for c in all_curves.values())
    assert n >= 4

    app.checkbox(key="analysis_skip_first").check()
    app.checkbox(key="analysis_skip_last").check().run()
    _run(app)
    curves = [c for c in app.session_state["analysis_curves"].values()]
    r1 = sorted((c["start"], c["end"]) for c in curves if c["reactor"] == "r1")
    assert len(r1) == n - 2
    first = min(c["start"] for c in all_curves.values() if c["reactor"] == "r1")
    last = max(c["end"] for c in all_curves.values() if c["reactor"] == "r1")
    assert r1[0][0] > first and r1[-1][1] < last


def test_e_batch_curves_show_mu_with_od(monkeypatch):
    t = np.linspace(0, 20, 241)
    app = _run(_page(monkeypatch, pd.DataFrame({"r1": _logistic(t)}, index=t)))
    assert app.session_state["analysis_show_mu_plot"] is True
    assert app.session_state["analysis_show_od_in_derivative"] is True
    assert any(r.label.startswith("μ from the data") for r in app.radio)


def test_e_mu_plot_with_od_on_a_second_axis(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    import check_fit_plots

    t = np.linspace(0, 20, 241)
    y = _logistic(t)
    plate = check_fit_plots.as_plate(
        "r1", t, y, stats={}, fit_result=None, window_points=5
    )
    gs = plate["growth_stats"]["r1"]
    fig = check_fit_plots.plot_derivative_metric(
        plate, "r1", metric="mu", gs=gs, show_od=True
    )
    od = [tr for tr in fig.data if tr.name == "OD"]
    assert len(od) == 1 and od[0].yaxis == "y2" and fig.data[0].name == "OD"
    np.testing.assert_allclose(np.asarray(od[0].y, dtype=float), y)
    assert fig.layout.yaxis2.overlaying == "y"
    plain = check_fit_plots.plot_derivative_metric(plate, "r1", metric="mu", gs=gs)
    assert not any(tr.name == "OD" for tr in plain.data)


def test_h_iqr_window_shrinks_for_short_series(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    from process_data import detect_outliers_column, fitting_iqr_window

    assert fitting_iqr_window(1000, 21) == 21
    assert fitting_iqr_window(12, 21) == 9  # needs 12 >= 1.5 * 9 - 1
    assert fitting_iqr_window(2, 21) == 0
    y = pd.Series(np.r_[np.linspace(0.1, 0.2, 12), 5.0, np.linspace(0.2, 0.3, 3)])
    mask = detect_outliers_column(y, method="iqr", window_size=21, factor=1.5)
    assert mask.tolist() == [False] * 12 + [True] + [False] * 3
    assert not detect_outliers_column(y[:2], method="iqr", window_size=21).any()


def test_g_margin_leaves_out_reads_around_each_dilution(monkeypatch):
    app = _page(monkeypatch, _turbidostat_df())
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    margin = app.number_input(key="analysis_drop_margin")
    assert margin.value == 3
    margin.set_value(0).run()
    _run(app)
    plain = app.session_state["analysis_dilutions"]["r1"]
    margin.set_value(3).run()
    _run(app)
    wide = app.session_state["analysis_dilutions"]["r1"]
    assert len(wide) == len(plain)
    step = 2 / 60  # read spacing
    for (p0, e0), (p1, e1) in zip(plain, wide, strict=True):
        if p0 > 0:
            assert abs((p0 - p1) - 3 * step) < 1e-6
        if e0 < 11.9:
            assert abs((e1 - e0) - 3 * step) < 1e-6
