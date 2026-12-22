import numpy as np
import pandas as pd

from growthcurve_app import dilutions, pipeline


def test_resplit_fits_only_new_segments(monkeypatch):
    fitted = []

    def fit_curve(t, y, options):
        fitted.append((float(t[0]), float(t[-1])))
        return {}, {}

    monkeypatch.setattr(pipeline, "fit_curve", fit_curve)
    t = np.arange(0, 10.01, 0.5)
    s = pd.Series(np.linspace(0.1, 1.0, t.size), index=t)
    df = pd.DataFrame({"R1": s, "R2": s})
    curves, fits = pipeline.analyse(df, {}, {"R1": [3.0, 6.0]})
    kept = pipeline.curve_id("R1", 6.0, 10.0)
    curves[kept]["params"] = {"edited": True}
    excluded = pipeline.curve_id("R1", 0.0, 3.0)
    del curves[excluded]
    fitted.clear()

    # remove the dilution at 6 h and add one at 8 h
    new, new_fits = pipeline.resplit(s, "R1", [3.0, 6.0], [3.0, 8.0], curves, fits, {})

    assert fitted == [(3.5, 8.0), (8.5, 10.0)]
    assert list(new) == [
        pipeline.curve_id("R1", 3.0, 8.0),
        pipeline.curve_id("R1", 8.0, 10.0),
        pipeline.curve_id("R2", 0.0, 10.0),
    ]
    assert excluded not in new and kept not in new
    assert set(new_fits) == set(new)


def test_segments_skip_the_reads_inside_each_drop():
    t = np.arange(0, 10.01, 0.5)
    assert pipeline.segments(t, [(3.0, 4.0), [6.0, 6.0], 8.0]) == [
        (0.0, 3.0),
        (4.0, 6.0),
        (6.0, 8.0),
        (8.0, 10.0),
    ]
    s = pd.Series(np.ones(t.size), index=t)
    assert pipeline.curve_series(s, 4.0, 6.0).index.tolist() == [4.5, 5.0, 5.5, 6.0]
    assert pipeline.curve_series(s, 0.0, 1.0).index.tolist() == [0.0, 0.5, 1.0]
    # overlapping drops merge, drops outside the reads are ignored
    assert pipeline.clean_drops([(5, 6), (2, 1), (5.5, 7)]) == [(1, 2), (5, 7)]
    assert pipeline.segments(t, [(-1.0, 0.0), (10.0, 11.0)]) == [(0.0, 10.0)]


