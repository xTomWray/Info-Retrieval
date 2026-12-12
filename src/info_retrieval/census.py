"""E1 collision census: near-identical passages of 3GPP specifications at different addresses.

Units are clauses (own text) and table records of a parsed source. Pairs of units are put on
an axis (release, specification, scope), compared token by token, and a near-identical pair is
HARMFUL when its differing tokens include a number, a modal verb or an identifier, CONFUSABLE
when the two texts are identical. Every rule here is registered in
experiments/e1_collision_census.yaml before the first run.
"""

import csv
import difflib
import hashlib
import json
import re
import zlib
from collections import Counter
from collections.abc import Callable
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from info_retrieval import layout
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
    left: list[tuple[str, str]] = []
    right: list[tuple[str, str]] = []
    substitution = False
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        first = first or (i1, j1)
        one = [(sa[k], _class(a["tokens"][k])) for k in range(i1, i2)]
        two = [(sb[k], _class(b["tokens"][k])) for k in range(j1, j2)]
        classes.update(k for _, k, _, _ in a["tokens"][i1:i2])
        classes.update(k for _, k, _, _ in b["tokens"][j1:j2])
        left, right = left + one, right + two
        substitution = substitution or (
            any(t == "not" for t, _ in one) != any(t == "not" for t, _ in two)
        )
        substitution = substitution or any(
            x[1] == y[1] and x[1] in SUBSTITUTED and x[0] != y[0]
            for x, y in zip(one, two, strict=False)
        )
    strict = {c for _, c in left + right}
    return {
        "sim": round(2 * matched / (len(sa) + len(sb)), 4),
        "exact": False,
        "classes": dict(classes),
        "first": first,
        "numeric_modal": bool({"NUMBER", "MODAL"} & strict),
        "strict": bool({"NUMBER", "MODAL", "STRICT_ID"} & strict),
        "substitution": substitution,
        "editorial": "".join(sa) == "".join(sb),
        "reorder": Counter(t for t, _ in left) == Counter(t for t, _ in right),
    }


SUBSTITUTED = {"NUMBER", "MODAL", "STRICT_ID"}


def _class(token: tuple[str, str, int, int]) -> str:
    """The class of a token for the stricter classifiers: an IDENTIFIER is STRICT_ID only if it
    is a timer (T + 3-4 digits), a cause (#n) or contains an underscore."""
    text, kind = token[0], token[1]
    if kind == "IDENTIFIER" and (re.fullmatch(r"t\d{3,4}[a-z]?|#\d+", text) or "_" in text):
        return "STRICT_ID"
    return kind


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


AXES = ["RELEASE_aligned", "RELEASE_moved", "SPEC", "SCOPE"]
Check = Callable[[dict[str, Any]], bool]
CLASSIFIERS: dict[str, Check] = {
    "registered": harmful,
    "numeric_modal": lambda r: not r["exact"] and r["numeric_modal"],
    "strict": lambda r: not r["exact"] and r["strict"],
    "substitution": lambda r: not r["exact"] and r["substitution"],
}


def _editorial(r: dict[str, Any]) -> bool:
    return not r["exact"] and (r["editorial"] or r["reorder"])


def _without_editorial(ok: Check) -> Check:
    def test(r: dict[str, Any]) -> bool:
        return ok(r) and not _editorial(r)

    return test


def _union(pairs: list[tuple[int, int]], members: set[int]) -> dict[int, int]:
    parent = {i: i for i in members}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in pairs:
        if i in parent and j in parent:
            parent[root(i)] = root(j)
    return {i: root(i) for i in members}


