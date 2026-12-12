"""GPU queue: run the configurations of ``gpu/queue/<name>.yaml`` in order, one commit each.

``run`` holds the decisions and takes every effect (flag, clock, GPU, DVC, git) as a function,
so tests drive it with fakes; ``Effects`` holds the real ones used by ``ir queue``.
Before each configuration: skip it if its result is already committed, then stop the whole
queue if the flag is off, outside the time window, or the GPU is busy. The remaining
configurations stay in the file and run next time.
"""

import base64
import io
import json
import os
import re
import statistics
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from ruamel.yaml import YAML

QUEUES = Path("gpu/queue")
RUNS = Path("gpu/runs")  # one record per gpu-run branch: gpu/runs/<queue>/<id>.json
LEGACY_RECORD = "gpu/last_run.json"  # the shared record of branches made before gpu/runs/


def record_path(queue: str, branch: str | None = None) -> Path:
    """Where a run of ``queue`` writes its record: ``gpu/runs/<queue>/<id>.json`` for branch
    ``gpu-run/<queue>/<id>`` (slashes in the id become ``__``), ``local`` without a branch.
    A resumed run on the same branch updates its own file; no two branches share one."""
    ident = "local"
    if branch:
        ident = branch.removeprefix(BRANCH_PREFIX).split("/", 1)[1].replace("/", "__")
    return RUNS / queue / f"{ident}.json"


