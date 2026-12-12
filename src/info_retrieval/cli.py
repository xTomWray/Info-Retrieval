"""Command-line entry point: argument parsing and dispatch only. Each pipeline stage in
dvc.yaml calls one subcommand, whose body lives in the module that owns its logic (COMMANDS),
so editing this file re-runs no stage. Besides the stages: status, queue, gpu-resume.

Commands print a few lines at most; the stage modules write full records under results/
"""

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import yaml

from info_retrieval import (
    bm25,
    census,
    checks,
    consistent,
    evaluate,
    hashing,
    layout,
    pairtest,
    resolver,
    runqueue,
    sources,
)


def _stale_stages() -> set[str] | None:
    """Run ids with out-of-date stages according to DVC, or None if DVC cannot say."""
    try:
        out = subprocess.run(
            ["dvc", "status", "--json"], capture_output=True, text=True, check=True
        ).stdout
        return {name.split("@", 1)[1] for name in json.loads(out or "{}") if "@" in name}
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return None


def _headline(metrics: dict[str, dict[str, float]]) -> str:
    """Scores to look at: the train split where a run has one; test numbers are for reporting
    only and are labelled so, never used to choose between runs."""
    split = "train" if "train" in metrics else "test"
    label = "train" if split == "train" else "test (report only)"
    return f"{label}: " + "  ".join(f"{m}={v:.4f}" for m, v in metrics[split].items())


def status_rows() -> list[tuple[str, str, str, str]]:
    runnable: dict[str, Any] = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))["runs"]
    ids = sorted({p.stem for p in layout.EXPERIMENTS.glob("*.yaml")} | set(runnable))
    stale = _stale_stages()
    rows = []
    for run_id in ids:
        spec = layout.load_spec(run_id)
        metrics_path = layout.RESULTS / run_id / "metrics.json"
        if run_id == consistent.RESOLVER_C_ID and metrics_path.exists():
            rows.extend(_resolver_rows(run_id, str(spec.get("status", "unregistered"))))
            continue
        if run_id in (resolver.RESOLVER_ID, resolver.RESOLVER_B_ID) and metrics_path.exists():
            rows.extend(_resolver_rows(run_id, str(spec.get("status", "unregistered"))))
            continue
        if run_id == pairtest.PAIRS_ID and (layout.RESULTS / run_id / "pairs.json").exists():
            rows.extend(_pair_rows(str(spec.get("status", "unregistered")), stale))
            continue
        if run_id not in runnable and metrics_path.exists():
            found = json.loads(metrics_path.read_text(encoding="utf-8"))
            h = found["masked"]["clause"]["H"]
            state = "census"
            headline = f"H masked ({found['verdict']}): " + "  ".join(
                f"{k}={h[k]:.4f}" for k in ("overall", "RELEASE", "SPEC", "SCOPE")
            )
        elif run_id not in runnable:
            state, headline = "no pipeline", str(spec.get("decision_rule", ""))
        elif not metrics_path.exists():
            state, headline = "not run", str(spec.get("decision_rule", ""))
        else:
            state = "unknown" if stale is None else ("stale" if run_id in stale else "up to date")
            headline = _headline(json.loads(metrics_path.read_text(encoding="utf-8")))
        rows.append((run_id, str(spec.get("status", "unregistered")), state, headline))
    return rows


def _pair_rows(status: str, stale: set[str] | None) -> list[tuple[str, str, str, str]]:
    """One row per E2 configuration, then the registered expectations as far as they can be read."""
    found = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in _pair_metrics()}
    for name, metrics in found.items():  # follow-up measures of runs made before them
        extra = layout.RESULTS / pairtest.PAIRS_ID / name / "followup.json"
        if "followup" not in metrics and extra.exists():
            metrics["followup"] = json.loads(extra.read_text(encoding="utf-8"))
    rows = []
    for name, metrics in sorted(found.items()):
        state = "unknown" if stale is None else ("stale" if name in stale else "up to date")
        rows.append((f"{pairtest.PAIRS_ID}/{name}", status, state, pairtest.headline(metrics)))
    readings = pairtest.hypotheses(found)
    for h, by in readings.items():
        text = "  ".join(f"{r}: {v['reading']} {v['ci']}" for r, v in sorted(by.items()))
        rows.append(
            (f"{pairtest.PAIRS_ID} {h}", status, "derived", text or "needs runs not committed yet")
        )
    return rows