def h_axes(
    rows: list[dict[str, Any]], scope: set[int], ok: Any, threshold: float, key: Any = None
) -> dict[str, Any]:
    """Share of the units (or of the groups ``key`` maps units to) in ``scope`` with a partner
    at >= ``threshold`` for which ``ok`` holds, by axis and overall."""
    group = key or (lambda i: i)
    hit: dict[str, set[Any]] = {a: set() for a in AXES}
    for r in rows:
        inside = r["i"] in scope and r["j"] in scope and r["sim"] >= threshold
        if inside and ok(r) and group(r["i"]) != group(r["j"]):
            hit[r["axis"]] |= {group(r["i"]), group(r["j"])}
    total = max(len({group(i) for i in scope}), 1)
    out = {a: round(len(units) / total, 4) for a, units in hit.items()}
    release = hit["RELEASE_aligned"] | hit["RELEASE_moved"]
    every = release | hit["SPEC"] | hit["SCOPE"]
    return out | {
        "RELEASE": round(len(release) / total, 4),
        "overall": round(len(every) / total, 4),
    }


def robustness(
    found: list[Unit],
    rows: list[dict[str, Any]],
    kind: str,
    floor: int,
    threshold: float,
    corpora: list[list[str]],
) -> dict[str, Any]:
    """The appended robustness measures of experiments/e1_collision_census.yaml for one kind."""
    scope = {i for i, u in enumerate(found) if u["kind"] == kind and len(u["tokens"]) >= floor}
    near = [
        r
        for r in rows
        if r["i"] in scope and r["j"] in scope and r["sim"] >= threshold and not r["exact"]
    ]
    same_doc = [
        (r["i"], r["j"]) for r in near + [r for r in rows if r["exact"]] if r["axis"] == "SCOPE"
    ]
    groups = Counter(_union(same_doc, scope).values())
    template = (
        {i for i, g in _union(same_doc, scope).items() if groups[g] >= 10}
        if kind == "clause"
        else set()
    )
    out: dict[str, Any] = {
        "near_nonexact_pairs": {
            a: {
                "harmful": sum(1 for r in near if r["axis"] == a and harmful(r)),
                "not_harmful": sum(1 for r in near if r["axis"] == a and not harmful(r)),
            }
            for a in AXES
        },
        "near_nonexact_units": {
            "with_harmful": len({x for r in near if harmful(r) for x in (r["i"], r["j"])}),
            "with_any": len({x for r in near for x in (r["i"], r["j"])}),
            "in_scope": len(scope),
        },
        "reorder_only_pairs": dict(
            sorted(Counter(r["axis"] for r in near if r["reorder"]).items())
        ),
        "editorial_pairs": dict(sorted(Counter(r["axis"] for r in near if r["editorial"]).items())),
        "template_groups": sum(1 for n in groups.values() if n >= 10) if kind == "clause" else 0,
        "template_units_removed": len(template),
        "H": {},
    }
    registered = [r for r in near if harmful(r)]
    out["survival_of_registered_pairs"] = {"registered": len(registered)}
    for name, ok in CLASSIFIERS.items():
        out["survival_of_registered_pairs"][name] = sum(1 for r in registered if ok(r))
        out["survival_of_registered_pairs"][f"{name}_editorial"] = sum(
            1 for r in registered if ok(r) and not _editorial(r)
        )
        for editorial in (False, True):
            test = _without_editorial(ok) if editorial else ok
            label = f"{name}{'_editorial' if editorial else ''}"
            out["H"][label] = h_axes(rows, scope, test, threshold)
            out["H"][f"{label}_no_templates"] = h_axes(rows, scope - template, test, threshold)
    passage = _union(
        [(r["i"], r["j"]) for r in rows if r["exact"] and r["axis"].startswith("RELEASE")], scope
    )
    out["H_unique_passages"] = {
        name: h_axes(rows, scope, ok, threshold, passage.get) for name, ok in CLASSIFIERS.items()
    } | {"passages": len(set(passage.values()))}
    out["H_single_release"] = {}
    for docs in corpora:
        part = {i for i in scope if f"{found[i]['spec']}@{found[i]['version']}" in docs}
        out["H_single_release"][" + ".join(docs)] = {
            name: h_axes(rows, part, ok, threshold) for name, ok in CLASSIFIERS.items()
        } | {"units": len(part)}
    sims = {(r["i"], r["j"]): r["sim"] for r in rows}
    where = {(u["kind"], u["spec"], u["version"], u["number"]): i for i, u in enumerate(found)}

    def renumbered(r: dict[str, Any]) -> bool:
        for x, y in ((r["i"], r["j"]), (r["j"], r["i"])):
            other = found[y]
            twin = where.get(
                (found[x]["kind"], found[x]["spec"], other["version"], found[x]["number"])
            )
            if twin is not None and sims.get((min(x, twin), max(x, twin)), 0.0) >= r["sim"]:
                return False
        return True

    for label, keep in (("renumbered", True), ("sibling", False)):

        def moved(r: dict[str, Any], keep: bool = keep) -> bool:
            return bool(r["axis"] == "RELEASE_moved" and renumbered(r) == keep)

        out[f"H_moved_{label}"] = {
            name: h_axes(rows, scope, lambda r, ok=ok, moved=moved: moved(r) and ok(r), threshold)[
                "RELEASE_moved"
            ]
            for name, ok in CLASSIFIERS.items()
        }
    out["moved_pairs"] = {
        "renumbered": sum(1 for r in near if r["axis"] == "RELEASE_moved" and renumbered(r)),
        "sibling": sum(1 for r in near if r["axis"] == "RELEASE_moved" and not renumbered(r)),
    }
    return out


