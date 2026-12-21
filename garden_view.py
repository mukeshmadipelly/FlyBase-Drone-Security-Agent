"""Presentation for two fixed simulated histories. Only server secrets enable API calls."""
from datetime import datetime, timezone

import streamlit as st

from garden import MODEL, PROMPT, assess, paired_inputs, rule_check


@st.cache_data(ttl=1800, max_entries=2, show_spinner=False)
def evaluate(case, configured, model, prompt):
    # Two fixed inputs limit shared provider usage to one pair per cache window.
    key = st.secrets["EXPLABS_API_KEY"] if configured else None
    result, reason = assess(case, key)
    return result, reason, datetime.now(timezone.utc).strftime("%H:%M UTC")


def show_history(case, configured):
    approach, gap, current = case["frames"]
    matched, triggers = rule_check(case)
    st.subheader("Through the gate" if approach["zone"] == "Main gate" else "Over the fence")
    st.markdown(f"**{approach['id']} · {approach['time'][11:16]}**  {approach['text']}")
    if triggers:
        st.error("Rule alert · High severity")
        for frame_id, reason in triggers:
            st.write(f"{frame_id} · {reason}")
    else:
        st.caption("Rules · No alert · " + ("Garden visit matches" if matched else "Outside visit scope"))

    with st.spinner("Checking the history…"):
        result, reason, stamp = evaluate(case, configured, MODEL, PROMPT)
    if result is None:
        st.warning(f"{reason}. No recording matches these observations. Rules remain active.")
        return
    if reason:
        st.info(f"Recorded fallback · gpt-6-luna · 21 Dec 2026\n\n{reason}. No live model verdict.")
    else:
        st.caption(f"Model result · {MODEL} · {stamp} · Cached for up to 30 minutes")

    if triggers:
        st.write("Additional AI assessment for this rule alert")
    elif result.alert:
        prefix = "AI-raised alert" if not reason else "AI-raised alert (recorded)"
        st.warning(f"**{prefix}** · {result.severity.title()} severity")
    else:
        st.success("No AI alert" + (" (recorded)" if reason else ""))
    st.markdown(f"**{result.label.title()}** · {result.confidence.title()} confidence")
    st.markdown("**Observed**")
    for frame in (approach, gap, current):
        if frame["id"] in result.evidence:
            st.write(f"{frame['id']} · {frame['text']}")
    for title, text in (("Inferred", result.inference), ("Unknown", result.unknown),
                        ("Recommended action", result.recommendation)):
        st.markdown(f"**{title}**")
        st.text(text)
    with st.expander("Inspect cited frames and telemetry"):
        for f in case["frames"]:
            st.write(f"**{f['id']} · {f['time'][11:19]} · {f['zone']}**")
            st.caption(f"Drone over {f['position']} · {f['altitude']} m · {f['battery']}% battery")
            st.write(f["text"])


def garden_page():
    cases = paired_inputs()
    profile = cases[0]["profile"]
    current = cases[0]["frames"][-1]
    st.title("Same garden, different history")
    st.write("Only the first sighting changes. Compare how the route into the property affects the assessment.")
    with st.container(border=True):
        st.markdown(f"**{current['id']} · {current['time'][11:16]} · {current['zone']}**  {current['text']}")
        st.write(f"Homeowner {profile['occupancy']} · {profile['visitor'].title()} expected "
                 f"{profile['from'][11:16]}–{profile['until'][11:16]} via the {profile['visitor_entrance'].lower()}.")
        st.caption("C02 · 09:59 · The camera turns away. Neither history establishes that the same person appears twice.")
    try:
        configured = bool(st.secrets.get("EXPLABS_API_KEY"))
    except FileNotFoundError:
        configured = False
    for column, case in zip(st.columns(2, gap="large"), cases):
        with column:
            show_history(case, configured)
    st.caption("The narrow rules check for smoke, fire and restricted-zone access. "
               "A fence-crossing rule could also detect this example. It does not prove AI outperforms rules.")