def _turbidostat(
    seed=0, dt_s=30, mu=0.4, target=0.6, drop_ln=0.5, pump_min=5, noise=0.01
):
    """Exponential growth to the target OD, then a linear fall in ln OD over the
    pump time. Returns the reads and the true (pump start, pump end) times."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, 30, dt_s / 3600)
    y, truth, start = np.empty(t.size), [], None
    ln, ln_target = np.log(0.2), np.log(target)
    for i in range(t.size):
        if i:
            dth = t[i] - t[i - 1]
            if start is None:
                ln += mu * dth
                if ln >= ln_target:
                    start = t[i]
            else:
                ln -= drop_ln * dth * 60 / pump_min
                if t[i] - start >= pump_min / 60:
                    truth.append((start, t[i]))
                    start = None
        y[i] = ln
    od = np.exp(y) * (1 + noise * rng.standard_normal(t.size))
    return pd.Series(od, index=t), truth


def test_detect_finds_every_drop_at_its_peak():
    s, truth = _turbidostat()
    drops = dilutions.detect(s)
    assert len(drops) == len(truth) > 5
    for (p, e), (tp, te) in zip(drops, truth, strict=True):
        assert abs(p - tp) * 60 <= 1.5
        assert abs(e - te) * 60 <= 1.5


def test_locate_places_the_drop_before_each_event():
    s, truth = _turbidostat(seed=1)
    events = [te + 0.5 / 60 for _, te in truth]  # logged when the pump has finished
    drops = dilutions.locate(s, events)
    for (p, e), (tp, te) in zip(drops, truth, strict=True):
        assert abs(p - tp) * 60 <= 1.5
        assert abs(e - te) * 60 <= 1.5


def test_no_drops_in_a_batch_curve():
    t = np.arange(0, 20, 30 / 3600)
    rng = np.random.default_rng(2)
    od = 0.05 * np.exp(0.3 * t) * (1 + 0.01 * rng.standard_normal(t.size))
    assert dilutions.detect(pd.Series(od, index=t)) == []


def test_resplit_refits_when_a_cut_moves_by_seconds(monkeypatch):
    monkeypatch.setattr(pipeline, "fit_curve", lambda t, y, options: ({}, {}))
    t = np.arange(0, 6.001, 1 / 360)  # a read every 10 s
    s = pd.Series(np.linspace(0.1, 1.0, t.size), index=t)
    curves, fits = pipeline.analyse(pd.DataFrame({"R1": s}), {}, {"R1": [3.0]})
    new, _ = pipeline.resplit(s, "R1", [3.0], [3.003], curves, fits, {})
    assert [(c["start"], c["end"]) for c in new.values()] == [
        (0.0, 3.003),
        (3.003, 6.0),
    ]
    # display labels stay rounded
    table = pipeline.summary_table(new)
    assert table.index.get_level_values("segment").tolist() == [
        "0.00-3.00",
        "3.00-6.00",
    ]


def test_rekey_restores_ids_of_sessions_saved_with_rounded_ids():
    c = {"reactor": "R1", "start": 0.0, "end": 3.003, "params": {"edited": True}}
    curves, fits = pipeline.rekey({"R1 | 0.00-3.00": c}, {"R1 | 0.00-3.00": None})
    cid = pipeline.curve_id("R1", 0.0, 3.003)
    assert curves == {cid: c} and fits == {cid: None}


def test_stale_curves_are_those_the_data_no_longer_covers():
    t = np.linspace(0, 10, 11)
    df = pd.DataFrame({"r1": np.ones(11), "r2": np.ones(11)}, index=t)
    curves = {
        "kept": {"reactor": "r1", "start": 0.0, "end": 10.0},
        "excluded": {"reactor": "r3", "start": 0.0, "end": 10.0},
        "trimmed": {"reactor": "r2", "start": 12.0, "end": 20.0},
    }
    assert pipeline.stale_curves(df, curves) == ["excluded", "trimmed"]


def test_stale_curves_need_two_readings_in_the_segment():
    t = np.linspace(0, 10, 11)
    df = pd.DataFrame({"r1": np.ones(11)}, index=t)
    curves = {"one_read": {"reactor": "r1", "start": 9.5, "end": 10.0}}
    assert pipeline.stale_curves(df, curves) == ["one_read"]


def _fake_fits(monkeypatch):
    fitted = []

    def fit_curve(t, y, options):
        fitted.append((float(t[0]), float(t[-1]), options.get("window_points")))
        return {"fit": True}, {"mu_max": float(len(t))}

    monkeypatch.setattr(pipeline, "fit_curve", fit_curve)
    return fitted


def test_refresh_refits_curves_whose_readings_changed(monkeypatch):
    fitted = _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.linspace(0.1, 1, 41), "r2": np.ones(41)}, index=t)
    curves, fits = pipeline.analyse(df, {"window_points": 5})
    r1, r2 = (pipeline.curve_id(r, 0.0, 20.0) for r in ("r1", "r2"))
    curves[r1]["params"] = {"window_points": 9}
    curves[r1]["used_times"] = [1.0, 2.0, 3.0]
    fitted.clear()

    # r1 trimmed to 5-10 h (stays in the same segment); r2 unchanged
    trimmed = df.copy()
    trimmed.loc[(t < 5) | (t > 10), "r1"] = np.nan
    assert pipeline.changed_curves(trimmed, curves) == [r1]
    new, new_fits, dropped, refitted = pipeline.refresh(
        trimmed, curves, fits, {"window_points": 5}
    )

    r1_trimmed = pipeline.curve_id("r1", 5.0, 10.0)  # bounds follow the reads
    assert (dropped, refitted) == ([], [r1_trimmed])
    assert list(new) == [r1_trimmed, r2]
    assert fitted == [(5.0, 10.0, 9)]  # own window size kept
    c = new[r1_trimmed]
    assert (c["start"], c["end"]) == (5.0, 10.0)
    assert c["stats"] == {"mu_max": 11.0} and c["used_times"] is None
    assert new[r2] == curves[r2] and new_fits[r2] is fits[r2]
    assert pipeline.changed_curves(trimmed, new) == []


def test_refresh_notices_other_readings_with_the_same_times(monkeypatch):
    _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.linspace(0.1, 1, 41)}, index=t)
    curves, _ = pipeline.analyse(df, {})
    assert pipeline.changed_curves(df * 1.01, curves) == list(curves)


def test_signatures_survive_a_csv_round_trip_and_old_sessions_get_one(monkeypatch):
    _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.random.default_rng(0).random(41)}, index=t)
    curves, fits = pipeline.analyse(df, {})
    restored = pd.read_csv(pd.io.common.StringIO(df.to_csv()), index_col=0)
    assert pipeline.changed_curves(restored, curves) == []

    old = {
        k: {kk: v for kk, v in c.items() if kk != "signature"}
        for k, c in curves.items()
    }
    assert pipeline.changed_curves(df, old) == []
    new, _, _, refitted = pipeline.refresh(df, old, fits, {})
    assert refitted == [] and all(c["signature"] for c in new.values())


def test_a_drop_over_all_reads_leaves_no_segment():
    t = np.linspace(0, 10, 11)
    assert pipeline.segments(t, [(-1.0, 11.0)]) == []
    assert pipeline.segments(t, [(0.0, 10.0)]) == []
    # later drops do not bring a segment back
    assert pipeline.segments(t, [(0.0, 10.0), (4.0, 5.0)]) == []


def test_numeric_reactor_names_find_their_column(monkeypatch):
    _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({1: np.linspace(0.1, 1, 41), 2: np.ones(41)}, index=t)
    curves, fits = pipeline.analyse(df, {})
    assert {c["reactor"] for c in curves.values()} == {"1", "2"}
    assert pipeline.stale_curves(df, curves) == []
    assert pipeline.changed_curves(df, curves) == []
    assert pipeline.reactor_series(df, "1").equals(df[1])

    trimmed = df.copy()
    trimmed.loc[t > 10, 1] = np.nan
    _, _, dropped, refitted = pipeline.refresh(trimmed, curves, fits, {})
    assert dropped == [] and refitted == [pipeline.curve_id("1", 0.0, 10.0)]


def test_refresh_moves_curve_bounds_to_a_trimmed_global_window(monkeypatch):
    _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.linspace(0.1, 1, 41)}, index=t)
    curves, fits = pipeline.analyse(df, {}, {"r1": [(10.0, 11.0)]})
    assert [(c["start"], c["end"]) for c in curves.values()] == [
        (0.0, 10.0),
        (11.0, 20.0),
    ]

    trimmed = df.loc[5.5:]  # global time window now starts at 5.5 h
    new, new_fits, dropped, refitted = pipeline.refresh(trimmed, curves, fits, {})

    first = pipeline.curve_id("r1", 5.5, 10.0)
    last = pipeline.curve_id("r1", 11.0, 20.0)
    assert list(new) == [first, last] and set(new_fits) == {first, last}
    assert (dropped, refitted) == ([], [first])
    assert new[first]["start"] == 5.5
    # the stored bounds match the windows of the current reads
    t_now = pipeline.reactor_series(trimmed, "r1").index.to_numpy(float)
    wins = pipeline.segments(t_now, [(10.0, 11.0)])
    assert [pipeline.curve_id("r1", *w) for w in wins] == list(new)
    assert pipeline.changed_curves(trimmed, new) == []


def test_skip_segments_leaves_out_the_first_and_last_window():
    t = np.arange(0, 10.01, 0.5)
    drops = [(3.0, 4.0), (6.0, 6.5)]
    assert pipeline.segments(t, drops) == [(0.0, 3.0), (4.0, 6.0), (6.5, 10.0)]
    first = pipeline.skip_segments(t, drops, first=True)
    assert pipeline.segments(t, first) == [(4.0, 6.0), (6.5, 10.0)]
    last = pipeline.skip_segments(t, drops, last=True)
    assert pipeline.segments(t, last) == [(0.0, 3.0), (4.0, 6.0)]
    both = pipeline.skip_segments(t, drops, first=True, last=True)
    assert pipeline.segments(t, both) == [(4.0, 6.0)]
    # the only remaining window is kept
    assert pipeline.segments(t, pipeline.skip_segments(t, [], first=True)) == [
        (0.0, 10.0)
    ]
    one = pipeline.skip_segments(t, [(3.0, 4.0)], first=True, last=True)
    assert pipeline.segments(t, one) == [(4.0, 10.0)]


def test_widen_drops_leaves_out_reads_next_to_each_dilution():
    t = np.arange(0, 10.01, 0.5)
    assert pipeline.widen_drops(t, [(3.0, 4.0)], 0) == [(3.0, 4.0)]
    assert pipeline.widen_drops(t, [(3.0, 4.0)], 2) == [(2.0, 5.0)]
    # clamped to the reads, overlapping drops merge, drops between reads widen
    assert pipeline.widen_drops(t, [(0.5, 1.0), (9.0, 9.5)], 3) == [
        (0.0, 2.5),
        (7.5, 10.0),
    ]
    assert pipeline.widen_drops(t, [(3.0, 4.0), (5.5, 6.0)], 2) == [(2.0, 7.0)]
    # a drop ending between reads: one more read after the end (4.0) is left out
    assert pipeline.widen_drops(t, [(3.2, 3.7)], 1) == [(2.5, 4.0)]
    assert pipeline.segments(t, pipeline.widen_drops(t, [(5.2, 5.7)], 3)) == [
        (0.0, 3.5),
        (7.0, 10.0),
    ]
    assert pipeline.segments(t, pipeline.widen_drops(t, [(3.0, 4.0)], 1)) == [
        (0.0, 2.5),
        (4.5, 10.0),
    ]


def test_widen_drops_leaves_drops_outside_the_reads_unchanged():
    # events of the full run, reads of a 5-10 h time window
    t = np.arange(5, 10.01, 0.5)
    drops = [(1.0, 1.2), (12.0, 12.3)]
    assert pipeline.widen_drops(t, drops, 3) == drops
    assert pipeline.segments(t, pipeline.widen_drops(t, drops, 3)) == [(5.0, 10.0)]
    # a drop over the first read still trims n more reads
    assert pipeline.widen_drops(t, [(4.0, 5.0)], 2) == [(4.0, 6.0)]


def test_a_reactor_without_reads_has_only_stale_curves(monkeypatch):
    _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.linspace(0.1, 1, 41), "r2": np.ones(41)}, index=t)
    curves, fits = pipeline.analyse(df, {})
    empty = df.copy()
    empty["r1"] = np.nan  # e.g. its own window is outside the global window
    assert pipeline.curve_series(empty["r1"].dropna(), 0.0, 20.0).empty
    r1, r2 = (pipeline.curve_id(r, 0.0, 20.0) for r in ("r1", "r2"))
    assert pipeline.stale_curves(empty, curves) == [r1]
    assert pipeline.changed_curves(empty, curves) == []
    new, _, dropped, refitted = pipeline.refresh(empty, curves, fits, {})
    assert list(new) == [r2] and dropped == [r1] and refitted == []


def test_widening_a_trimmed_window_again_keeps_the_curve(monkeypatch):
    fitted = _fake_fits(monkeypatch)
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.linspace(0.1, 1, 41)}, index=t)
    curves, fits = pipeline.analyse(df, {}, {"r1": [(10.0, 11.0)]})
    assert [c["start_inclusive"] for c in curves.values()] == [True, False]

    trimmed = df.loc[5.5:]
    curves, fits, _, _ = pipeline.refresh(trimmed, curves, fits, {})
    first = pipeline.curve_id("r1", 5.5, 10.0)
    curves[first]["used_times"] = [6.0, 7.0]  # lasso selection after the trim
    fitted.clear()

    # widened again: the curve keeps its reads from 5.5 h, its fit and lasso
    assert pipeline.changed_curves(df, curves) == []
    new, _, dropped, refitted = pipeline.refresh(df, curves, fits, {})
    assert (dropped, refitted, fitted) == ([], [], [])
    assert pipeline.curve_reads(df, new[first]).index[0] == 5.5
    assert new[first]["used_times"] == [6.0, 7.0]


def test_window_points_span_the_minimum_window_duration():
    dense = np.arange(0, 3, 30 / 3600)  # a read every 30 s
    sparse = np.arange(0, 20, 5 / 60)  # every 5 min
    opts = {"window_points": 5}
    assert pipeline.window_points_for(dense, opts) == 5
    assert pipeline.window_points_for(dense, {**opts, "min_window_hours": 0.5}) == 61
    assert pipeline.window_points_for(sparse, {**opts, "min_window_hours": 0.25}) == 5
    assert pipeline.window_points_for(sparse, {**opts, "min_window_hours": 0.5}) == 7
    assert pipeline.window_points_for(dense[:20], {**opts, "min_window_hours": 1}) == 20


def test_min_window_hours_keeps_mu_max_off_short_noise_bursts():
    rng = np.random.default_rng(3)
    t = np.arange(0, 2.5, 30 / 3600)
    y = 0.05 * np.exp(0.3 * t) * (1 + 0.02 * rng.standard_normal(t.size))
    opts = dict(
        selected_model="sliding_window",
        lag_cutoff=0.15,
        exp_cutoff=0.15,
        phase_boundary_method="threshold",
        window_points=5,
        min_data_points=10,
        min_signal_to_noise=0.0,
        min_od_increase=0.0,
        min_growth_rate=0.0,
        min_fold=1.0,
    )
    _, short = pipeline.fit_curve(t, y, opts)
    _, long = pipeline.fit_curve(t, y, {**opts, "min_window_hours": 0.5})
    assert long["window_points"] == 61
    assert abs(long["mu_max"] - 0.3) < abs(short["mu_max"] - 0.3)
    assert abs(long["mu_max"] - 0.3) < 0.1


def test_window_points_follow_the_densest_reads():
    # 10 min spacing, then a stretch of 1 min reads: every window of n reads
    # must span 0.5 h, also inside the dense stretch
    t = np.r_[np.arange(0, 2, 1 / 6), np.arange(2, 3, 1 / 60)]
    n = pipeline.window_points_for(t, {"window_points": 5, "min_window_hours": 0.5})
    assert n == 31
    spans = t[n - 1 :] - t[: len(t) - n + 1]
    assert spans.min() >= 0.5 - 1e-9


def test_window_points_cover_a_short_dense_stretch_at_the_end():
    opts = {"window_points": 3, "min_window_hours": 0.5}
    # the dense reads at the end span less than 0.5 h themselves
    t = np.array([0, 1, 1.1, 1.2, 1.3, 1.4])
    assert pipeline.window_points_for(t, opts) == 6
    t = np.r_[np.arange(0, 5, 0.25), 5 + np.arange(20) / 60]
    n = pipeline.window_points_for(t, opts)
    spans = t[n - 1 :] - t[: len(t) - n + 1]
    assert n < len(t) and spans.min() >= 0.5 - 1e-9
    assert (t[n - 2 :] - t[: len(t) - n + 2]).min() < 0.5  # no larger than needed


def test_curves_shorter_than_the_minimum_window_are_not_fitted():
    t = np.arange(20) * 30 / 3600  # 20 reads 30 s apart: 9.5 minutes
    y = 0.05 * np.exp(0.3 * t)
    opts = dict(
        selected_model="sliding_window",
        lag_cutoff=0.15,
        exp_cutoff=0.15,
        phase_boundary_method="threshold",
        window_points=5,
        min_data_points=10,
        min_signal_to_noise=0.0,
        min_od_increase=0.0,
        min_growth_rate=0.0,
        min_fold=1.0,
        min_window_hours=0.5,
    )
    fit, stats = pipeline.fit_curve(t, y, opts)
    assert fit is None
    assert "minimum window duration" in stats["no_growth_reason"]
    assert pipeline.shorter_than_min_window(t, opts)
    assert not pipeline.shorter_than_min_window(t, {**opts, "min_window_hours": 0})
    assert not pipeline.shorter_than_min_window(t, {**opts, "selected_model": "spline"})


def test_umax_window_at_the_edge_is_flagged():
    t = np.arange(0, 2.01, 0.1)
    sw = {"model_name": "sliding_window"}
    assert pipeline.umax_window_at_edge(t, {**sw, "fit_t_min": 1.0, "fit_t_max": 2.0})
    assert pipeline.umax_window_at_edge(t, {**sw, "fit_t_min": 0.0, "fit_t_max": 0.5})
    assert not pipeline.umax_window_at_edge(
        t, {**sw, "fit_t_min": 0.5, "fit_t_max": 1.5}
    )
    assert not pipeline.umax_window_at_edge(
        t, {"model_name": "spline", "fit_t_min": 0.0, "fit_t_max": 2.0}
    )
    assert not pipeline.umax_window_at_edge(t, {**sw, "fit_t_min": None})


def test_input_changes_notice_added_reactors_and_widened_reads():
    t = np.linspace(0, 20, 41)
    df = pd.DataFrame({"r1": np.ones(41), 2: np.ones(41)}, index=t)
    covered = pipeline.run_inputs(df)
    assert covered == {
        "r1": {"first": 0.0, "last": 20.0},
        "2": {"first": 0.0, "last": 20.0},
    }
    assert pipeline.input_changes(covered, df) == ([], [], covered)

    # trimmed to 6-20 h and reactor 2 excluded: nothing uncovered, bounds narrow
    trimmed = df.loc[6.0:, ["r1"]]
    added, widened, covered = pipeline.input_changes(covered, trimmed)
    assert (added, widened) == ([], [])
    assert covered == {"r1": {"first": 6.0, "last": 20.0}}

    # widened again and reactor 2 included again: both stay uncovered
    for _ in range(2):
        added, widened, covered = pipeline.input_changes(covered, df)
        assert (added, widened) == (["2"], ["r1"])
        assert covered == {"r1": {"first": 6.0, "last": 20.0}}


def test_moved_dilutions_ignores_trimming_but_not_other_dilutions():
    s, _ = _turbidostat(seed=1)
    df = pd.DataFrame({"r1": s})
    drops = pipeline.detect_dilutions(df)
    assert len(drops["r1"]) > 5
    covered = pipeline.run_inputs(df)

    def moved(new, covered=covered):
        return pipeline.moved_dilutions(new, ["r1"], drops, covered=covered)

    assert moved(df) == [] and moved(df * 1.3) == []
    # every way of trimming, also through a drop; then widened again
    for lo in np.arange(3, 8, 0.4):
        trimmed = df.loc[lo : lo + 15]
        assert moved(trimmed) == [], lo
        assert moved(df, pipeline.run_inputs(trimmed)) == [], lo
    # the same times and reactor, other dilution times
    shifted = pd.DataFrame({"r1": np.roll(s.to_numpy(), 40)}, index=s.index)
    assert moved(shifted) == ["r1"]
    # no dilutions any more
    assert moved(pd.DataFrame({"r1": np.exp(0.05 * s.index)}, index=s.index)) == ["r1"]
