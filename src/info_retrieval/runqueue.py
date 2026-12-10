"""GPU queue: run the configurations of ``gpu/queue/<name>.yaml`` in order, one commit each.

``run`` holds the decisions and takes every effect (flag, clock, GPU, DVC, git) as a function,
so tests drive it with fakes; ``Effects`` holds the real ones used by ``ir queue``.
Before each configuration: skip it if its result is already committed, then stop the whole
queue if the flag is off, outside the time window, or the GPU is busy. The remaining
configurations stay in the file and run next time.
"""

import io
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from ruamel.yaml import YAML

QUEUES = Path("gpu/queue")
LAST_RUN = Path("gpu/last_run.json")
PARAMS = Path("params.yaml")
FLAG = {"branch": "gpu-control", "path": "gpu/ENABLED"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULTS: dict[str, Any] = {
    "window": "always",
    "gpu_idle": {"max_util": 10, "max_mem_mb": 2000},
    "on_failure": "stop",
    "dry_run": True,  # used only when the trigger does not say (a pull request)
    "pause": 0,  # seconds to wait before each configuration after the first
}
STOPS = {"stopped-by-flag", "outside-window", "gpu-busy"}


@dataclass
class Config:
    id: str
    stage: str
    set: dict[str, Any] = field(default_factory=dict)


def load(path: Path) -> tuple[dict[str, Any], list[Config]]:
    """A queue file: settings (``DEFAULTS`` filled in) and its configurations in order."""
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    settings = {**DEFAULTS, **{k: v for k, v in raw.items() if k != "configurations"}}
    configs = [Config(c["id"], c["stage"], c.get("set") or {}) for c in raw["configurations"]]
    if len({c.id for c in configs}) != len(configs):
        raise SystemExit(f"{path}: configuration ids must be unique")
    return settings, configs


def in_window(now: datetime, window: Any) -> bool:
    """``always``, or ``{days: [mon, ...], start: "HH:MM", end: "HH:MM", tz: <IANA>}``."""
    if window == "always":
        return True
    local = now.astimezone(ZoneInfo(window.get("tz", "America/New_York")))
    days = [d.lower()[:3] for d in window.get("days", DAYS[:5])]
    hhmm = local.strftime("%H:%M")
    return DAYS[local.weekday()] in days and window["start"] <= hhmm < window["end"]


def gpu_idle(smi: str, limits: dict[str, Any]) -> bool:
    """``nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader,nounits``:
    idle when every GPU is under both limits."""
    rows = [[float(x) for x in line.split(",")] for line in smi.strip().splitlines()]
    return bool(rows) and all(
        u <= limits["max_util"] and m <= limits["max_mem_mb"] for u, m in rows
    )


def set_params(text: str, overrides: dict[str, Any]) -> str:
    """``params.yaml`` text with each dotted key set (a missing mapping is created)."""
    rt = _yaml()
    doc = rt.load(text)
    for dotted, value in overrides.items():
        *parents, last = dotted.split(".")
        node = doc
        for key in parents:
            node = node.setdefault(key, {})
        node[last] = value
    out = io.StringIO()
    rt.dump(doc, out)
    return out.getvalue()


def _yaml() -> YAML:
    """Round-trip YAML in the layout ``params.yaml`` is kept in, so a write changes only values."""
    rt = YAML()
    rt.preserve_quotes = True
    rt.indent(mapping=2, sequence=4, offset=2)
    rt.width = 4096
    return rt


def up_to_date(status: dict[str, Any]) -> bool:
    """``dvc status --json`` of a target: up to date apart from outputs not checked out here."""
    for changes in status.values():
        for change in changes:
            if not isinstance(change, dict):
                return False  # "changed command", "always changed", ...
            for paths in change.values():
                if any(s not in ("deleted", "not in cache") for s in paths.values()):
                    return False
    return True


@dataclass
class Hooks:
    """The effects ``run`` needs. ``prepare`` applies a configuration's overrides and says
    whether its result is already committed; ``reset`` undoes uncommitted changes."""

    flag: Callable[[], bool]
    now: Callable[[], datetime]
    gpu: Callable[[], bool]
    prepare: Callable[[Config], bool]
    execute: Callable[[Config], bool]
    commit: Callable[[Config, list[dict[str, Any]]], bool]
    reset: Callable[[], None]
    sleep: Callable[[float], None] = time.sleep


def run(
    configs: list[Config], settings: dict[str, Any], hooks: Hooks, dry_run: bool
) -> list[dict[str, Any]]:
    """One pass over the queue; one record per configuration with its ``status``."""
    records: list[dict[str, Any]] = []
    stop = ""
    for i, config in enumerate(configs):
        record: dict[str, Any] = {"id": config.id, "stage": config.stage}
        records.append(record)
        if stop:
            record["status"] = stop
            continue
        if i and settings["pause"]:
            hooks.sleep(float(settings["pause"]))
        record["started"] = _stamp(hooks.now())
        if hooks.prepare(config):
            record["status"] = "skipped-done"
        elif not hooks.flag():
            record["status"] = stop = "stopped-by-flag"
        elif not in_window(hooks.now(), settings["window"]):
            record["status"] = stop = "outside-window"
        elif not hooks.gpu():
            record["status"] = stop = "gpu-busy"
        elif dry_run:
            record["status"] = "would-run"
        elif hooks.execute(config) and hooks.commit(config, records):
            record["status"] = "ran"
        else:
            record["status"] = "failed"
            if settings["on_failure"] == "stop":
                stop = "not-started"
        if record["status"] != "ran":
            hooks.reset()
        record["finished"] = _stamp(hooks.now())
    return records


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="seconds")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


