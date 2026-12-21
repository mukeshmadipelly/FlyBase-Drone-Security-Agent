"""Presentation for two fixed simulated histories. Only server secrets enable API calls."""
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from uuid import uuid4

import streamlit as st

from garden import (MODEL, PROMPT, RUBRIC, assess, combined_result, observations,
                    paired_inputs, rules_result, run_evaluation)


@st.cache_data(ttl=1800, max_entries=6, show_spinner=False)
def evaluate(case, configured, model, prompt, _key, _request_id):
    # Streamlit ignores underscored arguments in the cache key. The original
    # request ID distinguishes a fresh call from a shared cache hit.
    result, reason = assess(case, _key)
    return result, reason, datetime.now(timezone.utc).strftime("%H:%M UTC"), _request_id


def demo_assessment(case, key):
    request_id = uuid4().hex
    result, reason, stamp, origin = evaluate(case, bool(key), MODEL, PROMPT, key, request_id)
    if reason:
        return result, "recorded" if result else "failed", reason
    return result, "live" if request_id == origin else "cached", stamp


def model_key():
    try:
        return st.secrets.get("EXPLABS_API_KEY")
    except FileNotFoundError:
        return None


def show_source(source, detail):
    if source == "recorded":
        st.info(f"Recorded fallback · gpt-6-luna · 21 Dec 2026\n\n{detail}. No live model verdict.")
    elif source == "failed":
        st.warning(f"Failed · {detail}. No model verdict. Rules remain active.")
    else:
        st.caption(f"{source.title()} · {MODEL} · {detail}")


def show_history(case, key, rules_only=False, evaluation=None):
    approach = case["frames"][0]
    rules = rules_result(case)
    st.subheader("Through the gate" if approach["zone"] == "Main gate" else "Over the fence")
    st.caption("Live · Rules only" if rules_only else "Live · Rules")
    if rules.alert:
        st.error(f"Rule alert · {rules.severity.title()} severity")
        st.write(f"{rules.inference} Rule evidence · {', '.join(rules.evidence)}")
    else:
        st.write("No rule alert · " + rules.label.title())
    result = rules
    if not rules_only:
        if evaluation is None:
            with st.spinner("Checking the history…"):
                ai, source, detail = demo_assessment(case, key)
        else:
            ai, source = evaluation["ai"], evaluation["source"]
            detail = evaluation["failure"] or "Uncached evaluation"
        show_source(source, detail)
        if ai:
            result = combined_result(rules, ai)
            suffix = " (recorded)" if source == "recorded" else ""
            if rules.alert:
                st.write(f"AI review · {ai.label.title()} · {ai.confidence.title()} confidence · " +
                         (f"{ai.severity.title()} severity" if ai.alert else "No AI alert"))
                st.caption("The rule alert remains active. The higher severity applies.")
                with st.expander("Inspect the AI review"):
                    st.write(f"Evidence · {', '.join(ai.evidence)}")
                    st.text(ai.inference)
                    st.text(ai.unknown)
                    st.text(ai.recommendation)
            elif ai.alert:
                st.warning(f"**AI-raised alert{suffix}** · {ai.severity.title()} severity")
            else:
                st.success("No AI alert" + suffix)
        elif evaluation is not None:
            return
        else:
            st.caption("Live · Rule assessment only")
    st.markdown(f"**{result.label.title()}** · {result.confidence.title()} confidence")
    st.markdown("**Observed**")
    for f in case["frames"]:
        if f["id"] in result.evidence:
            st.write(f"{f['id']} · {f['text']}")
    for title, text in (("Inferred", result.inference), ("Unknown", result.unknown),
                        ("Recommended action", result.recommendation)):
        st.markdown(f"**{title}**")
        st.text(text)
    with st.expander("Inspect all input frames and telemetry"):
        for f in case["frames"]:
            st.write(f"**{f['id']} · {f['time'][11:19]} · {f['zone']}**")
            st.caption(f"Drone over {f['position']} · {f['altitude']} m · {f['battery']}% battery")
            st.write(f["text"])


def compare_inputs(cases):
    left, right = map(observations, cases)
    if left["profile"] != right["profile"] or left["frames"][1:] != right["frames"][1:]:
        raise ValueError("Comparison requires identical profiles, camera gap and current frame")
    first, second = left["frames"][0], right["frames"][0]
    fields = {"id": "Frame ID", "zone": "Zone", "action": "Action"}
    if {k for k in first.keys() | second.keys() if first.get(k) != second.get(k)} != set(fields):
        raise ValueError("Unexpected differences in the earlier observation")
    return [{"Changed field": label, "Gate history": first[k], "Fence history": second[k]}
            for k, label in fields.items()]


@st.cache_resource
def evaluation_window():
    return Lock(), {"next": 0}


def garden_page():
    cases = paired_inputs()
    diff = compare_inputs(cases)
    profile = cases[0]["profile"]
    current = cases[0]["frames"][-1]
    st.title("Same garden, different history")
    st.markdown("**Identical inputs checked** · Same profile, timestamps, telemetry, camera gap and current frame.")
    st.write(f"{profile['visitor'].title()} scheduled {profile['from'][11:16]}–{profile['until'][11:16]} "
             f"via the {profile['visitor_entrance'].lower()}. Homeowner {profile['occupancy']}.")
    st.table(diff)
    st.write("Rules catch the fence climb even when the later garden work matches the schedule. "
             "The gate history raises no rule alert. Compare how the model explains the gap.")
    st.caption("Only the earlier sighting changes. Its ID is a citation, not evidence of identity. "
               "Display captions are excluded from both assessments.")
    st.write(f"C02 · 09:59 · Camera turns away.   {current['id']} · {current['time'][11:16]} · {current['text']}")
    rules_only = st.radio("Assessment mode", ["Rules + AI", "Rules only"], horizontal=True, key="mode") == "Rules only"
    key = None if rules_only else model_key()
    with st.expander("Severity guide and comparison method"):
        st.text(RUBRIC)
        st.write("Confidence measures evidence strength. Severity measures potential harm and urgency.")
        st.write("Rules check scheduled activity, entry time and route, boundary climbing, forced access, "
                 "restricted areas, sustained night-time gate presence, smoke and fire. "
                 "A later visit match cannot cancel an earlier alert.")
    report = None
    fresh = st.button("Run fresh evaluation", disabled=not rules_only and not key)
    st.caption("Fresh runs bypass both cache and recordings. One fresh AI pair per minute across this server. "
               "Demo results may be cached for 30 minutes.")
    summary = st.empty()
    results = st.empty()
    if fresh:
        lock, window = evaluation_window()
        with lock:
            allowed = rules_only or monotonic() >= window["next"]
            if allowed and not rules_only:
                window["next"] = monotonic() + 60
        if allowed:
            with st.spinner("Running both histories without cache or fallback…"):
                report = run_evaluation(cases, key, rules_only=rules_only)
            summary.markdown(f"**Fresh evaluation** · {len(cases)} histories · {report['failures']} failures")
        else:
            summary.warning("Evaluation not started. Wait up to one minute. Demo results below.")
    for i, column in enumerate(results.container().columns(2, gap="large")):
        with column:
            show_history(cases[i], key, rules_only, report["runs"][i] if report else None)
