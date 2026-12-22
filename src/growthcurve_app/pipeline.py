"""Growth analysis pipeline for batch and turbidostat data.

A *curve* is the readings of one reactor between two dilutions: from the end of
one drop to the peak of the next, so the reads where OD falls are left out.
Without dilutions (batch culture) each reactor is a single curve, so batch
analysis is the special case of no drops:

    drops (optional) -> segments -> fit_curve per segment -> summary

Curves are stored as plain dicts keyed by a curve id (``"reactor | segment"``),
so results survive the session-state export (JSON). No Streamlit code here.
"""

from __future__ import annotations

import hashlib
import time

import growthcurves as gc
import numpy as np
import pandas as pd

from growthcurve_app import dilutions as dil
from growthcurve_app.analyze import build_fit_kwargs

SEP = " | "


# --- dilutions ----------------------------------------------------------------
# A dilution is a drop (peak, end) in hours: the last read before OD falls and the
# first read after the fall. See ``growthcurve_app.dilutions``.
def dilutions_from_events(
    df: pd.DataFrame,
    events: pd.DataFrame,
    start_time: pd.Timestamp,
    *,
    timestamp_col: str,
    reactor_col: str,
) -> dict[str, list[tuple[float, float]]]:
    """Drops per reactor at the logged dilution events.

    Rows with an ``event_name`` other than ``DilutionEvent`` are ignored. The event
    is written when the pump has finished, so each drop is fitted in the reads just
    before its event (``dilutions.locate``).
    """
    if "event_name" in events:
        events = events[events["event_name"] == "DilutionEvent"]
    hours = (
        pd.to_datetime(events[timestamp_col]) - start_time
    ).dt.total_seconds() / 3600
    out = {}
    for reactor, h in hours.groupby(events[reactor_col]):
        col = reactor_column(df, reactor)
        s = df[col] if col is not None else pd.Series(dtype=float)
        out[str(reactor)] = dil.locate(s, h.tolist())
    return out


def detect_dilutions(
    df: pd.DataFrame, *, k: float = 8
) -> dict[str, list[tuple[float, float]]]:
    """Drops per reactor detected from the reads (``dilutions.detect``); ``k`` is
    the detection threshold in noise SDs."""
    return {str(reactor): dil.detect(df[reactor], k=k) for reactor in df.columns}


def moved_dilutions(
    df: pd.DataFrame,
    reactors,
    drops: dict[str, list],
    *,
    k: float = 8,
    covered: dict[str, dict] | None = None,
) -> list[str]:
    """The ``reactors`` whose dilutions detected in ``df`` are not the ``drops``
    detected before: one appeared, disappeared or moved by more than 3 reads (at
    least 3 min, as the edges of a drop shift a little with other filters).

    Only times both cover are compared (``covered``: see ``run_inputs``), so
    trimming or widening the time window is no change. Drops close to the ends of
    that range are left out, as detection needs the reads on both sides.
    """
    out = []
    for r in map(str, reactors):
        if reactor_column(df, r) is None:
            continue
        s = reactor_series(df, r)
        if s.size < dil.MIN_READS:
            continue
        t = s.index.to_numpy(float)
        c = (covered or {}).get(r) or {"first": t[0], "last": t[-1]}
        lo = max(t[0], c["first"]) + dil.REACH / 60
        hi = min(t[-1], c["last"]) - dil.REACH / 60
        tol = max(3 * float(np.median(np.diff(t))), 3 / 60) + 1e-9
        old, new = clean_drops(drops.get(r, ())), dil.detect(s, k=k)

        def unmatched(a, b, lo=lo, hi=hi, tol=tol):
            return any(
                lo < p
                and e < hi
                and not any(abs(p - q) <= tol and abs(e - f) <= tol for q, f in b)
                for p, e in a
            )

        if unmatched(old, new) or unmatched(new, old):
            out.append(r)
    return out


