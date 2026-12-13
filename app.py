
"""Streamlit entry point for the SmartAttend AI frontend prototype."""

import streamlit as st

from demo_data import create_demo_data
from ui import PAGE_RENDERERS, apply_style


ROLE_PAGES = {
    "Admin": list(PAGE_RENDERERS),
    "Teacher": [page for page in PAGE_RENDERERS if page != "Teachers"],
    "Student": ["Dashboard", "Attendance Records", "Reports & Analytics", "Settings"],
}


def main():
    st.set_page_config(
        page_title="SmartAttend AI",
        page_icon="🎓",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    apply_style()
    if "demo_data" not in st.session_state:
        st.session_state.demo_data = create_demo_data()

    with st.sidebar:
        st.markdown("## 🎓 SmartAttend AI")
        st.caption("ATTENDANCE, SIMPLIFIED")
        st.divider()
        role = st.selectbox("Demo role", list(ROLE_PAGES), key="role")
        profile = {
            "Admin": ("Alex Morgan", "Institution administrator"),
            "Teacher": ("Priya Sharma", "Classes 10-A and 11-A"),
            "Student": ("Aanya Shah", "ST001 · Class 10-A"),
        }[role]
        st.markdown(f"**{profile[0]}**")
        st.caption(profile[1])
        st.divider()
        page = st.radio(
            "Workspace",
            ROLE_PAGES[role],
            key=f"navigation_{role}",
            label_visibility="collapsed",
        )
        st.divider()
        st.caption("DEMO WORKSPACE")
        st.caption(
            "Synthetic data only. Role switching is not authentication. "
            "Changes last only for this browser session."
        )

    st.caption(f"WORKSPACE / {role.upper()} / {page.upper()}")
    PAGE_RENDERERS[page](st.session_state.demo_data, role)
    st.divider()
    st.caption("SmartAttend AI · Frontend prototype · No live attendance is recorded")


if __name__ == "__main__":
    main()
