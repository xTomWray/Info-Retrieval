"""The GPU queue's decisions, with every effect faked."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from info_retrieval import runqueue
from info_retrieval.runqueue import Config, Hooks

WINDOW = {"days": ["mon", "tue", "wed", "thu", "fri"], "start": "08:00", "end": "17:00"}
# Wednesday 2026-12-09 15:00 UTC is 10:00 in New York; Saturday 12-12 is a weekend.
WEDNESDAY_10 = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
WEDNESDAY_18 = datetime(2026, 12, 9, 23, 0, tzinfo=UTC)
SATURDAY_10 = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)


def test_window() -> None:
    assert runqueue.in_window(SATURDAY_10, "always")
    assert runqueue.in_window(WEDNESDAY_10, WINDOW)
    assert not runqueue.in_window(WEDNESDAY_18, WINDOW)
    assert not runqueue.in_window(SATURDAY_10, WINDOW)
    assert runqueue.in_window(SATURDAY_10, {**WINDOW, "days": ["Sat"]})
    assert not runqueue.in_window(WEDNESDAY_10, {**WINDOW, "tz": "Asia/Tokyo"})  # 00:00 there


DESKTOP = "3, 2755, 21821\n"  # the owner's idle Windows desktop on the RTX 3090


def test_gpu_idle_needs_free_memory_and_low_median_utilisation() -> None:
    smoke = {"max_util": 15, "min_free_mb": 1000}
    ok, seen = runqueue.gpu_idle([DESKTOP] * 3, smoke)
    assert ok and seen == {
        "limits": smoke,
        "gpus": [{"util": 3.0, "used_mb": 2755.0, "free_mb": 21821.0}],
    }
    assert not runqueue.gpu_idle([DESKTOP] * 3, {"max_util": 15, "min_free_mb": 22000})[0]
    # one desktop spike among three samples does not block; a sustained load does
    assert runqueue.gpu_idle(["3, 2755, 21821", "90, 2755, 21821", "4, 2755, 21821"], smoke)[0]
    busy, seen = runqueue.gpu_idle(["90, 2755, 21821", "95, 2755, 21821", "4, 2755, 21821"], smoke)
    assert not busy and seen["gpus"][0]["util"] == 90.0
    # the old key still works
    assert not runqueue.gpu_idle([DESKTOP], {"max_util": 15, "max_mem_mb": 2000})[0]
    assert not runqueue.gpu_idle(["", "", ""], smoke)[0]
    assert not runqueue.gpu_idle(["3, 2755, 21821\n3, 100, 24000"] * 3, {"min_free_mb": 22000})[0]


def test_set_params_changes_only_the_value() -> None:
    text = Path("params.yaml").read_text(encoding="utf-8")
    assert runqueue.set_params(text, {}) == text  # params.yaml is kept in the round-trip layout
    k = yaml.safe_load(text)["runs"]["smoke"]["k"]
    changed = runqueue.set_params(text, {"runs.smoke.k": k + 1})
    diff = [(a, b) for a, b in zip(text.splitlines(), changed.splitlines(), strict=True) if a != b]
    assert diff == [(f"    k: {k}", f"    k: {k + 1}")]
    added = yaml.safe_load(runqueue.set_params(text, {"runs.new.bm25": {"k1": 0.9}}))
    assert added["runs"]["new"] == {"bm25": {"k1": 0.9}}


def test_up_to_date() -> None:
    missing_here = {
        "evaluate@smoke": [
            {"changed deps": {"results/smoke/run.trec": "deleted"}},
            {"changed outs": {"results/smoke/per_query.jsonl": "not in cache"}},
        ]
    }
    assert runqueue.up_to_date({}) and runqueue.up_to_date(missing_here)
    assert not runqueue.up_to_date({"evaluate@smoke": [{"changed params": {"params.yaml": {}}}]})
    assert not runqueue.up_to_date({"retrieve@smoke": [{"changed deps": {"src": "modified"}}]})
    assert not runqueue.up_to_date({"retrieve@smoke": ["changed command"]})


class Fake:
    """Effects that record what happened. ``flags`` is read once per configuration."""

    def __init__(self, **kw: Any) -> None:
        self.flags: list[bool] = kw.get("flags", [True] * 9)
        self.done: set[str] = kw.get("done", set())
        self.fail: set[str] = kw.get("fail", set())
        self.now = kw.get("now", WEDNESDAY_10)
        self.gpu_ok: bool = kw.get("gpu", True)
        self.ran: list[str] = []
        self.commits: list[str] = []
        self.resets = 0
        self.slept: list[float] = []

    def hooks(self) -> Hooks:
        return Hooks(
            flag=lambda: self.flags.pop(0),
            now=lambda: self.now,
            gpu=lambda: (self.gpu_ok, {"limits": {"min_free_mb": 1000}, "gpus": []}),
            prepare=lambda c: c.id in self.done,
            execute=self.execute,
            commit=lambda c, _records: self.commits.append(c.id) is None,
            reset=self.reset,
            sleep=self.slept.append,
        )

    def execute(self, config: Config) -> bool:
        self.ran.append(config.id)
        return config.id not in self.fail

    def reset(self) -> None:
        self.resets += 1


CONFIGS = [Config("a", "evaluate@a"), Config("b", "evaluate@b"), Config("c", "evaluate@c")]


def statuses(fake: Fake, dry_run: bool = False, **settings: Any) -> list[str]:
    found = runqueue.run(CONFIGS, {**runqueue.DEFAULTS, **settings}, fake.hooks(), dry_run)
    return [r["status"] for r in found]


def test_runs_all_and_commits_each() -> None:
    fake = Fake()
    assert statuses(fake) == ["ran", "ran", "ran"]
    assert fake.commits == ["a", "b", "c"]


def test_flag_off_stops_before_the_first() -> None:
    fake = Fake(flags=[False])
    assert statuses(fake) == ["stopped-by-flag"] * 3
    assert fake.ran == [] and fake.resets == 1


def test_flag_flipped_mid_run_stops_the_next() -> None:
    fake = Fake(flags=[True, False])
    assert statuses(fake, pause=30) == ["ran", "stopped-by-flag", "stopped-by-flag"]
    assert fake.ran == ["a"] and fake.slept == [30.0]


def test_done_is_skipped_without_reading_the_flag() -> None:
    fake = Fake(flags=[True], done={"a", "b"})
    assert statuses(fake) == ["skipped-done", "skipped-done", "ran"]


def test_outside_window_and_busy_gpu_stop() -> None:
    assert statuses(Fake(now=WEDNESDAY_18), window=WINDOW) == ["outside-window"] * 3
    assert statuses(Fake(now=WEDNESDAY_10), window=WINDOW) == ["ran"] * 3
    assert statuses(Fake(gpu=False)) == ["gpu-busy"] * 3


def test_gpu_reading_is_recorded_and_summarised() -> None:
    fake = Fake(gpu=False)
    found = runqueue.run(CONFIGS, dict(runqueue.DEFAULTS), fake.hooks(), False)
    assert found[0]["gpu"] == {"limits": {"min_free_mb": 1000}, "gpus": []}
    assert "gpu" not in found[1]  # never checked: the queue stopped before it
    found[0]["gpu"] = {
        "limits": {"max_util": 15, "min_free_mb": 1000},
        "gpus": [{"util": 3.0, "used_mb": 2755.0, "free_mb": 21821.0}],
    }
    text = runqueue.summary_markdown({"queue": "q", "dry_run": False, "runner": "gpu"}, found)
    assert "util 3%, used 2755 MiB, free 21821 MiB (limits: max_util 15, min_free_mb 1000)" in text


def test_failure_stops_by_default_or_continues() -> None:
    fake = Fake(fail={"a"})
    assert statuses(fake) == ["failed", "not-started", "not-started"]
    assert fake.commits == []
    fake = Fake(fail={"a"})
    assert statuses(fake, on_failure="continue") == ["failed", "ran", "ran"]


def test_dry_run_runs_nothing() -> None:
    fake = Fake(done={"b"})
    assert statuses(fake, dry_run=True) == ["would-run", "skipped-done", "would-run"]
    assert fake.ran == [] and fake.commits == []


def test_queue_files_load(tmp_path: Path) -> None:
    for path in Path("gpu/queue").glob("*.yaml"):
        settings, configs = runqueue.load(path)
        assert (configs or settings.get("diagnose")) and settings["on_failure"] in (
            "stop",
            "continue",
        )
    bad = tmp_path / "q.yaml"
    bad.write_text("configurations: [{id: a, stage: s}, {id: a, stage: s}]\n")
    with pytest.raises(SystemExit):
        runqueue.load(bad)


def test_time_comes_from_github_when_the_runner_clock_drifts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from email.utils import format_datetime

    github = datetime.now(UTC) + runqueue.timedelta(seconds=117)  # run 48680238993's drift

    class Reply:
        headers = {"Date": format_datetime(github, usegmt=True)}

        def __enter__(self) -> "Reply":
            return self

        def __exit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(runqueue.urllib.request, "urlopen", lambda *_a, **_k: Reply())
    fx = runqueue.Effects("smoke", True, {}, lambda _r: None, env={})
    assert abs((fx.now() - github).total_seconds()) < 3
    assert fx.offset is not None and 114 < fx.offset.total_seconds() < 120


def _records(*statuses: str) -> list[dict[str, Any]]:
    return [{"id": f"c{i}", "stage": "s", "status": s} for i, s in enumerate(statuses)]


def test_outcome_headline_warning_and_exit_rule() -> None:
    busy = _records("gpu-busy", "gpu-busy")
    busy[0]["gpu"] = {
        "limits": {"max_util": 15, "min_free_mb": 1000},
        "gpus": [{"util": 20.0, "used_mb": 2811.0, "free_mb": 21516.0}],
    }
    headline, warning, fail = runqueue.outcome(busy, dry_run=False, manual=True)
    assert headline.startswith("0 of 2 configurations ran: c0 gpu-busy (util 20%")
    assert warning and fail  # run 48707014306 would now be red
    assert not runqueue.outcome(busy, dry_run=False, manual=False)[2]  # pull request: green
    assert not runqueue.outcome(busy, dry_run=True, manual=True)[2]  # dry run: green
    for soft in ("stopped-by-flag", "outside-window"):
        _, warning, fail = runqueue.outcome(_records(soft, soft), dry_run=False, manual=True)
        assert warning and not fail  # a soft stop is visible but stays green
    headline, warning, fail = runqueue.outcome(
        _records("ran", "gpu-busy"), dry_run=False, manual=True
    )
    assert headline == "1 of 2 configurations ran: c1 gpu-busy" and not warning and not fail
    done = runqueue.outcome(_records("skipped-done"), dry_run=False, manual=True)
    assert done == ("0 of 1 configurations ran: c0 skipped-done", None, False)


def test_summary_starts_with_the_headline() -> None:
    meta = {"queue": "q", "dry_run": True, "runner": "hosted"}
    text = runqueue.summary_markdown(meta, _records("would-run", "skipped-done"))
    first = text.splitlines()[0]
    assert first == "**0 of 2 configurations ran (dry run): c0 would-run; c1 skipped-done**"


def test_a_crash_is_recorded_and_retried_with_one_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    from info_retrieval import dense

    crash = "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)"
    monkeypatch.setattr(dense, "SHELL_CHECKS", {"echo": "echo hello"})
    monkeypatch.setattr(
        dense,
        "CUDA_CHECKS",
        {"fine": "print('ok')", "segfault": crash, "error": "raise SystemExit(3)"},
    )
    monkeypatch.setattr(dense, "PROJECT_CHECKS", {"project only": "print(1)"})
    candidates = [
        {"name": "lock"},
        {"name": "switch", "env": {"X": 1}},
        {"name": "broken", "install": [["--no-such-option"]]},
    ]
    checks = dense.diagnose({"model": "m"}, candidates, timeout=60)
    found = [(c["candidate"], c["check"], c["status"], c["code"]) for c in checks]
    assert found[:5] == [
        ("system", "echo", "ok", 0),
        ("lock", "fine", "ok", 0),
        ("lock", "segfault", "crashed", -11),
        ("lock", "error", "failed", 3),
        ("lock", "project only", "ok", 0),
    ]
    assert [f[:3] for f in found[5:9]] == [
        ("switch", "fine", "ok"),
        ("switch", "segfault", "crashed"),
        ("switch", "error", "failed"),
        ("switch", "project only", "ok"),
    ]
    assert found[9][:3] == ("broken", "install", "failed") and len(found) == 10
    assert checks[2]["retry_one_thread"]["status"] == "crashed"
    assert "Fatal Python error" in checks[2]["output"]  # the faulthandler stack
    table = runqueue.diagnostics_markdown(checks)
    assert "| lock | **segfault** | crashed (-11) | crashed |" in table
    assert "| broken | **install** | failed" in table


def test_branch_names() -> None:
    assert runqueue.branch_queue("gpu-run/e2_dense_long/a1b2") == "e2_dense_long"
    assert runqueue.branch_queue("gpu-run/smoke/run-48808734680") == "smoke"
    assert runqueue.branch_queue("gpu-run/smoke/x/y") == "smoke"
    for bad in ("main", "gpu-run/smoke", "gpu-run//x", "gpu-run/smo ke/x", "gpu-run/smoke/"):
        with pytest.raises(ValueError):
            runqueue.branch_queue(bad)


def test_pending_state() -> None:
    done = {"queue": "q", "dry_run": False, "configurations": [{"status": "ran"}]}
    assert not runqueue.pending("q", done)
    assert not runqueue.pending("q", {**done, "configurations": [{"status": "skipped-done"}]})
    for status in ("stopped-by-flag", "gpu-busy", "outside-window", "failed", "not-started"):
        assert runqueue.pending(
            "q", {**done, "configurations": [{"status": "ran"}, {"status": status}]}
        )
    assert runqueue.pending("q", None)  # never ran on this branch
    assert runqueue.pending("q", {**done, "queue": "other"})  # main's record of another queue
    assert runqueue.pending("q", {**done, "dry_run": True})
    assert runqueue.pending("diagnose", {"queue": "diagnose", "configurations": []})
    assert not runqueue.pending("diagnose", {"queue": "diagnose", "diagnostics": {}})


def test_resume_starts_only_pending_idle_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64
    import json

    def record(queue: str, status: str) -> dict[str, Any]:
        found = {"queue": queue, "configurations": [{"status": status}]}
        return {"content": base64.b64encode(json.dumps(found).encode()).decode()}

    files = {
        "gpu-run/a/1": record("a", "stopped-by-flag"),
        "gpu-run/b/1": record("b", "ran"),
        "gpu-run/c/1": record("c", "gpu-busy"),
        "gpu-run/a/2": record("a", "stopped-by-flag"),
    }
    calls: list[tuple[str, str]] = []

    def api(_env: Any, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        calls.append((method, path))
        if path.startswith("/repos/o/r/branches"):
            names = [
                "main",
                "gpu-run/a/1",
                "gpu-run/a/2",
                "gpu-run/b/1",
                "gpu-run/c/1",
                "gpu-run/d/1",
                "gpu-run/bad",
            ]
            return 200, [{"name": n} for n in names]
        if "/contents/" in path:
            ref = path.split("ref=")[1].replace("%2F", "/")
            return (200, files[ref]) if ref in files else (404, None)
        if "/compare/" in path:  # gpu-run/a/2 continues gpu-run/a/1
            ahead = "gpu-run%2Fa%2F1...gpu-run%2Fa%2F2" in path
            return 200, {"status": "ahead" if ahead else "diverged"}
        if "/actions/runs" in path:
            busy = "gpu-run%2Fc%2F1" in path and "status=queued" in path
            return 200, {"total_count": 1 if busy else 0}
        assert method == "POST" and body["inputs"]["dry_run"] == "false"
        return 204, None

    monkeypatch.setattr(runqueue, "_api", api)
    found = {r["branch"]: r["action"] for r in runqueue.resume({"GITHUB_REPOSITORY": "o/r"})}
    assert found["gpu-run/a/1"] == "continued on gpu-run/a/2"
    assert found["gpu-run/a/2"] == "started"
    assert found["gpu-run/b/1"] == "finished"
    assert found["gpu-run/c/1"] == "already waiting or running"
    assert found["gpu-run/d/1"] == "started"  # no record yet: never ran
    assert found["gpu-run/bad"].startswith("skipped")
    posts = [p for m, p in calls if m == "POST"]
    assert posts == ["/repos/o/r/actions/workflows/gpu.yml/dispatches"] * 2


def test_pull_request_is_opened_once(monkeypatch: pytest.MonkeyPatch) -> None:
    open_prs: list[dict[str, Any]] = []

    def api(_env: Any, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        if method == "GET" and "/pulls?" in path:
            return 200, open_prs
        if method == "GET":
            return 200, {"default_branch": "main"}
        assert body["base"] == "main" and body["head"] == "gpu-run/q/1"
        open_prs.append({"number": 7})
        return 201, {"number": 7}

    monkeypatch.setattr(runqueue, "_api", api)
    env = {"GITHUB_REPOSITORY": "o/r"}
    assert runqueue.pull_request(env, "gpu-run/q/1", "q", "2 of 2 ran") == "pull request #7 opened"
    assert runqueue.pull_request(env, "gpu-run/q/1", "q", "x") == "pull request #7 is open"


def test_cpu_queues_and_thread_caps(tmp_path: Path) -> None:
    listed = ["fetch@a", "census", "gpu_embed@m", "gpu_pairs@m__plain", "pairs_followup@x", "pairs"]
    assert runqueue.cpu_stages(listed) == ["fetch@a", "census", "pairs"]
    caps = runqueue.thread_caps(6)
    assert caps["OMP_NUM_THREADS"] == "6" and caps["RAYON_NUM_THREADS"] == "6"
    assert caps["TOKENIZERS_PARALLELISM"] == "false"
    settings, configs = runqueue.load(Path("gpu/queue/pipeline.yaml"))
    assert settings["cpu"] is True and settings["threads"] == 6
    assert configs[0].stage == "*" and not configs[0].single_item
    queue = tmp_path / "q.yaml"
    queue.write_text("configurations: [{id: f, stage: 'pairs_followup@x', single_item: true}]\n")
    assert runqueue.load(queue)[1][0].single_item
    assert runqueue.DEFAULTS["cpu"] is False


def test_provenance_records_the_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    from info_retrieval import provenance

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert provenance._runner() == {"name": "local"}
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_NAME", "gpu")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    found = provenance._runner()
    assert found["name"] == "gpu" and found["run"] == "42"


def test_each_branch_has_its_own_record() -> None:
    assert runqueue.record_path("e2_rerank", "gpu-run/e2_rerank/40e6f26").as_posix() == (
        "gpu/runs/e2_rerank/40e6f26.json"
    )
    assert runqueue.record_path("q", "gpu-run/q/a/b").as_posix() == "gpu/runs/q/a__b.json"
    assert runqueue.record_path("q").as_posix() == "gpu/runs/q/local.json"


def test_relock_takes_mains_lock_and_drops_the_shared_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "gpu").mkdir()
    (tmp_path / "dvc.lock").write_text("stages:\n  a: 1\n")
    (tmp_path / "gpu/last_run.json").write_text("{}\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "gpu-run/q/1")
    (tmp_path / "dvc.lock").write_text("stages:\n  a: 2\n")
    (tmp_path / "gpu/last_run.json").write_text('{"x": 1}\n')
    git("commit", "-qam", "branch")
    git("checkout", "-q", "main")
    (tmp_path / "dvc.lock").write_text("stages:\n  a: 3\n")
    git("rm", "-q", "gpu/last_run.json")
    git("commit", "-qam", "main")
    git("checkout", "-q", "gpu-run/q/1")
    assert runqueue.relock("main") == []
    assert (tmp_path / "dvc.lock").read_text() == "stages:\n  a: 3\n"
    assert not (tmp_path / "gpu/last_run.json").exists()