def clean_drops(drops) -> list[tuple[float, float]]:
    """Drops as sorted (peak, end) pairs with peak <= end; overlapping drops merged.
    A single time (as stored by older sessions) is a cut there (peak = end)."""
    pairs = sorted(
        (
            (float(d), float(d))
            if np.isscalar(d)
            else (min(map(float, d)), max(map(float, d)))
        )
        for d in drops
    )
    out = []
    for p, e in pairs:
        if out and p <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((p, e))
    return out


# --- segments -------------------------------------------------------------------
def segments(t: np.ndarray, drops=()) -> list[tuple[float, float]]:
    """(start, end) of each segment of time points t: from the start (or a drop's
    end) to the next drop's peak (or the last time point). Drops outside the
    reads are ignored. A drop over the first (last) read trims the start (end) of
    the run: its reads belong to no segment. A drop over all reads leaves no
    segment."""
    t0, t1 = float(t[0]), float(t[-1])
    bounds, last = [t0], t1
    for p, e in clean_drops(drops):
        if e <= t0 or p >= t1:
            continue
        if p <= t0 and e >= t1:
            return []
        if p <= t0:
            bounds[0] = e
        elif e >= t1:
            last = p
            break
        else:
            bounds += [p, e]
    bounds.append(last)
    return list(zip(bounds[::2], bounds[1::2], strict=True))


def widen_drops(t: np.ndarray, drops=(), n: int = 0) -> list[tuple[float, float]]:
    """Drops widened by n reads of time points t on each side, so reads right
    next to a dilution (pump, mixing) are left out of the segments: n more reads
    before the peak and n more reads after the end belong to no segment. Drops
    wholly before the first or after the last read (e.g. events of a full run
    with a trimmed time window) are left unchanged."""
    drops = clean_drops(drops)
    if n <= 0 or not len(t):
        return drops
    t = np.asarray(t, dtype=float)
    out = []
    for p, e in drops:
        if e < t[0] or p > t[-1]:
            out.append((p, e))
            continue
        # segments are (start, end]: reads at or before p stay, reads up to and
        # including e are left out; both bounds move by n reads
        i = int(np.searchsorted(t, p, side="right")) - 1  # last read at or before p
        j = int(np.searchsorted(t, e, side="right")) - 1  # last read at or before e
        new_p = float(t[max(i - n, 0)]) if i >= 0 else p
        new_e = float(t[min(j + n, len(t) - 1)]) if j >= 0 else e
        out.append((min(new_p, p), max(new_e, e)))
    return clean_drops(out)


def skip_segments(
    t: np.ndarray, drops=(), *, first: bool = False, last: bool = False
) -> list[tuple[float, float]]:
    """Drops that also leave out the first and/or last segment of time points t,
    like deleting those windows: the reads join the trimmed start or end of the
    run. The only remaining segment is never left out."""
    drops = clean_drops(drops)
    segs = segments(t, drops)
    if first and len(segs) > 1:
        drops.append((float(t[0]), segs[0][1]))
        segs = segs[1:]
    if last and len(segs) > 1:
        drops.append((segs[-1][0], float(t[-1])))
    return clean_drops(drops)


def reactor_column(df: pd.DataFrame, reactor):
    """Column label of ``reactor`` in ``df``, or None. Curves store reactors as
    ``str``, while column labels keep their type (e.g. ``int`` reactor names)."""
    if reactor in df.columns:
        return reactor
    return next((c for c in df.columns if str(c) == str(reactor)), None)


def reactor_series(df: pd.DataFrame, reactor) -> pd.Series:
    """One reactor's readings (``reactor`` matched to the columns as text)."""
    return df[reactor_column(df, reactor)].dropna()


