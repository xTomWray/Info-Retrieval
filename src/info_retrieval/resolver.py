"""E3 collision-aware resolver: after retrieval, group the retrieved clauses into near-identical
families and pick the member the query is about, or say that it is ambiguous and how the members
differ. Rules in experiments/e3_resolver.yaml (registered before the first run).

``resolve(query, candidates)`` is the resolver; ``resolve_stage`` runs it on E2's queries and a
control set and measures it.
"""

import difflib
import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from info_retrieval import census, layout, pairtest

Unit = dict[str, Any]
Decision = dict[str, Any]
RESOLVER_ID = "e3_resolver"
FIELDS = ["spec", "release", "version", "clause"]
DIFF_ORDER = ["NUMBER", "MODAL", "IDENTIFIER", "REFERENCE", "OTHER"]
_NUM_END = r"(?![\d]|\.\d)"
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("spec", re.compile(r"(?<![\d.])(\d{2}\.\d{3})" + _NUM_END)),
    ("release", re.compile(r"\b(?:release|rel)\b\.?\s*-?\s*(\d{1,2})\b|\brel(\d{1,2})\b", re.I)),
    ("release", re.compile(r"\bR(\d{2})\b")),
    ("version", re.compile(r"(?<![\d.])[vV]?(\d{1,2}\.\d{1,2}\.\d{1,2})" + _NUM_END)),
    (
        "clause",
        re.compile(
            r"(?:\b(?:sub)?clause\s+|\bsection\s+|\bsec\.?\s*|§\s*)"
            r"([A-Z](?:\.\d+)+|\d+[a-z]?(?:\.\d+[a-z]?)*)" + _NUM_END,
            re.I,
        ),
    ),
]


# ── Address parser ──────────────────────────────────────────────────────────────────────────


def parse(query: str) -> list[tuple[str, str, str]]:
    """Every address mention in ``query``: (field, value, literal text of the mention)."""
    found = []
    for field, pattern in PATTERNS:
        for match in pattern.finditer(query):
            value = next(g for g in match.groups() if g is not None)
            found.append((field, value, match.group(0)))
    return found


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def matches(unit: Unit, field: str, value: str) -> bool:
    if field == "release":
        return int(unit["release"]) == int(value)
    if field == "clause":
        return str(unit["clause"]).lower() == value.lower()
    return str(unit[field]) == value


# ── Pair cache ──────────────────────────────────────────────────────────────────────────────


class Pairs:
    """Similarity and differences of two units, computed once per pair of addresses."""

    def __init__(self, near: float = 0.90) -> None:
        self.near = near  # pairs whose similarity bound is below it are not compared
        self._sets: dict[str, set[tuple[str, int]]] = {}
        self._sim: dict[tuple[str, str], float] = {}
        self._diff: dict[tuple[str, str], tuple[set[str], set[str], Counter[str]]] = {}
        self._class: dict[str, str] = {}
        self._grams: dict[str, set[str]] = {}

    def grams(self, unit: Unit) -> set[str]:
        if unit["id"] not in self._grams:
            self._grams[unit["id"]] = _bigrams(census.sequence(unit, False))
        return self._grams[unit["id"]]

    def klass(self, unit: Unit) -> str:
        if unit["id"] not in self._class:
            self._class[unit["id"]] = content_class(unit)
        return self._class[unit["id"]]

    def sim(self, a: Unit, b: Unit) -> float:
        key = (a["id"], b["id"]) if a["id"] < b["id"] else (b["id"], a["id"])
        if key not in self._sim:
            for u in (a, b):
                if u["id"] not in self._sets:
                    self._sets[u["id"]] = census._multiset(census.sequence(u, True))
            sa, sb = self._sets[a["id"]], self._sets[b["id"]]
            close = census._bound(sa, sb) >= self.near
            self._sim[key] = census.compare(a, b, True)["sim"] if close else 0.0
        return self._sim[key]

    def diff(self, a: Unit, b: Unit) -> tuple[set[str], set[str], Counter[str]]:
        """a's and b's evidence against each other and the E1 classes of the differing tokens.
        A member's evidence: the token bigrams of its text that span a non-equal opcode (a
        changed token with its neighbour, or the two tokens around a gap where the other has
        tokens), less every bigram that occurs anywhere in the other's text."""
        key = (a["id"], b["id"])
        if key not in self._diff:
            sa, sb = census.sequence(a, False), census.sequence(b, False)
            one: set[str] = set()
            two: set[str] = set()
            classes: Counter[str] = Counter()
            ops = difflib.SequenceMatcher(None, sa, sb, autojunk=False).get_opcodes()
            for tag, i1, i2, j1, j2 in ops:
                if tag == "equal":
                    continue
                one |= _spanning(sa, i1, i2)
                two |= _spanning(sb, j1, j2)
                classes.update(t[1] for t in a["tokens"][i1:i2])
                classes.update(t[1] for t in b["tokens"][j1:j2])
            one, two = one - _bigrams(sb), two - _bigrams(sa)
            self._diff[key] = (one, two, classes)
            self._diff[(b["id"], a["id"])] = (two, one, classes)
        return self._diff[key]


def _bigrams(tokens: list[str]) -> set[str]:
    return {f"{x} {y}" for x, y in zip(tokens, tokens[1:], strict=False)}


def _spanning(tokens: list[str], lo: int, hi: int) -> set[str]:
    """Bigrams touching tokens lo..hi-1, or the bigram across the gap at lo when lo == hi."""
    return _bigrams(tokens[max(lo - 1, 0) : hi + 1])


