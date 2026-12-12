"""dvc.yaml must list every module a stage's command executes, so stages rerun when it changes.

The modules are found statically: from the CLI handler of the stage's subcommand, every
module of the package it names (and the cli helpers it calls, transitively), then every module
those import at module level, transitively.
"""

import ast
from pathlib import Path
from typing import Any

import yaml

from info_retrieval import cli

SRC = Path(__file__).parents[2] / "src" / "info_retrieval"


def _imports(module: str) -> set[str]:
    """Package modules imported at module level by ``module``."""
    tree = ast.parse((SRC / f"{module}.py").read_text())
    found = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "info_retrieval":
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("info_retrieval."):
            found.add(node.module.split(".")[1])  # type: ignore[union-attr]
    return found


def _closure(modules: set[str]) -> set[str]:
    todo, seen = list(modules), set()
    while todo:
        module = todo.pop()
        if module not in seen:
            seen.add(module)
            todo += _imports(module)
    return seen


def _handler_modules(command: str) -> set[str]:
    """Modules a stage's command runs: the module holding its handler (cli.py only dispatches,
    so it is not one of them) and everything that module imports, transitively."""
    handler = cli.COMMANDS[command]
    module = handler.__module__.removeprefix("info_retrieval.")
    assert module != "cli", f"{command}: stage logic belongs in its module, not in cli.py"
    return _closure({module})


def _missing(stage: dict[str, Any]) -> set[str]:
    body = stage.get("do", stage)
    needed = _handler_modules(body["cmd"].split()[1])
    listed = {Path(d).stem for d in body["deps"] if str(d).startswith("src/info_retrieval/")}
    return needed - listed


def test_every_stage_lists_the_modules_it_runs() -> None:
    stages = yaml.safe_load((SRC.parents[1] / "dvc.yaml").read_text())["stages"]
    for name, stage in stages.items():
        assert not _missing(stage), f"{name}: dvc.yaml misses {sorted(_missing(stage))}"


def test_an_omitted_module_is_caught() -> None:
    stages = yaml.safe_load((SRC.parents[1] / "dvc.yaml").read_text())["stages"]
    for name in ("census", "pairs", "check_tables"):
        stage = dict(stages[name])
        for dropped in ("census.py", "specdoc.py", "layout.py"):
            deps = [d for d in stage["deps"] if not str(d).endswith(f"/{dropped}")]
            if len(deps) < len(stage["deps"]):
                assert _missing({**stage, "deps": deps}) == {dropped.removesuffix(".py")}
    retrieve = dict(stages["retrieve"]["do"])
    deps = [d for d in retrieve["deps"] if not str(d).endswith("/provenance.py")]
    assert _missing({"do": {**retrieve, "deps": deps}}) == {"provenance"}
