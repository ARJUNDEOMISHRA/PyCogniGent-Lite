import io
import json
import tarfile

import pytest

from pycognigent.evaluator import evaluate, score_files
from pycognigent.snapshots import extract_python, snapshot_digest


def test_metrics_deduplicate_and_charge_for_missing_gold():
    scores = score_files(["b.py", "b.py", "x.py", "a.py"], ["a.py", "b.py", "c.py"])
    assert scores["AP"] == pytest.approx((1 + 2 / 3) / 3)
    assert scores["RR"] == scores["Hit@1"] == 1
    missed = score_files(["x"] * 2 + ["a"], ["a"])
    assert missed == {"AP": 0.5, "RR": 0.5, "Hit@1": 0, "Hit@5": 1, "Hit@10": 1}
    assert not any(score_files([], ["a"]).values())
    assert score_files([str(i) for i in range(10)] + ["a"], ["a"])["AP"] == 1 / 11
    with pytest.raises(ValueError):
        score_files([], [])


def test_archive_skips_links_and_non_python_and_rejects_escape(tmp_path):
    sha = "a" * 40

    def unpack(entries):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name, kind in entries:
                info = tarfile.TarInfo(f"project-{sha}/{name}")
                info.type = kind
                tar.addfile(info)
        buf.seek(0)
        extract_python(buf, tmp_path, sha)

    unpack(
        [
            ("src/ok.py", tarfile.REGTYPE),
            ("linked.py", tarfile.SYMTYPE),
            ("readme.md", tarfile.REGTYPE),
        ]
    )
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["ok.py"]
    with pytest.raises(ValueError):
        unpack([("../escape.py", tarfile.REGTYPE)])


def test_end_to_end_manifest_and_offline_snapshot_validation(tmp_path):
    sha = "a" * 40
    root = tmp_path / sha
    root.mkdir()
    (root / "fix.py").write_text("def special_widget():\n    return 1\n")
    case = {
        "id": "case",
        "dataset": "fixture",
        "repo": "toy/project",
        "base_commit": sha,
        "report": 'File "fix.py", line 2, in special_widget',
        "gold_files": ["fix.py"],
        "source_sha256": snapshot_digest(root),
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"cases": [case]}))
    result = evaluate(manifest, tmp_path)
    assert result["summary"]["all"]["cases"] == 1
    for metrics in result["summary"]["all"]["methods"].values():
        assert metrics["MAP"] == metrics["Hit@1"] == 1
    assert result["summary"]["ST"]["cases"] == 1
    (root / "fix.py").write_text("pass")
    with pytest.raises(ValueError, match="digest"):
        evaluate(manifest, tmp_path)


def test_cutoffs_are_inclusive_and_queries_have_equal_weight():
    from pycognigent.evaluator import METHODS, summarize

    hits = score_files([str(n) for n in range(1, 12)], ["5", "10", "missing"])
    assert hits["Hit@1"] == 0
    assert hits["Hit@5"] == hits["Hit@10"] == 1
    rows = [
        {"metrics": dict.fromkeys(METHODS, metrics)}
        for metrics in [hits, score_files([], ["one"])]
    ]
    group = summarize(rows)
    assert group["methods"]["rrf"]["MAP"] == hits["AP"] / 2
    assert group["methods"]["rrf"]["Hit@5"] == 0.5


def test_preparation_reuses_a_verified_cache_offline(tmp_path):
    from pycognigent.snapshots import prepare

    sha = "b" * 40
    root = tmp_path / sha
    root.mkdir()
    (root / "ok.py").write_text("pass\n")
    case = {
        "repo": "toy/project",
        "id": "fixture",
        "base_commit": sha,
        "source_sha256": snapshot_digest(root),
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"cases": [case]}))
    prepare(manifest, tmp_path)
    (root / "ok.py").write_text("pass # edited")
    with pytest.raises(ValueError, match="digest"):
        prepare(manifest, tmp_path)