def curve_series(
    s: pd.Series, start: float, end: float, include_start: bool | None = None
) -> pd.Series:
    """Readings of one segment. Half-open, (start, end]: the reading at a cut
    ends the previous segment. The first segment includes its start. The reads
    inside a drop (peak, end] belong to no segment.

    ``include_start`` is a stored curve's ``start_inclusive``: whether it is the
    first segment of its reactor, which stays so when the reads before it come
    back (time window widened again). None (segments, older sessions): the
    segment starting at or before the first reading includes its start."""
    if s.empty:
        return s
    t = s.index
    if include_start is None:
        include_start = start <= t[0]
    lower = t >= start if include_start else t > start
    return s[lower & (t <= end)]


def curve_reads(df: pd.DataFrame, curve: dict) -> pd.Series | None:
    """Readings of a stored curve in ``df``, or None if its reactor is gone."""
    if reactor_column(df, curve["reactor"]) is None:
        return None
    return curve_series(
        reactor_series(df, curve["reactor"]),
        curve["start"],
        curve["end"],
        curve.get("start_inclusive"),
    )


def signature(reads: pd.Series) -> str:
    """Fingerprint of a curve's readings (times and ODs, rounded to 1e-9), stored
    with its fit to notice when the readings change. Rounded so that a session
    saved and restored as CSV keeps its fingerprints."""
    tv = np.round(np.c_[reads.index.to_numpy(float), reads.to_numpy(float)], 9)
    return hashlib.sha1(np.ascontiguousarray(tv).tobytes()).hexdigest()


def stale_curves(df: pd.DataFrame, curves: dict[str, dict]) -> list[str]:
    """Ids of the curves ``df`` no longer covers: their reactor is not a column
    of ``df``, or it has fewer than two readings in the curve's segment, e.g.
    after a reactor was excluded, the time windows trimmed or another file
    uploaded."""

    def covered(c: dict) -> bool:
        reads = curve_reads(df, c)
        return reads is not None and reads.size >= 2

    return [k for k, c in curves.items() if not covered(c)]


def changed_curves(df: pd.DataFrame, curves: dict[str, dict]) -> list[str]:
    """Ids of the covered curves whose readings in ``df`` differ from the ones
    they were fitted to (e.g. time windows trimmed, other processing options or a
    file with the same reactors uploaded). Curves without a stored signature
    (sessions saved before signatures) are not listed."""
    stale = set(stale_curves(df, curves))
    return [
        k
        for k, c in curves.items()
        if k not in stale
        and c.get("signature") is not None
        and c["signature"] != signature(curve_reads(df, c))
    ]


def refresh(
    df: pd.DataFrame,
    curves: dict[str, dict],
    fits: dict[str, dict | None],
    options: dict,
) -> tuple[dict[str, dict], dict[str, dict | None], list[str], list[str]]:
    """Bring stored curves in line with the current readings ``df``.

    Curves ``df`` no longer covers are dropped. Curves whose readings changed are
    refitted on all their current readings with their own options (global options
    plus per-curve overrides); their lasso selection and manual edits are reset.
    Curves without a signature get one. A curve that starts before its reactor's
    first reading (or ends after its last), e.g. after the time windows were
    trimmed, starts (ends) at that reading instead, like the segments of the
    current readings, and is keyed by its new ``curve_id``; the order is kept.
    Returns new ``(curves, fits, dropped, refitted)``: ``dropped`` holds the old
    ids, ``refitted`` the new ones.
    """
    dropped = stale_curves(df, curves)
    changed = set(changed_curves(df, curves))
    out_curves, out_fits, refitted = {}, {}, []
    for k, c in curves.items():
        if k in dropped:
            continue
        reads = curve_reads(df, c)
        t = reactor_series(df, c["reactor"]).index
        start = max(float(c["start"]), float(t[0]))
        end = min(float(c["end"]), float(t[-1]))
        # a start clipped to the first reading includes it (as read above);
        # curves of older sessions get the rule curve_series applied to them
        inclusive = c.get("start_inclusive")
        if start > float(c["start"]):
            inclusive = True
        elif inclusive is None:
            inclusive = start <= float(t[0])
        c = {
            **c,
            "start": start,
            "end": end,
            "start_inclusive": inclusive,
            "signature": signature(reads),
        }
        new_k = (
            k
            if (start, end) == (curves[k]["start"], curves[k]["end"])
            else (curve_id(c["reactor"], start, end))
        )
        if k in changed:
            out_fits[new_k], c["stats"] = fit_curve(
                reads.index.to_numpy(float),
                reads.to_numpy(float),
                {**options, **c["params"]},
            )
            c["used_times"] = None
            refitted.append(new_k)
        elif k in fits:
            out_fits[new_k] = fits[k]
        out_curves[new_k] = c
    return out_curves, out_fits, dropped, refitted


