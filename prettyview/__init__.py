"""PrettyView: print-quality SVG diagrams of the views of a validated SysML v2 model.

PrettyView is a renderer, not a parser. Its input is the JSON element export a validating tool
wrote for the model (OpenSysML ``-convert api-json``), that tool's library-references side file,
and a *stamp* binding the export to the validator and to the sha256 of the ``.sysml`` sources.
It refuses anything else. The views drawn are the model's own ``view`` usages: their kind (from
the ``render`` member or the standard view definition they are typed by), their ``expose``
memberships and their ``filter`` conditions decide what is drawn. Layout is automatic and
deterministic: the same input gives a byte-identical SVG.

User metadata is drawn through a declarative mapping in a small JSON config, for example::

    {"mappings": [{"when": {"metadata": "Storage", "feature": "store", "equals": "bucket"},
                   "style": {"dash": true}, "legend": "kept in the bucket"}]}

Command line: ``python -m prettyview --help``.
"""

from __future__ import annotations

from prettyview.check import check
from prettyview.cli import main, render
from prettyview.common import PRESETS, PrettyViewError, __version__, text_width
from prettyview.diagram import Diagram, Edge, Node, Pin
from prettyview.draw import svg
from prettyview.export import STAMP_FORMAT, load, make_stamp, read_export
from prettyview.model import Model
from prettyview.style import Style, style_of
from prettyview.views import build

__all__ = [
    "PRESETS",
    "STAMP_FORMAT",
    "Diagram",
    "Edge",
    "Model",
    "Node",
    "Pin",
    "PrettyViewError",
    "Style",
    "__version__",
    "build",
    "check",
    "load",
    "main",
    "make_stamp",
    "read_export",
    "render",
    "style_of",
    "svg",
    "text_width",
]