def _resolver_rows(run_id: str, status: str) -> list[tuple[str, str, str, str]]:
    """E3 / E3b: the headline at the primary k, then the expectations as far as they can be
    read."""
    path = layout.RESULTS / run_id / "metrics.json"
    metrics = json.loads(path.read_text(encoding="utf-8"))
    line = {
        resolver.RESOLVER_B_ID: resolver.headline_b,
        consistent.RESOLVER_C_ID: consistent.headline,
    }.get(run_id, resolver.headline)
    rows = [(run_id, status, "run", line(metrics))]
    for name, by in metrics["expectations"].items():
        text = "  ".join(
            f"{part}: {v['reading']} {v['value']} {v['ci']}" for part, v in sorted(by.items())
        )
        rows.append((f"{run_id} {name}", status, "derived", text))
    return rows


def _pair_metrics() -> list[Path]:
    return sorted((layout.RESULTS / pairtest.PAIRS_ID).glob("*/metrics.json"))


def cmd_status() -> None:
    for path in sorted((layout.RESULTS / "sources").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if path.stem.endswith("_table_eval"):
            continue  # the p2 record; no stage writes it any more
        if path.stem.endswith("_toc_check"):
            passed = sum(doc["passes"] for doc in record["documents"].values())
            print(f"toc check {path.stem}: {passed} of {len(record['documents'])} documents pass")
            continue
        if path.stem.endswith("_table_fidelity"):
            passed = sum(doc["passes"] for doc in record["documents"].values())
            print(
                f"table fidelity {path.stem}: {passed} of {len(record['documents'])} documents pass"
            )
            continue
        elif path.stem.endswith("_table_check"):
            passed = sum(all(doc["passes"].values()) for doc in record["documents"].values())
            print(f"table check {path.stem}: {passed} of {len(record['documents'])} documents pass")
        elif path.stem.endswith("_parse_check"):
            passed = sum(doc["passes"] for doc in record["documents"].values())
            print(f"parse check {path.stem}: {passed} of {len(record['documents'])} documents pass")
        else:
            print(f"source {path.stem}: {sources.source_line(record)}")
    rows = [("experiment", "status", "pipeline", "result or decision rule"), *status_rows()]
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for row in rows:
        print(
            "  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=False)) + "  " + row[3]
        )


def cmd_queue(name: str | None, dry_run: bool | None, hosted: bool, branch: str | None) -> None:
    """Run ``gpu/queue/<name>.yaml``; ``dry_run`` None takes the file's ``dry_run``. With
    ``branch`` (gpu-run/<queue>/<id>) the queue is the branch's, and a live run that did
    something opens a pull request from the branch."""
    if branch:
        name = runqueue.branch_queue(branch)
    if not name:
        raise SystemExit("ir queue: give a queue name or --branch gpu-run/<queue>/<id>")
    settings, configs = runqueue.load(runqueue.QUEUES / f"{name}.yaml")
    dry = bool(settings["dry_run"]) if dry_run is None else dry_run
    meta: dict[str, Any] = {
        "queue": name,
        "dry_run": dry,
        "runner": "hosted" if hosted else "gpu",
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
    }

    record_file = runqueue.record_path(name, branch or os.environ.get("GPU_BRANCH"))
    meta["branch"] = branch or os.environ.get("GPU_BRANCH")

    def write(records: list[dict[str, Any]]) -> None:
        layout.write_json(record_file, {**meta, "configurations": records})

    # A CPU queue (cpu: true) skips the GPU idle check, as on a hosted runner.
    fx = runqueue.Effects(
        name,
        hosted or bool(settings["cpu"]),
        settings["gpu_idle"],
        write,
        threads=settings["threads"],
        record=record_file,
    )
    hooks = runqueue.Hooks(
        flag=fx.flag,
        now=fx.now,
        gpu=fx.gpu,
        prepare=fx.prepare,
        execute=fx.execute,
        commit=fx.commit,
        reset=fx.reset,
    )
    meta["started"] = fx.now().isoformat(timespec="seconds")
    meta["clock_offset_s"] = round(fx.offset.total_seconds()) if fx.offset is not None else 0
    checks: list[dict[str, Any]] = []
    if settings.get("diagnose") and not dry and not fx.flag():
        print("::warning title=GPU diagnostics::the GPU switch is off: no diagnostics run")
    elif settings.get("diagnose") and not dry:
        from info_retrieval import dense

        model = settings["diagnose"]
        checks = dense.diagnose(
            pairtest.pairs_config()["retrievers"][model], settings.get("candidates") or []
        )
        meta["diagnostics"] = {"model": model, "checks": checks}
        write([])
    records = runqueue.run(configs, settings, hooks, dry)
    meta["finished"] = fx.now().isoformat(timespec="seconds")
    write(records)
    if not dry:
        subprocess.run(["git", "add", str(record_file)], check=False)
        message = f"gpu queue {name}: summary of run {meta['run_id']} [skip ci]"
        if subprocess.run(["git", "diff", "--cached", "--quiet"], check=False).returncode:
            subprocess.run(["git", "commit", "-q", "-m", message], check=False)
            fx.push()
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            out.write(runqueue.summary_markdown(meta, records))
            if checks:
                out.write(runqueue.diagnostics_markdown(checks))
    for record in records:
        print(f"{record['id']}: {record['status']}")
    did = any(r["status"] == "ran" for r in records) or bool(checks)
    if branch and not dry and did and os.environ.get("GITHUB_TOKEN"):
        print(runqueue.pull_request(dict(os.environ), branch, name, headline_of(records, dry)))
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    headline, warning, fail = runqueue.outcome(records, dry, manual)
    print(headline)
    if warning:
        print(f"::warning title=GPU queue {name}::{warning}")
    if fail:
        print(f"::error title=GPU queue {name}::the GPU was busy, so nothing ran")
    # Red when the system checks or the project's own environment fail; the other candidates
    # are there to compare and are reported only.
    own = {"system", *[c["name"] for c in settings.get("candidates") or [] if not c.get("install")]}
    broken = [
        f"{c['candidate']}: {c['check']}"
        for c in checks
        if c["status"] != "ok" and c["candidate"] in own | {"lock"}
    ]
    if broken:
        print(f"::error title=GPU diagnostics::failed or crashed: {', '.join(broken)}")
    if fail or broken or any(r["status"] == "failed" for r in records):
        raise SystemExit(1)


def headline_of(records: list[dict[str, Any]], dry: bool) -> str:
    return runqueue.outcome(records, dry, manual=False)[0]


def cmd_gpu_resume() -> None:
    """Start the GPU queue again on every pending gpu-run branch (run by the GPU switch)."""
    for record in runqueue.resume(dict(os.environ)):
        print(f"{record['branch']}: {record.get('queue', '?')}: {record['action']}")


COMMANDS = {
    "fetch": sources.fetch_stage,
    "check-parse": checks.check_parse,
    "check-tables": checks.check_tables,
    "check-toc": checks.check_toc,
    "lock-hashes": sources.lock_hashes_stage,
    "census": census.census_stage,
    "pairs-build": pairtest.pairs_build,
    "pairs-embed": pairtest.pairs_embed,
    "pairs-run": pairtest.pairs_run,
    "pairs-spans": pairtest.pairs_spans,
    "pairs-followup": pairtest.pairs_followup,
    "pairs-check": pairtest.pairs_check,
    "resolve": resolver.resolve_stage,
    "resolve-b": resolver.resolve_b_stage,
    "resolve-c": consistent.resolve_c_stage,
    "manifest": hashing.manifest_stage,
    "retrieve": bm25.retrieve_stage,
    "evaluate": evaluate.evaluate_stage,
}


def parser() -> argparse.ArgumentParser:
    """The ``ir`` parser: a subcommand per entry of ``COMMANDS``, plus ``status`` and ``queue``."""
    found = argparse.ArgumentParser(prog="ir", description=__doc__)
    sub = found.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        sub.add_parser(name).add_argument("run_id")
    sub.add_parser("status")
    sub.add_parser(
        "relock", help="merge origin/main into this gpu-run branch, taking main's dvc.lock"
    )
    sub.add_parser("gpu-resume", help="start every pending gpu-run branch (GPU switch on)")
    queue = sub.add_parser("queue", help="run gpu/queue/<name>.yaml (docs/GPU_RUNNER.md)")
    queue.add_argument("name", nargs="?")
    queue.add_argument("--branch", help="gpu-run/<queue>/<id>: the queue comes from the branch")
    queue.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=None)
    queue.add_argument("--hosted", action="store_true", help="no GPU check (GitHub-hosted)")
    return found


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    if args.command == "status":
        cmd_status()
    elif args.command == "queue":
        cmd_queue(args.name, args.dry_run, args.hosted, args.branch)
    elif args.command == "relock":
        left = runqueue.relock()
        if left:
            raise SystemExit(f"ir relock: resolve these by hand, then commit: {' '.join(left)}")
        print("ir relock: merged; push the branch and its queue re-records the branch's stages")
    elif args.command == "gpu-resume":
        cmd_gpu_resume()
    else:
        COMMANDS[args.command](args.run_id)
