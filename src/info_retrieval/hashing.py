"""Content hashing and data manifests."""

import hashlib
import json
from pathlib import Path

from info_retrieval import layout


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_json(obj: object) -> str:
    """Hash a JSON-serialisable object independently of key order."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def build_manifest(root: Path) -> dict[str, dict[str, object]]:
    """Map every file under ``root`` (POSIX relative path) to its hash and size."""
    files = sorted(p for p in root.rglob("*") if p.is_file())
    return {
        p.relative_to(root).as_posix(): {"sha256": sha256_file(p), "bytes": p.stat().st_size}
        for p in files
    }


def verify_manifest(root: Path, manifest: dict[str, dict[str, object]]) -> list[str]:
    """Return a list of differences between ``root`` and a stored manifest."""
    current = build_manifest(root)
    problems = [f"missing: {name}" for name in manifest if name not in current]
    problems += [f"unexpected: {name}" for name in current if name not in manifest]
    problems += [
        f"changed: {name}"
        for name, entry in manifest.items()
        if name in current and current[name]["sha256"] != entry["sha256"]
    ]
    return sorted(problems)


def manifest_stage(run_id: str) -> None:
    data = Path(layout.load_run_params(run_id)["data"])
    manifest = build_manifest(data)
    layout.write_json(layout.RESULTS / run_id / "manifest.json", manifest)
    print(f"{run_id}: manifest of {len(manifest)} files, {sha256_json(manifest)[:12]}")