@dataclass
class Effects:
    """The real effects: flag from the ``gpu-control`` branch, ``nvidia-smi``, DVC, git, the
    bucket. ``summary`` receives the records after each commit, so ``gpu/last_run.json`` goes
    into the same commit as the configuration it describes."""

    queue: str
    hosted: bool
    limits: dict[str, Any]
    summary: Callable[[list[dict[str, Any]]], None]
    env: dict[str, str] = field(default_factory=lambda: dict(os.environ))

    def flag(self) -> bool:
        """``true`` in ``gpu/ENABLED`` on ``gpu-control``; anything else, or no file, is off.
        Outside Actions (no ``GITHUB_REPOSITORY``) the environment variable ``GPU_ENABLED``."""
        repo = self.env.get("GITHUB_REPOSITORY")
        if not repo:
            return self.env.get("GPU_ENABLED", "false").strip().lower() == "true"
        url = (
            f"{self.env.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{repo}"
            f"/contents/{FLAG['path']}?ref={FLAG['branch']}"
        )
        request = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw"})
        if token := self.env.get("GITHUB_TOKEN"):
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return bool(response.read().decode().strip().lower() == "true")
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"flag: cannot read {FLAG['branch']}:{FLAG['path']} ({error}); treated as off")
            return False

    def gpu(self) -> bool:
        if self.hosted:
            return True
        query = "--query-gpu=utilization.gpu,memory.used"
        smi = subprocess.run(
            ["nvidia-smi", query, "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=False,
        )
        print(f"nvidia-smi: {smi.stdout.strip() or smi.stderr.strip()}")
        return smi.returncode == 0 and gpu_idle(smi.stdout, self.limits)

    def prepare(self, config: Config) -> bool:
        if config.set:
            text = PARAMS.read_text(encoding="utf-8")
            PARAMS.write_text(set_params(text, config.set), encoding="utf-8")
        found = subprocess.run(
            ["dvc", "status", "--json", "--with-deps", config.stage],
            capture_output=True,
            text=True,
            check=False,
        )
        return found.returncode == 0 and up_to_date(json.loads(found.stdout or "{}"))

    def execute(self, config: Config) -> bool:
        if self.env.get("HF_TOKEN"):
            subprocess.run(["dvc", "pull", "--with-deps", config.stage], check=False)
        return subprocess.run(["dvc", "repro", config.stage], check=False).returncode == 0

    def commit(self, config: Config, records: list[dict[str, Any]]) -> bool:
        records[-1].update(status="ran", finished=_stamp(datetime.now(UTC)))
        self.summary(records)
        _git("add", "params.yaml", "dvc.lock", "results", str(LAST_RUN))
        run_id = self.env.get("GITHUB_RUN_ID", "local")
        message = f"data: gpu queue {self.queue}: {config.id} (run {run_id}) [skip ci]"
        staged = _git("diff", "--cached", "--quiet").returncode != 0
        if staged and _git("commit", "-m", message).returncode:
            return False
        if not self.push():
            return False
        head = _git("rev-parse", "--short", "HEAD").stdout.strip()
        records[-1]["commit"] = head if staged else "no change"
        if self.env.get("HF_TOKEN") and self.env.get("HF_BUCKET"):
            cache = self.env.get("DVC_CACHE", ".dvc/cache")
            target = f"{self.env['HF_BUCKET']}/dvc-cache"
            sync = ["uvx", "--from", "huggingface_hub", "hf", "sync", "--ignore-existing"]
            subprocess.run([*sync, cache, target], check=False)
        return True

    def push(self) -> bool:
        if not self.env.get("GITHUB_ACTIONS"):
            return True  # a local run commits only
        _git("pull", "--rebase", "--autostash", "-q")
        return _git("push", "-q").returncode == 0

    def reset(self) -> None:
        _git("checkout", "--", "params.yaml", "dvc.lock", "results")


def summary_markdown(meta: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """The job summary: one row per configuration."""
    rows = [
        f"| `{r['id']}` | `{r['stage']}` | {r['status']} | {r.get('commit', '')} |" for r in records
    ]
    head = (
        f"### GPU queue `{meta['queue']}` ({'dry run' if meta['dry_run'] else 'live'},"
        f" {meta['runner']})\n\n| configuration | stage | status | commit |\n|---|---|---|---|"
    )
    return "\n".join([head, *rows]) + "\n"
