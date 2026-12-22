"""Frame search and bounded, session-local Q&A for simulated patrols and clips."""
from collections import deque
from datetime import datetime, time
import json
from threading import Lock
from time import monotonic

from openai import APIError
import streamlit as st

from garden import MODEL, assess, combined_result, rules_result, validate_result
from garden_view import model_key
from patrol import ROOT
from review import analyze, answer, digest, library, objects, query, read_samples


@st.cache_resource
def budget():
    return Lock(), deque()


def reserve():
    if not model_key():
        return "Live model unavailable."
    lock, calls = budget()
    with lock:
        now = monotonic()
        while calls and calls[0] < now - 60:
            calls.popleft()
        if len(calls) >= 7:
            return "Review limit reached. Try again in a minute."
        calls.append(now)
    return None


def ask(case, question=None, history=(), saved=None):
    reason = reserve()
    if not reason:
        try:
            with st.spinner("Checking the selected evidence…"):
                return answer(case, model_key(), question, history), "Live AI"
        except (APIError, ValueError, TypeError, IndexError, AttributeError, TimeoutError):
            reason = "The live answer failed or its citations could not be verified."
    if saved:
        st.caption(reason)
        return saved, "Recorded AI"
    st.warning(reason + " No saved answer matches this request.")
    return None, None


def stamp(row):
    return row["time"] if len(row["time"]) < 14 else row["time"][11:19]


def describe(row):
    return row.get("text") or row.get("action") or "No activity described"


def citations(rows, ids):
    with st.expander("Evidence · " + ", ".join(ids)):
        for f in rows:
            if f["id"] in ids:
                st.text(f"{f['id']} · {stamp(f)}   {describe(f)}")


def index_panel(case, scope, images=None):
    rows = case["frames"]
    options = sorted({kind for r in rows for kind in objects(r)})
    times = [f["time"] for f in rows]
    labels = {f["time"]: stamp(f) for f in rows}
    st.subheader("Frame index")
    if not images:
        with st.expander("Last view of each observed zone"):
            st.caption("End of this replay · A last sighting cannot confirm current conditions.")
            for zone, frame in {r["zone"]: r for r in rows}.items():
                st.text(f"{stamp(frame)}   {zone} · {frame['id']}")
    a, b, c = st.columns([1.1, 1, 1])
    kind = a.selectbox("Object", [None, *options], format_func=lambda x: x.title() if x else "All",
                       key=scope+"kind")
    lower = b.selectbox("From", times, format_func=labels.get, key=scope+"from")
    upper = c.selectbox("Through", times, index=len(times)-1, format_func=labels.get, key=scope+"to")
    filtered = query(rows, kind, lower, upper)
    if not filtered:
        st.info("Choose a start before the end." if lower > upper else "No matching frames in this range.")
        return
    st.caption(f"{len(filtered)} of {len(rows)} frames · Select a frame below to inspect it.")
    st.dataframe([{"Frame": r["id"], "Time": stamp(r), "Objects": ", ".join(objects(r)) or "—",
                   "Observation": describe(r)} for r in filtered],
                 hide_index=True, width="stretch", height="auto",
                 column_config={"Observation": st.column_config.TextColumn(width="large")})
    chosen = st.selectbox("Inspect frame", [r["id"] for r in filtered], key=scope+"inspect")
    row = next(r for r in filtered if r["id"] == chosen)
    with st.container(border=True):
        if images:
            st.image(images[chosen], caption=f"{chosen} · {stamp(row)} elapsed", width="stretch")
        else:
            st.markdown(f"**{chosen} · {row['zone']}**")
            st.caption(f"{row['time']} · Drone over {row['position']} · {row['altitude']} m · {row['battery']}%")
        st.text(describe(row))
        with st.expander("Structured observation"):
            st.json(row)


def question_panel(case, scope, recorded):
    st.caption("Answers use this history, including frames outside table filters. "
               "Questions and recent chat go to the model provider. Avoid personal details.")
    rows = case["frames"]
    chats = st.session_state.setdefault("desk_chats", {})
    thread = chats.setdefault(scope, [])
    a, b = st.columns(2)
    list_objects = a.button("List objects", key=scope+"objects", width="stretch")
    follow = b.button("What next?", key=scope+"next", width="stretch")
    with st.form(scope+"ask", clear_on_submit=True):
        q = st.text_input("Follow-up question", placeholder="What changed between sightings?",
                          max_chars=320, key=scope+"question")
        sent = st.form_submit_button("Send question", type="primary", icon=":material/send:", width="stretch")
    question = q.strip() if sent else ""
    if list_objects:
        question = "What objects were seen?"
        kinds = sorted({obj for r in rows for obj in objects(r)})
        reply = {"text": ", ".join(kinds).capitalize() if kinds else "No objects indexed.",
                 "evidence": [f["id"] for f in rows if objects(f)] or [f["id"] for f in rows]}
        source = "Live index"
    elif follow or question:
        question = "What should I check next?" if follow else question
        context = [{"question": q, "answer": item["text"]} for q, item, _ in thread]
        reply, source = ask(case, question, [] if follow else context,
                            recorded.get("followup") if follow else None)
    if question and reply:
        thread.append((question, reply, source))
        del thread[:-5]
    for question, reply, source in reversed(thread):
        with st.container(border=True):
            st.caption(source)
            st.text(question)
            st.text(reply["text"])
            citations(rows, reply["evidence"])
    if thread and st.button("Clear conversation", key=scope+"clear"):
        thread.clear()
        st.rerun()


