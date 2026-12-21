"""A separate replay per simulator outcome. Changing mode reuses the incident."""
import streamlit as st

from garden import RUBRIC, combined_result, fingerprint
from garden_view import demo_assessment, model_key, show_source
from incidents import Incident, load_scenario


def incident_page(name):
    case = load_scenario(name)
    frames = case["frames"]
    st.title("Smoke near the firewood" if name == "Smoke" else "Lost view of the garage")
    st.caption("Live · Simulated patrol and reinspection · No flight commands")
    st.write("The gardener is expected from 09:00 to 12:00. The visit covers garden work only.")
    left, right = st.columns(2)
    outcome = left.radio("Simulated response", ["Accepted", "Rejected"], horizontal=True, key="outcome")
    mode = right.radio("Assessment mode", ["Rules only", "Rules + AI"], horizontal=True, key="incident_mode")
    st.caption("Each response has its own replay. Switching modes preserves the same observations and incident.")

    run_id = f"{name}-{outcome}"
    if run_id not in st.session_state:
        incident = Incident(case["profile"])
        st.session_state[run_id] = incident
    else:
        incident = st.session_state[run_id]

    # Publish the rule alert at the first triggering frame, then apply further
    # observations to the same alert. The simulator and model run afterwards.
    alert_box = st.empty()
    if not incident.frames:
        for frame in frames:
            incident.observe(frame)
            if incident.alert:
                alert_box.error(f"Rule alert · {frame['id']} · {incident.alert.severity.title()} severity")
    alert = incident.alert
    if not alert:
        st.info("No rule alert.")
        return
    trigger = next(f for f in frames if f["id"] == alert.evidence[0])
    alert_box.error(f"**Live · Rule alert · {alert.severity.title()} severity · "
                    f"{trigger['time'][11:19]} · {trigger['id']}**\n\n"
                    f"{trigger['text']} {alert.recommendation}")
    if not incident.request:
        incident.reinspect(outcome)

    status, actions = st.columns([2, 1])
    with actions:
        if st.button("Resolve as homeowner", disabled=incident.resolved):
            incident.resolve_by_human()
        if st.button("Restart replay"):
            del st.session_state[run_id]
            st.rerun()
    with status:
        st.markdown(f"**{'Resolved by homeowner' if incident.resolved else 'Open'}** · "
                    f"One incident · Rule evidence {', '.join(alert.evidence)}")
        st.write(f"{alert.inference} {alert.unknown}")
        st.caption(f"{alert.label.title()} · {alert.confidence.title()} confidence · "
                   f"Input reference {fingerprint(case)[:10]}")
    st.subheader("Simulated reinspection")
    request = incident.request
    if request:
        st.write(f"Attempt 1 of 1 · {request['zone']} · {request['reason']}")
        if request["status"] == "Accepted":
            returned = incident.frames[-1]
            st.success(f"Accepted · {returned['id']} · {returned['text']}")
        else:
            st.warning(f"Rejected · {request['reason_denied']}. {request['unknown']} "
                       f"{request['recommendation']} No automatic retry.")
    st.caption("Only the homeowner can resolve an incident. An empty view cannot establish what happened during a gap.")
    st.dataframe([{"Frame": f["id"], "Time": f["time"][11:19], "Zone": f["zone"],
                   "Observation": f["text"], "Source": f.get("source", "Simulated patrol"),
                   "Altitude (m)": f["altitude"], "Battery (%)": f["battery"]}
                  for f in incident.frames], hide_index=True, width="stretch",
                 column_config={"Observation": st.column_config.TextColumn(width="large")})
    with st.expander("Severity guide"):
        st.text(RUBRIC)
    # Replace the prior run's output before waiting for any network response.
    review = st.empty()
    if mode == "Rules only":
        return
    with review.container():
        st.subheader("AI review of the original incident")
        st.caption("Both modes use the patrol through the coverage gap. The later simulator response is excluded.")
        with st.spinner("Reviewing the same patrol observations…"):
            ai, source, detail = demo_assessment(case, model_key())
        show_source(source, detail)
        if ai:
            final = combined_result(alert, ai)
            st.markdown(f"**Incident severity · {final.severity.title()}** · "
                        f"AI evidence {', '.join(ai.evidence)} · {ai.confidence} confidence")
            st.write(f"AI assessment · {ai.label} · " + ("Alert" if ai.alert else "No additional alert"))
            for heading, value in (("Inferred", ai.inference), ("Unknown", ai.unknown),
                                   ("Recommendation", ai.recommendation)):
                st.markdown(f"**{heading}**")
                st.text(value)