def families(candidates: list[Unit], near: float, pairs: Pairs) -> list[list[int]]:
    """Connected components (positions in ``candidates``) of the pairs with sim >= ``near``;
    each in rank order, the components ordered by their best rank."""
    parent = list(range(len(candidates)))

    def root(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            if root(i) != root(j) and pairs.sim(candidates[i], candidates[j]) >= near:
                parent[max(root(i), root(j))] = min(root(i), root(j))
    found: dict[int, list[int]] = defaultdict(list)
    for i in range(len(candidates)):
        found[root(i)].append(i)
    return [found[r] for r in sorted(found)]


# ── Resolver ────────────────────────────────────────────────────────────────────────────────


def _narrow(query: str, members: list[Unit]) -> tuple[list[Unit], list[str], list[tuple[str, str]]]:
    """Step (i): the members the query's address mentions leave, the fields that narrowed,
    and the mentions ignored as quoted content."""
    texts = [_flat(m["text"]) for m in members]
    kept: dict[str, set[str]] = defaultdict(set)
    quoted = []
    for field, value, literal in parse(query):
        if any(_flat(literal) in t for t in texts):
            quoted.append((field, literal))
        else:
            kept[field].add(value)
    used: list[str] = []
    for field in FIELDS:
        if not kept[field]:
            continue
        left = [m for m in members if any(matches(m, field, v) for v in kept[field])]
        if left and len(left) < len(members):
            members, used = left, [*used, field]
        elif left:
            used.append(field)
    return members, used, quoted


def _survivors(query: str, members: list[Unit], pairs: Pairs) -> list[Unit]:
    """Step (ii): members that lose to no other on the query's diff bigrams."""
    asked = _bigrams([t[0] for t in census.tokenize(query)])
    lost: set[int] = set()
    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            mine, theirs, _ = pairs.diff(members[i], members[j])
            for_i, for_j = bool(asked & mine), bool(asked & theirs)
            if for_i and not for_j:
                lost.add(j)
            elif for_j and not for_i:
                lost.add(i)
    left = [m for k, m in enumerate(members) if k not in lost]
    return left or members


def classify(members: list[Unit], pairs: Pairs) -> dict[str, Any]:
    """The difference among ambiguous members: identical_text, or the first E1 class present
    among the differing tokens; the address fields that differ; each member's side against the
    first."""
    classes: Counter[str] = Counter()
    sides: dict[str, list[str]] = {}
    for other in members[1:]:
        mine, theirs, found = pairs.diff(members[0], other)
        classes += found
        sides[other["id"]] = sorted(theirs)[:8]
        sides.setdefault(members[0]["id"], sorted(mine)[:8])
    kind = next((c for c in DIFF_ORDER if classes[c]), "identical_text")
    return {
        "class": kind,
        "classes": dict(sorted(classes.items())),
        "address_fields": [f for f in FIELDS if len({str(m[f]) for m in members}) > 1],
        "tokens": sides,
    }


def resolve_e3(
    query: str, candidates: list[Unit], near: float = 0.90, pairs: Pairs | None = None
) -> Decision:
    """E3's resolver (experiments/e3_resolver.yaml, design: resolve; kept for its stage).
    ``candidates`` are the retrieved units in rank order; each needs id, spec, version,
    release, clause, text and tokens (census.tokenize)."""
    if not candidates:
        return {"decision": "none", "addresses": [], "rule": "none", "family": 0}
    pairs = pairs or Pairs(near)
    family = [candidates[i] for i in families(candidates, near, pairs)[0]]
    members, used, quoted = _narrow(query, family)
    out: dict[str, Any] = {
        "family": len(family),
        "members": [m["id"] for m in family],
        "fields": used,
        "quoted": len(quoted),
    }
    if len(members) == 1:
        rule = "address" if used and len(family) > 1 else "unique"
        return {**out, "decision": "single", "addresses": [members[0]["id"]], "rule": rule}
    left = _survivors(query, members, pairs)
    if len(left) == 1:
        return {**out, "decision": "single", "addresses": [left[0]["id"]], "rule": "diff"}
    return {
        **out,
        "decision": "ambiguous",
        "addresses": [m["id"] for m in left],
        "rule": "ambiguous",
        "diff": classify(left, pairs),
    }


# ── Control set ─────────────────────────────────────────────────────────────────────────────


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def partnered(units: list[Unit], cfg: dict[str, Any]) -> set[int]:
    """Units in any pair E1's candidate generation and scoring find at >= ``near`` (masked,
    identical texts included)."""
    found = census.candidates(units, cfg["perms"], cfg["bands"], cfg["seed"])
    rows = census.scored(units, found, True, cfg["near"])
    return {r["i"] for r in rows} | {r["j"] for r in rows}


def control_queries(
    units: list[Unit], taken: set[int], size: int, width: int, start: int
) -> list[dict[str, Any]]:
    """Three constructions per control clause (design: control), numbered from ``start``."""
    eligible = [i for i, u in enumerate(units) if i not in taken and len(u["tokens"]) >= width]
    chosen = sorted(eligible, key=lambda i: _sha(units[i]["id"]))[:size]
    made = []
    for i in sorted(chosen):
        unit = units[i]
        span = len(unit["tokens"]) - width + 1
        at = {k: int(_sha(f"{k}|{unit['id']}"), 16) % span for k in ("c", "s")}
        window = {k: pairtest._span_text(unit, v, v + width) for k, v in at.items()}
        base = {"set": "control", "a": i, "b": i, "gold": "a", "split": pairtest.split(unit["id"])}
        base |= {"pair": unit["id"], "stratum": "control", "class": "control", "W": width}
        made += [
            {**base, "type": "content", "text": window["c"]},
            {**base, "type": "ambiguous", "text": window["s"]},
            {
                **base,
                "type": "address_version",
                "text": f"{pairtest.cue(unit, 'version')} {window['s']}",
            },
        ]
    for n, q in enumerate(made):
        q["qid"] = start + n
    return made


# ── Measures ────────────────────────────────────────────────────────────────────────────────


def _share(k: int, n: int) -> float | None:
    return round(k / n, 4) if n else None


def _ci(rows: list[dict[str, Any]], key: str, boot: dict[str, Any]) -> list[float] | None:
    by: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        by[r["pair"]].append(bool(r[key]))
    return pairtest.bootstrap(by, boot)["pairwise_ci"] if by else None


def outcome(
    q: dict[str, Any],
    d: Decision,
    top: list[int],
    units: list[Unit],
    where: dict[str, Unit] | None = None,
) -> dict[str, Any]:
    """One query's record: the decision against the gold (or both members). The measures
    added on dev (record: dev_amendment) are gold_in_family, side_correct and flagged_sides."""
    a, b = units[q["a"]]["id"], units[q["b"]]["id"]
    picked = d["addresses"]
    where = where or {u["id"]: u for u in units}

    def copies(x: str) -> set[str]:  # the decided addresses whose text is x's, token for token
        text = census.sequence(where[x], False)
        return {y for y in picked if census.sequence(where[y], False) == text}

    row: dict[str, Any] = {
        "qid": q["qid"],
        "pair": q["pair"],
        "decision": d["decision"],
        "rule": d["rule"],
        "top1": units[top[0]]["id"] if len(top) else None,
    }
    if q["set"] == "e2" and q["type"] == "ambiguous":
        both = q["a"] in top and q["b"] in top
        single = d["decision"] == "single"
        row |= {
            "both_in_top": both,
            "flagged_both": d["decision"] == "ambiguous" and a in picked and b in picked,
            "flagged_partial": d["decision"] == "ambiguous" and not (a in picked and b in picked),
            "single_member": single and picked[0] in (a, b),
            "single_other": single and picked[0] not in (a, b),
            "none": d["decision"] == "none",
            "flagged_sides": d["decision"] == "ambiguous" and bool(copies(a)) and bool(copies(b)),
            "family_has_both": a in d.get("members", []) and b in d.get("members", []),
        }
        return row
    gold = a if q["gold"] == "a" else b
    row |= {
        "gold_in_top": (q["a"] if q["gold"] == "a" else q["b"]) in top,
        "chosen": d["decision"] == "single" and picked == [gold],
        "wrong": d["decision"] == "single" and picked != [gold],
        "unresolved": d["decision"] != "single",
        "gold_among": d["decision"] == "ambiguous" and gold in picked,
        "base_chosen": row["top1"] == gold,
        "gold_in_family": gold in d.get("members", []),
        "side_correct": bool(picked) and copies(gold) == set(picked),
    }
    if q["set"] == "control":
        row |= {
            "false_ambiguity": d["decision"] == "ambiguous",
            "harm": row["base_chosen"] and row["wrong"],
            "lost": row["base_chosen"] and not row["chosen"],
        }
    return row


GOLD_KEYS = [
    "chosen",
    "wrong",
    "unresolved",
    "gold_among",
    "base_chosen",
    "gold_in_family",
    "side_correct",
]
AMBIG_KEYS = [
    "flagged_both",
    "flagged_partial",
    "single_member",
    "single_other",
    "none",
    "flagged_sides",
    "family_has_both",
]
CONTROL_KEYS = ["false_ambiguity", "harm", "lost", "chosen", "wrong", "unresolved", "base_chosen"]


def _block(
    rows: list[dict[str, Any]], keys: list[str], boot: dict[str, Any] | None
) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows), "pairs": len({r["pair"] for r in rows})}
    for key in keys:
        out[key] = _share(sum(bool(r[key]) for r in rows), len(rows))
    if boot is not None and rows:
        heads = {"chosen", "base_chosen", "flagged_both", "false_ambiguity", "harm"}
        heads = (heads | {"side_correct", "flagged_sides"}) & set(keys)
        out["ci"] = {key: _ci(rows, key, boot) for key in sorted(heads)}
    out["rules"] = dict(sorted(Counter(r["rule"] for r in rows).items()))
    return out


