import sys
import os
import threading
import queue
import time
import tempfile
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import theme
from clipmaker_core import (
    run_multi_match_clips,
    load_filter_snapshot,
    list_snapshots,
    read_csv_safe,
    INTENT_FLAG_TO_BOOL_COL,
)

st.set_page_config(
    page_title="Multi-Match Export — ClipMaker",
    page_icon="../ClipMaker_logo.png",
    layout="wide",
    initial_sidebar_state="expanded",
)

theme.inject(
    logo_path=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ClipMaker_logo.png")
)
theme.init_shared_state()
theme.render_top_nav("multi_match")

_logo_b64 = theme.load_logo_b64(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ClipMaker_logo.png")
)
st.markdown(
    theme.logo_header("Multi-Match Export", "Export clips from multiple matches into one or separate videos", _logo_b64 or None),
    unsafe_allow_html=True,
)

# =============================================================================
# HELPERS
# =============================================================================

def _match_label(path):
    for item in st.session_state.get("scraper_batch_results", []) or []:
        if item.get("path") == path:
            label = f"{item.get('home_team', '')} vs {item.get('away_team', '')}".strip(" vs ")
            if label:
                return label
    return os.path.basename(path)


def _all_match_paths():
    paths = []
    for p in st.session_state.get("multi_scraped_csv_paths", []) or []:
        if p and os.path.exists(p) and p not in paths:
            paths.append(p)
    return paths


PASS_TYPE_FLAG_MAP = {
    "[Pass] Key passes": "key_passes_only",
    "[Pass] Crosses": "crosses_only",
    "[Pass] Long balls": "long_balls_only",
    "[Pass] Switches of play": "switches_only",
    "[Pass] Diagonals": "diagonals_only",
    "[Pass] Through balls": "through_balls_only",
    "[Pass] Corners": "corners_only",
    "[Pass] Freekicks": "freekicks_only",
    "[Pass] Headers": "headers_only",
    "[Pass] Throw ins": "throw_ins_only",
    "[Any] Big chances": "big_chances_only",
    "[Pass] Big chances created": "big_chances_created_only",
    "[Shot] Own goal": "own_goals_only",
    "[Shot] Penalties": "penalties_only",
    "[Shot] Volleys": "volleys_only",
    "[Shot] Chipped shots": "chipped_only",
    "[Shot] Direct from corner": "direct_from_corner_only",
    "[Shot] Left foot": "left_foot_only",
    "[Shot] Right foot": "right_foot_only",
    "[Any] Fast break": "fast_break_only",
    "[Any] Touch in box": "touch_in_box_only",
    "[Pass] Assist (through ball)": "assist_throughball_only",
    "[Pass] Assist (cross)": "assist_cross_only",
    "[Pass] Assist (corner)": "assist_corner_only",
    "[Pass] Assist (free kick)": "assist_freekick_only",
    "[Pass] Intentional assists": "intentional_assists_only",
    "[GK] GK save": "gk_saves_only",
    "[Card] Yellow card": "yellow_cards_only",
    "[Card] Red card": "red_cards_only",
    "[Card] Second yellow": "second_yellow_only",
    "[Dribble] Nutmeg": "nutmegs_only",
    "[Dribble] Success in box": "success_in_box_only",
    "[Pass] Box entry (pass)": "box_entry_pass_only",
    "[Pass] Deep completion": "deep_completion_only",
    "[Pass] Final third entry (pass)": "final_third_entry_pass_only",
    "[Carry] Box entry (carry)": "box_entry_carry_only",
    "[Carry] Final third entry (carry)": "final_third_entry_carry_only",
    "Successful": "successful_only",
    "Unsuccessful": "unsuccessful_only",
}


