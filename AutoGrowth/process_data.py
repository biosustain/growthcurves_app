import csv
from numbers import Integral
from pathlib import Path

import pandas as pd
import streamlit as st

REQUIRED_COLUMNS = {
    "PioReactor": ("timestamp_localtime", "pioreactor_unit", "od_reading"),
    "Chi.Bio": ("exp_time", "od_measured"),
}

PIO_PIVOT_COLUMNS = ("timestamp_rounded", "pioreactor_unit", "od_reading")
DEFAULT_OD_ADJUSTMENT_WINDOW = 1

REQUIRED_COLUMNS_NAME_MAP = {
    "PioReactor": {
        # "timestamp_localtime": "timestamp",
        "pioreactor_unit": "reactor",
        "od_reading": "od_reading",
    },
    "Chi.Bio": {
        "exp_time": "elapsed_time",
        "reactor": "reactor",  # is added by processing function
        "od_measured": "od_reading",
    },
}


# specify datecolumns for now
COLUMN_TYPES_PIO: dict = {
    # need to be callable
    "timestamp_localtime": pd.Timestamp,
    #  'experiment': str,
    #  'pioreactor_unit': str,
    "timestamp": pd.Timestamp,
    # "od_reading": float,
    # "angle": float,
    # "channel": float,
}


