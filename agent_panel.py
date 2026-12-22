"""One conversation per evidence set, shared by the side panel and Agent tab."""
import json

import streamlit as st

from patrol import ROOT
from patrol_review import question_panel, stamp
from review import digest, library


def navigate(page):
    st.session_state.page = page
    st.session_state.agent_open = False
    st.session_state.playing = False


def toggle():
    state = st.session_state
    state.agent_open = not state.get("agent_open", False)
    state.playing = False
    state.advance = False


def header():
    state = st.session_state
    full = state.get("page") == "Agent"
    if full:
        # Streamlit normally drops hidden widgets. Restore the replay when leaving chat.
        for key in ("cursor", "threshold", "kind", "start", "end", "desk_history",
                    "outcome", "incident_mode", "mode", "garden_source"):
            if key in state:
                state[key] = state[key]
    st.html("""<style>
    .st-key-patrol_header {border-bottom:1px solid #d8e6e5;padding-bottom:.65rem}
    .st-key-agent_drawer {
        position:fixed;top:3.85rem;right:0;bottom:0;z-index:990;
        width:min(405px,100vw)!important;max-width:100vw!important;overflow-y:auto;
        height:calc(100dvh - 3.85rem)!important;box-sizing:border-box;
        padding:1rem 1.2rem 3rem;background:white;border-left:1px solid #d6e3e1;
        box-shadow:-8px 0 24px #122e3912;overscroll-behavior:contain;
    }
    .st-key-agent_drawer [data-testid="stForm"] {padding:.8rem;background:#f2f8f7}
    .st-key-agent_drawer [data-testid="stText"] {white-space:pre-wrap;overflow-wrap:anywhere}
    .st-key-agent_drawer [data-testid="stHorizontalBlock"] {flex-wrap:nowrap}
    .st-key-agent_drawer [data-testid="stButton"] button {font-size:.88rem}
    @media(min-width:1100px) {
        [data-testid="stMain"]:has(.st-key-agent_drawer) {padding-right:405px}
    }
    @media(max-width:700px) {
        .st-key-patrol_header [data-testid="stHorizontalBlock"] {flex-wrap:nowrap}
        .st-key-patrol_header .strap {display:none}
    }
    </style>""")
    with st.container(horizontal=True, vertical_alignment="center", key="patrol_header"):
        st.html("""<div style="color:#00695f;letter-spacing:2px;font-weight:750">◉ &nbsp;GATEWATCH
            <span class="strap" style="color:#536778;letter-spacing:0;font-size:13px;
            font-weight:400;padding-left:12px">Residential patrol</span></div>""", width="stretch")
        if full:
            st.button("Back to patrol", icon=":material/arrow_back:", on_click=navigate,
                      args=(state.get("patrol_origin", "Midnight gate"),))
        else:
            st.button("Close agent" if state.get("agent_open") else "Ask agent",
                      icon=":material/chat_bubble:", type="primary", on_click=toggle,
                      key="agent_toggle")
    page = st.segmented_control("Patrol", ["Midnight gate", "Garden history", "Smoke safety",
                                "Reinspection", "Patrol review", "Video", "Agent"],
                                key="page", default="Midnight gate", required=True,
                                label_visibility="collapsed")
    if page != "Agent":
        state.patrol_origin = page
    else:
        state.agent_open = False
    return page


def current_history(page, gate):
    state = st.session_state
    if page == "Midnight gate":
        return page, gate
    if page == "Patrol review":
        return state.desk_history, None
    if page == "Video":
        return "Video", None
    if page == "Garden history":
        return state.get("garden_source", "Garden · Open gate"), None
    name = "Smoke" if page == "Smoke safety" else "Garage"
    incident = state[f"{name}-{state.outcome}"]
    return f"{name} · {state.outcome}", {
        "profile": incident.profile, "frames": incident.frames,
        "reinspection": {"request": incident.request, "resolved_by_homeowner": incident.resolved}
    }


def show_agent(page, gate=None):
    state = st.session_state
    full = page == "Agent"
    if not full:
        state.active_history = current_history(page, gate)
        if not state.get("agent_open"):
            return
    name, snapshot = state.get("active_history", ("Midnight gate", None))
    catalog = library()
    if full:
        st.title("Patrol agent")
        choices = dict(catalog)
        if state.get("clip"):
            choices["Video"] = state.clip[0]
        if snapshot and snapshot != catalog.get(name):
            if name == "Midnight gate":
                name = f"Gate replay · through {snapshot['frames'][-1]['id']}"
            choices[name] = snapshot
        names = list(choices)
        selected = st.selectbox("Ask about", names, index=names.index(name) if name in names else 0,
                                key="agent_source")
        case = choices[selected]
        chat, details = st.columns([1.5, 1], gap="large")
        with details:
            st.subheader("Available evidence")
            st.caption(f"{len(case['frames'])} frames · {selected}")
            for row in case["frames"]:
                with st.expander(f"{row['id']} · {stamp(row)}"):
                    st.text(row.get("text") or row.get("action", "No visible activity"))
                    if row.get("zone"):
                        st.caption(row["zone"])
        with chat:
            st.subheader("Conversation")
            dialogue(case)
        return
    with st.container(key="agent_drawer"):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown("**Patrol agent**")
            st.button("Full tab", key="expand_agent", icon=":material/open_in_full:",
                      on_click=navigate, args=("Agent",))
            st.button("Close", key="dismiss_agent", on_click=toggle)
        if page == "Garden history":
            name = st.selectbox("Approach history", ["Garden · Open gate", "Garden · Fence"],
                                key="garden_source")
            state.active_history = name, None
        if page == "Video" and not state.get("clip"):
            st.info("Analyze a clip to ask about its frames, or open the full tab to choose a simulated patrol.")
            return
        case = state.clip[0] if page == "Video" else snapshot or catalog[name]
        rows = case["frames"]
        st.caption(f"{name}  /  {len(rows)} frames  /  through {rows[-1]['id']}")
        dialogue(case)


def dialogue(case):
    scope = "clip" if case.get("sampled") else digest(case)
    saved = json.loads((ROOT / "briefings.json").read_text(encoding="utf-8")).get(scope, {})
    question_panel(case, scope, saved)