def run_inputs(df: pd.DataFrame) -> dict[str, dict]:
    """Reads the analysis covers, per reactor (as text): ``first`` and ``last``
    read time. Stored when the analysis is run, to
    notice reads it does not cover after the data changed (see
    ``input_changes``). Reactors without reads are left out. JSON-serializable,
    so it survives a saved session."""
    out = {}
    for r in df.columns:
        t = reactor_series(df, r).index
        if len(t):
            out[str(r)] = {"first": float(t[0]), "last": float(t[-1])}
    return out


def input_changes(
    covered: dict[str, dict], df: pd.DataFrame
) -> tuple[list[str], list[str], dict[str, dict]]:
    """Compare the reads the analysis covers with the current readings ``df``.

    Returns ``(added, widened, covered)``: reactors of ``df`` the analysis has
    no curves for, reactors with reads before (after) the covered first (last)
    read, e.g. after a time window was widened, and the covered reads brought
    in line with ``df``. A trimmed reactor narrows its covered reads, so
    widening the window again is noticed; added reactors and widened reads stay
    uncovered until the analysis is run again. Reactors no longer in ``df`` are
    dropped (their curves are removed by ``refresh``).
    """
    now = run_inputs(df)
    added = [r for r in now if r not in covered]
    widened, out = [], {}
    for r, c in covered.items():
        if r not in now:
            continue
        n = now[r]
        if n["first"] < c["first"] or n["last"] > c["last"]:
            widened.append(r)
        out[r] = {
            "first": max(c["first"], n["first"]),
            "last": min(c["last"], n["last"]),
        }
    return added, widened, out


def curve_id(reactor: str, start: float, end: float) -> str:
    """Identity of a curve: its reactor and full-precision boundaries, so moving a
    boundary by a few seconds gives a new id. Use ``segment_label`` for display."""
    return f"{reactor}{SEP}{float(start)!r}-{float(end)!r}"


def segment_label(start: float, end: float) -> str:
    """Display label of a segment (hours, rounded to two decimals)."""
    return f"{start:.2f}-{end:.2f}"


def rekey(
    curves: dict[str, dict], fits: dict[str, dict | None]
) -> tuple[dict[str, dict], dict[str, dict | None]]:
    """Curves and fits keyed by ``curve_id`` of each curve's stored boundaries,
    e.g. for sessions saved with ids rounded to two decimals."""
    keys = {k: curve_id(c["reactor"], c["start"], c["end"]) for k, c in curves.items()}
    new_fits = {keys[k]: v for k, v in fits.items() if k in keys}
    return {keys[k]: c for k, c in curves.items()}, new_fits


# --- fitting --------------------------------------------------------------------
def window_points_for(t: np.ndarray, options: dict) -> int:
    """Minimum sliding-window size in reads: ``window_points``, raised so that
    every window of that many reads spans at least ``min_window_hours`` (dense
    reads, e.g. every 30 s, otherwise give windows of a few minutes that follow
    the noise). Uses the actual read times, so with irregular spacing the
    densest stretch sets the size. At most the number of reads; a curve shorter
    than ``min_window_hours`` is rejected in ``fit_curve``."""
    n = int(options["window_points"])
    hours = float(options.get("min_window_hours") or 0)
    if hours > 0 and len(t) > 1:
        t = np.asarray(t, dtype=float)
        starts = t[t + hours <= t[-1] + 1e-9]  # windows that can reach the span
        if not starts.size:  # the curve is shorter: all of its reads
            return len(t)
        ends = np.searchsorted(t, starts + hours - 1e-9, side="left")
        reads = ends - np.searchsorted(t, starts, side="left") + 1
        # later starts cannot reach it: enough reads that no window starts there
        n = max(n, int(reads.max()), len(t) - starts.size + 1)
    return max(1, min(n, len(t)))


