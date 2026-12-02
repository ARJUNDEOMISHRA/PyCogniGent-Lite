# Held-out file localization

The current explorer placed a changed file in the first five on 11 of 20 previously unused issues. Source-only BM25 did so on 13. The earlier explorer also reached 11, with one different success. The revisions improved first-place hits and mean average precision on this sample.

## Results

| Method | MAP | MRR | Hit@1 | Hit@5 | Hit@10 |
|---|---:|---:|---:|---:|---:|
| Source-only BM25 | 0.437 | 0.465 | 6/20 | 13/20 | 15/20 |
| Multi-view RRF | 0.370 | 0.394 | 4/20 | 13/20 | 15/20 |
| RRF with traceback seeding | 0.392 | 0.452 | 6/20 | 13/20 | 15/20 |
| Previous Click2Cause policy | 0.299 | 0.363 | 5/20 | 11/20 | 11/20 |
| Current Click2Cause policy | 0.338 | 0.408 | 6/20 | 11/20 | 11/20 |

The current explorer achieved Hit@5 on 8/10 LCA issues and 3/10 SWE-bench Lite issues. It returned an average of 3.2 distinct files and one empty ranking. All four traceback cases had a mapped frame and a top-five hit. Four of the six multi-file cases had a top-five hit. Each subgroup is small. Eleven files produced parse diagnostics across the snapshots. All gold files parsed.

## Paired check of the explorer changes

A temporary source copy reconstructed the earlier traceback parser, root selection, and visit scheduling. It reproduced every archived per-case development ranking and metric before the held-out comparison. Both policies used identical manifests, scoring code, observer thresholds, and search limits. BM25 and unseeded RRF produced identical rankings under both runs.

| Held-out issue | Change under the current explorer |
|---|---|
| `manimcommunity/manim/229/228` | First relevant file moved from absent to rank 1. |
| `iterative/dvc/1870/1869` | The relevant file previously at rank 4 disappeared. |
| `tweepy/tweepy/1262/1261` | AP rose from 0.667 to 1.000 across three changed files. |
| `pylint-dev__pylint-5859` | The relevant file moved from rank 3 to rank 2. |

The other 16 cases kept the same explorer metrics. This comparison measures the combined policy change. It does not estimate the individual contribution of each change.

## Sampling and reproducibility

The manifest was frozen before inference. Each dataset contributed ten issues from its official test split. Reports, identifiers, and base SHAs were checked for overlap with the 20 development cases. The held-out cohort spans 16 repositories. Beets and xarray also appear in development with different issues and revisions.

To bound local compute, LCA eligibility required Python as the repository language and at most 40,000 repository lines in the dataset metadata. The SWE repository pool comprised requests, Flask, seaborn, Pylint, pytest, Sphinx, and xarray. Within each eligible pool, candidates with Python source labels were ordered by the hexadecimal SHA-256 digest of `pycognigent-holdout-v1/` followed by the case ID. Selection took at most one LCA case or two SWE cases per repository. Labels used the development benchmark's existing-file and test exclusions. All selected cases completed. The results describe this size-limited sample. The full test splits have a different repository mix.

From the project root, prepare source snapshots once and run the evaluator offline.

```sh
.venv/bin/pycognigent prepare-eval --manifest data/heldout_subset.json
.venv/bin/pycognigent evaluate --manifest data/heldout_subset.json --output data/heldout_results.json
```

To replay the earlier policy, apply the recorded differences to a temporary copy of the package and run the same evaluator against the same cache.

```sh
prior_dir=$(mktemp -d)
cp -r src "$prior_dir/"
patch -d "$prior_dir" -p1 < docs/benchmarks/previous-explorer.patch
PYTHONPATH="$prior_dir/src" .venv/bin/pycognigent evaluate --manifest data/heldout_subset.json --output "$prior_dir/results.json"
```

The manifest and both result files record commit or content hashes. The result files include per-case rankings, labels, aggregate scores, and runtime versions. [Held-out manifest](../data/heldout_subset.json) · [Current results](../data/heldout_results.json) · [Previous-policy results](../data/heldout_prior_results.json)