def _build_match_config(csv_path, setup, snap_data):
    data_file = csv_path
    if snap_data:
        selected_players = snap_data.get("selected_players", [])
        team_filter = snap_data.get("team_filter", "")
        if selected_players or team_filter:
            try:
                df = read_csv_safe(csv_path)
                if team_filter and "team" in df.columns:
                    df = df[df["team"] == team_filter]
                if selected_players and "playerName" in df.columns:
                    df = df[df["playerName"].isin(selected_players)]
                if len(df) > 0:
                    tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w")
                    df.to_csv(tmp.name, index=False)
                    tmp.close()
                    data_file = tmp.name
            except Exception:
                pass

    cfg = {
        "match_label": _match_label(csv_path),
        "data_file": data_file,
        "video_file": setup.get("video_path", ""),
        "video2_file": setup.get("video2_path", ""),
        "split_video": setup.get("split_video", False),
        "half1_time": setup.get("half1_time", ""),
        "half2_time": setup.get("half2_time", ""),
        "half3_time": setup.get("half3_time", "") or "",
        "half4_time": setup.get("half4_time", "") or "",
        "half5_time": setup.get("half5_time", "") or "",
        "period_column": "period",
        "fallback_row": None,
        "before_buffer": int(setup.get("before_buffer") or 5),
        "after_buffer": int(setup.get("after_buffer") or 8),
        "min_gap": int(setup.get("min_gap") or 6),
        "half_filter": "Both halves",
        "filter_types": [],
        "progressive_only": False,
        "key_passes_only": False,
        "shots_and_key_passes_only": False,
        "successful_only": False,
        "unsuccessful_only": False,
        "pitch_zone_filter": "",
        "depth_zone_filter": "",
        "xt_min": 0.0,
        "top_n": None,
    }
    for flag in INTENT_FLAG_TO_BOOL_COL:
        cfg[flag] = False

    if snap_data:
        cfg["filter_types"] = snap_data.get("filter_types", [])
        cfg["pitch_zone_filter"] = snap_data.get("pitch_zone_filter", "")
        cfg["depth_zone_filter"] = snap_data.get("depth_zone_filter", "")
        cfg["progressive_only"] = snap_data.get("progressive_only", False)
        selected_pass_types = snap_data.get("selected_pass_types", [])
        cfg["key_passes_only"] = "[Pass] Key passes" in selected_pass_types
        for label, flag in PASS_TYPE_FLAG_MAP.items():
            if label in selected_pass_types:
                cfg[flag] = True

    return cfg


# =============================================================================
# MATCH LIST — lightweight table
# =============================================================================

paths = _all_match_paths()
setup_by_csv = st.session_state.get("match_setup_by_csv", {})

if not paths:
    st.warning("No matches loaded yet. Go to **Home** to scrape or load match data first.")
    st.stop()

if "mm_snap_override" not in st.session_state:
    st.session_state["mm_snap_override"] = {}

all_snaps = list_snapshots()

# Build status table in one pass (no file I/O per widget)
rows = []
for path in paths:
    setup = setup_by_csv.get(path, {})
    has_video = bool(setup.get("video_path"))
    has_times = bool(setup.get("half1_time") and setup.get("half2_time"))
    snap = st.session_state["mm_snap_override"].get(path) or setup.get("filter_snapshot_name", "")
    rows.append({
        "path": path,
        "label": _match_label(path),
        "has_video": has_video,
        "has_times": has_times,
        "snap": snap,
        "ready": has_video and has_times,
    })

ready_rows = [r for r in rows if r["ready"]]
not_ready_rows = [r for r in rows if not r["ready"]]

st.markdown(f"**{len(paths)} matches** — {len(ready_rows)} ready, {len(not_ready_rows)} incomplete")

# Compact status table
header_cols = st.columns([4, 1, 1, 3])
header_cols[0].caption("Match")
header_cols[1].caption("Video")
header_cols[2].caption("Times")
header_cols[3].caption("Filter preset")

for r in rows:
    c1, c2, c3, c4 = st.columns([4, 1, 1, 3])
    c1.markdown(f"{'**' if r['ready'] else ''}{r['label']}{'**' if r['ready'] else ''}")
    c2.markdown("✓" if r["has_video"] else "✗")
    c3.markdown("✓" if r["has_times"] else "✗")
    c4.markdown(r["snap"] if r["snap"] else "—")

# Override preset for a specific match
if all_snaps and ready_rows:
    st.markdown("---")
    st.caption("Override filter preset for a specific match:")
    ov_c1, ov_c2 = st.columns([3, 3])
    with ov_c1:
        match_to_override = st.selectbox(
            "Match",
            options=[r["path"] for r in ready_rows],
            format_func=_match_label,
            key="mm_override_match",
            label_visibility="collapsed",
        )
    with ov_c2:
        current_override = st.session_state["mm_snap_override"].get(match_to_override, "")
        snap_options = ["(use saved preset)"] + all_snaps
        current_idx = snap_options.index(current_override) if current_override in snap_options else 0
        chosen_override = st.selectbox(
            "Preset",
            snap_options,
            index=current_idx,
            key="mm_override_snap",
            label_visibility="collapsed",
        )
    if chosen_override != "(use saved preset)":
        if st.session_state["mm_snap_override"].get(match_to_override) != chosen_override:
            st.session_state["mm_snap_override"][match_to_override] = chosen_override
            st.rerun()
    elif match_to_override in st.session_state["mm_snap_override"]:
        del st.session_state["mm_snap_override"][match_to_override]
        st.rerun()

# =============================================================================
# EXPORT CONTROLS
# =============================================================================

st.divider()
st.markdown("### Export")

if not ready_rows:
    st.warning("No matches ready. Assign video and kick-off times on the **Home** page.")
    st.stop()

selected_for_export = st.multiselect(
    "Matches to export",
    options=[r["path"] for r in ready_rows],
    default=[r["path"] for r in ready_rows],
    format_func=_match_label,
    key="mm_export_selection",
)

if not selected_for_export:
    st.info("Select at least one match.")
    st.stop()

