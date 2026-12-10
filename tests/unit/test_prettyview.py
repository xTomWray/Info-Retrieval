"""PrettyView on a tiny model exported and stamped by the validator (tests/fixtures/prettyview)."""

import itertools
import json
import math
import os
import re
import shutil
from pathlib import Path

import prettyview as pv
import pytest
from prettyview.check import crossings
from prettyview.theme import THEMES, contrast, graphic_pairs, lab, load_theme, text_pairs

# PrettyView's tests run in .github/workflows/model.yml (which sets PRETTYVIEW_TESTS=1), never in
# the research CI, so they cannot fail a research pull request.
pytestmark = pytest.mark.skipif(
    os.environ.get("PRETTYVIEW_TESTS") != "1", reason="PrettyView tests run in the Model workflow"
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "prettyview"
EXPORT = FIXTURE / "tiny.json"
CONFIG = json.loads((FIXTURE / "tiny.config.json").read_text(encoding="utf-8"))
ALL_VIEWS = (
    "kettleStructure",
    "kettleParts",
    "tea",
    "teaDetail",
    "brewing",
    "splitting",
    "kitchen",
)
VIEWS = ("kettleStructure", "kettleParts", "tea", "teaDetail", "brewing", "kitchen")
CROSSINGS = {
    "brewing": 0,
    "kettleStructure": 0,
    "kettleParts": 0,
    "tea": 1,
    "teaDetail": 2,
    "kitchen": 0,
}
THEME_NAMES = ("modern", "mono", "modern-dark")
PACKAGE = Path(pv.__file__).parent


@pytest.fixture(scope="module")
def model() -> pv.Model:
    return pv.load(EXPORT)


def golden(view: str, theme: str) -> Path:
    return FIXTURE / "golden" / (f"{view}.svg" if theme == "modern" else f"{view}.{theme}.svg")


@pytest.mark.parametrize("theme", THEME_NAMES)
@pytest.mark.parametrize("view", VIEWS)
def test_matches_the_golden_file(model: pv.Model, view: str, theme: str) -> None:
    text, _ = pv.render(model, view, CONFIG, theme)
    assert text == golden(view, theme).read_text(encoding="utf-8")


@pytest.mark.parametrize("theme", THEME_NAMES)
@pytest.mark.parametrize("view", VIEWS)
def test_is_deterministic_and_passes_its_checks(view: str, theme: str) -> None:
    first, diagram = pv.render(pv.load(EXPORT), view, CONFIG, theme)
    second, _ = pv.render(pv.load(EXPORT), view, CONFIG, theme)
    assert first == second
    assert pv.check(diagram, "double") == []
    assert crossings(diagram) <= CROSSINGS[view]  # a regression shows here first


def test_views_come_from_the_model(model: pv.Model) -> None:
    kinds = {model.name(v): model.view_kind(v) for v in model.views()}
    assert kinds == {
        "kettleStructure": "general",
        "kettleParts": "interconnection",
        "tea": "action",
        "teaDetail": "action",
        "brewing": "action",
        "splitting": "action",
        "kitchen": "interconnection",
    }
    exposed = [model.name(e) for e in model.exposed(model.view("kettleStructure"))]
    assert exposed[:5] == ["Heater", "Tank", "Tap", "ElectricKettle", "Kettle"]  # parts only


def test_metadata_mapping(model: pv.Model) -> None:
    heater = next(e for e in model.elements if e.get("qualifiedName") == "Tiny::Kettle::heater")
    tank = next(e for e in model.elements if e.get("qualifiedName") == "Tiny::Tank")
    assert model.metadata(heater) == [("Mark", {"level": "high", "note": "hot"})]
    hot, low = pv.style_of(model, heater, CONFIG), pv.style_of(model, tank, CONFIG)
    assert (hot.dash, hot.pills, hot.fill) == (True, ["hot"], False)
    assert (low.fill, low.keywords, low.dash) == (True, ["low"], False)
    text, _ = pv.render(model, "kettleParts", CONFIG)
    assert "dashed: level high" in text and "level low" not in text  # legend lists what is drawn
    assert "store: holds water" in text  # a family given by a mapping (typed_by)


def test_flow_is_labelled_with_the_item_type(model: pv.Model) -> None:
    _, diagram = pv.render(model, "tea", CONFIG)
    flows = [e for e in diagram.edges if e.kind == "flow"]
    assert [e.label for e in flows] == ["Water"]
    kinds = sorted({e.kind for e in diagram.edges})
    assert kinds == ["binding", "flow", "succession"]


def test_provenance_is_recorded(model: pv.Model) -> None:
    text, _ = pv.render(model, "tea", CONFIG)
    stamp = json.loads((FIXTURE / "tiny.stamp.json").read_text(encoding="utf-8"))
    assert stamp["export"]["sha256"] in text and stamp["validator"]["name"] in text
    assert stamp["sources"][0]["sha256"] in text


def test_refuses_input_that_is_not_a_stamped_export(tmp_path: Path) -> None:
    other = tmp_path / "model.json"
    other.write_text(json.dumps([{"@id": "a", "@type": "PartDefinition"}]), encoding="utf-8")
    with pytest.raises(pv.PrettyViewError, match="not a validator export"):
        pv.read_export(other)
    copy = tmp_path / "tiny.json"
    copy.write_bytes(EXPORT.read_bytes() + b" ")
    with pytest.raises(pv.PrettyViewError, match="does not match its stamp"):
        pv.load(copy, FIXTURE / "tiny.stamp.json")
    with pytest.raises(pv.PrettyViewError, match="not a PrettyView stamp"):
        pv.load(EXPORT, FIXTURE / "tiny.config.json")


def test_check_reports_overlaps(model: pv.Model) -> None:
    _, diagram = pv.render(model, "kettleParts", CONFIG)
    a, b = diagram.roots[0].children
    b.x, b.y = a.x, a.y
    assert any("boxes overlap" in p for p in pv.check(diagram, None))


def test_command_line(tmp_path: Path) -> None:
    config = FIXTURE / "tiny.config.json"
    assert (
        pv.main(["render", str(EXPORT), "--all", "--config", str(config), "-o", str(tmp_path)]) == 0
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(f"{v}.svg" for v in ALL_VIEWS)
    themes = ["render", str(EXPORT), "--all", "--config", str(config), "-o", str(tmp_path / "t")]
    assert pv.main([*themes, "--theme", "modern,mono"]) == 0
    assert sorted(p.name for p in (tmp_path / "t").iterdir()) == sorted(
        [f"{v}.svg" for v in ALL_VIEWS] + [f"{v}.mono.svg" for v in ALL_VIEWS]
    )
    assert pv.main(["render", str(EXPORT), "--view", "nope", "--check"]) == 2


def test_attribute_compartments(model: pv.Model) -> None:
    text, diagram = pv.render(model, "kettleParts", CONFIG)
    heater = next(n for n in diagram.roots[0].children if "heater" in n.lines[0])
    rows = [r.text for title, rs in heater.compartments if title == "attributes" for r in rs]
    # a value given by reference to another attribute is shown as that attribute's value;
    # a long hash is shown git-style
    assert rows == ["power : Real = 2.2", 'label : String = "0123456\u2026"']
    capped = {**CONFIG, "compartment_lines": 1}
    _, diagram = pv.render(model, "kettleParts", capped)
    heater = next(n for n in diagram.roots[0].children if "heater" in n.lines[0])
    assert [r.text for r in heater.compartments[0][1]] == ["\u2026(2 more)"]
    _, tea = pv.render(model, "tea", CONFIG)
    boil = next(n for n in tea.roots[0].children if n.lines and n.lines[0].startswith("boil"))
    assert [r.text for r in boil.compartments[0][1]] == ["minutes : Integer = 4"]


def test_check_finds_lines_through_boxes_and_stray_labels(model: pv.Model) -> None:
    _, diagram = pv.render(model, "tea", CONFIG)
    flow = next(e for e in diagram.edges if e.kind == "flow")
    r = flow.label_rect
    assert r is not None
    flow.label_rect = (r[0] + 40, r[1] - 40, r[2] + 40, r[3] - 40)
    assert any("pt from its edge" in p for p in pv.check(diagram, None))
    (ax, ay), (bx, by) = flow.points[0], flow.points[1]
    mx, my = (ax + bx) / 2, (ay + by) / 2
    flow.label_rect = (mx - 5, my - 5, mx + 5, my + 5)
    assert any("lies on a line" in p for p in pv.check(diagram, None))
    fill = next(n for n in diagram.roots[0].children if n.lines and n.lines[0].startswith("fill"))
    binding = next(
        e
        for e in diagram.edges
        if e.kind == "binding" and fill not in (e.source.owner, e.target.owner)  # type: ignore[union-attr]
    )
    binding.points = [(fill.x - 10, fill.y + 5), (fill.x + fill.w + 10, fill.y + 5)]
    assert any("crosses" in p for p in pv.check(diagram, None))


def test_crossings_are_counted(model: pv.Model) -> None:
    _, diagram = pv.render(model, "tea", CONFIG)
    flow = next(e for e in diagram.edges if e.kind == "flow")
    binding = next(e for e in diagram.edges if e.kind == "binding")
    x, y = flow.points[0][0] + 5, flow.points[0][1]
    binding.points = [(x, y - 20), (x, y + 20)]
    assert crossings(diagram) == 1


@pytest.mark.parametrize("name", THEME_NAMES)
def test_every_text_and_line_meets_wcag_aa(name: str) -> None:
    theme = load_theme({}, name)
    for what, fg, bg in text_pairs(theme):
        assert contrast(fg, bg) >= 4.5, what
    for what, fg, bg in graphic_pairs(theme):
        assert contrast(fg, bg) >= 3.0, what


@pytest.mark.parametrize("name", ("modern", "modern-dark"))
def test_family_hues_stay_apart_with_colour_vision_deficiencies(name: str) -> None:
    """Outline hues of the families and the accent, simulated (Machado et al. 2009) for
    protanopia, deuteranopia and tritanopia: every pair at least 10 apart in CIELAB."""
    theme = THEMES[name]
    colours = {f: c["stroke"] for f, c in theme["families"].items() if f != "neutral"}
    colours["accent"] = theme["accent"]
    for vision in (None, "protan", "deutan", "tritan"):
        for (a, ca), (b, cb) in itertools.combinations(colours.items(), 2):
            assert math.dist(lab(ca, vision), lab(cb, vision)) >= 10, (vision, a, b)


@pytest.mark.parametrize("view", VIEWS)
def test_mono_uses_no_colour(model: pv.Model, view: str) -> None:
    text, _ = pv.render(model, view, CONFIG, "mono")
    for colour in re.findall(r"#[0-9A-Fa-f]{6}\b", text):
        r, g, b = (colour[i : i + 2] for i in (1, 3, 5))
        assert r == g == b, colour


def test_drawing_code_holds_no_colour() -> None:
    for module in PACKAGE.glob("*.py"):
        if module.name != "theme.py":
            assert not re.search(r"#[0-9A-Fa-f]{6}\b", module.read_text(encoding="utf-8")), module


def test_theme_overrides_and_files(tmp_path: Path) -> None:
    theme = load_theme({"theme_overrides": {"accent": "#123456"}})
    assert theme["name"] == "modern" and theme["accent"] == "#123456"
    own = tmp_path / "paper.json"
    own.write_text(json.dumps({"extends": "mono", "edge_radius": 2}), encoding="utf-8")
    theme = load_theme({"theme": str(own)})
    assert theme["name"] == "paper" and theme["edge_radius"] == 2 and theme["ink"] == "#000000"
    with pytest.raises(pv.PrettyViewError, match="nor a JSON file"):
        load_theme({"theme": "neon"})


def test_control_nodes_and_guards(model: pv.Model) -> None:
    _, diagram = pv.render(model, "teaDetail", CONFIG)
    shapes = sorted(n.shape for n in diagram.roots[0].walk() if n.shape)
    assert shapes == ["decision", "done", "fork", "join", "start"]
    guards = sorted(e.label for e in diagram.edges if e.kind == "succession" and e.label)
    assert guards == ["[a and not b]", "[else]"]  # `not` binds tighter than `and`
    text, _ = pv.render(model, "teaDetail", CONFIG)
    assert "start, done" in text and "fork, join" in text and "decision, merge" in text


def test_nested_bodies_only_where_exposed(model: pv.Model) -> None:
    def boil(view: str) -> pv.Node:
        _, diagram = pv.render(model, view, CONFIG)
        return next(n for n in diagram.roots[0].walk() if n.lines and n.lines[0] == "boil : Boil")

    assert [n.lines[0] for n in boil("teaDetail").children] == ["heat", "wait"]
    assert boil("tea").children == []


def test_top_down_layout_moves_pins_to_top_and_bottom(model: pv.Model) -> None:
    _, diagram = pv.render(model, "teaDetail", CONFIG)
    frame = diagram.roots[0]
    assert {p.side for p in frame.pins} == {"top", "bottom"}
    fill = next(n for n in frame.children if n.lines and n.lines[0].startswith("fill"))
    assert {p.name: p.side for p in fill.pins} == {"water": "top", "full": "bottom"}


def test_specialization_is_drawn(model: pv.Model) -> None:
    text, diagram = pv.render(model, "kettleStructure", CONFIG)
    special = [e for e in diagram.edges if e.kind == "specialization"]
    assert [(e.source.lines[0], e.target.lines[0]) for e in special] == [  # type: ignore[union-attr]
        ("ElectricKettle", "Kettle")
    ]
    assert "specializes" in text


def test_interconnection_with_several_roots_and_items(model: pv.Model) -> None:
    _, diagram = pv.render(model, "kitchen", CONFIG)
    assert [r.lines[0] for r in diagram.roots] == ["tap : Tap", "kettle : Kettle"]
    tap = diagram.roots[0]
    assert [(c.keyword, c.lines[0]) for c in tap.children] == [("«item»", "water : Water")]
    assert "supply" in [e.label for e in diagram.edges]


def test_unsupported_expressions_are_refused(model: pv.Model) -> None:
    with pytest.raises(pv.PrettyViewError, match="not supported"):
        model.expression_text({"@id": "x", "@type": "InvocationExpression"})


@pytest.mark.parametrize("view", VIEWS)
def test_single_column_preset(model: pv.Model, view: str) -> None:
    """With the 3.5 in preset the layout keeps to 252 pt, and every check passes."""
    _, diagram = pv.render(model, view, {**CONFIG, "preset": "single"})
    assert pv.check(diagram, "single") == []
    assert diagram.width + 2 * 6 <= pv.PRESETS["single"]


def test_preset_changes_the_layout(model: pv.Model) -> None:
    _, wide = pv.render(model, "kitchen", {**CONFIG, "preset": "double"})
    _, narrow = pv.render(model, "kitchen", {**CONFIG, "preset": "single"})
    assert narrow.width < wide.width  # side by side in two columns, stacked in one


def test_defined_by_uses_the_standard_symbol(model: pv.Model) -> None:
    """SysML v2 graphical BNF `definition`: hollow triangle with two dots behind it."""
    text, _ = pv.render(model, "kettleStructure", CONFIG)
    marker = text[text.index('id="m-typing"') :]
    marker = marker[: marker.index("</marker>")]
    assert marker.count("<circle") == 2 and "M5,0 L15,4 L5,8 z" in marker
    assert "typing-dot" not in text


def test_action_usage_as_root_and_succession_flow(model: pv.Model) -> None:
    """As the public SysML v2 examples write it: `action brew { ... }` in a package."""
    _, diagram = pv.render(model, "brewing", CONFIG)
    assert diagram.roots[0].keyword == "«action»"
    assert [(e.kind, e.label) for e in diagram.edges] == [("flow", "Water")]


def test_what_cannot_be_drawn_is_reported_not_dropped(model: pv.Model) -> None:
    _, diagram = pv.render(model, "splitting", CONFIG)
    assert diagram.omitted == ["flow make.w to f.w; (an end is not a drawn pin)"]
    assert "not drawn: flow make.w to f.w; (an end is not a drawn pin)" in pv.check(diagram, None)


def test_nested_connections_are_drawn(model: pv.Model) -> None:
    _, diagram = pv.render(model, "kitchen", CONFIG)
    assert sorted(e.label for e in diagram.edges) == ["pipe", "supply"]


ELK = shutil.which("node") is not None and (PACKAGE / "elk" / "node_modules" / "elkjs").is_dir()


@pytest.mark.skipif(not ELK, reason="the ELK backend needs Node and npm ci --prefix prettyview/elk")
@pytest.mark.parametrize("view", ["kettleStructure", "kettleParts", "tea", "brewing", "kitchen"])
def test_elk_backend(model: pv.Model, view: str) -> None:
    config = {**CONFIG, "layout": "elk", "preset": "screen"}
    first, diagram = pv.render(model, view, config)
    second, _ = pv.render(model, view, config)
    assert first == second  # byte-identical: ELK runs with a fixed seed
    assert pv.check(diagram, "screen") == []
    assert '"layout": {"integrity": "sha512-' in first.replace("&quot;", '"')


def test_unknown_layout_backend_is_refused(model: pv.Model) -> None:
    with pytest.raises(pv.PrettyViewError, match="use builtin or elk"):
        pv.render(model, "tea", {**CONFIG, "layout": "dot"})



@pytest.mark.skipif(not ELK, reason="the ELK backend needs Node and npm ci --prefix prettyview/elk")
def test_layout_defaults_by_view_kind(model: pv.Model) -> None:
    """ELK for action flow views, the builtin layout for the others; a view may override."""
    config = {k: v for k, v in CONFIG.items() if k != "layout"}
    assert pv.render(model, "tea", config)[1].engine["name"] == "elkjs"
    assert pv.render(model, "kitchen", config)[1].engine["name"] == "builtin"
    own = {**config, "views": {"tea": {"layout": "builtin"}}}
    assert pv.render(model, "tea", own)[1].engine["name"] == "builtin"


def test_paper_presentation_options(model: pv.Model) -> None:
    """Options under "paper" apply to the paper presets only: collapse, param_types."""
    paper = {"teaDetail": {"collapse": ["boil"], "param_types": False}}
    config = {**CONFIG, "paper": paper}
    _, on_paper = pv.render(model, "teaDetail", {**config, "preset": "double"})
    _, on_screen = pv.render(model, "teaDetail", {**config, "preset": "screen"})

    def boil(d: pv.Diagram) -> pv.Node:
        return next(n for n in d.roots[0].walk() if n.lines and n.lines[0] == "boil : Boil")

    assert boil(on_paper).children == [] and boil(on_screen).children != []
    assert {p.label for p in on_paper.roots[0].pins} == {"water", "steam"}
    assert {p.label for p in on_screen.roots[0].pins} == {"water : Water", "steam : Steam"}


def test_page_height_is_checked(model: pv.Model) -> None:
    _, diagram = pv.render(model, "tea", {**CONFIG, "preset": "double"})
    diagram.figure = (200.0, 900.0)
    assert "900 pt tall; a page allows 700 pt" in pv.check(diagram, "double")
    assert pv.check(diagram, "screen") == []