def measure(
    queries: list[dict[str, Any]], rows: list[dict[str, Any]], boot: dict[str, Any]
) -> dict[str, Any]:
    """Measures of one k (design: measures)."""
    cells: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, q in enumerate(queries):
        cells[(q["set"], q["split"], q["type"])].append(i)
    out: dict[str, Any] = {}
    for (kind, part, qtype), members in sorted(cells.items()):
        picked = [rows[i] for i in members]
        if kind == "control":
            entry = _block(picked, CONTROL_KEYS, boot)
            entry["top1_gold"] = _block([r for r in picked if r["base_chosen"]], CONTROL_KEYS, None)
        elif qtype == "ambiguous":
            entry = {
                "overall": _block(picked, AMBIG_KEYS, boot),
                "both_in_top": _block([r for r in picked if r["both_in_top"]], AMBIG_KEYS, boot),
                "family_has_both": _block(
                    [r for r in picked if r["family_has_both"]], AMBIG_KEYS, None
                ),
            }
        else:
            hit = [i for i in members if rows[i]["gold_in_top"]]
            entry = {
                "overall": _block(picked, GOLD_KEYS, boot),
                "gold_in_top": _block([rows[i] for i in hit], GOLD_KEYS, boot),
                "gold_in_family": _block(
                    [rows[i] for i in members if rows[i]["gold_in_family"]], GOLD_KEYS, None
                ),
                "by_stratum": _by(queries, rows, hit, "stratum"),
                "by_class": _by(queries, rows, hit, "class"),
            }
        out.setdefault(kind, {}).setdefault(part, {})[qtype] = entry
    for part, by_type in out.get("control", {}).items():
        pooled = [
            rows[i] for (k, p, _), m in cells.items() if k == "control" and p == part for i in m
        ]
        by_type["pooled"] = _block(pooled, CONTROL_KEYS, boot)
        by_type["pooled"]["top1_gold"] = _block(
            [r for r in pooled if r["base_chosen"]], CONTROL_KEYS, None
        )
    return out


