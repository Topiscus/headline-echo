"""Dashboard entry point. Start with `uv run headline-echo ui` (real data) or `uv run headline-echo demo`."""

import streamlit as st

from headline_echo.ui import data, pages

st.set_page_config(page_title="headline-echo", page_icon="📰", layout="wide")

pages.PAGES.update({
    "main": st.Page(pages.coverage_vs_curiosity, title="Coverage vs curiosity", icon=":material/monitoring:", default=True),
    "tags": st.Page(pages.tags_and_articles, title="Tags & articles", icon=":material/sell:", url_path="tags"),
    "bursts": st.Page(pages.events_page, title="Coverage bursts", icon=":material/bolt:", url_path="bursts"),
    "method": st.Page(pages.method, title="Method & limits", icon=":material/rule:", url_path="method"),
})
navigation = st.navigation(list(pages.PAGES.values()))

with st.sidebar:
    st.markdown("### headline<span style='color:#f2a541'>·</span>echo", unsafe_allow_html=True)
    if data.db_path().exists():
        last = data.last_day() if data.has_metrics() else None
        st.caption(f"Data: {data.data_label()}" + (f" · up to {last:%d %b %Y}" if last is not None else ""))
    if st.button("Reload data", help="Clear the cache after running `headline-echo update`."):
        data.clear()
        st.rerun()

navigation.run()
