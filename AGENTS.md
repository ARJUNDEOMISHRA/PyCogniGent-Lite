# PyCogniGent-Lite

## Current milestone
Stage 3 includes offline and opt-in live localization, local interfaces, and two evaluation cohorts.
Deadline 2026-12-21. Follow Build, Test, Review, Document, Ship, then Automate.
Keep commits small, atomic, and descriptive at each stage.

## Stack
Python 3.11+, ast, NetworkX DiGraph, rank_bm25, pytest, Ruff, FastAPI, Streamlit.
Default to a deterministic CPU-only provider. Support an optional OpenAI-compatible provider.
Use an in-memory graph. Parse target repositories statically without importing them.

## Module map (under src/pycognigent)
- graph_builder.py builds file, class, and function nodes, typed edges, and line lookup.
- representations.py builds STRUCT, SUMMARY, and SOURCE indexes and fuses BM25 ranks.
- seeder.py classifies ST/PE/NL reports and maps traceback frames to graph seeds.
- click2cause.py coordinates hypotheses, bounded DFS, backtracking, and independent validation.
- live_provider.py adapts the three roles to an explicitly selected Chat Completions endpoint.
- evaluator.py compares SOURCE BM25 and the full pipeline on identical pinned cases.
- cli.py and api.py expose the same localization function; app/streamlit_app.py presents results.
- data/eval_subset.json pins cases and revisions. Keep labels exclusive to the evaluator.

## Commands (from the project root once implemented)
- Install development dependencies: python -m pip install -e '.[dev]'
- All offline tests: python -m pytest -q
- Focused tests: python -m pytest -q tests/test_evaluator.py
- Lint: python -m ruff check .
- API: python -m uvicorn pycognigent.api:app --reload
- Dashboard: python -m streamlit run app/streamlit_app.py

## Coding and testing rules
- Write a failing characterization or unit test before implementing each behavior.
- Use small local fixtures, fixed visit budgets, sorted ties, and injected providers.
- Every test runs offline with no API keys. Block network access during pytest.
- Live inference requires explicit opt-in. Read optional secrets only from the environment.
- Use OPENAI_API_KEY for the live provider. Never commit credentials or personal paths.
- Store evidence as paths, spans, typed edges, scores, and concise decision records.
- Keep gold patches, changed-file labels, and post-fix source out of localization inputs.
- CI runs pytest and Ruff on every push and pull request.
