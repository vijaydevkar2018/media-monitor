"""Admin dashboard: browse the delivered scripts by date, type and topic, and write
10 scripts on a trending topic.

Hosted on Streamlit Community Cloud (see README, "Admin dashboard").
Run it on your computer with:  .venv\\Scripts\\streamlit run dashboard/streamlit_app.py
"""
from __future__ import annotations

import hmac
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# The database saved by the scheduled runs (collected news for topic scripts).
os.environ.setdefault("MONITOR_DB", "state/monitor.db")

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

st.set_page_config(page_title="Media Monitor Admin", page_icon="🎬", layout="wide")

SECRET_KEYS = ("GEMINI_API_KEY", "GOOGLE_SERVICE_ACCOUNT_JSON", "GOOGLE_SHEET_URL",
               "ADMIN_PASSWORD")


def _secrets_to_env() -> None:
    """Streamlit Cloud keeps the keys in "Secrets"; the program reads them from the
    environment. On your computer .env and config/google_service_account.json are used."""
    try:
        for key in SECRET_KEYS:
            if key in st.secrets and not os.environ.get(key):
                value = st.secrets[key]
                os.environ[key] = value if isinstance(value, str) else json.dumps(dict(value))
    except Exception:
        pass  # no secrets file


_secrets_to_env()

from monitor.config import DB_PATH, load_config  # noqa: E402
from monitor.gsheet import SheetWriter  # noqa: E402
from monitor.providers.base import AuthError  # noqa: E402
from monitor.store import Store  # noqa: E402
from monitor.topic import generate_topic_scripts, topic_rows  # noqa: E402


# ---- sign-in ------------------------------------------------------------------
def _check_password() -> None:
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not password or st.session_state.get("signed_in"):
        return
    st.title("Media Monitor Admin")
    with st.form("sign_in"):
        entered = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in"):
            if hmac.compare_digest(entered.encode(), password.encode()):
                st.session_state.signed_in = True
                st.rerun()
            st.error("Wrong password.")
    st.stop()


_check_password()


@st.cache_resource
def _cfg():
    return load_config()


cfg = _cfg()
SHEET = cfg.settings.get("google_sheet", {})