def _by(
    queries: list[dict[str, Any]], rows: list[dict[str, Any]], hit: list[int], key: str
) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for i in hit:
        groups[str(queries[i][key])].append(rows[i])
    return {name: _block(found, GOLD_KEYS, None) for name, found in sorted(groups.items())}


def _reading(ci: list[float] | None, threshold: float, above: bool) -> str:
    if not ci:
        return "no data"
    low, high = ci
    if (low >= threshold) if above else (high <= threshold):
        return "supported"
    if (high < threshold) if above else (low > threshold):
        return "refuted"
    return "inconclusive"


EXPECTATIONS = {
    "A1": ("e2", "address_primary", "gold_in_top", "chosen", 0.95, True),
    "A2": ("e2", "content", "gold_in_top", "chosen", 0.85, True),
    "A3": ("e2", "ambiguous", "both_in_top", "flagged_both", 0.80, True),
    "A4_false_ambiguity": ("control", "pooled", None, "false_ambiguity", 0.05, False),
    "A4_harm": ("control", "pooled", None, "harm", 0.01, False),
}


def expectations(results: dict[str, Any], primary: int) -> dict[str, Any]:
    """A1-A4 read per split at the primary k (the registered reading is held_out's)."""
    found: dict[str, Any] = {}
    at = results.get(f"k{primary}", {})
    for name, (kind, qtype, cond, key, threshold, above) in EXPECTATIONS.items():
        for part, by_type in at.get(kind, {}).items():
            cell = by_type.get(qtype)
            if cell is None:
                continue
            cell = cell[cond] if cond else cell
            ci = cell.get("ci", {}).get(key)
            found.setdefault(name, {})[part] = {
                "value": cell.get(key),
                "ci": ci,
                "n": cell["n"],
                "reading": _reading(ci, threshold, above),
            }
    return found


def headline(metrics: dict[str, Any]) -> str:
    k = metrics["primary_k"]
    at = metrics["results"][f"k{k}"]
    parts = []
    for part in metrics["splits"]:
        e2 = at.get("e2", {}).get(part, {})

        def get(qtype: str, cond: str, key: str, e2: dict[str, Any] = e2) -> Any:
            return e2.get(qtype, {}).get(cond, {}).get(key)

        ctl = at.get("control", {}).get(part, {}).get("pooled", {})
        parts.append(
            f"{part} k={k}: address chosen={get('address_primary', 'gold_in_top', 'chosen')}"
            f" content chosen={get('content', 'gold_in_top', 'chosen')}"
            f" side={get('content', 'gold_in_top', 'side_correct')}"
            f" (top-1 {get('content', 'gold_in_top', 'base_chosen')})"
            f" ambiguous both={get('ambiguous', 'both_in_top', 'flagged_both')}"
            f" control false-amb={ctl.get('false_ambiguity')} harm={ctl.get('harm')}"
        )
    return "  ".join(parts)


def failures(
    queries: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    decisions: list[Decision],
    units: list[Unit],
    size: int,
) -> list[dict[str, Any]]:
    """Up to ``size`` of each failure kind, by address only (no specification text)."""
    kinds: dict[str, list[int]] = defaultdict(list)
    for i, (q, r) in enumerate(zip(queries, rows, strict=True)):
        if q["set"] == "e2" and q["type"] == "ambiguous":
            if r["both_in_top"] and not r["flagged_both"]:
                kinds["ambiguous_not_flagged"].append(i)
        elif q["set"] == "control":
            if r["false_ambiguity"] or r["harm"]:
                kinds["control_" + ("harm" if r["harm"] else "false_ambiguity")].append(i)
        elif r["gold_in_top"] and not r["chosen"]:
            kinds[f"{q['type']}_{'wrong' if r['wrong'] else 'unresolved'}"].append(i)
    out = []
    for kind, found in sorted(kinds.items()):
        for i in sorted(found, key=lambda i: _sha(str(queries[i]["qid"])))[:size]:
            q, d = queries[i], decisions[i]
            out.append(
                {
                    "kind": kind,
                    "qid": q["qid"],
                    "type": q["type"],
                    "stratum": q["stratum"],
                    "class": q["class"],
                    "gold": units[q["a"] if q["gold"] in ("a", None) else q["b"]]["id"],
                    "twin": units[q["b"] if q["gold"] in ("a", None) else q["a"]]["id"],
                    "decision": d["decision"],
                    "rule": d["rule"],
                    "addresses": d["addresses"],
                    "family": d["family"],
                    "fields": d.get("fields", []),
                    "diff_class": d.get("diff", {}).get("class"),
                }
            )
    return out


