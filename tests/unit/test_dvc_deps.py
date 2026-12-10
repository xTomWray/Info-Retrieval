"""dvc.yaml must list every module a stage's command executes, so stages rerun when it changes.

The modules are found statically: from the CLI handler of the stage's subcommand, every
module of the package it names (and the cli helpers it calls, transitively), then every module
those import at module level, transitively.
"""

import ast
from pathlib import Path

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


def _handler_modules(handler: str) -> set[str]:
    """Modules a cli function uses, following calls to other cli functions."""
    tree = ast.parse((SRC / "cli.py").read_text())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    imported = {
        alias.asname or alias.name: (node.module or "").split(".")[-1]
        if node.module != "info_retrieval"
        else alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("info_retrieval")
        for alias in node.names
    }
    found, todo, seen = set(), [handler], set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(functions[name]):
            if isinstance(node, ast.Name) and node.id in imported:
                found.add(imported[node.id])
            elif isinstance(node, ast.Name) and node.id in functions:
                todo.append(node.id)
    return _closure(found) | {"cli"}  # cli's own imports are not followed: only what it calls


def test_every_stage_lists_the_modules_it_runs() -> None:
    stages = yaml.safe_load((SRC.parents[1] / "dvc.yaml").read_text())["stages"]
    for name, stage in stages.items():
        body = stage.get("do", stage)
        command = body["cmd"].split()[1]
        needed = _handler_modules(cli.COMMANDS[command].__name__)
        listed = {Path(d).stem for d in body["deps"] if str(d).startswith("src/info_retrieval/")}
        assert needed <= listed, f"{name}: dvc.yaml misses {sorted(needed - listed)}"
