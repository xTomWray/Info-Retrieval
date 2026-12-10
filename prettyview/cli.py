"""Command line: python -m prettyview stamp | render."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from prettyview.check import check, crossings
from prettyview.common import MARGIN, PRESETS, PrettyViewError
from prettyview.diagram import Diagram
from prettyview.draw import svg
from prettyview.export import _read_json, load, make_stamp
from prettyview.model import Model
from prettyview.theme import THEMES, load_theme
from prettyview.views import build

SIZE_ENDINGS = ("below 7 pt", "allows 700 pt")
DESCRIPTION = "PrettyView: print-quality SVG diagrams of the views of a validated SysML v2 model."


def render(
    model: Model, view_name: str, config: dict[str, Any], theme: str | None = None
) -> tuple[str, Diagram]:
    diagram = build(model, model.view(view_name), config)
    return svg(diagram, model, config, load_theme(config, theme)), diagram


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="prettyview", description=DESCRIPTION)
    sub = parser.add_subparsers(dest="command", required=True)
    st = sub.add_parser("stamp", help="bind an export to its validator and sources")
    st.add_argument("--export", type=Path, required=True)
    st.add_argument(
        "--library", type=Path, required=True, help="the validator's library-references file"
    )
    st.add_argument("--validator", required=True, help="validator name, e.g. OpenSysML")
    st.add_argument("--validator-version", required=True)
    st.add_argument("sources", nargs="+", type=Path)
    st.add_argument("-o", "--output", type=Path, required=True)
    rd = sub.add_parser("render", help="draw views of a stamped export as SVG")
    rd.add_argument("export", type=Path)
    rd.add_argument("--stamp", type=Path)
    rd.add_argument("--config", type=Path)
    which = rd.add_mutually_exclusive_group(required=True)
    which.add_argument("--view")
    which.add_argument("--all", action="store_true")
    rd.add_argument(
        "-o", "--output", type=Path, help="SVG file (with --view) or directory (with --all)"
    )
    rd.add_argument("--preset", choices=sorted(PRESETS), default=None)
    rd.add_argument(
        "--suffix", default="", help="with --all and one theme: written as <view><suffix>.svg"
    )
    rd.add_argument(
        "--theme",
        help=f"{', '.join(sorted(THEMES))} or a theme file (default: the config's); with --all, "
        "several separated by commas: the first is written as <view>.svg, each other as "
        "<view>.<theme>.svg",
    )
    rd.add_argument("--check", action="store_true", help="fail on overlaps, crossings or size")
    rd.add_argument(
        "--allow-oversize",
        action="store_true",
        help="with --check: report a figure too large for the preset, but do not fail on it",
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "stamp":
            record = make_stamp(
                args.export, args.library, args.sources, args.validator, args.validator_version
            )
            args.output.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            return 0
        model = load(args.export, args.stamp)
        config = _read_json(args.config) if args.config else {}
        preset = args.preset or config.get("preset")
        if preset:
            config = {**config, "preset": preset}  # the layout keeps to the preset's width
        names = [model.name(v) for v in model.views()] if args.all else [args.view]
        failed = False
        themes = (args.theme or "").split(",") if args.all else [args.theme]
        for name in names:
            diagram = build(model, model.view(name), config)
            text = ""
            for k, theme_name in enumerate(themes):
                theme = load_theme(config, theme_name or None)
                text = svg(diagram, model, config, theme)
                if args.output:
                    stem = name if k == 0 else f"{name}.{theme['name']}"
                    stem = f"{name}{args.suffix}" if args.suffix and len(themes) == 1 else stem
                    target = args.output / f"{stem}.svg" if args.all else args.output
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(text, encoding="utf-8")
                elif not args.check:
                    sys.stdout.write(text)
            if args.check:
                problems = check(diagram, preset)
                if args.allow_oversize:
                    for p in [p for p in problems if p.endswith(SIZE_ENDINGS)]:
                        print(f"{name}: does not fit: {p}", file=sys.stderr)
                    problems = [p for p in problems if not p.endswith(SIZE_ENDINGS)]
                for problem in problems:
                    print(f"{name}: {problem}", file=sys.stderr)
                if problems:
                    print(f"{name}: {crossings(diagram)} crossings", file=sys.stderr)
                failed |= bool(problems)
                if not problems:
                    width = diagram.width + 2 * MARGIN
                    print(
                        f"{name}: ok ({width:.0f} pt wide, {crossings(diagram)} crossings)",
                        file=sys.stderr,
                    )
        return 1 if failed else 0
    except PrettyViewError as error:
        print(f"prettyview: {error}", file=sys.stderr)
        return 2
