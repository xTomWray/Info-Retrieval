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


def test_gpu_idle() -> None:
    limits = {"max_util": 10, "max_mem_mb": 2000}
    assert runqueue.gpu_idle("3, 812\n", limits)
    assert not runqueue.gpu_idle("97, 812\n", limits)
    assert not runqueue.gpu_idle("0, 812\n0, 20000\n", limits)
    assert not runqueue.gpu_idle("", limits)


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
            gpu=lambda: self.gpu_ok,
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
        assert configs and settings["on_failure"] in ("stop", "continue")
    bad = tmp_path / "q.yaml"
    bad.write_text("configurations: [{id: a, stage: s}, {id: a, stage: s}]\n")
    with pytest.raises(SystemExit):
        runqueue.load(bad)