def visit_result(case, saved, scope):
    baseline = rules_result(case)
    st.write(f"**Live rules · {baseline.label.title()}** · " +
             (baseline.severity.title()+" alert" if baseline.alert else "No alert"))
    if st.button("Run live assessment", key=scope+"verify"):
        error = reserve()
        if not error:
            with st.spinner("Reviewing this history…"):
                ai, error = assess(case, model_key(), allow_recording=False)
            if ai:
                st.session_state[scope+"ai"] = ai
        if error:
            st.session_state.pop(scope+"ai", None)
            st.warning(error)
    ai = st.session_state.get(scope+"ai")
    source = "Live AI · session result"
    if ai is None and saved.get("assessment"):
        ai = validate_result(case, saved["assessment"])
        source = "Recorded AI"
    if ai:
        result = combined_result(baseline, ai)
        st.caption(f"{source} · {MODEL} · {result.label.title()} · {result.confidence} confidence")
        if result.alert:
            st.warning(f"{'Rule' if baseline.alert else 'AI-raised'} alert · {result.severity.title()} severity")
        else:
            st.write("No alert")
        st.text(ai.inference)
        st.text("Unknown · " + ai.unknown)
        st.text("Next · " + ai.recommendation)
        citations(case["frames"], ai.evidence)


def compare_profile(case, scope):
    with st.expander("Try a different property profile"):
        st.caption("Separate experiment on these frames. The original summary and conversation stay unchanged.")
        p = case["profile"]
        day = datetime.fromisoformat(case["frames"][0]["time"])
        choices = ["home", "away", "unknown"]
        zones = sorted({"Main gate", "Fence", "Garage", "Garden", "Driveway", "Patio", "Lawn",
                        "Firewood stand", *p["restricted_zones"], *[f["zone"] for f in case["frames"]]})
        with st.form("profile"+scope):
            a, b = st.columns(2)
            occupancy = a.selectbox("Occupancy", choices, index=choices.index(p["occupancy"]))
            restricted = b.multiselect("Restricted zones", zones, default=p["restricted_zones"])
            visitor = a.text_input("Visitor role", p.get("visitor") or "", max_chars=48).strip()
            activity = b.text_input("Scheduled action", p.get("activity") or "", max_chars=80).strip()
            entrance = a.selectbox("Entrance", zones, index=zones.index(p.get("visitor_entrance") or "Main gate"))
            zone = b.selectbox("Work area", zones, index=zones.index(p.get("zone") or "Garden"))
            start = a.time_input("Visit begins", datetime.fromisoformat(p["from"]).time() if p.get("from") else time(9))
            end = b.time_input("Visit ends", datetime.fromisoformat(p["until"]).time() if p.get("until") else time(12))
            st.caption("Same local date. Leave role and action blank for no visit. Avoid personal information.")
            include_ai = st.checkbox("Include a fresh AI assessment")
            submitted = st.form_submit_button("Check changed profile")
        if not submitted:
            return
        if bool(visitor) != bool(activity) or (visitor and start >= end):
            st.warning("Enter both role and action with an end after the start, or leave both blank.")
            return
        def iso(t):
            return datetime.combine(day.date(),t,day.tzinfo).isoformat() if visitor else None
        changed = {"frames": case["frames"], "profile": {
            "occupancy": occupancy, "restricted_zones": restricted,
            "visitor": visitor or None, "activity": activity or None, "zone": zone if visitor else None,
            "visitor_entrance": entrance if visitor else None, "from": iso(start), "until": iso(end)}}
        rules = rules_result(changed)
        announce = st.warning if rules.alert else st.info
        announce(f"Live rules · {rules.label.title()} · {rules.severity.title()} severity · "
                 f"{rules.inference} Frames {', '.join(rules.evidence)}")
        if include_ai:
            reason = reserve()
            if not reason:
                with st.spinner("Reviewing the changed profile…"):
                    ai, reason = assess(changed, model_key(), allow_recording=False)
            if reason:
                st.warning(reason + " No saved assessment used.")
            else:
                final = combined_result(rules, ai)
                st.write(f"Live rules + AI · {final.label.title()} · {final.severity.title()} severity")
                st.text(ai.inference)
                st.text(ai.unknown)
                citations(changed["frames"], ai.evidence)


