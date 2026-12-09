"""PrettyView on a tiny model exported and stamped by the validator (tests/fixtures/prettyview)."""

import json
from pathlib import Path

import prettyview as pv
import pytest

FIXTURE = Path(__file__).parent.parent / "fixtures" / "prettyview"
EXPORT = FIXTURE / "tiny.json"
CONFIG = json.loads((FIXTURE / "tiny.config.json").read_text(encoding="utf-8"))
VIEWS = ("kettleStructure", "kettleParts", "tea")


@pytest.fixture(scope="module")
def model() -> pv.Model:
    return pv.load(EXPORT)


@pytest.mark.parametrize("view", VIEWS)
def test_matches_the_golden_file(model: pv.Model, view: str) -> None:
    text, _ = pv.render(model, view, CONFIG)
    assert text == (FIXTURE / "golden" / f"{view}.svg").read_text(encoding="utf-8")


@pytest.mark.parametrize("view", VIEWS)
def test_is_deterministic_and_passes_its_checks(view: str) -> None:
    first, diagram = pv.render(pv.load(EXPORT), view, CONFIG)
    second, _ = pv.render(pv.load(EXPORT), view, CONFIG)
    assert first == second
    assert pv.check(diagram, "double") == []


def test_views_come_from_the_model(model: pv.Model) -> None:
    kinds = {model.name(v): model.view_kind(v) for v in model.views()}
    assert kinds == {
        "kettleStructure": "general",
        "kettleParts": "interconnection",
        "tea": "action",
    }
    exposed = [model.name(e) for e in model.exposed(model.view("kettleStructure"))]
    assert exposed == ["Heater", "Tank", "Kettle", "heater", "tank"]  # the filter keeps parts


def test_metadata_mapping(model: pv.Model) -> None:
    heater = next(e for e in model.elements if e.get("qualifiedName") == "Tiny::Kettle::heater")
    tank = next(e for e in model.elements if e.get("qualifiedName") == "Tiny::Tank")
    assert model.metadata(heater) == [("Mark", {"level": "high", "note": "hot"})]
    hot, low = pv.style_of(model, heater, CONFIG), pv.style_of(model, tank, CONFIG)
    assert (hot.dash, hot.pills, hot.fill) == (True, ["hot"], False)
    assert (low.fill, low.keywords, low.dash) == (True, ["low"], False)
    text, _ = pv.render(model, "kettleParts", CONFIG)
    assert "dashed: level high" in text and "level low" not in text  # legend lists what is drawn


def test_flow_is_labelled_with_the_item_type(model: pv.Model) -> None:
    _, diagram = pv.render(model, "tea", CONFIG)
    flows = [e for e in diagram.edges if e.kind == "flow"]
    assert [e.label for e in flows] == ["Water"]
    assert sorted(e.kind for e in diagram.edges) == ["binding", "binding", "flow", "succession"]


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
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(f"{v}.svg" for v in VIEWS)
    assert pv.main(["render", str(EXPORT), "--view", "nope", "--check"]) == 2
