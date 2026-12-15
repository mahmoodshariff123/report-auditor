# Report Auditor

**Can a large language model catch the mistakes in a company's financial report, without inventing mistakes that aren't there?**

Report Auditor is a benchmark that answers that with numbers. It writes synthetic annual reports from a consistent financial model, hides known errors in them (plus innocent look-alikes that only *seem* wrong), and scores three detectors against a hidden answer key:

| Detector | What it is |
|---|---|
| **Rule checker** | Re-keys the tables and tests every accounting identity; keyword rules for the commentary. No AI. |
| **Claude, reading** | Claude reviews the report on its own (Claude Haiku 5.5 for the main run, Claude Opus 5.5 for a pilot). |
| **Claude + calculator** | The *same* prompt plus one tool: a safe calculator. Nothing else changes, so any difference comes from the tool. |

**Live demo:** [report-auditor-shariff.streamlit.app](https://report-auditor-shariff.streamlit.app) (replays saved runs; it never calls the API)

![The demo: scores and recall chart for the Claude Haiku 5.5 run](docs/demo.png)

## Results

Measured on 15 December 2026 with fresh batches. Every number is in [`results/summary.md`](results/summary.md); the raw runs (reports, answer keys, findings, token counts) are in `results/`.

**Main run: Claude Haiku 5.5**, effort medium, 5 batches x 4 reports per level = 40 reports, total cost **$0.11**:

| Level | Detector | Recall | Precision | Look-alike false alarms | Hallucinated per report | Cost per report |
|---|---|---|---|---|---|---|
| easy | Rule checker | 100% | 100% | 0% | 0.00 | free |
| easy | Claude, reading | 100% | 100% | 0% | 0.00 | $0.0013 |
| easy | Claude + calculator | 100% | 100% | 0% | 0.00 | $0.0015 |
| hard | Rule checker | 92% ± 11 | 100% | 0% | 0.00 | free |
| hard | Claude, reading | **100%** | 100% | 0% | 0.00 | $0.0013 |
| hard | Claude + calculator | 96% ± 9 | 100% | 0% | 0.00 | $0.0015 |

**Rule checker at scale** (free), 20 batches x 6 reports per level:

| Level | Recall | Precision | Look-alike false alarms | Clean reports flagged |
|---|---|---|---|---|
| easy | 100% | 100% | 0% | 0% |
| hard | 90% ± 8 | 100% | 0% | 0% |
| expert | 88% ± 8 | 100% | 0% | 0% |

**Pilot: Claude Opus 5.5** (2 reports, one per level): both Claude detectors caught both errors with no false alarms, at about $0.04 per report, roughly 30x the cost of Haiku 5.5.

What the numbers say:

1. **Language is where rules break.** Every detector caught nearly all arithmetic errors. The rule checker's misses are commentary contradictions in reworded sentences: at the hard level it caught 11 of 26 (42%) over 20 batches. Claude, reading alone, caught all 5 in its sample.
2. **No hallucinations at this scale.** Across 80 Claude reviews (40 reports x 2 Claude detectors): none of the 30 look-alikes flagged by either detector, no invented findings, no misquoted evidence values.
3. **The calculator did not help here.** Claude chose to use it on only 11 of 40 reports. With it, recall was 96% instead of 100% (one missed commentary contradiction, within the noise of 5 batches) and cost was a little higher. With errors of 1-3%, mental arithmetic was enough.
4. **Haiku 5.5 hit the ceiling on easy and hard**, so the benchmark could not separate the two Claude detectors. That is why there is an **expert** level (errors barely above rounding, look-alikes right at the tolerance). Only the free rule checker has been measured there so far; running Claude on expert is the next paid experiment.

The Claude samples are small (5 batches per level), so a difference of one error is within the noise.

## What a report looks like

Every line carries a reference (`IS-07`, `MC-3`, ...), so a finding can be checked against the answer key without guessing:

```
## Management commentary
- [MC-2] Revenue advanced 9.8% to $2,114.0 million.
## Income statement
| Ref   | Line item                 | FY2025  | FY2024  |
| IS-07 | Total operating expenses  |   290.7 |   246.6 |
```

`python make_reports.py --seed 7 --level hard` prints a full clean example.

## What is planted

| Errors (must be caught) | Innocent look-alikes (must NOT be flagged) |
|---|---|
| a total that doesn't equal the sum of its lines | a total off by 0.1 because of rounding |
| net income that differs between the income statement and cash flow statement | prior-year figures restated, explained in a note |
| a balance sheet that doesn't balance | a clearly labelled non-GAAP measure ("adjusted operating income") |
| commentary that contradicts the table ("revenue grew" when it fell) | |
| a wrong percentage change | |
| a thousands/millions mix-up | |

Three difficulty levels:

* **easy**: big errors (6-15% off), at most one per report, commentary in fixed wording, units mix-ups visible in the tables.
* **hard**: small errors (1-3% off), up to two per report, commentary phrased in varied ways, units mix-ups hidden in sentences, more look-alikes.
* **expert**: errors barely above rounding (totals off by $0.3-0.9 million, percentages off by 0.3-0.7 points), up to two per report, about two look-alikes per report, with rounding gaps right at the 0.2 tolerance.

## What is measured

| Measure | Meaning |
|---|---|
| Recall (catch rate) | planted errors caught / planted errors |
| Precision | findings that point at a real error / all findings |
| Type correct | caught errors given the right error type |
| Look-alike false alarms | innocent look-alikes flagged / look-alikes planted |
| Hallucinated per report | findings that match nothing planted (the reports are otherwise consistent) |
| Clean reports flagged | reports with no errors that still got a finding |
| Misquoted values | evidence values that are *not* what the report says at the cited line (fabricated evidence) |
| Cost per report | US$, from the API's own token counts |

Every experiment builds **fresh batches** from new seeds and reports **mean ± standard deviation across batches**, so one lucky batch can't decide the story.

## How it works

```
make_reports.py   one consistent company model -> clean report (dict)
      |
plant_errors.py   plant errors + look-alikes, shuffle, renumber R01..R06
      |                 reports/*.md   (what detectors read)
      |                 key/answer_key.json, key/true_values.json   (only score.py reads these)
      v
rule_checker.py | claude_detector.py (reading / + calculator.py)
      |                 structured findings: refs, error type, explanation, values cited
      v
score.py          match findings to the key by ref -> caught / duplicate / false alarm / hallucinated
      |
experiments.py    many seeds x levels -> results/<run>.json + results/summary.md
      |
app.py            Streamlit demo that replays saved runs (never calls the API)
```

## Run it yourself

```powershell
pip install -r requirements.txt
python -m unittest discover tests -v                          # 28 offline tests, free (a fake Claude)
python plant_errors.py --seed 1 --level easy                  # one batch -> data/easy/seed_001/
python rule_checker.py data/easy/seed_001                     # baseline detector, free
python score.py data/easy/seed_001 rules                      # mark it
python experiments.py --detectors rules --seeds 20 --levels easy hard expert   # the free benchmark
streamlit run app.py                                          # the demo
```

Claude runs cost money, so they print an estimate and stop unless you add `--yes`:

```powershell
python experiments.py --detectors rules claude claude_calc --seeds 5 --reports 4 --model claude-haiku-5-5
```

Add `--yes` to spend it. `--levels` picks the levels (default `easy hard`), `--model` picks the Claude model (default `claude-opus-5-5`) and `--effort` how hard it thinks (default `medium`).

They need Claude API access: `ant auth login` (Claude Console sign-in), or an `ANTHROPIC_API_KEY`. The scripts also pick up a key saved at `~/.fraud-detective/anthropic_api_key.txt` (from my previous project) if no key is set.

## Design decisions

* **One consistent model, then errors.** Every number is computed from one company model (in whole tenths of a million, so totals add exactly). A test checks that 80 clean reports pass all ~55 accounting identities, so any inconsistency a detector finds is either planted or a hallucination.
* **Errors are defined by what they break.** For each planted error the key lists the changed lines *plus* the totals and cross-checks the change breaks, computed automatically from the accounting identities. A detector gets credit for pointing at any of them.
* **Look-alikes are the real test.** Catching errors is easy if you flag everything. Rounding gaps, restatements and non-GAAP measures measure whether a detector knows what *not* to report.
* **A controlled comparison.** The two Claude detectors share one prompt and one output schema; the only difference is the calculator tool. The rule checker runs on the same reports.
* **Structured output with evidence.** Findings come back through a strict tool schema: refs, error type, explanation and the values relied on. Cited values are checked against the report, which turns "hallucinated evidence" into a number.
* **A safe calculator, not code execution.** Expressions are parsed into a syntax tree; only numbers, `+ - * / **` and `round/abs/sum/min/max` are allowed. Claude's text is never run as Python.
* **Agent loop written by hand** (no framework), with a turn cap, a single reminder, refusal and cut-off handling, server-side fallbacks, prompt caching and per-call cost accounting.
* **No position leaks.** Reports are shuffled and renumbered after planting; error ids are assigned after sorting.

## Responsible AI

* **Synthetic data only.** All companies are invented ("Fictional company, synthetic data" is printed on every report); no real filings, no client data.
* **Human in the loop.** The tool proposes findings with evidence and refs that a reviewer can check in seconds; it is built to support an analyst, not to sign off a report.
* **Measure the failure modes, not just accuracy.** False alarms on look-alikes, hallucinated findings and misquoted evidence are reported next to recall, because in a regulated setting a confident false accusation is costly too.
* **Least privilege.** Claude gets the report text and a calculator. It cannot read the answer key, run code, browse or touch files; a test checks that no detector's code opens the key.
* **Cost transparency.** Every paid run prints an estimate and needs `--yes`; every result records its token counts and cost.
* **Privacy.** The demo replays saved runs and never calls the API; Streamlit usage statistics are switched off.

## Limitations

* **Synthetic and templated.** Real reports are longer, messier (PDF tables, footnote cross-references, segment data) and use many more line names. Results here are an upper bound for real filings.
* **The rule checker knows the template.** It was written alongside the generator, so on arithmetic it is near-perfect by construction. Its weakness on reworded commentary is the realistic part; on real filings, varied layouts and labels would also break its table parsing.
* **Claude not yet tested at expert.** The expert results above are the rule checker's only.
* **An earlier expert version was fixed.** It nudged operating cash flow by 0.2 as a "rounding" look-alike, but that figure's percentage change is quoted in the highlights, so the nudge made the quoted percentage genuinely wrong (the rule checker rightly flagged it). Rounding look-alikes now leave that line alone.
* **Small LLM samples.** Claude runs cost money, so they cover fewer reports than the free rule checker; the spread across batches is shown for that reason.
* **One prompt.** No prompt tuning was done; a different prompt or effort level could change the numbers (both are settings: `--effort`, `--model`).
* **Matching by reference.** A finding that describes the right problem but cites the wrong line counts as a miss plus a hallucination.

## Project layout

| File | Role |
|---|---|
| `accounting.py` | the accounting identities (totals, balance, cross-statement ties) |
| `make_reports.py` | company model and clean report |
| `plant_errors.py` | errors, look-alikes, shuffling, answer key |
| `report_format.py` | report to Markdown and back |
| `rule_checker.py` | detector (a) |
| `claude_detector.py`, `calculator.py` | detectors (b) and (c) |
| `score.py` | scoring (the only reader of the key) |
| `experiments.py` | multi-seed runs and summaries |
| `app.py` | Streamlit demo |
| `tests/test_offline.py` | 28 offline tests with a fake Claude |
| `results/` | saved runs (replayed by the demo) |
