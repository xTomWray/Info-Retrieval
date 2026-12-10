"""E1 collision census: near-identical passages of 3GPP specifications at different addresses.

Units are clauses (own text) and table records of a parsed source. Pairs of units are put on
an axis (release, specification, scope), compared token by token, and a near-identical pair is
HARMFUL when its differing tokens include a number, a modal verb or an identifier, CONFUSABLE
when the two texts are identical. Every rule here is registered in
experiments/e1_collision_census.yaml before the first run.
"""

import difflib
import hashlib
import re
import zlib
from collections import Counter
from itertools import combinations
from typing import Any

import numpy as np

from info_retrieval.specdoc import NUMBERED

Unit = dict[str, Any]

TOKEN = re.compile(r"#?[A-Za-z0-9]+(?:[._\-'/][A-Za-z0-9]+)*")
MARKER = re.compile(r"^\[[^\]\n]*@[^\]\n]*\]$", re.MULTILINE)  # our "[<table address>]" lines
CUES = {"clause", "clauses", "subclause", "subclauses", "table", "tables", "figure", "figures"}
CUES |= {"annex", "ts", "tr", "release", "rel", "version"}
MODALS = {"shall", "should", "may", "can", "cannot", "must", "not"}
HARMFUL = {"NUMBER", "MODAL", "IDENTIFIER"}
CLASSES = ["NUMBER", "MODAL", "IDENTIFIER", "REFERENCE", "OTHER"]
VOID = {"void", "spare", "reserved"}
SECTIONS = {"1": "scope", "2": "scope", "3": "scope", "4": "general", "5": "procedures"}
SECTIONS |= {"6": "procedures", "7": "error handling", "8": "messages"}
SECTIONS |= {"9": "information elements", "10": "timers and parameters"}


def _kind(token: str, previous: str, bracketed: bool) -> str:
    low = token.lower()
    digit = any(ch.isdigit() for ch in low)
    if (
        bracketed
        or re.fullmatch(r"\d+[a-z]?(?:\.\d+[a-z0-9]*){2,}(?:-\d+)?", low)
        or re.fullmatch(r"v?\d+\.\d+\.\d+", low)
        or (previous in CUES and digit)
    ):
        return "REFERENCE"
    if low in MODALS:
        return "MODAL"
    letters = [ch for ch in token if ch.isalpha()]
    if (
        re.fullmatch(r"t\d{3,4}[a-z]?", low)
        or re.fullmatch(r"#\d+", low)
        or "_" in token
        or (len(letters) >= 2 and all(ch.isupper() for ch in letters))
    ):
        return "IDENTIFIER"
    return "NUMBER" if digit else "OTHER"


def tokenize(text: str) -> list[tuple[str, str, int, int]]:
    """(lower-cased token, class, start, end) for every token of ``text``."""
    found: list[tuple[str, str, int, int]] = []
    previous = ""
    for match in TOKEN.finditer(text):
        start, end = match.span()
        bracketed = text[start - 1 : start] == "[" and text[end : end + 1] == "]"
        found.append((match.group().lower(), _kind(match.group(), previous, bracketed), start, end))
        previous = match.group().lower()
    return found


def sequence(unit: Unit, masked: bool) -> list[str]:
    return [("<ref>" if masked and k == "REFERENCE" else t) for t, k, _, _ in unit["tokens"]]


def _section(number: str) -> str:
    top = number.split(".")[0]
    return "annexes" if top.isalpha() else SECTIONS.get(top, "other")


def units(
    clauses: list[dict[str, Any]], records: list[dict[str, Any]], floor: int
) -> tuple[list[Unit], dict[str, Counter[str]]]:
    """Clause and table units with at least ``floor`` tokens, and the excluded ones by reason."""
    titles = {c["_id"]: c["title"] for c in clauses}
    found: list[Unit] = []
    excluded: dict[str, Counter[str]] = {"clause": Counter(), "table": Counter()}
    history = {c["_id"] for c in clauses if c["title"].casefold().endswith("change history")}
    for c in clauses:
        text = MARKER.sub("", c["text"]).strip()
        base = c["clause"].split("~")[0]
        reason = (
            "unnumbered"
            if not NUMBERED.match(base)
            else "change history"
            if c["_id"] in history
            else "void"
            if c["title"].casefold().strip(" .") in VOID or text.casefold().strip(" .") in VOID
            else ""
        )
        found.append(_unit("clause", c["_id"], c, c["clause"], base, text, reason))
    for r in records:
        text = "\n".join(c["text"] for c in sorted(r["cells"], key=lambda c: (c["row"], c["col"])))
        owner = r["clause"].split("#", 1)[1]
        number = r["label"] or r["_id"].split("#", 1)[1]
        reason = (
            "cover"
            if owner == "preamble"
            else "change history"
            if r["clause"] in history
            or titles.get(r["clause"], "").casefold().endswith("change history")
            else ""
        )
        found.append(_unit("table", r["_id"], r, number, owner.split("~")[0], text, reason))
    kept = []
    for unit in found:
        reason = unit.pop("reason") or ("short" if len(unit["tokens"]) < floor else "")
        if reason:
            excluded[unit["kind"]][reason] += 1
        else:
            kept.append(unit)
    return kept, excluded


