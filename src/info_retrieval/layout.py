"""Where things are: the parameter file, experiment records, results, and the small readers and
writers every stage uses. All file layout decisions live here."""

import json
from pathlib import Path
from typing import Any

import yaml

PARAMS = Path("params.yaml")
EXPERIMENTS = Path("experiments")
RESULTS = Path("results")


def load_run_params(run_id: str) -> dict[str, Any]:
    runs: dict[str, dict[str, Any]] = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["runs"]
    if run_id not in runs:
        raise SystemExit(f"unknown run '{run_id}'; defined in {PARAMS}: {', '.join(runs)}")
    return runs[run_id]


def load_spec(run_id: str) -> dict[str, Any]:
    """The experiment record; a grid cell ``<id>__<variant>`` uses the record of ``<id>``."""
    path = EXPERIMENTS / f"{run_id.split('__', 1)[0]}.yaml"
    spec: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    return spec


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def capped(items: list[Any], cap: int = 50) -> dict[str, Any]:
    return {"total": len(items), "first": items[:cap]}
