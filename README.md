# PyCogniGent-Lite

The first build milestone indexes a Python checkout into an in-memory NetworkX graph. Each file, class, and function has a repository-relative path and line span. The indexer parses source using Python's AST and runs without API keys.

## Try the graph builder

From the project root, run the example against the included two-file repository.

```sh
.venv/bin/pycognigent graph tests/fixtures/mini_repo
.venv/bin/python -m pytest -q
```

Replace the fixture path with a local repository to inspect its node counts, evidence counts, and file-level parsing diagnostics. For a fresh installation, create an environment with Python 3.11 or newer and install the package.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

## Use the graph from Python

```python
from pycognigent.graph_builder import build_graph

index = build_graph("tests/fixtures/mini_repo")
symbol = index.locate("pkg/worker.py", 7)
print(index.graph.nodes[symbol])
for _, target, data in index.graph.out_edges(symbol, data=True):
    print(target, data["evidence"])
```

The graph records direct calls, simple inheritance, guarded calls, explicit raises matched to local handlers, and reads and writes of receiver attributes. Potential handler edges indicate lexical protection around the call. Dynamic dispatch, exception propagation, and alias-dependent state changes can require runtime information. Review the evidence lines when interpreting the graph.

## Retrieve suspects for a report

```sh
.venv/bin/pycognigent retrieve tests/fixtures/mini_repo --report 'File "pkg/base.py", line 7, in normalize' --top-k 3
```

Use `--report-file issue.txt` for a multiline issue or traceback. The command returns ranked files, ranked symbols with source spans, per-view ranks, and a match status for every parsed frame.

Each view uses BM25Plus with zero delta. Positive matches contribute `1 / (60 + rank)` to a symbol's score. The candidate pool per view is 50 or the requested result count, whichever is larger. The innermost matched frame takes priority, followed by other matched frames, known direct callers, and then remaining lexical hits. The parser accepts paths wrapped across two lines. When a line points outside the reported function, a unique match for the quoted statement inside that function can relocate the frame. Frame output preserves both the reported line and the matched checkout line. Ambiguous frames remain visible. File ranking uses the first occurrence of each path in the combined symbol ranking.

## Explore and validate suspects offline

```sh
.venv/bin/pycognigent localize tests/fixtures/mini_repo --report 'File "pkg/base.py", line 7, in normalize' --top-k 3
```

The default run explores up to three roots, three edges deep, with 24 total visits. Set `--roots`, `--max-depth`, and `--max-visits` to adjust those limits. Active roots take turns, one DFS visit at a time. Root selection prioritizes mapped frames from distinct files, then distinct files with the strongest fused scores. Extra symbols from the same file fill any remaining slots.

Each root gets a hypothesis derived from report terms and local code. DFS follows typed edges in either direction and carries only the current branch's scratchpad. Each visit reads up to 24 lines and 2,400 characters of source. A child scoring below its parent is pruned. The observer checks remaining candidates against the original report and source independently of the explorer's score. A score of 0.50 admits a suspect. When both scores reach 0.90, exploration advances to the next root. These defaults are heuristic and await benchmark calibration.

The JSON includes `hypotheses`, a bounded visit `trace`, and deduplicated suspect and file rankings. A visit records the edge's original source, target, kind and line, the decision, and its evidence. A report can produce an empty ranking if the observer finds insufficient evidence. From Python, call `pycognigent.click2cause.localize` with the same arguments. Supply a custom `provider` to exercise different hypothesis, assessment, and observation policies.

## Run the dashboard or API

From the project root, use Python 3.11 or newer and install the interface dependencies in your virtual environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[ui]'
.venv/bin/python -m streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

Choose **Localize issue** to run the bundled two-file example. Supply a checkout path and an issue or traceback to analyze your own repository. The dashboard shows ranked files and symbols, retrieval scores, frames, the visited graph, and observer decisions. The benchmark tab reads saved results for each cohort. Issue localization runs inside the dashboard process.

For HTTP clients, launch the local service from the same project root.

```sh
.venv/bin/python -m uvicorn pycognigent.api:app --host 127.0.0.1
curl --fail-with-body http://127.0.0.1:8000/localize \
  -H 'Content-Type: application/json' \
  -d '{"repository":"tests/fixtures/mini_repo","report":"Worker.update() fails","top_k":3}'
```

The API schema is available at `/docs`. The API and dashboard resolve repository paths inside the current working directory by default. Set `PYCOGNIGENT_REPO_ROOT` to another checkout or parent directory before starting either interface. Use `.` to analyze that root itself. The endpoint accepts the same `roots`, `max_visits`, `max_depth`, and `top_k` controls as the CLI. All three use offline inference by default.

## Use an OpenAI-compatible model

Select a model ID supported by your server with `PYCOGNIGENT_MODEL`. For the OpenAI service, supply `OPENAI_API_KEY` in the environment. To use another service, set `OPENAI_BASE_URL` to its API base, including the `/v1` prefix if required. A local server that accepts anonymous requests can run without an API key. The client posts to `chat/completions` under that base, requests up to 1,024 completion tokens, and expects a JSON object in the assistant message.

For example, with a compatible local server already running, substitute its actual model ID:

```sh
export OPENAI_BASE_URL=http://localhost:8001/v1
export PYCOGNIGENT_MODEL='your-served-model-id'
.venv/bin/pycognigent localize tests/fixtures/mini_repo \
  --report 'Worker.update() fails on negative values' \
  --provider openai-compatible --roots 1 --max-visits 2
```

In the dashboard, select **Use live model** before submitting. For HTTP clients, add `"provider": "openai-compatible"` to the request. Environment settings belong to the process running the CLI, API, or dashboard. Python callers can pass `provider="openai-compatible"` to `localize`. The result identifies the provider and its configured model.

Live execution sends report excerpts (up to 12,000 characters), candidate locations, bounded source snippets, and AST role summaries to the configured service. Each selected root uses one hypothesis request. Each visit uses one explorer request and up to one independent observer request. The example allows up to five requests. The default three roots and 24 visits allow up to 51. A provider error stops the run and reports the failed role. The frozen benchmarks always use offline inference.

## Run the file localization benchmark

```sh
.venv/bin/pycognigent prepare-eval
.venv/bin/pycognigent evaluate --output data/eval_results.json
```

The evaluator compares four rankings on 20 frozen cases. Setup requires network access for uncached snapshots. Scoring works offline. The [evaluation notes](docs/evaluation.md) cover case selection, label policy, metric definitions, and measured results. A second frozen cohort compares the current and earlier explorer policies on 20 held-out issues. [Held-out evaluation](docs/heldout-evaluation.md)

## Build order

1. Index repository snapshots and validate graph evidence on offline fixtures.
2. Retrieve candidates using STRUCT, SUMMARY, and SOURCE indexes with BM25 and RRF. Add traceback frame seeding.
3. Explore candidate neighborhoods with bounded DFS and independent validation. Implement deterministic inference before connecting a live provider.
4. Compare baselines on pinned cases using MAP, MRR, and Hit@1/5/10.
5. Expose ranked suspects and evidence through the CLI, FastAPI, and Streamlit. Review, document, and package the release.

The dataset notebook and inventory live in this project. The downloaded splits are local files under `data/cache/`.

## License

PyCogniGent-Lite is licensed under the [Apache License, Version 2.0](LICENSE). Third-party issue reports, datasets, and repository snapshots retain their upstream licenses.
