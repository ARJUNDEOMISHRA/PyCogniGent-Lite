"""Present localization evidence and saved benchmark measurements in Streamlit."""

import json
from pathlib import Path

from .api import LocalizationRequest, run_in_workspace, workspace_root

DEFAULT_REPORT = 'File "pkg/base.py", line 7, in normalize\nValueError: negative'
METHODS = {
    "source_bm25": "Source BM25",
    "rrf": "Fused retrieval",
    "seeded_rrf": "Traceback-seeded retrieval",
    "click2cause": "Click2Cause",
}


def analyze(root, **inputs):
    return run_in_workspace(root, LocalizationRequest(**inputs))


def trace_dot(trace):
    """Draw visited nodes and hops, preserving the source graph's direction."""
    lines = ["digraph visits {", "rankdir=LR;", 'node [shape=box, style="rounded"];']
    nodes = dict.fromkeys(event["node"] for event in trace)
    edges = {}
    for event in trace:
        hop = event["hop"]
        if hop:
            edge = hop["source"], hop["target"], hop["kind"], hop["line"]
            edges[edge] = None
    lines.extend(f"{json.dumps(node)};" for node in nodes)
    for source, target, kind, line in edges:
        label = json.dumps(f"{kind} · L{line}")
        lines.append(f"{json.dumps(source)} -> {json.dumps(target)} [label={label}];")
    return "\n".join([*lines, "}"])


def benchmark_summary(path):
    return json.loads(path.read_text(encoding="utf-8"))["summary"]


def _results(st, result):
    a, b, c = st.columns(3)
    a.metric("Report type", result["report_type"])
    b.metric("Graph visits", result["visits"])
    c.metric("Ranked files", len(result["ranked_files"]))

    st.subheader("Ranked files")
    if result["ranked_files"]:
        st.table(
            [
                {"Rank": i, "File": path}
                for i, path in enumerate(result["ranked_files"], 1)
            ]
        )
    else:
        st.info("The observer found insufficient evidence to rank a file.")
    if result["suspects"]:
        st.subheader("Suspect locations")
        st.dataframe(
            [
                {
                    "File": s["path"],
                    "Symbol": s["symbol"] or "(module)",
                    "Lines": f"{s['start']}–{s['end']}",
                    "Observer score": s["observer_score"],
                    "Evidence": s["evidence"],
                }
                for s in result["suspects"]
            ],
            hide_index=True,
        )
    with st.expander("Retrieval scores"):
        seeds = result["retrieval"]["suspects"]
        if seeds:
            st.dataframe(
                [
                    {
                        "Location": s["node"],
                        "Seed": s["reason"],
                        "RRF": s["rrf_score"],
                        **s["view_ranks"],
                    }
                    for s in seeds
                ],
                hide_index=True,
            )
        else:
            st.caption("No matching retrieval candidates.")
    if result["frames"]:
        with st.expander("Traceback frames"):
            st.dataframe(result["frames"], hide_index=True)
    if result["trace"]:
        st.subheader("Explored graph")
        st.graphviz_chart(trace_dot(result["trace"]))
        with st.expander("Hypotheses and traversal decisions"):
            st.dataframe(
                [
                    {"Root": h["root"], "Hypothesis": h["statement"], "Stop": h["stop"]}
                    for h in result["hypotheses"]
                ],
                hide_index=True,
            )
            st.dataframe(
                [
                    {
                        "Visit": i,
                        "Location": e["node"],
                        "Depth": e["depth"],
                        "Decision": e["action"],
                        "Score": e["score"],
                        "Evidence": e["evidence"],
                        "Observer evidence": e.get("observer_evidence", ""),
                    }
                    for i, e in enumerate(result["trace"], 1)
                ],
                hide_index=True,
            )
    if result["diagnostics"]:
        with st.expander("Parse diagnostics"):
            st.json(result["diagnostics"])


def _localization(st, root):
    demo = Path("tests/fixtures/mini_repo")
    has_demo = (root / demo).is_dir()
    with st.form("localize"):
        repo = st.text_input(
            "Repository directory",
            value=demo.as_posix() if has_demo else ".",
            help=f"Paths are relative to {root}",
        )
        report = st.text_area(
            "Issue report or Python traceback",
            value=DEFAULT_REPORT if has_demo else "",
            height=140,
        )
        live = st.checkbox(
            "Use live model",
            value=False,
            help="Sends the report and visited source excerpts to the configured model endpoint.",
        )
        with st.expander("Search limits"):
            left, right = st.columns(2)
            top_k = left.number_input("Results", 1, 100, 10)
            roots = right.number_input("Roots", 1, 50, 3)
            visits = left.number_input("Maximum visits", 1, 256, 24)
            depth = right.number_input("Maximum depth", 0, 16, 3)
        submitted = st.form_submit_button("Localize issue", type="primary")
    if submitted:
        st.session_state.pop("localization_run", None)
        try:
            with st.spinner("Inspecting source and exploring candidates…"):
                result = analyze(
                    root,
                    repository=repo,
                    provider="openai-compatible" if live else "offline",
                    report=report,
                    top_k=top_k,
                    roots=roots,
                    max_visits=visits,
                    max_depth=depth,
                )
        except (ValueError, OSError, RuntimeError) as exc:
            st.error(str(exc))
        else:
            st.session_state["localization_run"] = repo, result
    if "localization_run" in st.session_state:
        repo, result = st.session_state["localization_run"]
        provider = result["provider"]
        st.caption(f"Results for {repo} · {provider.get('model', provider['name'])}")
        _results(st, result)


def _benchmark(st, data):
    files = {
        "Held-out": data / "heldout_results.json",
        "Development": data / "eval_results.json",
    }
    cohort = st.selectbox("Benchmark cohort", list(files))
    try:
        groups = benchmark_summary(files[cohort])
    except FileNotFoundError:
        st.info(f"Run the evaluator to create {files[cohort].name}.")
        return
    except (ValueError, KeyError, OSError) as exc:
        st.error(f"Could not load benchmark results. {exc}")
        return
    group = groups[st.selectbox("Issue group", list(groups))]
    st.caption(f"{group['cases']} issues")
    rows = [
        {"Method": METHODS.get(m, m), **scores}
        for m, scores in group["methods"].items()
    ]
    st.table(rows)
    if group["cases"]:
        metric = st.selectbox("Metric", ["Hit@5", "Hit@1", "Hit@10", "MAP", "MRR"])
        st.bar_chart(rows, x="Method", y=metric, color="#206A64")


def render(st, project):
    st.set_page_config(page_title="PyCogniGent-Lite", layout="wide")
    st.title("PyCogniGent-Lite")
    run, bench = st.tabs(["Localize an issue", "Benchmark results"])
    with run:
        _localization(st, workspace_root())
    with bench:
        _benchmark(st, project / "data")
