"""Fetch pinned Python source archives once and verify local contents on replay."""

import hashlib
import json
import re
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen


def extract_python(stream, destination, commit):
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith(".py"):
                continue
            path = PurePosixPath(member.name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or len(path.parts) < 2
                or not path.parts[0].endswith("-" + commit)
            ):
                raise ValueError(f"Unexpected archive member {member.name!r}")
            target = destination.joinpath(*path.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)


def snapshot_digest(root):
    """Hash relative names and binary contents in deterministic path order."""
    if not root.is_dir():
        raise FileNotFoundError(
            f"Missing source snapshot {root}. Run prepare-eval first."
        )
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Unexpected entry in source snapshot: {path}")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def snapshot_path(cache, case):
    if not re.fullmatch("[0-9a-f]{40}", case["base_commit"]):
        raise ValueError("Expected a full Git commit SHA")
    return cache / case["base_commit"]


def verify(root, case):
    if snapshot_digest(root) != case["source_sha256"]:
        raise ValueError(f"Snapshot digest mismatch for {case['id']}")


def fetch_snapshot(cache, case):
    root = snapshot_path(cache, case)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", case["repo"]):
        raise ValueError(f"Invalid GitHub repository {case['repo']!r}")
    if root.exists():
        verify(root, case)
        return
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        staged = Path(tmp) / "src"
        staged.mkdir()
        url = f"https://codeload.github.com/{case['repo']}/tar.gz/{case['base_commit']}"
        with urlopen(url, timeout=90) as response:
            extract_python(response, staged, case["base_commit"])
        verify(staged, case)
        try:
            staged.rename(root)
        except OSError:
            if not root.is_dir():
                raise
            verify(root, case)


def prepare(manifest, cache):
    for case in json.loads(manifest.read_text())["cases"]:
        fetch_snapshot(cache, case)