def _unit(
    kind: str, address: str, row: dict[str, Any], number: str, clause: str, text: str, reason: str
) -> Unit:
    return {
        "kind": kind,
        "id": address,
        "spec": row["spec"],
        "version": row["version"],
        "release": int(row["version"].split(".")[0]),
        "number": number,
        "depth": len(clause.split(".")),
        "section": _section(clause),
        "text": text,
        "tokens": tokenize(text),
        "reason": reason,
    }


def axis(a: Unit, b: Unit) -> str | None:
    """The axis on which two units differ in address, or None if the pair is not counted."""
    if a["spec"] == b["spec"] and a["version"] == b["version"]:
        return "SCOPE"
    if a["spec"] == b["spec"]:
        return "RELEASE_aligned" if a["number"] == b["number"] else "RELEASE_moved"
    return "SPEC" if a["release"] == b["release"] else None


def compare(a: Unit, b: Unit, masked: bool) -> dict[str, Any]:
    """Similarity, exactness, differing tokens by class and the first difference."""
    sa, sb = sequence(a, masked), sequence(b, masked)
    if sa == sb:
        return {"sim": 1.0, "exact": True, "classes": {}, "first": None}
    matcher = difflib.SequenceMatcher(None, sa, sb, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    classes: Counter[str] = Counter()
    first = None
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        first = first or (i1, j1)
        classes.update(k for _, k, _, _ in a["tokens"][i1:i2])
        classes.update(k for _, k, _, _ in b["tokens"][j1:j2])
    return {
        "sim": round(2 * matched / (len(sa) + len(sb)), 4),
        "exact": False,
        "classes": dict(classes),
        "first": first,
    }


def harmful(result: dict[str, Any]) -> bool:
    return not result["exact"] and bool(HARMFUL & set(result["classes"]))


def _bound(a: set[tuple[str, int]], b: set[tuple[str, int]]) -> float:
    """Upper bound on ``compare``'s sim: twice the multiset overlap over the total length."""
    return 2 * len(a & b) / (len(a) + len(b))


def _multiset(tokens: list[str]) -> set[tuple[str, int]]:
    seen: Counter[str] = Counter()
    found = set()
    for token in tokens:
        seen[token] += 1
        found.add((token, seen[token]))
    return found


def candidates(found: list[Unit], perms: int, bands: int, seed: int) -> set[tuple[int, int]]:
    """Index pairs to compare: every same-spec, same-number pair across versions, and the pairs
    MinHash LSH puts in one bucket (masked word bigrams), restricted to counted axes."""
    pairs: set[tuple[int, int]] = set()
    aligned: dict[tuple[str, str, str], list[int]] = {}
    for i, unit in enumerate(found):
        aligned.setdefault((unit["kind"], unit["spec"], unit["number"]), []).append(i)
    for group in aligned.values():
        pairs |= set(combinations(group, 2))
    rng = np.random.default_rng(seed)
    prime = np.uint64(4294967311)
    mult = rng.integers(1, 2**32, perms, dtype=np.uint64)
    add = rng.integers(0, 2**32, perms, dtype=np.uint64)
    rows = perms // bands
    buckets: dict[tuple[int, bytes], list[int]] = {}
    for i, unit in enumerate(found):
        tokens = sequence(unit, True)
        shingles = {
            zlib.crc32(f"{x} {y}".encode()) for x, y in zip(tokens, tokens[1:], strict=False)
        }
        if not shingles:
            continue
        values = np.array(sorted(shingles), dtype=np.uint64)[:, None]
        signature = ((values * mult % prime + add) % prime).min(axis=0)
        for band in range(bands):
            key = (band, signature[band * rows : (band + 1) * rows].tobytes())
            buckets.setdefault(key, []).append(i)
    for members in buckets.values():
        pairs |= set(combinations(members, 2))
    return {
        (i, j)
        for i, j in pairs
        if found[i]["kind"] == found[j]["kind"] and axis(found[i], found[j])
    }


def scored(
    found: list[Unit], pairs: set[tuple[int, int]], masked: bool, low: float
) -> list[dict[str, Any]]:
    """Every candidate pair with sim >= ``low`` under one normalisation."""
    sets = [_multiset(sequence(u, masked)) for u in found]
    rows = []
    for i, j in sorted(pairs):
        if _bound(sets[i], sets[j]) < low:
            continue
        result = compare(found[i], found[j], masked)
        if result["sim"] >= low:
            rows.append({"i": i, "j": j, "axis": axis(found[i], found[j]), **result})
    return rows


def recall(
    found: list[Unit], pairs: set[tuple[int, int]], sample: int, low: float
) -> dict[str, Any]:
    """Share of the brute-force pairs (masked sim >= ``low``) of ``sample`` clauses that are
    candidates."""
    clauses = [i for i, u in enumerate(found) if u["kind"] == "clause"]
    chosen = sorted(clauses, key=lambda i: hashlib.sha256(found[i]["id"].encode()).hexdigest())[
        :sample
    ]
    sets = {i: _multiset(sequence(found[i], True)) for i in clauses}
    true: set[tuple[int, int]] = set()
    for i in chosen:
        for j in clauses:
            if i == j or not axis(found[i], found[j]) or _bound(sets[i], sets[j]) < low:
                continue
            if compare(found[i], found[j], True)["sim"] >= low:
                true.add((min(i, j), max(i, j)))
    hit = len(true & pairs)
    return {
        "sample": len(chosen),
        "pairs": len(true),
        "found": hit,
        "recall": round(hit / max(len(true), 1), 4),
    }


def shares(
    found: list[Unit], rows: list[dict[str, Any]], kind: str, floor: int, threshold: float
) -> dict[str, Any]:
    """H and the secondary shares for one unit kind, by axis and overall."""
    scope = {i for i, u in enumerate(found) if u["kind"] == kind and len(u["tokens"]) >= floor}
    axes = ["RELEASE_aligned", "RELEASE_moved", "SPEC", "SCOPE"]
    hit: dict[str, dict[str, set[int]]] = {
        m: {a: set() for a in axes} for m in ("H", "confusable", "similar")
    }
    for row in rows:
        i, j = row["i"], row["j"]
        if i not in scope or j not in scope:
            continue
        for measure, ok in (
            ("H", row["sim"] >= threshold and harmful(row)),
            ("confusable", row["exact"]),
            ("similar", True),
        ):
            if ok:
                hit[measure][row["axis"]] |= {i, j}
    total = max(len(scope), 1)
    out: dict[str, Any] = {"units": len(scope)}
    for measure, by_axis in hit.items():
        release = by_axis["RELEASE_aligned"] | by_axis["RELEASE_moved"]
        every = release | by_axis["SPEC"] | by_axis["SCOPE"]
        out[measure] = {a: round(len(s) / total, 4) for a, s in by_axis.items()}
        out[measure] |= {
            "RELEASE": round(len(release) / total, 4),
            "overall": round(len(every) / total, 4),
        }
    harmed = set().union(*hit["H"].values())
    for field in ("depth", "section"):
        groups: dict[str, list[int]] = {}
        for i in scope:
            groups.setdefault(str(found[i][field]), []).append(i)
        out[f"H_by_{field}"] = {
            key: {
                "units": len(members),
                "H": round(sum(i in harmed for i in members) / len(members), 4),
            }
            for key, members in sorted(groups.items())
        }
    return out


def groups(
    found: list[Unit], rows: list[dict[str, Any]], kind: str, threshold: float
) -> dict[str, int]:
    """Number of groups by size: connected components of pairs with sim >= ``threshold``."""
    parent = {i: i for i, u in enumerate(found) if u["kind"] == kind}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for row in rows:
        if row["sim"] >= threshold and row["i"] in parent:
            parent[root(row["i"])] = root(row["j"])
    sizes = Counter(Counter(root(i) for i in parent).values())
    return {str(size): n for size, n in sorted(sizes.items())}


def mix(
    rows: list[dict[str, Any]], found: list[Unit], kind: str, threshold: float
) -> dict[str, Any]:
    """Diff classes of harmful pairs: pairs containing each class, and token totals."""
    chosen = [
        r for r in rows if found[r["i"]]["kind"] == kind and r["sim"] >= threshold and harmful(r)
    ]
    return {
        "harmful_pairs": len(chosen),
        "pairs_with_class": {c: sum(c in r["classes"] for r in chosen) for c in CLASSES},
        "tokens_by_class": {c: sum(r["classes"].get(c, 0) for r in chosen) for c in CLASSES},
        "pairs_by_axis": dict(sorted(Counter(r["axis"] for r in chosen).items())),
    }


def context(unit: Unit, index: int, width: int = 150) -> str:
    """At most 2 x ``width`` characters of a unit's text around its ``index``-th token."""
    tokens = unit["tokens"]
    start = tokens[min(index, len(tokens) - 1)][2] if tokens else 0
    return " ".join(unit["text"][max(0, start - width) : start + width].split())


def diff_tokens(a: Unit, b: Unit, masked: bool) -> dict[str, list[str]]:
    """The differing tokens of a pair by class, side a then side b (original case)."""
    sa, sb = sequence(a, masked), sequence(b, masked)
    found: dict[str, list[str]] = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, sa, sb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for unit, lo, hi, side in ((a, i1, i2, "a"), (b, j1, j2, "b")):
            for _, kind, start, end in unit["tokens"][lo:hi]:
                found.setdefault(kind, []).append(f"{side}:{unit['text'][start:end]}")
    return dict(sorted(found.items()))
