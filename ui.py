"""Shared presentation helpers and pages not connected to attendance data."""

import re

import pandas as pd
import streamlit as st


def apply_style():
    st.markdown(
        """
        <style>
        .stApp {background: #f7f9fc;}
        .block-container {padding: 2rem; max-width: 1440px;}
        [data-testid="stSidebar"] {background: #ffffff; border-right: 1px solid #e2e8f0;}
        h1, h2, h3 {letter-spacing: -0.025em; color: #172b3a;}
        [data-testid="stMetric"] {
            background: white; border: 1px solid #e2e8f0;
            border-radius: 10px; padding: 16px 20px;
        }
        [data-testid="stMetricValue"] {font-size: 1.8rem; color: #0f766e;}
        [data-testid="stMetricLabel"] {color: #526477;}
        [data-testid="stMetricLabel"] p {white-space: normal;}
        [data-testid="stSidebar"] [role="radiogroup"] {gap: 0.35rem;}
        [data-testid="stSidebar"] [role="radiogroup"] label {padding: 0.3rem 0;}
        .stButton button {border-radius: 7px;}
        @media (max-width: 1100px) {
            [data-testid="stMain"] [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
            [data-testid="stMain"] [data-testid="stColumn"] {
                flex: 1 1 240px; min-width: min(100%, 240px); width: auto;
            }
        }
        @media (max-width: 640px) {
            .block-container {padding: 1rem;}
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def heading(title, subtitle):
    st.title(title)
    st.caption(subtitle)
    st.space("small")


def table(frame):
    st.dataframe(frame, hide_index=True, width="stretch")


def metrics(items):
    for column, (label, value) in zip(st.columns(len(items)), items):
        column.metric(label, value)


def valid_email(value):
    return re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.strip()) is not None


def attendance_placeholder(method):
    heading(
        f"{method} Attendance",
        f"{method} attendance is planned; no camera or microphone is accessed.",
    )
    st.info("Preview only. Attendance recording and recognition are not implemented.")
    with st.container(border=True):
        st.subheader("Planned workflow")
        st.markdown(
            "1. Choose an assigned class and subject.\n"
            "2. Start a consent-aware attendance session.\n"
            "3. Review suggested matches or roll-call responses.\n"
            "4. Confirm attendance before saving."
        )
        st.button(
            f"Start {method.lower()} attendance",
            disabled=True,
            width="stretch",
            type="primary",
        )


def face_page():
    attendance_placeholder("Face")


def voice_page():
    attendance_placeholder("Voice")


def records_page():
    heading("Attendance Records", "Attendance history will be available in a later development stage.")
    st.info("No attendance data is recorded or shown in this prototype.")


def reports_page():
    heading("Reports & Analytics", "Attendance analytics will be available after attendance recording is implemented.")
    st.info("Reports are intentionally empty; no sample figures are presented as institutional data.")


def settings_page():
    heading("Settings", "Customize this browser session and review the prototype's current scope.")
    preferences = st.session_state.get("preferences", {})
    with st.form("workspace_settings"):
        institution = st.text_input(
            "Institution name",
            value=preferences.get("institution", ""),
            placeholder="School or college name",
        )
        institution_type = st.selectbox(
            "Institution type",
            ["School", "College"],
            index=0 if preferences.get("institution_type", "School") == "School" else 1,
        )
        email_updates = st.checkbox(
            "Attendance email summaries (preview)",
            value=preferences.get("email_updates", False),
        )
        st.caption("Preferences are session-only. No email summaries are sent.")
        submitted = st.form_submit_button("Save preferences", type="primary")
    if submitted:
        if not institution.strip():
            st.error("Enter an institution name.")
        else:
            st.session_state.preferences = {
                "institution": institution.strip(),
                "institution_type": institution_type,
                "email_updates": email_updates,
            }
            st.success("Preferences saved for this browser session.")

    st.subheader("Feature status")
    table(pd.DataFrame([
        {"Feature": "Academic records", "Status": "Supabase-backed"},
        {"Feature": "Face registration", "Status": "Available to Admins"},
        {"Feature": "Face and voice attendance", "Status": "Planned"},
        {"Feature": "Attendance history and analytics", "Status": "Planned"},
    ]))
    st.caption("Page access is enforced by the app and Supabase row-level security.")


PAGE_RENDERERS = {
    "Face Attendance": face_page,
    "Voice Attendance": voice_page,
    "Attendance Records": records_page,
    "Reports & Analytics": reports_page,
    "Settings": settings_page,
}