# ── Stage ───────────────────────────────────────────────────────────────────────────────────


def config() -> dict[str, Any]:
    params = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))
    found = {"resolver": params["resolver"], "census": params["census"], "pairs": params["pairs"]}
    return found | ({"resolver_b": params["resolver_b"]} if "resolver_b" in params else {})


def _e2_queries(path: Path, width: int, splits: Iterable[str]) -> list[dict[str, Any]]:
    keep = set(splits)
    return [
        {**q, "set": "e2"}
        for q in layout.read_jsonl(path)
        if q["tier"] == "primary" and q["W"] == width and q["split"] in keep
    ]


def retrieve(
    run_id: str, rc: dict[str, Any], cfg: dict[str, Any]
) -> tuple[list[Unit], list[dict[str, Any]], dict[str, np.ndarray], set[int]]:
    """E2's units, the E2 and control queries of the configured splits, and their BM25 top
    max(k) (design: retrieval, control)."""
    pc = cfg["pairs"]
    units = pairtest.pair_units(pc)
    summary = json.loads((layout.RESULTS / pairtest.PAIRS_ID / "pairs.json").read_text("utf-8"))
    if _sha("\n".join(u["id"] for u in units)) != summary["units_sha256"]:
        raise SystemExit(f"{run_id}: the units differ from those E2's queries were built on")
    queries = _e2_queries(
        layout.RESULTS / pairtest.PAIRS_ID / "queries.jsonl", rc["window"], rc["splits"]
    )
    taken = partnered(units, {**cfg["census"], "near": rc["near"]})
    control = control_queries(units, taken, rc["control"], rc["window"], 0)
    control = [q for q in control if q["split"] in set(rc["splits"])]
    queries = [{**q, "qid": n} for n, q in enumerate(queries + control)]
    run = pc["runs"][rc["retrieval"]]
    spec = pc["retrievers"][run["retriever"]]
    windows, owners = pairtest.chunk(
        units, run["units"], pairtest.tokenizer(pc["retrievers"][run["chunker"]]), **pc["chunk"]
    )
    scores = pairtest.best_window(
        pairtest.bm25_scores(windows, [q["text"] for q in queries], spec), owners, len(units)
    )
    ranked = pairtest.rank(
        scores,
        len(queries),
        np.array([q["a"] for q in queries]),
        np.array([q["b"] for q in queries]),
        max(rc["ks"]),
    )
    return units, queries, ranked, taken


