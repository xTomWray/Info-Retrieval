"""Run metadata, laid out after the ir_metadata (PRIMAD) schema for TREC runs."""

import os
import platform
import subprocess
from importlib import metadata

LIBRARIES = (
    "info-retrieval",
    "bm25s",
    "ir-measures",
    "pytrec-eval-terrier",
    "numpy",
    "scipy",
    "dvc",
)


# Pipeline outputs change during a run by design, so they are excluded.
TRACKED_CODE_CHANGES = (
    "status",
    "--porcelain",
    "--untracked-files=no",
    "--",
    ".",
    ":!results",
    ":!dvc.lock",
)


def _git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def _version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "not installed"


def _runner() -> dict[str, str]:
    """Where the run happened: the GitHub Actions runner and run, or "local"."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return {"name": "local"}
    keys = {
        "name": "RUNNER_NAME",
        "os": "RUNNER_OS",
        "workflow": "GITHUB_WORKFLOW",
        "run": "GITHUB_RUN_ID",
        "branch": "GITHUB_REF_NAME",
    }
    return {k: os.environ.get(v, "") for k, v in keys.items()}


def collect(
    *, experiment: str, goal: str, method: dict[str, object], data: dict[str, object]
) -> dict[str, object]:
    """Describe a run: platform, research goal, implementation, method, actor, data."""
    return {
        "tag": experiment,
        "platform": {
            "operating system": platform.platform(),
            "python": platform.python_version(),
            "libraries": {name: _version(name) for name in LIBRARIES},
        },
        "research goal": {"experiment": experiment, "description": goal},
        "implementation": {
            "commit": _git("rev-parse", "HEAD"),
            "uncommitted code changes": _git(*TRACKED_CODE_CHANGES) not in ("", "unknown"),
        },
        "method": method,
        "actor": {"name": _git("config", "user.name")},
        "runner": _runner(),
        "data": data,
    }
