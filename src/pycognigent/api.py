"""Local HTTP interface for deterministic bug localization."""

import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .click2cause import localize
from .live_provider import LiveProviderError

Text = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


class LocalizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    provider: Literal["offline", "openai-compatible"] = "offline"
    repository: Text
    report: Annotated[Text, Field(max_length=100_000)]
    top_k: int = Field(default=10, ge=1, le=100)
    roots: int = Field(default=3, ge=1, le=50)
    max_visits: int = Field(default=24, ge=1, le=256)
    max_depth: int = Field(default=3, ge=0, le=16)


def workspace_root() -> Path:
    return Path(os.environ.get("PYCOGNIGENT_REPO_ROOT", ".")).resolve()


def run_in_workspace(root: Path, request: LocalizationRequest) -> dict:
    root = root.resolve()
    repo = (root / request.repository).resolve()
    if not repo.is_relative_to(root):
        raise PermissionError("Select a repository inside the configured workspace.")
    if not repo.is_dir():
        raise FileNotFoundError("Repository directory does not exist.")
    return localize(
        repo,
        request.report,
        top_k=request.top_k,
        roots=request.roots,
        max_visits=request.max_visits,
        max_depth=request.max_depth,
        provider=request.provider,
    )


def create_app(root: Path | None = None) -> FastAPI:
    base = root.resolve() if root is not None else workspace_root()
    api = FastAPI(
        title="PyCogniGent-Lite",
        description="Localize Python bug reports in a local checkout.",
    )

    @api.post("/localize")
    def localize_report(request: LocalizationRequest) -> dict:
        try:
            return run_in_workspace(base, request)
        except LiveProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, "Repository access denied.") from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, "Repository or source file is missing.") from exc
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(
                422, "Could not read or analyze this checkout."
            ) from exc

    return api


app = create_app()