def resolve_stage(run_id: str) -> None:
    """experiments/e3_resolver.yaml: retrieve, resolve, measure."""
    cfg = config()
    rc, pc = cfg["resolver"], cfg["pairs"]
    units, queries, ranked, taken = retrieve(run_id, rc, cfg)
    ks = sorted(rc["ks"])
    pairs = Pairs(rc["near"])
    where = {u["id"]: u for u in units}
    out = layout.RESULTS / run_id
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    with (out / "decisions.jsonl").open("w", encoding="utf-8") as handle:
        for k in ks:
            decisions, rows = [], []
            for i, q in enumerate(queries):
                top = [int(x) for x in ranked["top"][i, :k]]
                d = resolve_e3(q["text"], [units[t] for t in top], rc["near"], pairs)
                decisions.append(d)
                rows.append(outcome(q, d, top, units, where))
                handle.write(json.dumps({"k": k, **d, **rows[-1]}, sort_keys=True) + "\n")
            results[f"k{k}"] = measure(queries, rows, pc["bootstrap"])
            if k == rc["primary_k"]:
                sample = failures(queries, rows, decisions, units, rc["failures"])
    metrics = {
        "experiment": run_id,
        "retrieval": rc["retrieval"],
        "near": rc["near"],
        "ks": ks,
        "primary_k": rc["primary_k"],
        "splits": rc["splits"],
        "units": len(units),
        "queries": dict(
            sorted(Counter(f"{q['set']}/{q['split']}/{q['type']}" for q in queries).items())
        ),
        "control": {"partnered_units": len(taken), "eligible_size": rc["control"]},
        "results": results,
    }
    metrics["expectations"] = expectations(results, rc["primary_k"])
    layout.write_json(out / "metrics.json", metrics)
    with (out / "failures_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(f, sort_keys=True) + "\n" for f in sample)
    print(f"{run_id}: {headline(metrics)}")


# ── E3b: families over all of the top k, content classes (experiments/e3b_resolver.yaml) ───

RESOLVER_B_ID = "e3b_resolver"


def content_class(unit: Unit) -> str:
    """The unit's content class: its masked token sequence (E1's normalisation), hashed."""
    return _sha("\x1f".join(census.sequence(unit, True)))


def _quoted(asked: list[tuple[str, str, int, int]], start: int, end: int, texts: list[str]) -> bool:
    """A mention is quoted content if it, with up to two query tokens on each side (at least
    one), occurs as a contiguous token sequence in some candidate's text."""
    inside = [i for i, t in enumerate(asked) if t[2] < end and t[3] > start]
    if not inside:
        return False
    lo, hi = max(inside[0] - 2, 0), min(inside[-1] + 3, len(asked))
    if lo == inside[0] and hi == inside[-1] + 1:
        return False
    needle = " " + " ".join(t[0] for t in asked[lo:hi]) + " "
    return any(needle in text for text in texts)


def constraints(query: str, candidates: list[Unit]) -> tuple[list[int], dict[str, Any]]:
    """Step (2): the candidates (positions) the query's address mentions leave, and a record
    of what was parsed, applied, unmatched and quoted."""
    asked = census.tokenize(query)
    texts = [" " + " ".join(census.sequence(c, False)) + " " for c in candidates]
    kept: dict[str, set[str]] = defaultdict(set)
    record: dict[str, Any] = {"parsed": [], "applied": [], "unmatched": [], "quoted": []}
    for field, pattern in PATTERNS:
        for match in pattern.finditer(query):
            value = next(g for g in match.groups() if g is not None)
            record["parsed"].append([field, value])
            if _quoted(asked, match.start(), match.end(), texts):
                record["quoted"].append([field, value])
            else:
                kept[field].add(value)
    left = list(range(len(candidates)))
    for field in FIELDS:
        if not kept[field]:
            continue
        found = [i for i in left if any(matches(candidates[i], field, v) for v in kept[field])]
        if found:
            left = found
            record["applied"].append(field)
        else:
            record["unmatched"].append(field)
    return left, record


def resolve(
    query: str, candidates: list[Unit], near: float = 0.90, pairs: Pairs | None = None
) -> Decision:
    """The resolver (experiments/e3b_resolver.yaml, design: resolve). ``candidates``: the
    retrieved units in rank order (id, spec, version, release, clause, text, tokens). Pure:
    the same query and candidates give the same decision."""
    if not candidates:
        return {
            "decision": "none",
            "chosen": [],
            "classes": [],
            "rule": "none",
            "constraints": {"parsed": [], "applied": [], "unmatched": [], "quoted": []},
        }
    pairs = pairs or Pairs(near)
    groups = families(candidates, near, pairs)
    family_of = {i: n for n, group in enumerate(groups) for i in group}
    left, record = constraints(query, candidates)
    allowed = set(left)
    asked = _bigrams([t[0] for t in census.tokenize(query)])
    losing: set[str] = set()  # content classes inconsistent with the query
    phrases: set[str] = set()  # the query's bigrams that tell members of some family apart
    for group in groups:
        reps: dict[str, int] = {}
        for i in group:
            if i in allowed:
                reps.setdefault(pairs.klass(candidates[i]), i)
        names = list(reps)
        for x in range(len(names)):
            for y in range(x + 1, len(names)):
                mine, theirs, _ = pairs.diff(candidates[reps[names[x]]], candidates[reps[names[y]]])
                one, two = asked & mine, asked & theirs
                phrases |= one | two
                if one and not two:
                    losing.add(names[y])
                elif two and not one:
                    losing.add(names[x])
    if phrases:  # keep the candidates whose text holds the most of those phrases
        cover = {i: len(phrases & pairs.grams(candidates[i])) for i in left}
        most = max(cover.values())
        left = [i for i in left if cover[i] == most]
    consistent = [i for i in left if pairs.klass(candidates[i]) not in losing] or left
    record["phrases"] = sorted(phrases)[:10]
    best = consistent[0]
    mine_family = [i for i in consistent if family_of[i] == family_of[best]]
    classes: dict[str, list[int]] = {}
    for i in mine_family:
        classes.setdefault(pairs.klass(candidates[i]), []).append(i)
    listed = [
        {"class": name[:12], "addresses": [candidates[i]["id"] for i in members]}
        for name, members in classes.items()
    ]
    rule = "+".join(record["applied"] + (["phrase"] if phrases else [])) or "rank"
    out: dict[str, Any] = {
        "classes": listed,
        "constraints": record,
        "rule": rule,
        "family": len(groups[family_of[best]]),
    }
    if len(classes) == 1:
        return {**out, "decision": "single", "chosen": [candidates[best]["id"]]}
    reps_list = [candidates[members[0]] for members in classes.values()]
    return {
        **out,
        "decision": "ambiguous",
        "chosen": [u["id"] for u in reps_list],
        "diff": classify(reps_list, pairs),
    }


CUE_FIELDS = {"release": ["release"], "version": ["spec", "version"], "clause": ["spec", "clause"]}


def outcome_b(
    q: dict[str, Any], d: Decision, top: list[int], units: list[Unit], where: dict[str, Unit]
) -> dict[str, Any]:
    """One query's record under E3b's scoring (design: scoring)."""
    a, b = units[q["a"]], units[q["b"]]
    top_units = [units[t] for t in top]
    in_top = {content_class(u) for u in top_units}
    answer_classes = {content_class(where[entry["addresses"][0]]) for entry in d.get("classes", [])}
    single = d["decision"] == "single"
    chosen: Unit = where[d["chosen"][0]] if single else {}
    first = top_units[0] if top_units else None
    row: dict[str, Any] = {
        "qid": q["qid"],
        "pair": q["pair"],
        "decision": d["decision"],
        "rule": d["rule"],
        "n_classes": len(d.get("classes", [])),
    }
    if q["set"] == "e2" and q["type"] == "ambiguous":
        ca, cb = content_class(a), content_class(b)
        row |= {
            "both_classes_in_top": ca in in_top and cb in in_top,
            "contains_both": d["decision"] == "ambiguous" and {ca, cb} <= answer_classes,
            "single_member_class": single and content_class(chosen) in (ca, cb),
            "single_other": single and content_class(chosen) not in (ca, cb),
            "none": d["decision"] == "none",
        }
        return row
    gold = a if q["gold"] == "a" else b
    gc = content_class(gold)
    cue = q.get("cue") or q["type"].removeprefix("address_")
    fields = CUE_FIELDS.get(cue, [])
    row |= {
        "gold_in_top": gold["id"] in [u["id"] for u in top_units],
        "class_in_top": gc in in_top,
        "address_correct": single and chosen["id"] == gold["id"],
        "content_correct": single and content_class(chosen) == gc,
        "cue_correct": single
        and content_class(chosen) == gc
        and all(str(chosen[f]) == str(gold[f]) for f in fields),
        "unresolved": not single,
        "contains_gold_class": d["decision"] == "ambiguous" and gc in answer_classes,
        "twin_excluded": gc in answer_classes
        and content_class(b if gold is a else a) not in answer_classes,
        "base_address_correct": first is not None and first["id"] == gold["id"],
        "base_content_correct": first is not None and content_class(first) == gc,
    }
    if q["set"] == "control":
        row |= {
            "false_ambiguity": d["decision"] == "ambiguous",
            "harm": row["base_address_correct"] and single and content_class(chosen) != gc,
            "lost": row["base_address_correct"] and not row["content_correct"],
        }
    return row


B_GOLD = [
    "twin_excluded",
    "address_correct",
    "content_correct",
    "cue_correct",
    "unresolved",
    "contains_gold_class",
    "base_address_correct",
    "base_content_correct",
    "gold_in_top",
    "class_in_top",
]
B_AMBIG = ["contains_both", "single_member_class", "single_other", "none", "both_classes_in_top"]
B_CONTROL = ["false_ambiguity", "harm", "lost", *B_GOLD]
B_HEADS = {
    "address_correct",
    "content_correct",
    "cue_correct",
    "base_address_correct",
    "base_content_correct",
    "contains_both",
    "false_ambiguity",
    "harm",
}


def _block_b(
    rows: list[dict[str, Any]], keys: list[str], boot: dict[str, Any] | None
) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows), "pairs": len({r["pair"] for r in rows})}
    for key in keys:
        out[key] = _share(sum(bool(r[key]) for r in rows), len(rows))
    if boot is not None and rows:
        out["ci"] = {key: _ci(rows, key, boot) for key in sorted(B_HEADS & set(keys))}
    out["rules"] = dict(sorted(Counter(r["rule"] for r in rows).items()))
    out["classes"] = dict(sorted(Counter(str(r["n_classes"]) for r in rows).items()))
    return out


