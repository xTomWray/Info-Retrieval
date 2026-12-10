"""Reading a validator's export, and the stamp binding it to the validator and sources."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from prettyview.common import Element, PrettyViewError
from prettyview.model import Model

STAMP_FORMAT = "prettyview-stamp/1"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PrettyViewError(f"{path}: cannot read JSON: {error}") from error


def read_export(path: Path) -> list[Element]:
    """The elements of a validator's JSON export; anything else is refused."""
    data = _read_json(path)
    if not isinstance(data, list) or not data:
        raise PrettyViewError(f"{path}: not a model export (expected a JSON array of elements)")
    for element in data:
        if not (
            isinstance(element, dict)
            and isinstance(element.get("@id"), str)
            and isinstance(element.get("@type"), str)
        ):
            raise PrettyViewError(f"{path}: not a model export (an entry lacks @id or @type)")
    if not any(e["@type"] == "Package" and e.get("sysx:sourceLanguage") for e in data):
        raise PrettyViewError(
            f"{path}: not a validator export (no package read from a source file); "
            "PrettyView draws only what a validating tool exported"
        )
    return data


def make_stamp(
    export: Path, library: Path, sources: list[Path], validator: str, version: str
) -> dict[str, Any]:
    """Bind an export to its validator and to the sha256 of each source it was produced from."""
    documents = sorted(
        {e["sysx:sourceDocument"] for e in read_export(export) if e.get("sysx:sourceDocument")}
    )
    given = sorted(str(p) for p in sources)
    if documents and documents != given:  # a one-file export names no document
        raise PrettyViewError(
            f"the export was produced from {documents}, not from the sources given: {given}"
        )
    if not isinstance(_read_json(library), list):
        raise PrettyViewError(f"{library}: not a library-references file")
    return {
        "format": STAMP_FORMAT,
        "validator": {"name": validator, "version": version},
        "export": {"file": export.name, "sha256": sha256_file(export)},
        "library_references": {"file": library.name, "sha256": sha256_file(library)},
        "sources": [{"path": str(p), "sha256": sha256_file(p)} for p in sorted(sources)],
    }


def load(export: Path, stamp: Path | None = None) -> Model:
    """Read a stamped export; refuse it when the stamp does not match it byte for byte."""
    stamp = stamp or export.with_name(export.stem + ".stamp.json")
    record = _read_json(stamp)
    if not isinstance(record, dict) or record.get("format") != STAMP_FORMAT:
        raise PrettyViewError(f"{stamp}: not a PrettyView stamp ({STAMP_FORMAT})")
    if sha256_file(export) != record["export"]["sha256"]:
        raise PrettyViewError(f"{export}: does not match its stamp {stamp} (sha256 differs)")
    library = stamp.parent / record["library_references"]["file"]
    if sha256_file(library) != record["library_references"]["sha256"]:
        raise PrettyViewError(f"{library}: does not match its stamp {stamp} (sha256 differs)")
    return Model(read_export(export), _read_json(library), record)
