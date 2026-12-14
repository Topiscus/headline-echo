"""Dashboard entry point. Start with `uv run headline-echo ui` (real data) or `uv run headline-echo demo`."""

import streamlit as st

from headline_echo.ui import data, pages

st.set_page_config(page_title="headline-echo", page_icon="📰", layout="wide")

navigation = st.navigation([
    st.Page(pages.overview, title="Overview", icon="📈", default=True),
    st.Page(pages.entity_explorer, title="Topic explorer", icon="🔎", url_path="topics"),
    st.Page(pages.events_page, title="Coverage bursts", icon="📰", url_path="bursts"),
    st.Page(pages.this_week, title="This week", icon="🗓️", url_path="this-week"),
    st.Page(pages.method, title="Method & limits", icon="📐", url_path="method"),
])

with st.sidebar:
    st.caption(f"Data: {data.data_label()}")
    if st.button("Reload data", help="Clear the cache after running `headline-echo update`."):
        data.clear()
        st.rerun()

navigation.run()