def measure_b(
    queries: list[dict[str, Any]], rows: list[dict[str, Any]], boot: dict[str, Any]
) -> dict[str, Any]:
    cells: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, q in enumerate(queries):
        cells[(q["set"], q["split"], q["type"])].append(i)
    out: dict[str, Any] = {}
    for (kind, part, qtype), members in sorted(cells.items()):
        picked = [rows[i] for i in members]

        def where(key: str, picked: list[dict[str, Any]] = picked) -> list[dict[str, Any]]:
            return [r for r in picked if r[key]]

        if kind == "control":
            entry = _block_b(picked, B_CONTROL, boot)
            entry["top1_gold"] = _block_b(where("base_address_correct"), B_CONTROL, None)
        elif qtype == "ambiguous":
            entry = {
                "overall": _block_b(picked, B_AMBIG, boot),
                "both_classes_in_top": _block_b(where("both_classes_in_top"), B_AMBIG, boot),
            }
        else:
            entry = {
                "overall": _block_b(picked, B_GOLD, boot),
                "gold_in_top": _block_b(where("gold_in_top"), B_GOLD, boot),
                "class_in_top": _block_b(where("class_in_top"), B_GOLD, boot),
            }
            for key in ("stratum", "class"):
                groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for i in members:
                    if rows[i]["gold_in_top"]:
                        groups[str(queries[i][key])].append(rows[i])
                entry[f"by_{key}"] = {
                    name: _block_b(found, B_GOLD, None) for name, found in sorted(groups.items())
                }
        out.setdefault(kind, {}).setdefault(part, {})[qtype] = entry
    for part, by_type in out.get("control", {}).items():
        pooled = [
            rows[i] for (k, p, _), m in cells.items() if k == "control" and p == part for i in m
        ]
        by_type["pooled"] = _block_b(pooled, B_CONTROL, boot)
        by_type["pooled"]["top1_gold"] = _block_b(
            [r for r in pooled if r["base_address_correct"]], B_CONTROL, None
        )
    return out


EXPECTATIONS_B = {
    "B1": ("e2", "address_primary", "gold_in_top", "address_correct", 0.90, True),
    "B2": ("e2", "content", "class_in_top", "content_correct", 0.85, True),
    "B3": ("e2", "ambiguous", "both_classes_in_top", "contains_both", 0.80, True),
    "B4_false_ambiguity": ("control", "pooled", None, "false_ambiguity", 0.05, False),
    "B4_harm": ("control", "pooled", None, "harm", 0.01, False),
}