def shorter_than_min_window(t: np.ndarray, options: dict) -> bool:
    """Whether a sliding-window curve spans less than ``min_window_hours``, so
    no window can reach the minimum duration."""
    hours = float(options.get("min_window_hours") or 0)
    if options.get("selected_model") != "sliding_window" or hours <= 0:
        return False
    return len(t) < 2 or float(t[-1]) - float(t[0]) < hours - 1e-9


def fit_curve(t: np.ndarray, y: np.ndarray, options: dict) -> tuple[dict | None, dict]:
    """Fit one curve and apply the no-growth checks.

    Returns ``(fit_result, stats)``; ``fit_result`` is None for no growth.
    """
    t_start = time.time()
    model = options["selected_model"]
    if shorter_than_min_window(t, options):
        span = float(t[-1]) - float(t[0]) if len(t) else 0.0
        stats = no_growth_stats(
            f"Curve spans {span:.2f} h, shorter than the minimum window duration "
            f"({float(options['min_window_hours']):.2f} h)"
        )
        stats["elapsed_time"] = time.time() - t_start
        stats["model_name"] = model
        stats["umax_window_at_edge"] = False
        return None, stats
    window_points = window_points_for(t, options)
    fit, stats = gc.fit_model(
        t=t,
        N=y,
        model_name=model,
        lag_threshold=options["lag_cutoff"],
        exp_threshold=options["exp_cutoff"],
        phase_boundary_method=options["phase_boundary_method"],
        **build_fit_kwargs(
            model_name=model,
            window_points=window_points,
            smooth_mode=options.get("smooth_mode", "auto"),
            min_fold=options.get("min_fold", 1.5),
        ),
    )
    check = gc.inference.detect_no_growth(
        t=t,
        N=y,
        growth_stats=stats,
        min_data_points=options["min_data_points"],
        min_signal_to_noise=options["min_signal_to_noise"],
        min_od_increase=options["min_od_increase"],
        min_growth_rate=options["min_growth_rate"],
    )
    if check["is_no_growth"]:
        fit, stats = None, no_growth_stats(check.get("reason", "No growth detected"))
    stats["elapsed_time"] = time.time() - t_start
    stats["model_name"] = model
    if model == "sliding_window":
        stats["window_points"] = window_points  # used, after min_window_hours
    stats["umax_window_at_edge"] = umax_window_at_edge(t, stats)
    return fit, stats


def umax_window_at_edge(t: np.ndarray, stats: dict) -> bool:
    """Whether the window of the sliding-window μmax starts or ends within two
    reads of the first or last read of the curve. Such a μmax may come from the edge of a drop
    (or from cut-off growth) rather than from the curve: worth a look."""
    lo, hi = stats.get("fit_t_min"), stats.get("fit_t_max")
    if stats.get("model_name") != "sliding_window" or len(t) < 2:
        return False
    if lo is None or hi is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return False
    tol = 2 * float(np.median(np.diff(np.asarray(t, dtype=float))))
    return bool(lo <= float(t[0]) + tol or hi >= float(t[-1]) - tol)


def no_growth_stats(reason: str) -> dict:
    stats = gc.inference.bad_fit_stats()
    stats["no_growth_reason"] = reason
    return stats