def census_stage(run_id: str) -> None:
    """experiments/e1_collision_census.yaml: near-identical clauses and tables at different
    addresses, harmful or confusable, by axis, under both normalisations."""
    config = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))["census"]
    data = Path("data") / config["source"]
    found, excluded = units(
        layout.read_jsonl(data / "corpus.jsonl"),
        layout.read_jsonl(data / "tables.jsonl"),
        min(config["sensitivity"]["min_tokens"]),
    )
    floor, near, low = config["min_tokens"], config["near"], config["similar"]
    pairs = candidates(found, config["perms"], config["bands"], config["seed"])
    rows = {m: scored(found, pairs, m == "masked", low) for m in ("masked", "unmasked")}
    short = Counter(
        u["kind"] for u in found if len(u["tokens"]) < floor
    )  # between the sensitivity floor and the registered floor
    metrics: dict[str, Any] = {
        "census": True,
        "rule": {"min_tokens": floor, "near": near, "similar": low},
        "excluded": {
            kind: dict(sorted((excluded[kind] + Counter({"short": short[kind]})).items()))
            for kind in ("clause", "table")
        },
        "candidate_pairs": len(pairs),
        "candidate_recall": recall(found, pairs, config["recall_sample"], low),
    }
    for mode, scored_rows in rows.items():
        metrics[mode] = {
            kind: {
                **shares(found, scored_rows, kind, floor, near),
                "diff_mix": mix(scored_rows, found, kind, near),
                "group_sizes": groups(found, scored_rows, kind, near),
            }
            for kind in ("clause", "table")
        }
    masked = rows["masked"]
    metrics["sensitivity"] = {
        "min_tokens": {
            str(n): shares(found, masked, "clause", n, near)["H"]["overall"]
            for n in config["sensitivity"]["min_tokens"]
        },
        "threshold": {
            str(t): shares(found, masked, "clause", floor, t)["H"]["overall"]
            for t in config["sensitivity"]["threshold"]
        },
    }
    metrics["robustness"] = {
        mode: {
            kind: robustness(found, scored_rows, kind, floor, near, config["release_corpora"])
            for kind in ("clause", "table")
        }
        for mode, scored_rows in rows.items()
    }
    narrow = metrics["robustness"]["masked"]["clause"]["H"]["substitution_no_templates"]
    best = max(narrow["overall"], narrow["RELEASE_aligned"])
    metrics["robustness_reading"] = (
        "robustly supported"
        if best >= 0.15
        else "supported in a narrower form"
        if best >= 0.05
        else "the registered H was mostly classifier breadth"
    )
    h = metrics["masked"]["clause"]["H"]["overall"]
    metrics["verdict"] = "dropped" if h < 0.05 else "weak" if h < 0.15 else "supports"
    out = layout.RESULTS / run_id
    layout.write_json(out / "metrics.json", metrics)

    def in_scope(row: dict[str, Any]) -> bool:
        return all(len(found[row[k]]["tokens"]) >= floor for k in ("i", "j"))

    near_harmful = [r for r in masked if r["sim"] >= near and harmful(r) and in_scope(r)]
    minimal = sorted(
        (
            {
                "a": found[r["i"]]["id"],
                "b": found[r["j"]]["id"],
                "kind": found[r["i"]]["kind"],
                "axis": r["axis"],
                "sim": r["sim"],
                "classes": dict(sorted(r["classes"].items())),
                "minimal": r["substitution"],
            }
            for r in near_harmful
        ),
        key=lambda p: (p["a"], p["b"]),
    )
    with (out / "minimal_pairs.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(p, sort_keys=True) + "\n" for p in minimal)
    sample = []
    confusable = [r for r in masked if r["exact"] and in_scope(r)]
    for chosen, size in (
        (near_harmful, config["sample"]["harmful"]),
        (confusable, config["sample"]["confusable"]),
    ):
        clauses = [r for r in chosen if found[r["i"]]["kind"] == "clause"]
        order = sorted(
            clauses,
            key=lambda r: hashlib.sha256(
                f"{found[r['i']]['id']}|{found[r['j']]['id']}".encode()
            ).hexdigest(),
        )
        by_axis: dict[str, list[dict[str, Any]]] = {}
        for r in order:
            by_axis.setdefault(r["axis"], []).append(r)
        picked: list[dict[str, Any]] = []
        while len(picked) < size and any(by_axis.values()):
            for name in sorted(by_axis):
                if by_axis[name] and len(picked) < size:
                    picked.append(by_axis[name].pop(0))
        for r in picked:
            a, b = found[r["i"]], found[r["j"]]
            first = r["first"] or (0, 0)
            sample.append(
                {
                    "a": a["id"],
                    "b": b["id"],
                    "axis": r["axis"],
                    "sim": r["sim"],
                    "type": "confusable" if r["exact"] else "harmful",
                    "diff_tokens": diff_tokens(a, b, True),
                    "classes": r["classes"],
                    "context_a": context(a, first[0]),
                    "context_b": context(b, first[1]),
                }
            )
    with (out / "pairs_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in sample)
    _review_sheet(
        found, [r for r in near_harmful if found[r["i"]]["kind"] == "clause"], config["review"], out
    )
    clause = metrics["masked"]["clause"]["H"]
    print(
        f"{run_id}: H masked overall {clause['overall']} ({metrics['verdict']}),"
        f" {len(minimal)} harmful pairs"
    )


def _review_sheet(found: list[Any], pairs: list[dict[str, Any]], size: int, out: Path) -> None:
    """review_sample.csv: ``size`` harmful clause pairs for people to label, stratified by axis
    and by tier, lowest sha256 of the pair id first; the label columns stay empty."""

    def tier(r: dict[str, Any]) -> str:
        return (
            "substitution"
            if r["substitution"]
            else "strict only"
            if r["strict"]
            else "registered only"
        )

    def pair_id(r: dict[str, Any]) -> str:
        return f"{found[r['i']]['id']}|{found[r['j']]['id']}"

    strata: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in sorted(pairs, key=lambda r: hashlib.sha256(pair_id(r).encode()).hexdigest()):
        strata.setdefault((r["axis"], tier(r)), []).append(r)
    picked: list[dict[str, Any]] = []
    while len(picked) < size and any(strata.values()):
        for key in sorted(strata):
            if strata[key] and len(picked) < size:
                picked.append(strata[key].pop(0))
    with (out / "review_sample.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "a",
                "b",
                "axis",
                "tier",
                "sim",
                "diff_tokens",
                "context_a",
                "context_b",
                "substantive (y/n)",
                "note",
            ]
        )
        for r in sorted(picked, key=lambda r: (r["axis"], tier(r), pair_id(r))):
            a, b = found[r["i"]], found[r["j"]]
            first = r["first"] or (0, 0)
            writer.writerow(
                [
                    a["id"],
                    b["id"],
                    r["axis"],
                    tier(r),
                    r["sim"],
                    json.dumps(diff_tokens(a, b, True), ensure_ascii=False),
                    context(a, first[0], 100),
                    context(b, first[1], 100),
                    "",
                    "",
                ]
            )