def headline_b(metrics: dict[str, Any]) -> str:
    k = metrics["primary_k"]
    at = metrics["results"][f"k{k}"]
    parts = []
    for part in metrics["splits"]:
        e2 = at.get("e2", {}).get(part, {})

        def get(qtype: str, cond: str, key: str, e2: dict[str, Any] = e2) -> Any:
            return e2.get(qtype, {}).get(cond, {}).get(key)

        ctl = at.get("control", {}).get(part, {}).get("pooled", {})
        parts.append(
            f"{part} k={k}: address={get('address_primary', 'gold_in_top', 'address_correct')}"
            f" content={get('content', 'class_in_top', 'content_correct')}"
            f" (top-1 {get('content', 'class_in_top', 'base_content_correct')})"
            f" ambiguous both={get('ambiguous', 'both_classes_in_top', 'contains_both')}"
            f" control false-amb={ctl.get('false_ambiguity')} harm={ctl.get('harm')}"
        )
    return "  ".join(parts)


def failures_b(
    queries: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    decisions: list[Decision],
    units: list[Unit],
    size: int,
) -> list[dict[str, Any]]:
    """Up to ``size`` of each failure kind, by address and class only (no text)."""
    kinds: dict[str, list[int]] = defaultdict(list)
    for i, (q, r) in enumerate(zip(queries, rows, strict=True)):
        if q["set"] == "e2" and q["type"] == "ambiguous":
            if r["both_classes_in_top"] and not r["contains_both"]:
                kinds["ambiguous_missing_class"].append(i)
        elif q["set"] == "control":
            if r["false_ambiguity"] or r["harm"]:
                kinds["control_" + ("harm" if r["harm"] else "false_ambiguity")].append(i)
        elif q["type"] == "content" and r["class_in_top"] and not r["content_correct"]:
            kinds["content_" + ("unresolved" if r["unresolved"] else "wrong")].append(i)
        elif q["type"].startswith("address") and r["gold_in_top"] and not r["address_correct"]:
            kinds[f"{q['type']}_" + ("unresolved" if r["unresolved"] else "wrong")].append(i)
    out = []
    for kind, found in sorted(kinds.items()):
        for i in sorted(found, key=lambda i: _sha(str(queries[i]["qid"])))[:size]:
            q, d = queries[i], decisions[i]
            gold = units[q["a"] if q["gold"] in ("a", None) else q["b"]]
            twin = units[q["b"] if q["gold"] in ("a", None) else q["a"]]
            out.append(
                {
                    "kind": kind,
                    "qid": q["qid"],
                    "type": q["type"],
                    "stratum": q["stratum"],
                    "class": q["class"],
                    "gold": gold["id"],
                    "twin": twin["id"],
                    "decision": d["decision"],
                    "rule": d["rule"],
                    "chosen": d["chosen"],
                    "classes": [c["addresses"] for c in d.get("classes", [])],
                    "family": d.get("family"),
                    "constraints": d.get("constraints"),
                    "diff_class": d.get("diff", {}).get("class"),
                }
            )
    return out


def resolve_b_stage(run_id: str) -> None:
    """experiments/e3b_resolver.yaml: retrieve, resolve, measure (both scorings)."""
    cfg = config()
    rc, pc = cfg["resolver_b"], cfg["pairs"]
    units, queries, ranked, taken = retrieve(run_id, rc, cfg)
    ks = sorted(rc["ks"])
    pairs = Pairs(rc["near"])
    where = {u["id"]: u for u in units}
    out = layout.RESULTS / run_id
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    sample: list[dict[str, Any]] = []
    with (out / "decisions.jsonl").open("w", encoding="utf-8") as handle:
        for k in ks:
            decisions, rows = [], []
            for i, q in enumerate(queries):
                top = [int(x) for x in ranked["top"][i, :k]]
                d = resolve(q["text"], [units[t] for t in top], rc["near"], pairs)
                decisions.append(d)
                rows.append(outcome_b(q, d, top, units, where))
                handle.write(json.dumps({"k": k, **d, **rows[-1]}, sort_keys=True) + "\n")
            results[f"k{k}"] = measure_b(queries, rows, pc["bootstrap"])
            if k == rc["primary_k"]:
                sample = failures_b(queries, rows, decisions, units, rc["failures"])
    metrics: dict[str, Any] = {
        "experiment": run_id,
        "retrieval": rc["retrieval"],
        "near": rc["near"],
        "ks": ks,
        "primary_k": rc["primary_k"],
        "splits": rc["splits"],
        "units": len(units),
        "queries": dict(
            sorted(Counter(f"{q['set']}/{q['split']}/{q['type']}" for q in queries).items())
        ),
        "control": {"partnered_units": len(taken), "eligible_size": rc["control"]},
        "results": results,
    }
    found: dict[str, Any] = {}
    at = results.get(f"k{rc['primary_k']}", {})
    for name, (kind, qtype, cond, key, threshold, above) in EXPECTATIONS_B.items():
        for part, by_type in at.get(kind, {}).items():
            cell = by_type.get(qtype)
            if cell is None:
                continue
            cell = cell[cond] if cond else cell
            ci = cell.get("ci", {}).get(key)
            found.setdefault(name, {})[part] = {
                "value": cell.get(key),
                "ci": ci,
                "n": cell["n"],
                "reading": _reading(ci, threshold, above),
            }
    metrics["expectations"] = found
    layout.write_json(out / "metrics.json", metrics)
    with (out / "failures_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(f, sort_keys=True) + "\n" for f in sample)
    print(f"{run_id}: {headline_b(metrics)}")