def analyse(
    df: pd.DataFrame, options: dict, dilutions: dict | None = None
) -> tuple[dict[str, dict], dict[str, dict | None]]:
    """Fit every curve of every reactor.

    Returns ``(curves, fits)``, both keyed by curve id. A curve is
    ``{"reactor", "start", "end", "start_inclusive", "stats", "params",
    "used_times", "signature"}``;
    ``params`` holds per-curve option overrides, ``used_times`` a lasso subset (or
    None) and ``signature`` the fingerprint of the readings it was fitted to.
    """
    curves, fits = {}, {}
    for reactor in df.columns:
        s = reactor_series(df, reactor)
        if s.size < 2:
            continue
        drops = (dilutions or {}).get(str(reactor), ())
        for start, end in segments(s.index.to_numpy(float), drops):
            _fit_segment(s, reactor, start, end, options, curves, fits)
    return curves, fits


def _fit_segment(s, reactor, start, end, options, curves, fits):
    """Fit one segment of s into curves and fits (skipped if under two reads)."""
    c = curve_series(s, start, end)
    if c.size < 2:
        return
    cid = curve_id(reactor, start, end)
    fits[cid], stats = fit_curve(c.index.to_numpy(float), c.to_numpy(float), options)
    curves[cid] = {
        "reactor": str(reactor),
        "start": float(start),
        "end": float(end),
        "start_inclusive": bool(start <= s.index[0]),
        "stats": stats,
        "params": {},
        "used_times": None,
        "signature": signature(c),
    }


# --- editing dilutions ----------------------------------------------------------
def resplit(
    s: pd.Series,
    reactor: str,
    old_drops,
    new_drops,
    curves: dict[str, dict],
    fits: dict[str, dict | None],
    options: dict,
) -> tuple[dict[str, dict], dict[str, dict | None]]:
    """Re-split one reactor after its drops changed from old_drops to new_drops.

    Unchanged segments keep their curve and review edits (or stay excluded);
    only new segments are fitted. Returns new ``(curves, fits)``.
    """
    reactor = str(reactor)
    t = s.index.to_numpy(float)
    old = {curve_id(reactor, a, b) for a, b in segments(t, old_drops)}
    block, fits = {}, dict(fits)
    for start, end in segments(t, new_drops):
        cid = curve_id(reactor, start, end)
        if cid not in old:
            _fit_segment(s, reactor, start, end, options, block, fits)
        elif cid in curves:
            block[cid] = curves[cid]
    # Put this reactor's curves where its old ones were
    out, placed = {}, False
    for cid, c in curves.items():
        if c["reactor"] != reactor:
            out[cid] = c
        elif not placed:
            out.update(block)
            placed = True
    if not placed:
        out.update(block)
    return out, {k: v for k, v in fits.items() if k in out}


# --- outputs --------------------------------------------------------------------
def summary_table(curves: dict[str, dict]) -> pd.DataFrame:
    """One row per curve, indexed by (reactor, segment)."""
    if not curves:
        return pd.DataFrame()
    index = pd.MultiIndex.from_tuples(
        [(c["reactor"], segment_label(c["start"], c["end"])) for c in curves.values()],
        names=["reactor", "segment"],
    )
    rows = [
        {"segment_start": c["start"], "segment_end": c["end"], **c["stats"]}
        for c in curves.values()
    ]
    return pd.DataFrame.from_records(rows, index=index)


def params_table(curves: dict[str, dict], options: dict) -> pd.DataFrame:
    """Analysis options used per curve (global options plus overrides)."""
    keys = [
        "selected_model",
        "phase_boundary_method",
        "min_fold",
        "min_od_increase",
        "min_growth_rate",
        "min_signal_to_noise",
        "min_data_points",
        "window_points",
        "min_window_hours",
        "smooth_mode",
    ]
    rows = []
    for c in curves.values():
        used = {**options, **c["params"]}
        rows.append(
            {
                "curve": f"{c['reactor']}{SEP}{segment_label(c['start'], c['end'])}",
                **{k: used.get(k) for k in keys},
                "lasso_points": len(c["used_times"]) if c["used_times"] else None,
                "fit_t_min": c["stats"].get("fit_t_min"),
                "fit_t_max": c["stats"].get("fit_t_max"),
            }
        )
    return pd.DataFrame(rows)
