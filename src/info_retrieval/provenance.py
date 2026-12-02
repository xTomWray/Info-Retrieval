"""Run metadata, laid out after the ir_metadata (PRIMAD) schema for TREC runs."""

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
            "uncommitted changes": _git("status", "--porcelain") not in ("", "unknown"),
        },
        "method": method,
        "actor": {"name": _git("config", "user.name")},
        "data": data,
    }