def fitting_iqr_window(n_reads: int, window_size: int) -> int:
    """IQR window (odd) for a series of n_reads: window_size, or the largest odd
    window growthcurves' IQR detection can use on that few reads (it needs
    n_reads >= 1.5 * window - 1). 0 when the series is too short."""
    window_size = int(window_size) | 1
    k = min(window_size // 2, n_reads // 3)
    return 2 * k + 1 if k >= 1 else 0


def detect_outliers_column(
    s: pd.Series, *, own_reads: bool = False, **kwargs
) -> pd.Series:
    """Outlier mask of one reactor (``growthcurves.preprocessing.detect_outliers``);
    the IQR window is shortened for short series, none flagged if too short.
    With own_reads, only the reactor's reads count (missing values dropped first),
    as needed with exact timestamps, where each reactor has reads at other times."""
    import growthcurves as gc

    if own_reads:
        reads = s.dropna()
        mask = detect_outliers_column(reads, **kwargs) if len(reads) else reads
        return mask.reindex(s.index, fill_value=False).astype(bool)
    if kwargs.get("method") == "iqr":
        w = fitting_iqr_window(len(s), kwargs["window_size"])
        if w == 0:
            return pd.Series(False, index=s.index)
        kwargs = {**kwargs, "window_size": w}
    return pd.Series(
        gc.preprocessing.detect_outliers(s.to_numpy(float), **kwargs), index=s.index
    ).astype(bool)


def own_reads_rolling_mean(reads: pd.Series, window: int) -> pd.Series:
    """Centred rolling mean of the non-negative reads around each of a reactor's
    own reads (missing values are other reactors' read times). Negative reads count
    as positions without a value, so one at either end gets the mean of its
    neighbours too. Inside, a stretch of negatives longer than the window is
    interpolated."""
    own = reads.dropna()
    mean = own.mask(own < 0).rolling(window, min_periods=1, center=True).mean()
    return mean.interpolate(limit_area="inside").reindex(reads.index)


def calibration_anchors(
    column: pd.Series, targets: list[float], endpoint_window: int
) -> dict | str:
    """Anchors of one reactor's linear OD calibration, or the reason it cannot
    be calibrated.

    The medians of the first and last ``endpoint_window`` non-missing reads
    (fewer, non-overlapping, for short curves) map to the first and last target
    OD. Returns ``{"start_index", "end_index", "source_start", "source_end",
    "target_start", "target_end", "slope"}`` with the index labels of the reads
    in each endpoint window.
    """
    if len(targets) < 2:
        return "fewer than two OD values in adjustment table"
    positions = column.notna().to_numpy().nonzero()[0]
    if len(positions) < 2:
        return "fewer than two available OD readings"
    window = min(endpoint_window, len(positions) // 2)
    start_pos, end_pos = positions[:window], positions[-window:]
    source_start = column.iloc[start_pos].median()
    source_end = column.iloc[end_pos].median()
    if source_end == source_start:
        return "identical start and end median OD readings"
    target_start, target_end = targets[0], targets[-1]
    return {
        "start_index": column.index[start_pos],
        "end_index": column.index[end_pos],
        "source_start": float(source_start),
        "source_end": float(source_end),
        "target_start": float(target_start),
        "target_end": float(target_end),
        "slope": float((target_end - target_start) / (source_end - source_start)),
    }


def calibration_targets(adjustment_table: pd.DataFrame) -> dict:
    """Target ODs per reactor of an adjustment table, in table order."""
    missing_columns = {"reactor", "od"} - set(adjustment_table.columns)
    if missing_columns:
        raise KeyError(
            "Adjustment table is missing columns: "
            f"{', '.join(sorted(missing_columns))}.",
        )
    table = adjustment_table.loc[:, ["reactor", "od"]].dropna(subset=["reactor"])
    return {
        reactor: group["od"].dropna().tolist()
        for reactor, group in table.groupby("reactor", sort=False)
    }


def _column_of(df: pd.DataFrame, reactor):
    """Column label of reactor in df, matched as text (tables read from files
    give str, OD data may have numeric labels)."""
    if reactor in df.columns:
        return reactor
    return next((c for c in df.columns if str(c) == str(reactor)), None)


def apply_linear_adjustments(
    df_rolling: pd.DataFrame,
    adjustment_table: pd.DataFrame,
    endpoint_window: int = DEFAULT_OD_ADJUSTMENT_WINDOW,
) -> tuple[pd.DataFrame, list[str]]:
    """Map each reactor's start and end window medians to its target ODs.

    Each window uses up to ``endpoint_window`` non-missing readings from its
    end of the time-ordered curve (see ``calibration_anchors``), so reads left
    out (set to NaN, e.g. outside the time windows) do not count. The same
    affine transformation applies to every reading. A one-point window anchors
    the first and last available readings directly.
    """
    if not isinstance(endpoint_window, Integral) or endpoint_window < 1:
        raise ValueError("The OD adjustment window must be a positive integer.")

    warnings = []
    adjusted = df_rolling.copy()
    for reactor, targets in calibration_targets(adjustment_table).items():
        col = _column_of(df_rolling, reactor)
        if col is None:
            warnings.append(f"Reactor '{reactor}' not found in df_rolling columns.")
            continue
        anchors = calibration_anchors(df_rolling[col], targets, endpoint_window)
        if isinstance(anchors, str):
            warnings.append(f"Reactor '{reactor}' has {anchors}.")
            continue
        adjusted[col] = (
            anchors["target_start"]
            + (df_rolling[col] - anchors["source_start"]) * anchors["slope"]
        )

    return adjusted, warnings


def maybe_aggregate_high_frequency_raw_data(
    df_raw_od_data: pd.DataFrame,
    min_interval_seconds: int = 15,
    aggregation_method: str = "median",
) -> tuple[pd.DataFrame, bool, float | None]:
    """Aggregate OD data if sampling is faster than the minimum interval.

    Returns
    -------
    tuple[pd.DataFrame, bool, float | None]
        (possibly aggregated data, whether aggregation was applied,
        median sampling interval in seconds).
    """
    sampling_interval = (
        df_raw_od_data.sort_values(["pioreactor_unit", "timestamp_localtime"])
        .groupby("pioreactor_unit")["timestamp_localtime"]
        .diff()
        .dt.total_seconds()
        .dropna()
    )
    median_interval_seconds = (
        float(sampling_interval.median()) if not sampling_interval.empty else None
    )
    if (
        median_interval_seconds is None
        or median_interval_seconds >= min_interval_seconds
    ):
        return df_raw_od_data, False, median_interval_seconds

    df_aggregated = df_raw_od_data.copy()
    # flooring to 00, 15, 30, 45 seconds for example, to aggregate to 15s intervals
    # ? Can it cause trouble with metadata?
    df_aggregated["timestamp_localtime"] = df_aggregated[
        "timestamp_localtime"
    ].dt.floor(f"{min_interval_seconds}s")
    group_columns = ["timestamp_localtime", "pioreactor_unit"]
    agg_map = {
        col: (aggregation_method if col == "od_reading" else "first")
        for col in df_aggregated.columns
        if col not in group_columns
    }
    df_aggregated = df_aggregated.groupby(
        group_columns,
        sort=False,
        dropna=False,
        as_index=False,
    ).agg(agg_map)
    return df_aggregated.convert_dtypes(), True, median_interval_seconds


def read_od_adjustment_table(file) -> pd.DataFrame:
    """Read OD adjustment table from CSV/TXT or Excel files.

    Parameters
    ----------
    file
        Uploaded file-like object with a ``name`` attribute.

    Returns
    -------
    pd.DataFrame
        Adjustment table expected to include ``reactor`` and ``od`` columns.
    """
    suffix = Path(getattr(file, "name", "")).suffix.lower()
    if hasattr(file, "seek"):
        file.seek(0)
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(file).convert_dtypes()
    if hasattr(file, "read"):
        preview = file.read(4096)
        if hasattr(file, "seek"):
            file.seek(0)
    else:
        preview = ""
    if isinstance(preview, bytes):
        preview = preview.decode("utf-8", errors="ignore")
    header = next((line for line in preview.splitlines() if line.strip()), "")
    try:
        delimiter = csv.Sniffer().sniff(header, delimiters=",;").delimiter
    except csv.Error:
        delimiter = ","
    return pd.read_csv(file, sep=delimiter).convert_dtypes()


def round_timestamps(ts: pd.Series, round_time: int, exact: bool = False) -> pd.Series:
    """Timestamps rounded to round_time seconds, or unchanged if exact."""
    return ts.copy() if exact else ts.dt.round(f"{round_time}s")


def median_interval_seconds(times: pd.Series, groups: pd.Series) -> float | None:
    """Median over reactors of each reactor's median time between reads, in seconds.

    ``times`` are datetimes or numbers in seconds; ``groups`` the reactor of each read.
    Only one reactor's differences are held in memory at a time.
    """
    medians = []
    for _, t in times.groupby(groups):
        d = t.dropna().sort_values().diff().dropna()
        if pd.api.types.is_timedelta64_dtype(d):
            d = d.dt.total_seconds()
        d = d[d > 0]
        if len(d):
            medians.append(float(d.median()))
    return float(pd.Series(medians).median()) if medians else None


def raw_time_summary(
    times: pd.Series, groups: pd.Series, as_datetime: bool = True
) -> str:
    """Summary line of the time span and sampling interval of the raw reads."""
    interval = median_interval_seconds(times, groups)
    span = times.max() - times.min()
    span_h = (span.total_seconds() if as_datetime else float(span)) / 3600
    text = f"- Raw reads span {span_h:,.1f} h"
    if as_datetime:
        text += f" ({times.min()} to {times.max()})"
    if interval is not None:
        text += f"; median (of median) time between reads per reactor: {interval:.1f}s"
    return text + ".\n"


def timepoint_reduction_summary(n_reads: int, df_wide: pd.DataFrame) -> str:
    """Summary line on how many reads are left as timepoints of the wide data."""
    return (
        f"- Wide data has {df_wide.shape[0]:,d} timepoints for {df_wide.shape[1]} "
        f"reactors ({n_reads:,d} reads before; "
        f"{n_reads / max(df_wide.shape[0] * df_wide.shape[1], 1):.1f} reads per "
        "reactor timepoint).\n"
    )


AGGREGATED_MARKER = "- Aggregated high-frequency raw OD data"


def stored_raw_reads(df_raw_od_data, reactor_type: str) -> pd.DataFrame | None:
    """The raw reads kept in the session (``df_raw_od_data``) as read from the
    uploaded file(s), without the columns derived from the time options, to apply
    other time options when the file is gone (restored session, or after visiting
    another page). None if they lack a required column."""
    if df_raw_od_data is None:
        return None
    df = df_raw_od_data.drop(
        columns=["timestamp_rounded", "elapsed_time_in_seconds"], errors="ignore"
    )
    required = {*REQUIRED_COLUMNS[reactor_type]}
    if reactor_type == "PioReactor":
        names = {v: k for k, v in REQUIRED_COLUMNS_NAME_MAP["PioReactor"].items()}
        df = df.rename(columns=names)
        if "timestamp_localtime" in df:  # text in a restored session
            df["timestamp_localtime"] = pd.to_datetime(
                df["timestamp_localtime"], format="ISO8601"
            )
    else:
        required.add("reactor")
    return df.convert_dtypes() if required <= set(df.columns) else None


def read_pioreactor_csv(file, round_time: int = 60, exact: bool = False):
    """Read raw OD data from a PioReactor export CSV file (or take the raw reads
    of ``stored_raw_reads``) and round timestamps (kept as they are if exact)."""
    if isinstance(file, pd.DataFrame):
        df_raw_od_data = file.copy()
    else:
        df_raw_od_data = pd.read_csv(file, converters=COLUMN_TYPES_PIO)
        df_raw_od_data = df_raw_od_data.convert_dtypes()

    # ! add check that required columns are in data and have correct dtypes (pandera)
    msg = (
        f"- Loaded {df_raw_od_data.shape[0]:,d} rows "
        f"and {df_raw_od_data.shape[1]:,d} columns.\n"
    )
    if {"timestamp_localtime", "pioreactor_unit"} <= set(df_raw_od_data.columns):
        msg += raw_time_summary(
            df_raw_od_data["timestamp_localtime"], df_raw_od_data["pioreactor_unit"]
        )
    # round timestamp data
    df_raw_od_data.insert(
        0,
        "timestamp_rounded",
        round_timestamps(df_raw_od_data["timestamp_localtime"], round_time, exact),
    )
    return df_raw_od_data, msg


def read_chibio_csv(
    files: list[Path] | pd.DataFrame, round_time: int = 60, exact: bool = False
) -> pd.DataFrame:
    """Read Chi.Bio files, one per reactor (or take the raw reads of
    ``stored_raw_reads``), and round the elapsed time (kept as it is if exact)."""
    if isinstance(files, pd.DataFrame):
        df = files.copy()
    else:
        dfs = []
        for file in files:
            df = pd.read_csv(file)
            df["reactor"] = file.name
            dfs.append(df)
        df = pd.concat(dfs, ignore_index=True)
    # elapsed time in seconds is rounded (kept as it is if exact)
    if exact:
        df["elapsed_time_in_seconds"] = df["exp_time"].astype(float)
    else:
        df["elapsed_time_in_seconds"] = (
            df["exp_time"] / round_time
        ).dropna().round().astype(int) * round_time
    msg = f"- Loaded {df.shape[0]:,d} rows " f"and {df.shape[1]:,d} columns.\n"
    if "exp_time" in df.columns:
        msg += raw_time_summary(
            df["exp_time"].astype(float), df["reactor"], as_datetime=False
        )
    return df, msg


def drop_na_pioreactor_raw_od_data(
    df_raw_od_data, subset=("timestamp_rounded", "pioreactor_unit", "od_reading")
):
    """Drop rows with NA values in core columns and return the number of dropped
    rows.
    """
    N_before = df_raw_od_data.shape[0]
    df_raw_od_data = df_raw_od_data.dropna(subset=subset)
    N_after = df_raw_od_data.shape[0]
    N_dropped = N_before - N_after
    return df_raw_od_data, N_dropped


def pivot_reads(
    df: pd.DataFrame,
    index: str,
    columns: str,
    values: str,
    round_time: int,
    aggregate: bool = True,
    method: str = "mean",
) -> pd.DataFrame:
    """Wide data (one column per reactor) of the long reads. Reads of a reactor at
    the same (rounded) time are aggregated using method; if aggregate is False, the
    app stops with an error instead."""
    try:
        return df.pivot(index=index, columns=columns, values=values)
    except ValueError as e:
        st.error(
            "Rounding produced duplicated timepoints in reactors; "
            f"consider decreasing the rounding time below {round_time} seconds."
        )
        if not aggregate:
            # Clear potentially stale wide/derived data before stopping to avoid
            # inconsistencies with the current df_raw_od_data.
            st.session_state["df_wide_raw_od_data"] = None
            st.session_state["df_wide_raw_od_data_filtered"] = None
            st.info(
                "Consider aggregating duplicated timepoints if you do not "
                "want to decrease the rounding time."
            )
            with st.expander("Show error details"):
                st.write(e)
                st.write(df)
            st.stop()
        st.warning(f"Aggregating duplicated timepoint using the {method}.")
        return (
            df.groupby([index, columns], sort=False)[values]
            .agg(method)
            .reset_index()
            .pivot(index=index, columns=columns, values=values)
        )


def process_chibio_data(
    files: list[Path],
    round_time: int = 60,
    keep_core_data: bool = True,
    exact_timestamps: bool = False,
    aggregate_duplicated_rounded_timepoint: bool = True,
    aggregate_duplicated_rounded_timepoint_method: str = "mean",
) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    df, msg = read_chibio_csv(files, round_time, exact=exact_timestamps)
    df, N_dropped = drop_na_pioreactor_raw_od_data(
        df, subset=REQUIRED_COLUMNS["Chi.Bio"]
    )
    msg += f"- Dropped {N_dropped:,d} rows with NA values.\n"
    if keep_core_data:
        # core data and added reactor column only
        df = df[
            [
                "exp_time",
                "elapsed_time_in_seconds",
                "reactor",
                "od_measured",
            ]
        ]
    df_wide = pivot_reads(
        df,
        index="elapsed_time_in_seconds",
        columns="reactor",
        values="od_measured",
        round_time=round_time,
        aggregate=aggregate_duplicated_rounded_timepoint,
        method=aggregate_duplicated_rounded_timepoint_method,
    )
    if not exact_timestamps:
        msg += f"- Elapsed time rounded to {round_time} seconds.\n"
    msg += timepoint_reduction_summary(df.shape[0], df_wide)
    return df, df_wide, msg


def process_od_pioreactor(
    file: str,
    round_time: int = 60,
    keep_core_data: bool = True,
    aggregate_duplicated_rounded_timepoint: bool = True,
    aggregate_duplicated_rounded_timepoint_method: str = "mean",
    aggregate_high_frequency_raw_data: bool = False,
    min_raw_sampling_interval_seconds: int = 15,
    exact_timestamps: bool = False,
):
    """Process raw OD data from a PioReactor export CSV file and return both the
    raw and wide formats of the data, along with a summary message and a boolean
    indicating whether this is the first time processing (i.e. whether to trigger a
    re-run of the app to update with the new data). The raw data is processed by
    rounding timestamps, adding elapsed time in seconds, and optionally keeping only
    core data columns. The wide data is processed by pivoting the raw data to have
    timestamp_rounded as the index and pioreactor_unit as columns, with od_reading as
    values. If rounding produces duplicated timepoints in reactors, the duplicates
    are optionally aggregated using the specified method.

    Parameters
    ----------
    file : str or pd.DataFrame
        PioReactor export CSV file containing raw OD data, or the raw reads of
        ``stored_raw_reads``.
    round_time : int, optional
        Time in seconds to round timestamps, by default 60
    keep_core_data : bool, optional
        Whether to keep only core data columns, by default True
    aggregate_duplicated_rounded_timepoint : bool, optional
        Whether to aggregate duplicated rounded timepoints, by default True
    aggregate_duplicated_rounded_timepoint_method : str, optional
        Method to use for aggregating duplicated rounded timepoints, by default "mean".
        Options are what pandas groupby.agg accepts, e.g. "mean", "median",
        "min", "max", etc.
    aggregate_high_frequency_raw_data : bool, optional
        Whether to aggregate raw OD data before processing when sampling is faster
        than the minimum sampling interval. Ignored with ``exact_timestamps``.
    min_raw_sampling_interval_seconds : int, optional
        Minimum expected sampling interval in seconds, default 15.
    exact_timestamps : bool, optional
        Whether to keep each read at its own time: no rounding, no reads merged.

    Returns
    -------
    pd.DataFrame, pd.DataFrame, str
        The processed raw OD data, the processed wide OD data, a summary message of
        the processing steps.
    """
    df_raw_od_data, msg = read_pioreactor_csv(file, round_time, exact=exact_timestamps)
    if exact_timestamps:
        msg += "- Kept the exact timestamps (no rounding).\n"
    if aggregate_high_frequency_raw_data and not exact_timestamps:
        n_before = df_raw_od_data.shape[0]
        df_raw_od_data, was_aggregated, median_interval_seconds = (
            maybe_aggregate_high_frequency_raw_data(
                df_raw_od_data=df_raw_od_data,
                min_interval_seconds=min_raw_sampling_interval_seconds,
                aggregation_method=aggregate_duplicated_rounded_timepoint_method,
            )
        )
        if was_aggregated:
            df_raw_od_data["timestamp_rounded"] = round_timestamps(
                df_raw_od_data["timestamp_localtime"], round_time
            )
            n_after = df_raw_od_data.shape[0]
            msg += (
                f"{AGGREGATED_MARKER} sampled every "
                f"{median_interval_seconds:.1f}s to {min_raw_sampling_interval_seconds}s "
                f"(rows: {n_before:,d} -> {n_after:,d}).\n"
            )
        elif median_interval_seconds is not None:
            msg += (
                "- Raw OD data sampling interval is "
                f"{median_interval_seconds:.1f}s (>= "
                f"{min_raw_sampling_interval_seconds}s), so no pre-aggregation was "
                "applied.\n"
            )
    # use starttime to compute elapsed time
    start_time = df_raw_od_data["timestamp_rounded"].min()
    st.session_state["start_time"] = start_time
    df_raw_od_data["elapsed_time_in_seconds"] = (
        df_raw_od_data["timestamp_rounded"] - start_time
    ).dt.total_seconds()
    msg += f"- Added elapsed time in seconds since start ({start_time}).\n"
    st.session_state["round_time"] = round_time
    # only keep core data?
    if keep_core_data:
        try:
            df_raw_od_data = df_raw_od_data[
                [
                    "timestamp_rounded",
                    "timestamp_localtime",
                    "elapsed_time_in_seconds",
                    "pioreactor_unit",
                    "od_reading",
                ]
            ]
            msg += "- Kept only core data columns.\n"
        except KeyError:
            st.error(
                "Could not keep only core data columns. "
                "Please check that the uploaded file contains "
                "the required columns: "
                "timestamp_localtime, pioreactor_unit, od_reading."
            )
            st.stop()
    st.session_state["df_raw_od_data"] = df_raw_od_data
    # re-run now with data set

    if not exact_timestamps:
        msg += f"- Wide OD data with rounded timestamps to {round_time} seconds.\n"
    # wide data of raw data
    # - can be used in plot for visualization,
    # - and in curve fitting (where gaps would be interpolated)
    df_raw_od_data, N_dropped = drop_na_pioreactor_raw_od_data(df_raw_od_data)
    if N_dropped > 0:
        msg += (
            f"- Dropped {N_dropped:,d} rows with missing values in core columns "
            "(timestamp_rounded, pioreactor_unit, od_reading).\n"
        )
    df_wide_raw_od_data = pivot_reads(
        df_raw_od_data,
        index="timestamp_rounded",
        columns="pioreactor_unit",
        values="od_reading",
        round_time=round_time,
        aggregate=aggregate_duplicated_rounded_timepoint,
        method=aggregate_duplicated_rounded_timepoint_method,
    )
    msg += timepoint_reduction_summary(df_raw_od_data.shape[0], df_wide_raw_od_data)
    df_raw_od_data = df_raw_od_data.rename(
        columns=REQUIRED_COLUMNS_NAME_MAP["PioReactor"]
    )
    return (df_raw_od_data, df_wide_raw_od_data, msg)
