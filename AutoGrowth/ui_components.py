import streamlit as st

from growthcurve_app import pipeline


def page_header_with_help(title: str, help_text: str):
    """Render a standard title row with a right-aligned help popover."""
    title_col, popover_col = st.columns([9, 2])
    with title_col:
        st.title(title)
    with popover_col:
        st.write("")
        with st.popover("Help", width="stretch"):
            st.markdown(help_text)
    st.divider()


def show_warning_to_upload_data():
    """Show a warning message to upload data."""
    with st.container(border=True, key="card_upload_warning"):
        col1, col2 = st.columns([4, 1], vertical_alignment="bottom")
        with col1:
            st.warning("No data available for analysis. Please upload data first.")
        with col2:
            st.page_link(
                "0_upload_data.py",
                icon=":material/upload:",
                label="Upload Data",
                help="Go to upload data page.",
            )


def render_markdown(fpath: str):
    """Open and write markdown content from file."""
    with open(fpath, "r", encoding="utf-8") as f:
        about_content = f.read()
    st.write(about_content)


def drop_stale_analysis():
    """Drop stored analysis curves the current data no longer covers.

    The data can change after an analysis on the Upload Data page (reactors
    excluded, time windows trimmed, another file uploaded). Removes those curves,
    their fits and the curve review widgets, and says so. If no curve is left,
    the stored analysis is cleared so it is run again.
    """
    ss = st.session_state
    df, curves = ss.get("df_rolling"), ss.get("analysis_curves")
    if df is None or not curves:
        return
    stale = pipeline.stale_curves(df, curves)
    if not stale:
        return
    reactors = sorted({str(curves[k]["reactor"]) for k in stale})
    fits = ss.get("analysis_fits") or {}
    for k in stale:
        del curves[k]
        fits.pop(k, None)
    for k in [k for k in ss if str(k).startswith("an_")]:  # curve review widgets
        del ss[k]
    if not curves:
        for k in ("analysis_curves", "analysis_fits", "analysis_curve"):
            ss.pop(k, None)
        st.info(
            "The uploaded data changed since the last analysis: run the analysis "
            "again."
        )
        return
    if ss.get("analysis_curve") not in curves:
        ss["analysis_curve"] = next(iter(curves))
    st.warning(
        f"Removed curves no longer in the uploaded data: {', '.join(reactors)}. "
        "Run the analysis again to include changes to the data."
    )
