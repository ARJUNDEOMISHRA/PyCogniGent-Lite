# File localization benchmark

## Cohort

The frozen development cohort contains ten LCA Python training issues and ten SWE-bench Lite development issues. The manifest fixes their IDs, dataset revisions, issue text, base commits, relevant file paths, and source checksums. Selection favored repositories small enough to replay locally and included traceback and multi-file cases. The SQLFluff issue used during implementation (1625) is excluded. A separate evaluation uses issues from the official test splits. [Held-out results](heldout-evaluation.md)

The SWE input is the problem statement. The LCA input combines issue title and body. For SWE, gold paths come from pre-image paths in the gold fix. For LCA, they come from the dataset's changed-file list. Targets must exist at the base revision and end in `.py`. The cohort excludes test labels in `test/`, `tests/`, or `unittest/` directories, modules named `conftest.py`, and filenames starting with `test_` or ending in `_test.py` or `_tests.py`. All indexable Python files remain searchable, including tests. Changed files are a proxy for fault locations.

## Run

From the project root:

```sh
.venv/bin/pycognigent prepare-eval
.venv/bin/pycognigent evaluate --output data/eval_results.json
```

Preparation downloads GitHub archives by full commit SHA and extracts regular Python source files. The source digest covers relative paths and contents. Preparation reuses a verified cache. Evaluation verifies those digests again and runs offline. The program stops on missing or modified snapshots. Gold labels enter scoring after prediction. The JSON records exact environment versions, settings, manifest hash, per-case predictions and aggregate metrics.

## Scoring

Each issue contributes equally. File order follows the first occurrence of each path in the returned ranking. AP sums precision at every relevant rank and divides by the total number of relevant files. RR is the reciprocal of the first relevant rank. Both are zero for an empty ranking. Hit@k is one when at least one relevant file occurs in the first k results. MAP and MRR average AP and RR across issues.

All four methods use the same source graph and report. SOURCE BM25 uses the top 50 positive symbol matches. RRF fuses the top 50 matches from each of three views. Seeded RRF additionally promotes matched frames and direct callers. Click2Cause takes the first 50 seeded suspects and explores with three roots, depth three, and 24 total visits. Scoring uses each method's entire returned file list for AP and RR. Unreturned gold files contribute zero. The visit budget can result in short Click2Cause rankings.

## Results on 20 development issues

| Method | MAP | MRR | Hit@1 | Hit@5 | Hit@10 |
|---|---:|---:|---:|---:|---:|
| SOURCE BM25 | 0.414 | 0.437 | 25% | 65% | 80% |
| RRF | 0.552 | 0.588 | 50% | 70% | 75% |
| Seeded RRF | 0.621 | 0.648 | 60% | 65% | 75% |
| Click2Cause | 0.567 | 0.592 | 55% | 65% | 65% |

Nine issues contain stack traces and seven now have a mapped frame. Four issues have multiple gold files. Four source files produced parse diagnostics across the snapshots. Every gold file parsed successfully.

## Review of two Hit@5 regressions

The original explorer spent 22 of 24 visits on the first root in both cases. The revised explorer rotates visits among active DFS stacks and selects roots from distinct files before taking another symbol from the same file. Limits remain three roots, three edges, and 24 visits.

- **Astroid 1196.** Retrieval placed `astroid/nodes/node_classes.py` fourth. The original explorer never visited it. The report pointed to line 2254, but the quoted statement has a unique match at line 2364 inside `Dict.getitem` in the pinned checkout. The revised explorer visited that symbol and ranked its file first.
- **Beets 3197/3201.** Retrieval placed `beets/util/confit.py` third. Its original root got one visit and the observer rejected it. Eight wrapped Windows frames now map to the checkout. The revised explorer ranked the two files named by those frames, then used its remaining 22 visits in the `confit.py` branch. The observer rejected its root and DFS pruned 21 lower-scoring children. The issue reports an AST compilation error inside `functemplate.py`. The paired patch changes five other files, including the use of Python collection interfaces in `confit.py`. This case still scores zero. The changed-file labels were retained.

On this development cohort, explorer MAP rose from 0.492 to 0.567 and Hit@5 from 12/20 to 13/20. Among the nine stack-trace reports, Hit@5 rose from 5/9 to 6/9. RRF still has the highest overall Hit@5 at 14/20. These development cases informed the changes. The paired held-out comparison measures their effect on a fresh cohort. [Held-out comparison](heldout-evaluation.md)