export_mode = st.radio(
    "Export mode",
    options=["single", "per_match"],
    format_func=lambda x: "One combined video (all matches)" if x == "single" else "One video per match",
    horizontal=True,
    key="mm_export_mode",
)

oc1, oc2 = st.columns([5, 1])
with oc1:
    out_dir_input = st.text_input(
        "Output folder",
        value=st.session_state.get("output_dir", ""),
        placeholder="Click Browse or paste full path",
    )
with oc2:
    import queue as _q_mod
    st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
    if st.button("Browse", key="mm_browse_out"):
        import tkinter as tk
        from tkinter import filedialog
        import threading as _th
        _q = _q_mod.Queue()
        def _pick():
            r = tk.Tk(); r.withdraw()
            try: r.wm_attributes("-topmost", True)
            except: pass
            p = filedialog.askdirectory(); r.destroy(); _q.put(p)
        _t = _th.Thread(target=_pick, daemon=True); _t.start(); _t.join(timeout=60)
        try:
            picked = _q.get_nowait()
            if picked:
                st.session_state["output_dir"] = picked
                st.rerun()
        except: pass

if out_dir_input and out_dir_input != st.session_state.get("output_dir", ""):
    st.session_state["output_dir"] = out_dir_input

final_out_dir = st.session_state.get("output_dir") or out_dir_input or "output"

combined_filename = "Multi_Match_Reel.mp4"
if export_mode == "single":
    combined_filename = st.text_input("Combined video filename", value="Multi_Match_Reel.mp4")

# Warn about matches with no preset
no_preset = [_match_label(p) for p in selected_for_export
             if not (st.session_state["mm_snap_override"].get(p) or
                     setup_by_csv.get(p, {}).get("filter_snapshot_name"))]
if no_preset:
    st.info(f"No filter preset: **{', '.join(no_preset)}** — will export all events.", icon=":material/info:")

run_btn = st.button("Export All Clips", type="primary", use_container_width=True,
                    icon=theme.icon_shortcode("[RUN]"), key="mm_run_btn")

progress_ph = st.empty()
log_ph = st.empty()

if run_btn:
    match_configs = []
    for path in selected_for_export:
        setup = setup_by_csv.get(path, {})
        snap_name = st.session_state["mm_snap_override"].get(path) or setup.get("filter_snapshot_name", "")
        snap_data = load_filter_snapshot(snap_name) if snap_name else None
        match_configs.append(_build_match_config(path, setup, snap_data))

    log_queue = queue.Queue()
    prog_queue = queue.Queue()
    log_lines = []

    thread = threading.Thread(
        target=run_multi_match_clips,
        args=(match_configs, final_out_dir, combined_filename, export_mode, log_queue, prog_queue),
        daemon=True,
    )
    thread.start()

    last_prog = {"current": 0, "total": 1, "elapsed": 0}
    while thread.is_alive() or not log_queue.empty():
        while not prog_queue.empty():
            last_prog = prog_queue.get_nowait()
        updated = False
        while not log_queue.empty():
            msg = log_queue.get_nowait()
            if msg.get("type") == "log":
                log_lines.append(msg["msg"])
                updated = True

        cur, tot, elapsed = last_prog["current"], last_prog["total"], last_prog["elapsed"]
        frac = cur / tot if tot > 0 else 0
        if cur > 0 and elapsed > 0:
            remaining = (tot - cur) / (cur / elapsed)
            eta_str = f"{int(remaining // 60)}m {int(remaining % 60):02d}s remaining"
        else:
            eta_str = "Starting..."

        with progress_ph.container():
            st.markdown(f'<div class="cm-progress-label">Clip {cur} of {tot} — {eta_str}</div>', unsafe_allow_html=True)
            st.progress(frac)

        if updated:
            log_ph.markdown(
                f'<div class="cm-log-box">{"<br>".join(theme.ui_html(str(l)) for l in log_lines[-50:])}</div>',
                unsafe_allow_html=True,
            )
        time.sleep(0.4)

    thread.join()
    log_ph.markdown(
        f'<div class="cm-log-box">{"<br>".join(theme.ui_html(str(l)) for l in log_lines[-50:])}</div>',
        unsafe_allow_html=True,
    )
    progress_ph.empty()

    if any("[OK]" in l for l in log_lines):
        st.success("Export complete!", icon=theme.icon_shortcode("[OK]"))
        if export_mode == "single":
            reel = os.path.join(final_out_dir, combined_filename)
            if os.path.exists(reel):
                st.video(reel)
                with open(reel, "rb") as vf:
                    st.download_button("Download combined reel", data=vf.read(),
                                       file_name=combined_filename, mime="video/mp4",
                                       use_container_width=True, icon=theme.icon_shortcode("[DL]"))
        else:
            st.markdown(f"Reels saved to: `{final_out_dir}`")

theme.render_support_footer("Multi-Match Export")