# ---- data -----------------------------------------------------------------------
@st.cache_data(ttl=120, show_spinner="Loading scripts from the Google Sheet...")
def load_scripts() -> pd.DataFrame:
    writer = SheetWriter(SHEET)
    rows = []
    for r in writer.read_tab(SHEET.get("scripts_tab", "Daily Scripts")):
        when = r.get("Run") or r.get("Date", "")
        rows.append({
            "Kind": "Scheduled", "When": when, "Date": when[:10],
            "Run": when[11:16] or "06:00", "Topic": "", "#": r.get("#", ""),
            "Type": r.get("Type", ""), "Thumbnail title": r.get("Thumbnail title", ""),
            "Script": r.get("Voice-over script", ""), "Visual notes": r.get("Visual notes", ""),
            "Words": r.get("Words", ""), "Stance": r.get("Stance", ""),
            "Headline": r.get("Headline", ""),
            "Sources": f"{r.get('Source', '')}: {r.get('Source URL', '')}".strip(": "),
            "Facts used": r.get("Summary", ""),
            "Needs fact check": r.get("Needs fact check", ""),
            "Review status": r.get("Review status", ""),
        })
    for r in writer.read_tab(SHEET.get("topic_tab", "Topic Scripts")):
        when = r.get("Generated (IST)", "")
        rows.append({
            "Kind": "Trending topic", "When": when, "Date": when[:10], "Run": when[11:16],
            "Topic": r.get("Topic", ""), "#": r.get("#", ""), "Type": r.get("Type", ""),
            "Thumbnail title": r.get("Thumbnail title", ""),
            "Script": r.get("Voice-over script", ""), "Visual notes": r.get("Visual notes", ""),
            "Words": r.get("Words", ""), "Stance": r.get("Stance", ""), "Headline": "",
            "Sources": r.get("Sources", ""), "Facts used": r.get("Facts used", ""),
            "Needs fact check": r.get("Needs fact check", ""),
            "Review status": r.get("Review status", ""),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce").dt.date
        df["_n"] = pd.to_numeric(df["#"], errors="coerce")
        df = df.sort_values(["When", "_n"], ascending=[False, True]).drop(columns="_n")
    return df


def script_card(row) -> None:
    with st.container(border=True):
        left, right = st.columns([3, 1])
        left.markdown(f"**{row['#']}. {row['Thumbnail title'] or '(no title)'}**")
        max_words = int(cfg.settings["script"].get("max_words", 90))
        try:
            long = int(row["Words"]) > max_words
        except (TypeError, ValueError):
            long = False
        words = f":orange[{row['Words']} words, over {max_words}]" if long else f"{row['Words']} words"
        right.markdown(f":blue-background[{row['Type']}]  ·  {words}")
        st.code(row["Script"], language=None, wrap_lines=True)
        with st.expander("Details and sources"):
            if row["Headline"]:
                st.markdown(f"**News:** {row['Headline']}")
            if row["Visual notes"]:
                st.markdown(f"**Visual notes:** {row['Visual notes']}")
            if row["Facts used"]:
                st.markdown(f"**Facts used:** {row['Facts used']}")
            for line in str(row["Sources"]).splitlines():
                st.markdown(f"- {line}")
            st.caption(f"Stance: {row['Stance'] or '-'} · Needs fact check: "
                       f"{row['Needs fact check'] or '-'} · Review: {row['Review status'] or '-'}")


def group_label(kind: str, when: str, topic: str) -> str:
    try:
        d = date.fromisoformat(when[:10]).strftime("%d %b %Y")
    except ValueError:
        d = when[:10]
    if kind == "Trending topic":
        return f"Trending topic: {topic}  ·  {d} {when[11:16]}"
    return f"{d}  ·  {when[11:16] or '06:00'} run"


# ---- page -------------------------------------------------------------------------
st.title("Media Monitor Admin")
tab_scripts, tab_generate = st.tabs(["Scripts", "Generate from a trending topic"])

with tab_scripts:
    try:
        df = load_scripts()
    except Exception as exc:
        st.error(f"Could not read the Google Sheet: {exc}")
        df = pd.DataFrame()

    if df.empty:
        st.info("No scripts in the Google Sheet yet.")
    else:
        dates = df["Date"].dropna()
        newest = dates.max() if not dates.empty else date.today()
        oldest = dates.min() if not dates.empty else newest
        with st.sidebar:
            st.header("Filters")
            picked = st.date_input("Dates", value=(max(oldest, newest - timedelta(days=6)), newest),
                                   min_value=oldest, max_value=max(newest, date.today()))
            # While a range is being picked, only its first day is set.
            if isinstance(picked, (tuple, list)):
                start, end = (picked[0], picked[-1]) if picked else (oldest, newest)
            else:
                start = end = picked
            kind = st.radio("Show", ["All", "Scheduled", "Trending topic"], horizontal=True)
            types = st.multiselect("Type", sorted(t for t in df["Type"].unique() if t))
            topics = st.multiselect("Trending topic",
                                    sorted(t for t in df["Topic"].unique() if t))
            runs = st.multiselect("Run time", sorted(r for r in df["Run"].unique() if r))
            search = st.text_input("Search in scripts")
            if st.button("Refresh from the Google Sheet"):
                load_scripts.clear()
                st.rerun()

        view = df[(df["Date"] >= start) & (df["Date"] <= end)]
        if kind != "All":
            view = view[view["Kind"] == kind]
        if types:
            view = view[view["Type"].isin(types)]
        if topics:
            view = view[view["Topic"].isin(topics)]
        if runs:
            view = view[view["Run"].isin(runs)]
        if search:
            mask = (view["Script"].str.contains(search, case=False, regex=False)
                    | view["Thumbnail title"].str.contains(search, case=False, regex=False)
                    | view["Headline"].str.contains(search, case=False, regex=False))
            view = view[mask]

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Scripts", len(view))
        c2.metric("Scheduled", int((view["Kind"] == "Scheduled").sum()))
        c3.metric("Trending topic", int((view["Kind"] == "Trending topic").sum()))
        c4.metric("Types", view["Type"].nunique())

        if not view.empty:
            with st.expander("Scripts per type"):
                st.bar_chart(view["Type"].value_counts(), horizontal=True)
            st.download_button(
                "Download these scripts (CSV)",
                view.drop(columns=["Date"]).to_csv(index=False).encode("utf-8-sig"),
                file_name=f"scripts_{start}_{end}.csv", mime="text/csv",
            )

        LIMIT = 200
        if len(view) > LIMIT:
            st.caption(f"Showing the newest {LIMIT} of {len(view)} scripts. "
                       "Narrow the filters to see others.")
        for (when, kind_, topic), group in view.head(LIMIT).groupby(
                ["When", "Kind", "Topic"], sort=False):
            st.subheader(group_label(kind_, when, topic))
            for _, row in group.iterrows():
                script_card(row)
        if view.empty:
            st.info("No scripts match these filters.")

with tab_generate:
    n = int(cfg.settings.get("topic", {}).get("scripts", 10))
    st.write(f"Type a trending topic in Marathi or English. The AI finds the collected "
             f"news and current web reports about it and writes {n} scripts in the "
             "usual style. They are saved to the 'Topic Scripts' tab of the Google Sheet.")
    with st.form("topic_form"):
        topic = st.text_input("Trending topic",
                              placeholder="for example: लाडकी बहीण योजना हप्ता, or Delimitation bill")
        go = st.form_submit_button(f"Generate {n} scripts", type="primary")

    if go:
        if len(topic.strip()) < 2:
            st.warning("Enter a topic first.")
        else:
            with st.status(f"Writing {n} scripts on '{topic.strip()}'...",
                           expanded=True) as status:
                try:
                    run = generate_topic_scripts(cfg, Store(DB_PATH), topic, log=status.write)
                    if run.scripts:
                        try:
                            SheetWriter(SHEET).add_topic_scripts(topic_rows(run))
                            status.write("Saved to the 'Topic Scripts' tab.")
                            load_scripts.clear()
                        except Exception as exc:
                            run.notes.append(f"Not saved to the Google Sheet: {exc}")
                    st.session_state.last_run = run
                    status.update(label=f"{len(run.scripts)} scripts written",
                                  state="complete" if run.scripts else "error")
                except AuthError as exc:
                    status.update(label="Gemini refused the request", state="error")
                    st.error(str(exc))
                except Exception as exc:
                    status.update(label="Something went wrong", state="error")
                    st.error(f"{type(exc).__name__}: {exc}")

    run = st.session_state.get("last_run")
    if run is not None:
        for note in run.notes:
            st.warning(note)
        if run.scripts:
            st.subheader(f"Trending topic: {run.topic}  ·  {run.generated_at}")
            for s in run.scripts:
                script_card({
                    "#": s["position"], "Thumbnail title": s["thumbnail_title"],
                    "Type": s["type"], "Words": s["word_count"], "Script": s["text"],
                    "Headline": "", "Visual notes": s["visual_notes"],
                    "Facts used": s["facts_used"], "Sources": s["sources"],
                    "Stance": run.result.stance.capitalize() if run.result else "",
                    "Needs fact check": "Yes" if run.result and run.result.needs_human_fact_check
                    else "No",
                    "Review status": "To review",
                })
