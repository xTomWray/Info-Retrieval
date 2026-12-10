"""docs/model/Config.sysml is what docs/model/gen_config.py writes from params.yaml."""

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# This check runs in .github/workflows/model.yml (which sets PRETTYVIEW_TESTS=1), never in
# the research CI, so it cannot fail a research pull request.
pytestmark = pytest.mark.skipif(
    os.environ.get("PRETTYVIEW_TESTS") != "1",
    reason="The Config.sysml check runs in the Model workflow",
)


def _generator():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("gen_config", ROOT / "docs/model/gen_config.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_config_sysml_is_generated_from_params() -> None:
    text = _generator().generate()
    assert (ROOT / "docs/model/Config.sysml").read_text(encoding="utf-8") == text
    assert 'attribute baselineRun : String = "e0_telco_dpr_bm25__sum_stem_k09";' in text