PARAMS = Path("params.yaml")
FLAG = {"branch": "gpu-control", "path": "gpu/ENABLED"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULTS: dict[str, Any] = {
    "window": "always",
    "gpu_idle": {"max_util": 15, "min_free_mb": 4000},
    "on_failure": "stop",
    "cpu": False,  # true: CPU stages only, no GPU idle check
    "threads": 6,  # cap for BLAS / OpenMP / tokenizer thread pools (8 cores on the owner's PC)
    "dry_run": True,  # used only when the trigger does not say (a pull request)
    "pause": 0,  # seconds to wait before each configuration after the first
}
STOPS = {"stopped-by-flag", "outside-window", "gpu-busy"}


@dataclass
class Config:
    id: str
    stage: str  # a DVC target, several separated by spaces, or "*": every stage not gpu_*
    set: dict[str, Any] = field(default_factory=dict)
    single_item: bool = False  # dvc repro --single-item: this stage only, not its upstream


def load(path: Path) -> tuple[dict[str, Any], list[Config]]:
    """A queue file: settings (``DEFAULTS`` filled in) and its configurations in order."""
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    settings = {**DEFAULTS, **{k: v for k, v in raw.items() if k != "configurations"}}
    configs = [
        Config(c["id"], c["stage"], c.get("set") or {}, bool(c.get("single_item")))
        for c in raw.get("configurations") or []
    ]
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


SMI_QUERY = "--query-gpu=utilization.gpu,memory.used,memory.free"


def cpu_stages(listed: list[str]) -> list[str]:
    """``*`` in a queue: every stage except those needing the GPU (gpu_*) and those that read
    GPU outputs alone (pairs_followup@*, run them with single_item)."""
    return [s for s in listed if not s.startswith(("gpu_", "pairs_followup@"))]


def thread_caps(threads: int) -> dict[str, str]:
    """Environment that keeps one stage's thread pools within ``threads`` cores."""
    names = ("OMP", "MKL", "OPENBLAS", "NUMEXPR", "NUMBA", "RAYON")
    caps = {f"{n}_NUM_THREADS": str(threads) for n in names}
    return caps | {"TOKENIZERS_PARALLELISM": "false"}


def gpu_idle(samples: list[str], limits: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Samples of ``nvidia-smi {SMI_QUERY} --format=csv,noheader,nounits`` (one line per GPU).
    Idle when, on every GPU, the median utilisation is at most ``max_util`` and the free memory
    of the last sample at least ``min_free_mb`` (and the used memory at most ``max_mem_mb``,
    kept for old queue files). Returns the decision and what it was based on."""
    parsed = [
        [[float(x) for x in line.split(",")] for line in s.strip().splitlines()] for s in samples
    ]
    observed: dict[str, Any] = {"limits": dict(limits), "gpus": []}
    ok = bool(parsed) and bool(parsed[-1])
    for i, (_, used, free) in enumerate(parsed[-1] if ok else []):
        util = statistics.median(sample[i][0] for sample in parsed)
        observed["gpus"].append({"util": util, "used_mb": used, "free_mb": free})
        ok = ok and util <= limits.get("max_util", 15)
        ok = ok and free >= limits.get("min_free_mb", 0)
        ok = ok and used <= limits.get("max_mem_mb", float("inf"))
    return ok, observed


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
    gpu: Callable[[], tuple[bool, dict[str, Any]]]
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
        elif not _gpu_ok(hooks, record):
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


def _gpu_ok(hooks: Hooks, record: dict[str, Any]) -> bool:
    ok, observed = hooks.gpu()
    if observed:
        record["gpu"] = observed
    return ok


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="seconds")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


@dataclass
class Effects:
    """The real effects: flag from the ``gpu-control`` branch, ``nvidia-smi``, DVC, git, the
    bucket. ``summary`` receives the records after each commit, so the run's record
    (``record``, see ``record_path``) goes into the same commit as the configuration it
    describes."""

    queue: str
    hosted: bool
    limits: dict[str, Any]
    summary: Callable[[list[dict[str, Any]]], None]
    threads: int = 6
    record: Path = Path("gpu/runs/local.json")
    env: dict[str, str] = field(default_factory=lambda: dict(os.environ))
    offset: timedelta | None = None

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

    def gpu(self) -> tuple[bool, dict[str, Any]]:
        """Three ``nvidia-smi`` samples one second apart; no check on a hosted runner."""
        if self.hosted:
            return True, {}
        samples = []
        for i in range(3):
            if i:
                time.sleep(1)
            smi = subprocess.run(
                ["nvidia-smi", SMI_QUERY, "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                check=False,
            )
            if smi.returncode:
                print(f"nvidia-smi failed: {smi.stderr.strip()}")
                return False, {"limits": dict(self.limits), "error": smi.stderr.strip()}
            samples.append(smi.stdout)
        ok, observed = gpu_idle(samples, self.limits)
        print(f"GPU: {observed}")
        return ok, observed

    def now(self) -> datetime:
        """GitHub's clock when it can be read (the ``Date`` header, once), else this machine's:
        the time window must not depend on a drifting WSL clock."""
        if self.offset is None:
            self.offset = timedelta(0)
            url = self.env.get("GITHUB_API_URL", "https://api.github.com") + "/zen"
            request = urllib.request.Request(url)
            if token := self.env.get("GITHUB_TOKEN"):
                request.add_header("Authorization", f"Bearer {token}")
            try:
                try:
                    with urllib.request.urlopen(request, timeout=30) as response:
                        date = response.headers["Date"]
                except urllib.error.HTTPError as refused:  # an error reply still has a Date
                    date = refused.headers["Date"]
                self.offset = parsedate_to_datetime(date) - datetime.now(UTC)
            except (urllib.error.URLError, TimeoutError, TypeError, ValueError) as error:
                print(f"clock: cannot read GitHub's Date header ({error}); using this machine's")
            behind = round(self.offset.total_seconds())
            print(f"clock: this machine is {behind} s behind GitHub (negative: ahead)")
        return datetime.now(UTC) + self.offset

    def targets(self, config: Config) -> list[str]:
        if config.stage != "*":
            return config.stage.split()
        listed = subprocess.run(
            ["dvc", "stage", "list", "--name-only"], capture_output=True, text=True, check=False
        ).stdout.split()
        return cpu_stages(listed)

    def prepare(self, config: Config) -> bool:
        if config.set:
            text = PARAMS.read_text(encoding="utf-8")
            PARAMS.write_text(set_params(text, config.set), encoding="utf-8")
        deps = [] if config.single_item else ["--with-deps"]
        found = subprocess.run(
            ["dvc", "status", "--json", *deps, *self.targets(config)],
            capture_output=True,
            text=True,
            check=False,
        )
        return found.returncode == 0 and up_to_date(json.loads(found.stdout or "{}"))

    def execute(self, config: Config) -> bool:
        if self.env.get("HF_TOKEN"):
            # --allow-missing: the stage's own outputs do not exist before its first run, so
            # they cannot be pulled; that is not an error.
            print(f"pulling the inputs of {config.stage} from the bucket", flush=True)
            subprocess.run(
                ["dvc", "pull", "--allow-missing", "--with-deps", *self.targets(config)],
                check=False,
            )
        single = ["--single-item"] if config.single_item else []
        command = ["dvc", "repro", *single, *self.targets(config)]
        env = {**self.env, **thread_caps(self.threads)}
        return subprocess.run(command, env=env, check=False).returncode == 0

    def commit(self, config: Config, records: list[dict[str, Any]]) -> bool:
        records[-1].update(status="ran", finished=_stamp(self.now()))
        self.summary(records)
        _git("add", "params.yaml", "dvc.lock", "results", str(self.record))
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


def _gpu_text(record: dict[str, Any]) -> str:
    gpu = record.get("gpu")
    if not gpu:
        return ""
    limits = gpu["limits"]
    seen = "; ".join(
        f"util {g['util']:g}%, used {g['used_mb']:g} MiB, free {g['free_mb']:g} MiB"
        for g in gpu.get("gpus", [])
    ) or gpu.get("error", "")
    return f"{seen} (limits: {', '.join(f'{k} {v}' for k, v in limits.items())})"


def outcome(
    records: list[dict[str, Any]], dry_run: bool, manual: bool
) -> tuple[str, str | None, bool]:
    """The headline ``N of M configurations ran: <id> <reason>, ...``, a warning when none ran
    because of a stop (gpu-busy, flag, window), and whether the job should fail: only a manual,
    live run in which nothing ran and the GPU was busy. A soft stop (flag, window) stays green."""
    ran = sum(r["status"] == "ran" for r in records)
    reasons = [
        f"{r['id']} {r['status']}" + (f" ({_gpu_text(r)})" if r.get("gpu") else "")
        for r in records
        if r["status"] != "ran"
    ]
    headline = f"{ran} of {len(records)} configurations ran" + (" (dry run)" if dry_run else "")
    if reasons:
        headline += ": " + "; ".join(reasons)
    stops = {r["status"] for r in records} & STOPS
    warning = f"Nothing ran: {headline}" if not ran and stops else None
    fail = manual and not dry_run and not ran and "gpu-busy" in stops
    return headline, warning, fail


def diagnostics_markdown(checks: list[dict[str, Any]]) -> str:
    """The diagnose queue's table: one row per check, the first crash in bold."""
    firsts: dict[str, str] = {}
    for c in checks:
        if c["status"] != "ok":
            firsts.setdefault(c.get("candidate", ""), c["check"])
    rows = []
    for c in checks:
        where = c.get("candidate", "")
        retry = c.get("retry_one_thread", {}).get("status")
        name = f"**{c['check']}**" if firsts.get(where) == c["check"] else c["check"]
        last = c["output"].strip().splitlines()[-1:] or [""]
        text = last[0][:150].replace("|", "/")
        rows.append(f"| {where} | {name} | {c['status']} ({c['code']}) | {retry or ''} | {text} |")
    head = (
        "### GPU diagnostics\n\n"
        "| environment | check | status (exit) | retried, 1 thread | last line |"
    )
    return "\n".join([head, "|---|---|---|---|---|", *rows]) + "\n"


def summary_markdown(meta: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """The job summary: the headline, then one row per configuration."""
    rows = [
        f"| `{r['id']}` | `{r['stage']}` | {r['status']} | {r.get('commit', '')} | {_gpu_text(r)} |"
        for r in records
    ]
    mode = "dry run" if meta["dry_run"] else "live"
    headline = outcome(records, meta["dry_run"], manual=False)[0]
    head = (
        f"**{headline}**\n\n### GPU queue `{meta['queue']}` ({mode}, {meta['runner']})\n\n"
        "| configuration | stage | status | commit | GPU |\n|---|---|---|---|---|"
    )
    return "\n".join([head, *rows]) + "\n"


# ── Branch runs (docs/GPU_RUNNER.md, "Starting a queue") ──────────────────────────────────
# A queue runs on a branch gpu-run/<queue>/<id>: a push of such a branch starts it, results are
# committed to that branch only, and a pull request takes them to main. The GPU switch, set to
# on, starts again every gpu-run branch whose queue is not finished.

BRANCH_PREFIX = "gpu-run/"
FINISHED = {"ran", "skipped-done"}
NAME = re.compile(r"[A-Za-z0-9_.-]+")


def branch_queue(branch: str) -> str:
    """``gpu-run/<queue>/<id>`` -> ``<queue>``; anything else is refused."""
    parts = branch.removeprefix(BRANCH_PREFIX).split("/")
    if not branch.startswith(BRANCH_PREFIX) or len(parts) < 2 or not all(parts):
        raise ValueError(f"{branch!r}: a queue branch is named {BRANCH_PREFIX}<queue>/<id>")
    if not NAME.fullmatch(parts[0]):
        raise ValueError(f"{branch!r}: {parts[0]!r} is not a queue name")
    return parts[0]


def pending(queue: str, last_run: dict[str, Any] | None) -> bool:
    """Whether a branch's queue still has work: no live record of this queue on the branch, or
    a configuration that did not run or finish (a diagnose queue: no diagnostics yet)."""
    if not last_run or last_run.get("queue") != queue or last_run.get("dry_run"):
        return True
    configs = last_run.get("configurations") or []
    if not configs:
        return "diagnostics" not in last_run
    return any(c.get("status") not in FINISHED for c in configs)


def _api(
    env: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None
) -> tuple[int, Any]:
    """One GitHub REST call with the workflow's token: (status, parsed JSON or text)."""
    url = f"{env.get('GITHUB_API_URL', 'https://api.github.com')}{path}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("Authorization", f"Bearer {env['GITHUB_TOKEN']}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode()
            status = response.status
    except urllib.error.HTTPError as error:
        status, text = error.code, error.read().decode()
    try:
        return status, json.loads(text) if text else None
    except json.JSONDecodeError:
        return status, text


def resume(env: dict[str, str], workflow: str = "gpu.yml") -> list[dict[str, Any]]:
    """Start the GPU queue again on every gpu-run branch whose queue is pending and that has
    no run waiting or in progress. One record per branch: queue, state, what was done."""
    repo = env["GITHUB_REPOSITORY"]
    branches: list[str] = []
    for page in range(1, 20):
        status, found = _api(env, "GET", f"/repos/{repo}/branches?per_page=100&page={page}")
        names = [b["name"] for b in found] if status == 200 and found else []
        branches += [n for n in names if n.startswith(BRANCH_PREFIX)]
        if len(names) < 100:
            break
    records = []
    for branch in sorted(branches):
        record: dict[str, Any] = {"branch": branch}
        records.append(record)
        try:
            queue = record["queue"] = branch_queue(branch)
        except ValueError as error:
            record["action"] = f"skipped: {error}"
            continue
        # A branch continued on another one (e.g. a retry pushed from its tip) is not restarted.
        later = [
            other
            for other in branches
            if other != branch
            and other.startswith(f"{BRANCH_PREFIX}{queue}/")
            and _compare(env, repo, branch, other) == "ahead"
        ]
        if later:
            record["action"] = f"continued on {later[0]}"
            continue
        quoted = urllib.parse.quote(branch, safe="")
        last = None
        for path in (record_path(queue, branch).as_posix(), LEGACY_RECORD):
            status, found = _api(env, "GET", f"/repos/{repo}/contents/{path}?ref={quoted}")
            if status == 200 and isinstance(found, dict) and "content" in found:
                last = json.loads(base64.b64decode(found["content"]))
                break
        if not pending(queue, last):
            record["action"] = "finished"
            continue
        busy = 0
        for state in ("queued", "in_progress", "waiting"):
            _, runs = _api(env, "GET", f"/repos/{repo}/actions/runs?branch={quoted}&status={state}")
            busy += (runs or {}).get("total_count", 0) if isinstance(runs, dict) else 0
        if busy:
            record["action"] = "already waiting or running"
            continue
        inputs = {"queue": queue, "runner": "gpu", "dry_run": "false"}
        status, _ = _api(
            env,
            "POST",
            f"/repos/{repo}/actions/workflows/{workflow}/dispatches",
            {"ref": branch, "inputs": inputs},
        )
        record["action"] = "started" if status in (200, 204) else f"start failed (HTTP {status})"
    return records


def _compare(env: dict[str, str], repo: str, base: str, head: str) -> str:
    """GitHub's comparison of two branches: "ahead" when ``head`` contains ``base`` and more."""
    left, right = (urllib.parse.quote(b, safe="") for b in (base, head))
    path = f"/repos/{repo}/compare/{left}...{right}"
    status, found = _api(env, "GET", path)
    return str(found.get("status", "")) if status == 200 and isinstance(found, dict) else ""


def pull_request(env: dict[str, str], branch: str, queue: str, summary: str) -> str:
    """Open (or find) the pull request that takes a queue branch's results to main."""
    repo = env["GITHUB_REPOSITORY"]
    owner = repo.split("/")[0]
    head = urllib.parse.quote(f"{owner}:{branch}", safe="")
    status, found = _api(env, "GET", f"/repos/{repo}/pulls?head={head}&state=open")
    if status == 200 and found:
        return f"pull request #{found[0]['number']} is open"
    _, info = _api(env, "GET", f"/repos/{repo}")
    base = info.get("default_branch", "main") if isinstance(info, dict) else "main"
    body = {
        "title": f"GPU queue {queue}: results ({branch})",
        "head": branch,
        "base": base,
        "body": f"Results of the GPU queue `{queue}`, committed on `{branch}`.\n\n{summary}",
    }
    status, made = _api(env, "POST", f"/repos/{repo}/pulls", body)
    if status == 201 and isinstance(made, dict):
        return f"pull request #{made['number']} opened"
    return (
        f"could not open a pull request (HTTP {status}): allow it under Settings > Actions >"
        " General > Workflow permissions > Allow GitHub Actions to create and approve pull"
        f" requests, or open one from {branch} by hand"
    )


def relock(base: str = "origin/main") -> list[str]:
    """Bring ``base`` into the current gpu-run branch by an ordinary merge, taking ``base``'s
    dvc.lock and dropping the legacy shared record. Returns the paths still in conflict (the
    merge is committed only when there are none). Pushing the result re-records the branch's
    stages: their entries are missing from the lock, so the queue runs them again. A lock that
    merges without conflict is kept as merged."""
    _git("fetch", "-q", "origin")
    _git("merge", "--no-ff", "--no-commit", base)
    if _git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode:
        return []  # already up to date, nothing merged
    conflicted = _git("diff", "--name-only", "--diff-filter=U").stdout.split()
    if "dvc.lock" in conflicted:
        _git("checkout", base, "--", "dvc.lock")
        _git("add", "dvc.lock")
    if Path(LEGACY_RECORD).exists() or LEGACY_RECORD in conflicted:
        _git("rm", "-q", "--cached", "--ignore-unmatch", LEGACY_RECORD)
        Path(LEGACY_RECORD).unlink(missing_ok=True)
    left = _git("diff", "--name-only", "--diff-filter=U").stdout.split()
    if not left:
        _git("commit", "-q", "--no-edit")
    return left
