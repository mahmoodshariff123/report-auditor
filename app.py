"""
app.py - the Report Auditor demo. It REPLAYS saved runs; it never calls the Claude API.

Run it with:   streamlit run app.py
"""

import json
import re
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import experiments
import score

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
NAMES = {"rules": "Rule checker", "claude": "Claude, reading", "claude_calc": "Claude + calculator"}
# Categorical slots 1-3 of the dataviz reference palette, always in this order.
COLORS = {"Rule checker": "#257de0", "Claude, reading": "#f47230", "Claude + calculator": "#00b894"}
OUTCOME_LABELS = {"caught": "✅ caught a planted error", "duplicate": "➖ repeats a caught error",
                  "lookalike": "⚠️ false alarm on an innocent look-alike", "hallucinated": "👻 matches nothing (hallucinated)"}

st.set_page_config(page_title="Report Auditor", layout="wide")


def run_files():
    return sorted(p for p in RESULTS_DIR.glob("*.json") if p.name != "summary.json")


@st.cache_data
def load_runs(signature):
    """signature (file names and change times) makes the cache reload when a run is added or updated."""
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in run_files()}


def pct(x):
    return "n/a" if x is None else f"{x * 100:.0f}%"


st.title("Report Auditor")
st.caption("Can an AI catch the mistakes in a financial report? A benchmark with planted errors, "
           "innocent look-alikes and a hidden answer key. All companies are fictional; this page "
           "replays saved runs and never calls the Claude API.")

runs = load_runs(tuple((p.name, p.stat().st_mtime) for p in run_files()))
if not runs:
    st.info("No saved runs yet. Run `python experiments.py --detectors rules --seeds 20` first.")
    st.stop()

# Runs that include Claude come first: they are the interesting ones.
order = sorted(runs, key=lambda t: (len(runs[t]["meta"]["detectors"]) == 1, t))
tag = st.sidebar.selectbox("Saved run", order)
data = runs[tag]
meta = data["meta"]
st.sidebar.write(f"**Levels:** {', '.join(meta['levels'])}  \n**Batches per level:** {len(meta['seeds'])}  \n"
                 f"**Reports per batch:** {meta['reports_per_batch']}")
if meta.get("model"):
    st.sidebar.write(f"**Claude model:** {meta['model']}  \n**Effort:** {meta['effort']}")
if meta.get("stopped_early"):
    st.sidebar.warning(f"This run stopped early: {meta['stopped_early']}")

results_tab, explorer_tab, how_tab = st.tabs(["Results", "Report explorer", "How it works"])

# ---------------------------------------------------------------- results
with results_tab:
    rows = experiments.summarize(data["records"])
    table = pd.DataFrame([{
        "Level": r["level"], "Detector": NAMES[r["detector"]], "Reports": r["reports"],
        "Recall": experiments.fmt(r["recall_mean"], r["recall_sd"]),
        "Precision": experiments.fmt(r["precision_mean"], r["precision_sd"]),
        "Type correct": pct(r["type_accuracy"]),
        "Look-alike false alarms": experiments.fmt(r["lookalike_false_alarm_rate_mean"], r["lookalike_false_alarm_rate_sd"]),
        "Hallucinated per report": f"{r['hallucinated_per_report']:.2f}",
        "Misquoted values": pct(r["misquote_rate"]),
        "Cost per report": f"${r['cost_per_report']:.3f}",
    } for r in rows])
    st.subheader("Scores (mean ± standard deviation across batches)")
    st.dataframe(table, hide_index=True, width="stretch")

    measure = st.radio("Chart", ["Recall", "Precision", "Look-alike false alarms"], horizontal=True)
    key = {"Recall": "recall", "Precision": "precision", "Look-alike false alarms": "lookalike_false_alarm_rate"}[measure]
    chart_data = pd.DataFrame([{"Level": r["level"], "Detector": NAMES[r["detector"]],
                                "Value": (r[key + "_mean"] or 0) * 100,
                                "Spread": "" if r[key + "_sd"] is None else f"± {r[key + '_sd'] * 100:.0f}"}
                               for r in rows])
    present = [n for n in COLORS if n in set(chart_data["Detector"])]
    chart = alt.Chart(chart_data).mark_bar(cornerRadiusEnd=4, size=26).encode(
        x=alt.X("Detector:N", sort=present, title=None, axis=alt.Axis(labels=False, ticks=False)),
        y=alt.Y("Value:Q", title=f"{measure} (%)", scale=alt.Scale(domain=[0, 100])),
        color=alt.Color("Detector:N", sort=present, legend=alt.Legend(orient="top", title=None),
                        scale=alt.Scale(domain=present, range=[COLORS[n] for n in present])),
        column=alt.Column("Level:N", title=None, sort=["easy", "hard", "expert"]),
        tooltip=["Level", "Detector", alt.Tooltip("Value:Q", format=".0f", title=f"{measure} %"), "Spread"],
    ).properties(width=220, height=260)
    st.altair_chart(chart)

    st.subheader("Catch rate by error type")
    types = score.ERROR_TYPES
    st.dataframe(pd.DataFrame([{
        "Level": r["level"], "Detector": NAMES[r["detector"]],
        **{t.replace("_", " "): (f"{round((r['recall_by_type'].get(t) or 0) * r['planted_by_type'][t])}"
                                 f"/{r['planted_by_type'][t]}" if r["planted_by_type"].get(t) else "-") for t in types},
    } for r in rows]), hide_index=True, width="stretch")