def desk():
    st.title("Patrol review")
    st.caption("Simulation library · Search a patrol or ask a question. Visit histories also let you "
               "test changes to the property profile below the frame index.")
    catalog = library()
    name = st.selectbox("Patrol history", list(catalog), key="desk_history")
    case = catalog[name]
    scope = digest(case)
    recorded = json.loads((ROOT / "briefings.json").read_text(encoding="utf-8")).get(scope, {})
    with st.container(border=True):
        left, right = st.columns([3, 1])
        if right.button("Refresh summary", width="stretch"):
            st.session_state[scope+"summary"] = ask(case, saved=recorded.get("summary"))
        summary, source = st.session_state.get(scope+"summary", (recorded.get("summary"), "Recorded AI"))
        with left:
            if summary:
                st.caption(f"PATROL SUMMARY   /   {source} · {MODEL}")
                st.text(summary["text"])
                citations(case["frames"], summary["evidence"])
            else:
                st.info("Refresh to request a summary.")
    if name in ("Unusual visitor", "Driveway review"):
        visit_result(case, recorded, scope)
        st.caption("Evidence limit · Different tracks cannot establish how many individuals were present.")
    elif name == "Midnight gate":
        alert = case["rule_alert"]
        if alert:
            st.warning(f"Live rule · {stamp(alert)} · Main gate · {alert['seconds']} seconds of linked "
                       f"observations. Truck entries logged · {case['frames'][-1]['entries']}. "
                       "Vehicle identity is unconfirmed.")
    else:
        result = rules_result(case)
        if result.alert:
            st.warning(f"Live rule · {result.severity.title()} severity · {result.inference} "
                       f"{result.recommendation} Evidence · {', '.join(result.evidence)}")
        else:
            st.caption("Live rules · " + result.label.title() + " · No alert")
    review_panels(case, scope, recorded)
    if name != "Midnight gate":
        compare_profile(case, scope)


def review_panels(case, scope, recorded, images=None):
    if st.session_state.get("agent_open"):
        index_panel(case, scope, images)
        return
    left, right = st.columns([1.45, 1], gap="large")
    with left:
        index_panel(case, scope, images)
    with right:
        st.subheader("Ask about this patrol")
        question_panel(case, scope, recorded)


def video_page():
    st.title("Review a video")
    st.write("Choose an MP4 or WebM up to 2 minutes and 100 MB. Preview locally before sending samples.")
    st.caption("Only use footage you can share. Analyze sends up to 10 stills through this app to "
               "Experiential Labs for model processing. The original file and audio stay in your browser. "
               "Use non-sensitive footage. Follow-up questions send descriptions and recent chat context.")
    sampler = st.components.v2.component("gatewatch_sampler",
        html="""<input type="file" aria-label="Choose a clip" accept="video/mp4,video/webm">
        <video muted playsinline controls hidden></video>
        <output aria-live="polite"></output><button disabled>Analyze sampled frames</button>""",
        css="""input,output,button{font:inherit;display:block;margin:8px 0;max-width:100%}
        video{max-width:100%;max-height:290px;border-radius:10px}
        output{color:#496373;font-size:.9rem}
        button,input::file-selector-button{background:#007467;color:white;border:0;padding:10px 16px;
        border-radius:8px;cursor:pointer;font:inherit}input::file-selector-button{margin-right:12px}
        button:disabled{opacity:.5;cursor:default}""",
        js=(ROOT / "sampler.js").read_text(encoding="utf-8"))
    epoch = st.session_state.get("clip_epoch", 0)
    result = sampler(key=f"sampler{epoch}", on_samples_change=lambda: None)
    if result.samples is not None:
        forget_video()
        error = reserve()
        if error:
            st.warning(error)
        else:
            try:
                samples = read_samples(result.samples)
                with st.spinner("Reading stills in timestamp order…"):
                    case, summary = analyze(samples, model_key())
                st.session_state["clip"] = (case, summary, {fid: jpeg for fid, _, jpeg in samples})
            except (APIError, ValueError, TypeError, OSError, IndexError, AttributeError, TimeoutError):
                st.error("The scan failed or returned incomplete evidence. Try a shorter clip. "
                         "No recorded results are substituted for a private clip.")
    st.caption("Sampled review only · Elapsed time · No drone telemetry, identity or continuous tracking. "
               "Brief events may be missed. This is not a live safety monitor.")
    if "clip" not in st.session_state:
        return
    case, summary, images = st.session_state["clip"]
    st.divider()
    if st.button("Clear video and results"):
        forget_video()
        st.session_state.clip_epoch = epoch + 1
        st.rerun()
    st.caption(f"LAST ANALYSIS   /   Live AI · {MODEL} · {len(images)} frames")
    st.text(summary)
    hazards = [f for f in case["frames"] if f["severity"] == "high"]
    access = [f for f in case["frames"] if f["severity"] == "medium"]
    if hazards:
        st.error("High · Possible smoke or fire · Check immediately from safety. Frames " +
                 ", ".join(f["id"] for f in hazards))
    if access:
        st.warning("Medium · Possible boundary or forced access · Verify promptly. Frames " +
                   ", ".join(f["id"] for f in access))
    if not hazards and not access:
        st.info("No sampled smoke, fire, boundary climbing or forced access triggered a rule.")
    review_panels(case, "clip", {}, images)


def forget_video():
    st.session_state.pop("clip", None)
    st.session_state.get("desk_chats", {}).pop("clip", None)
    for name in ("kind", "from", "to", "inspect"):
        st.session_state.pop("clip"+name, None)
