"""Run with streamlit run app.py."""
from contextlib import closing
import time

import streamlit as st

from patrol import THRESHOLDS, first_alert, index_patrol, read_frames, schematic, search

st.set_page_config(page_title="Gatewatch | Drone patrol", layout="wide")
st.html("""<style>
.block-container {max-width: 1220px; padding-top: 3.5rem}
[data-testid="stImage"] img {border-radius: 12px}
</style>""")

frames = read_frames()
state = st.session_state
state.setdefault("cursor", len(frames))
state.setdefault("playing", False)


def seek(position, play=False):
    state.playing = play
    state.cursor = position


def pause():
    state.playing = False


def duration(seconds):
    return f"{seconds // 60}m {seconds % 60:02d}s"


def clear_filters():
    state.kind = "All objects"
    state.start = frames[0]["time"]
    state.end = frames[-1]["time"]


if state.pop("advance", False) and state.playing:
    state.cursor = min(len(frames), state.cursor + 1)
if state.cursor == len(frames):
    state.playing = False

st.html("""<div style="display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #d8e6e5;padding-bottom:12px;margin-bottom:4px">
<div style="font-weight:750;letter-spacing:2px;color:#00695f">◉ &nbsp;GATEWATCH</div>
<div style="font-size:13px;color:#536778">Residential patrol &nbsp; / &nbsp; Analyst console</div></div>""")
page = st.segmented_control("Patrol", ["Midnight gate", "Garden history", "Smoke safety", "Reinspection",
                                       "Patrol review", "Video"],
                            default="Midnight gate", required=True, label_visibility="collapsed")
if page in ("Patrol review", "Video"):
    from patrol_review import desk, video_page
    pause()
    if page == "Video":
        video_page()
    else:
        desk()
    st.stop()
st.caption("Simulated patrol · Open Patrol review for the complete index, AI summaries and follow-up questions.")
if page == "Garden history":
    from garden_view import garden_page
    pause()
    garden_page()
    st.stop()
if page in ("Smoke safety", "Reinspection"):
    from incident_view import incident_page
    pause()
    incident_page("Smoke" if page == "Smoke safety" else "Garage")
    st.stop()

st.title("Midnight gate patrol")
st.caption("Live · Rules only · Simulated inputs · 20–21 Dec 2026 · UTC+05:30")
scene, monitor = st.columns([1.55, 1], gap="large")
with monitor:
    st.subheader("Gate monitor")
    threshold = st.selectbox("Loitering threshold", THRESHOLDS, index=3,
                             format_func=duration, key="threshold")

# Rebuild only the small visible prefix. Each rerun gets its own SQLite connection.
with closing(index_patrol(frames[:state.cursor])) as db:
    rows = search(db)
    current = rows[-1]
    alert = first_alert(rows, threshold)
    with scene:
        st.markdown(f"**{current['id']} · {current['zone']}**   {current['time'][11:19]}")
        st.image(schematic(current), width="stretch")
        st.write(current["text"])
        st.caption("Entry evidence · " + (", ".join(r["id"] for r in rows
                   if r["event"].startswith("Truck entry")) or "No inward crossings yet"))
        st.caption(f"Drone over {current['position']} · {current['altitude']} m altitude · "
                   f"{current['battery']}% battery · {current['entries']} truck entries")
        st.slider("Replay frame", 1, len(frames), key="cursor", on_change=pause)
        with st.container(horizontal=True):
            if state.playing:
                st.button("Pause", on_click=pause, type="primary")
            else:
                finished = state.cursor == len(frames)
                st.button("Replay" if finished else "Play", type="primary", on_click=seek,
                          args=(1 if finished else state.cursor, True))
            st.button("Previous", disabled=state.cursor == 1, on_click=seek, args=(state.cursor - 1,))
            st.button("Next", disabled=state.cursor == len(frames), on_click=seek, args=(state.cursor + 1,))
    with monitor:
        st.progress(min(1.0, current["seconds"] / threshold),
                    text=f"{duration(current['seconds'])} observed continuously")
        st.caption("Quiet hours 22:00–06:00. Losing sight of the gate resets the timer.")
        if alert:
            st.warning(f"**Rule alert · {alert['time'][11:19]} · Medium severity**\n\nLoitering at the main gate. "
                       f"Observed for {duration(alert['seconds'])} at the trigger. "
                       "Identity and intent are unknown.")
            st.write("Review the supporting frames")
            positions = {row["id"]: n for n, row in enumerate(rows, 1)}
            with st.container(horizontal=True):
                for frame_id in alert["evidence"]:
                    st.button(frame_id, on_click=seek, args=(positions[frame_id],))
        elif current["zone"] != "Main gate":
            st.info("Coverage gap · Gate activity is unknown. The next sighting starts a new timer.")
        else:
            st.info("No alert · Observed presence is below the threshold.")

    st.divider()
    st.subheader("Activity log")
    kinds, start, end, reset = st.columns([2, 2, 2, 1], vertical_alignment="bottom")
    kind = kinds.selectbox("Object", ["All objects", "Truck", "Person"], key="kind")
    times = [f["time"] for f in frames]
    lower = start.selectbox("From", times, format_func=lambda t: t[11:19], key="start")
    upper = end.selectbox("To", times, index=len(times)-1, format_func=lambda t: t[11:19], key="end")
    reset.button("Clear", on_click=clear_filters)
    matches = search(db, None if kind == "All objects" else kind.lower(), lower, upper)

st.caption(f"{len(matches)} of {len(rows)} indexed frames · Newest first")
if matches:
    st.dataframe([{
        "Frame": r["id"], "Time": r["time"][11:19], "Zone": r["zone"],
        "Event": "Loitering alert" if alert and r["id"] == alert["id"] else r["event"],
        "Observation": r["text"], "Drone": r["position"],
        "Altitude (m)": r["altitude"], "Battery (%)": r["battery"],
    } for r in reversed(matches)], hide_index=True, width="stretch",
        column_config={"Observation": st.column_config.TextColumn(width="large")})
else:
    st.info("Choose an earlier start time." if lower > upper else "No matching frames so far.")

if state.playing:
    time.sleep(1.5)
    state.advance = True
    st.rerun()