# ---------------------------------------------------------------- explorer
with explorer_tab:
    c1, c2, c3 = st.columns(3)
    level = c1.selectbox("Level", meta["levels"])
    seed = c2.selectbox("Batch (seed)", meta["seeds"])
    report_ids = sorted({r["report_id"] for r in data["records"] if r["level"] == level and r["seed"] == seed})
    rid = c3.selectbox("Report", report_ids)
    text = data["reports"].get(f"{level}/{seed}/{rid}", "")
    entry = data["keys"][f"{level}/{seed}"]["reports"][rid]

    left, right = st.columns([3, 2])
    with left:
        with st.container(height=760):
            # smaller headings, and keep the two header lines on separate lines
            shown = re.sub(r"^## ", "##### ", re.sub(r"^# ", "#### ", text, flags=re.M), flags=re.M)
            st.markdown(shown.replace("synthetic data\n", "synthetic data  \n"))
    with right:
        st.markdown("**Answer key** (hidden from every detector)")
        for e in entry["errors"]:
            st.markdown(f"- 🔴 **{e['id']} {e['type'].replace('_', ' ')}** ({', '.join(e['refs'])}): {e['description']}")
        for la in entry["lookalikes"]:
            st.markdown(f"- 🟢 **{la['id']} look-alike: {la['kind']}** ({', '.join(la['refs'])}): {la['description']}")
        if not entry["errors"] and not entry["lookalikes"]:
            st.markdown("- A clean report: nothing planted.")
        for det in meta["detectors"]:
            record = next((r for r in data["records"] if r["level"] == level and r["seed"] == seed
                           and r["report_id"] == rid and r["detector"] == det), None)
            if not record:
                continue
            result, s = record["result"], record["score"]
            st.markdown(f"---\n**{NAMES[det]}**: caught {s['n_caught']} of {s['n_errors']}, "
                        f"{s['n_findings']} finding(s), ${result.get('cost_usd', 0):.3f}")
            if result.get("error"):
                st.warning(result["error"])
            for f, o in zip(result["findings"], s["outcomes"]):
                st.markdown(f"- {OUTCOME_LABELS[o['outcome']]}: *{f['error_type'].replace('_', ' ')}* "
                            f"({', '.join(f['refs'])}) {f['explanation']}")
                if o["misquoted"]:
                    st.caption(f"   Misquoted values (not in the report at that ref): {o['misquoted']}")
            for miss in s["missed"]:
                st.markdown(f"- ❌ missed {miss}")
            if result.get("steps"):
                with st.expander(f"How {NAMES[det]} worked ({result.get('turns', 0)} turn(s))"):
                    for step in result["steps"]:
                        st.markdown(f"**{step['kind']}**")
                        st.text(step["text"])

# ---------------------------------------------------------------- how it works
with how_tab:
    st.markdown("""
**The benchmark**

1. `make_reports.py` invents a company and computes its accounts from one consistent model, so every
   true number is known: income statement, balance sheet, cash flow, highlights, commentary and notes.
2. `plant_errors.py` hides six kinds of real-world errors (totals that don't add, net income that differs
   between statements, an unbalanced balance sheet, commentary that contradicts the tables, wrong
   percentages, thousands/millions mix-ups) **and** innocent look-alikes (rounding, restated prior-year
   figures explained in a note, labelled non-GAAP measures). Reports are shuffled and renumbered.
3. Three detectors read only the report text:
   - **Rule checker**: re-keys the tables and tests every accounting identity; keyword rules for the commentary.
   - **Claude, reading**: Claude reviews the report on its own.
   - **Claude + calculator**: the same prompt plus a safe calculator tool, nothing else changed.
4. `score.py` (the only file that reads the answer key) measures recall, precision, false alarms on
   look-alikes, hallucinated findings (claims that match nothing), misquoted evidence values and cost.

**Levels:** easy errors are big and the commentary uses fixed wording; hard errors are 1-3% off,
reports can hold two errors, and the commentary is phrased in varied ways; expert errors sit barely
above rounding, with about two look-alikes per report right at the rounding tolerance.
""")
