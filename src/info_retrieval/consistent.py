"""E3c: the resolver scored against the consistent set C(q) - every unit the query is true of
(its window verbatim, its address constraints), collapsed by content class. Rules in
experiments/e3c_resolver.yaml (registered before the first run).
"""

import hashlib
import json
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import yaml

from info_retrieval import census, layout, pairtest, resolver

Unit = dict[str, Any]
RESOLVER_C_ID = "e3c_resolver"


def config() -> dict[str, Any]:
    params = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))
    return {k: params[k] for k in ("resolver_c", "census", "pairs")}


def _flat(tokens: list[str]) -> str:
    return " " + " ".join(tokens) + " "


def cue_form(q: dict[str, Any]) -> str | None:
    if not q["type"].startswith("address"):
        return None
    return str(q.get("cue") or q["type"].removeprefix("address_"))


def gold_of(q: dict[str, Any], units: list[Unit]) -> Unit:
    found: Unit = units[q["b"] if q["gold"] == "b" else q["a"]]
    return found


def window(q: dict[str, Any], units: list[Unit]) -> str:
    """The query's content window: its text, or for an address query its text after the cue."""
    form = cue_form(q)
    if form is None:
        return str(q["text"])
    prefix = pairtest.cue(gold_of(q, units), form) + " "
    if not q["text"].startswith(prefix):
        raise ValueError(f"query {q['qid']}: does not start with its cue")
    return str(q["text"][len(prefix) :])


class Index:
    """Units' unmasked token sequences, and which units hold each token."""

    def __init__(self, units: list[Unit]) -> None:
        self.units = units
        self.text = [_flat(census.sequence(u, False)) for u in units]
        self.holding: dict[str, set[int]] = defaultdict(set)
        for i, u in enumerate(units):
            for t in set(census.sequence(u, False)):
                self.holding[t].add(i)

    def containing(self, text: str) -> set[int]:
        """Units whose token sequence contains ``text``'s tokens contiguously."""
        tokens = [t[0] for t in census.tokenize(text)]
        if not tokens:
            return set()
        rarest = min(set(tokens), key=lambda t: len(self.holding.get(t, ())))
        needle = _flat(tokens)
        return {i for i in self.holding.get(rarest, ()) if needle in self.text[i]}


def consistent(q: dict[str, Any], units: list[Unit], index: Index) -> set[int]:
    """C(q) (design: consistent_set)."""
    found = index.containing(window(q, units))
    form = cue_form(q)
    if form is None:
        return found
    gold = gold_of(q, units)
    fields = resolver.CUE_FIELDS[form]
    return {i for i in found if all(str(units[i][f]) == str(gold[f]) for f in fields)}


def contiguous(q: dict[str, Any], units: list[Unit], index: Index) -> bool:
    """The window occurs contiguously in both members of the query's pair."""
    tokens = _flat([t[0] for t in census.tokenize(window(q, units))])
    return tokens in index.text[q["a"]] and tokens in index.text[q["b"]]


def score(
    q: dict[str, Any],
    d: dict[str, Any],
    top: list[int],
    where: dict[str, int],
    members: set[int],
    keys: list[str],
) -> dict[str, Any]:
    """One query's record against C(q) (design: scoring). ``keys``: each unit's class."""
    classes = {keys[i] for i in members}
    single = d["decision"] == "single"
    chosen = where[d["chosen"][0]] if single else None
    if single:
        shown = {keys[chosen]}  # type: ignore[index]
    else:
        shown = {keys[where[c["addresses"][0]]] for c in d.get("classes", [])}
    address = cue_form(q) is not None
    if single:
        exact = len(classes) == 1 and (chosen in members if address else shown == classes)
    else:
        exact = d["decision"] == "ambiguous" and shown == classes
    first = top[0] if top else None
    base = (
        first is not None
        and len(classes) == 1
        and (first in members if address else keys[first] in classes)
    )
    size = len(classes)
    row = {
        "qid": q["qid"],
        "pair": q["pair"],
        "rule": d["rule"],
        "exact": exact,
        "precision": len(shown & classes) / len(shown) if shown else 0.0,
        "recall": len(shown & classes) / len(classes),
        "over": bool(shown - classes),
        "under": bool(classes - shown),
        "ceiling": classes <= {keys[t] for t in top},
        "base_exact": base,
        "ambiguous": d["decision"] == "ambiguous",
        "size": "1" if size == 1 else "2" if size == 2 else "3+",
        "units_in_set": len(members),
    }
    if q["set"] == "control":
        row["false_ambiguity"] = row["ambiguous"] and size == 1
        row["harm"] = base and single and not exact
    return row


def _bootstrap(rows: list[dict[str, Any]], key: str, boot: dict[str, Any]) -> list[float] | None:
    """95% percentile interval of the mean of ``key`` over pairs (clusters)."""
    by: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by[r["pair"]].append(float(r[key]))
    if not by:
        return None
    names = sorted(by)
    rng = np.random.default_rng([boot["seed"], len(names)])
    idx = rng.integers(0, len(names), size=(boot["samples"], len(names)))
    sums = np.array([sum(by[p]) for p in names])
    counts = np.array([len(by[p]) for p in names], dtype=float)
    found = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return [round(float(x), 4) for x in np.percentile(found, [2.5, 97.5])]


KEYS = ["exact", "precision", "recall", "over", "under", "base_exact", "ambiguous"]
CONTROL_KEYS = [*KEYS, "false_ambiguity", "harm"]
HEADS = {"exact", "recall", "base_exact", "false_ambiguity", "harm"}


def block(
    rows: list[dict[str, Any]], keys: list[str], boot: dict[str, Any] | None
) -> dict[str, Any]:
    n = len(rows)
    out: dict[str, Any] = {"n": n, "pairs": len({r["pair"] for r in rows})}
    for key in keys:
        out[key] = round(sum(float(r[key]) for r in rows) / n, 4) if n else None
    out["sizes"] = dict(sorted(Counter(r["size"] for r in rows).items()))
    out["rules"] = dict(sorted(Counter(r["rule"] for r in rows).items()))
    if boot is not None and n:
        out["ci"] = {k: _bootstrap(rows, k, boot) for k in sorted(HEADS & set(keys))}
    return out


def measure(
    queries: list[dict[str, Any]], rows: list[dict[str, Any] | None], boot: dict[str, Any]
) -> dict[str, Any]:
    cells: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, q in enumerate(queries):
        cells[(q["set"], q["split"], q["type"])].append(i)
    out: dict[str, Any] = {}
    for (kind, part, qtype), members in sorted(cells.items()):
        found = [rows[i] for i in members]
        kept = [r for r in found if r is not None]
        keys = CONTROL_KEYS if kind == "control" else KEYS
        entry: dict[str, Any] = {
            "queries": len(members),
            "empty_set": len(members) - len(kept),
            "ceiling_share": round(sum(r["ceiling"] for r in kept) / len(kept), 4)
            if kept
            else None,
            "overall": block(kept, keys, None),
            "ceiling": block([r for r in kept if r["ceiling"]], keys, boot),
        }
        if kind == "e2":
            for flag in ("contiguous", "not_contiguous"):
                want = flag == "contiguous"
                picked = [
                    r
                    for i, r in zip(members, found, strict=True)
                    if r is not None and r["ceiling"] and queries[i]["contiguous"] == want
                ]
                entry[f"ceiling_{flag}"] = block(picked, keys, boot if want else None)
            for field in ("stratum", "class"):
                groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for i, r in zip(members, found, strict=True):
                    if r is not None and r["ceiling"]:
                        groups[str(queries[i][field])].append(r)
                entry[f"by_{field}"] = {k: block(v, keys, None) for k, v in sorted(groups.items())}
        out.setdefault(kind, {}).setdefault(part, {})[qtype] = entry
    for part, by_type in out.get("control", {}).items():
        pooled = [
            rows[i]
            for (k, p, _), m in cells.items()
            if k == "control" and p == part
            for i in m
            if rows[i] is not None
        ]
        kept = [r for r in pooled if r is not None]
        by_type["pooled"] = {
            "overall": block(kept, CONTROL_KEYS, None),
            "ceiling": block([r for r in kept if r["ceiling"]], CONTROL_KEYS, boot),
        }
    return out


EXPECTATIONS = {
    "C1_address": ("e2", "address_primary", "ceiling", "exact", 0.80, True),
    "C1_content": ("e2", "content", "ceiling", "exact", 0.75, True),
    "C1_ambiguous": ("e2", "ambiguous", "ceiling_contiguous", "exact", 0.75, True),
    "C2_address": ("e2", "address_primary", "ceiling", "recall", 0.90, True),
    "C2_content": ("e2", "content", "ceiling", "recall", 0.90, True),
    "C2_ambiguous": ("e2", "ambiguous", "ceiling_contiguous", "recall", 0.90, True),
    "C3_false_ambiguity": ("control", "pooled", "ceiling", "false_ambiguity", 0.05, False),
    "C3_harm": ("control", "pooled", "ceiling", "harm", 0.01, False),
}


def expectations(at: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for name, (kind, qtype, cond, key, threshold, above) in EXPECTATIONS.items():
        for part, by_type in at.get(kind, {}).items():
            cell = by_type.get(qtype, {}).get(cond)
            if not cell or not cell.get("n"):
                continue
            ci = cell.get("ci", {}).get(key)
            found.setdefault(name, {})[part] = {
                "value": cell.get(key),
                "ci": ci,
                "n": cell["n"],
                "reading": resolver._reading(ci, threshold, above),
            }
    return found


def headline(metrics: dict[str, Any]) -> str:
    at = metrics["results"][metrics["variants"][-1]][f"k{metrics['primary_k']}"]
    parts = []
    for part in metrics["splits"]:
        e2 = at.get("e2", {}).get(part, {})

        def get(qtype: str, cond: str, e2: dict[str, Any] = e2) -> Any:
            return e2.get(qtype, {}).get(cond, {}).get("exact")

        ctl = at.get("control", {}).get(part, {}).get("pooled", {}).get("ceiling", {})
        parts.append(
            f"{part} k={metrics['primary_k']} ({metrics['variants'][-1]}):"
            f" address={get('address_primary', 'ceiling')} content={get('content', 'ceiling')}"
            f" ambiguous={get('ambiguous', 'ceiling_contiguous')}"
            f" control false-amb={ctl.get('false_ambiguity')} harm={ctl.get('harm')}"
        )
    return "  ".join(parts)


def failures(
    queries: list[dict[str, Any]],
    rows: list[dict[str, Any] | None],
    decisions: list[dict[str, Any]],
    units: list[Unit],
    size: int,
) -> list[dict[str, Any]]:
    """Up to ``size`` misses per query type under the ceiling, by address only."""
    kinds: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        if r is not None and r["ceiling"] and not r["exact"]:
            kinds[f"{queries[i]['set']}_{queries[i]['type']}"].append(i)
    out = []
    for kind, found in sorted(kinds.items()):
        order = sorted(found, key=lambda i: hashlib.sha256(str(i).encode()).hexdigest())
        for i in order[:size]:
            q, d, r = queries[i], decisions[i], rows[i]
            assert r is not None
            out.append(
                {
                    "kind": kind,
                    "qid": q["qid"],
                    "stratum": q["stratum"],
                    "class": q["class"],
                    "gold": gold_of(q, units)["id"] if q["gold"] else units[q["a"]]["id"],
                    "twin": units[q["b"]]["id"] if q["gold"] != "b" else units[q["a"]]["id"],
                    "decision": d["decision"],
                    "rule": d["rule"],
                    "chosen": d["chosen"],
                    "classes_shown": len(d.get("classes", [])),
                    "classes_in_set": r["size"],
                    "units_in_set": r["units_in_set"],
                    "over": r["over"],
                    "under": r["under"],
                    "contiguous": q.get("contiguous"),
                }
            )
    return out


VARIANTS = {"e3b": resolver.resolve}


def resolve_c_stage(run_id: str) -> None:
    """experiments/e3c_resolver.yaml: retrieve, compute C(q), resolve, score."""
    cfg = config()
    rc, pc = cfg["resolver_c"], cfg["pairs"]
    units, queries, ranked, _ = resolver.retrieve(run_id, rc, cfg)
    index = Index(units)
    keys = [resolver.content_class(u) for u in units]
    where = {u["id"]: i for i, u in enumerate(units)}
    sets: list[set[int]] = []
    for q in queries:
        sets.append(consistent(q, units, index))
        q["contiguous"] = contiguous(q, units, index) if q["set"] == "e2" else True
    ks = sorted(rc["ks"])
    out = layout.RESULTS / run_id
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    sample: list[dict[str, Any]] = []
    with (out / "decisions.jsonl").open("w", encoding="utf-8") as handle:
        for name in rc["variants"]:
            resolve = VARIANTS[name]
            pairs = resolver.Pairs(rc["near"])
            for k in ks:
                decisions, rows = [], []
                for i, q in enumerate(queries):
                    top = [int(x) for x in ranked["top"][i, :k]]
                    d = resolve(q["text"], [units[t] for t in top], rc["near"], pairs)
                    decisions.append(d)
                    row = score(q, d, top, where, sets[i], keys) if sets[i] else None
                    rows.append(row)
                    record = {"variant": name, "k": k, **d, **(row or {"empty_set": True})}
                    handle.write(json.dumps(record, sort_keys=True) + "\n")
                results.setdefault(name, {})[f"k{k}"] = measure(queries, rows, pc["bootstrap"])
                if name == rc["variants"][-1] and k == rc["primary_k"]:
                    sample = failures(queries, rows, decisions, units, rc["failures"])
    final = rc["variants"][-1]
    metrics = {
        "experiment": run_id,
        "retrieval": rc["retrieval"],
        "ks": ks,
        "primary_k": rc["primary_k"],
        "splits": rc["splits"],
        "variants": rc["variants"],
        "units": len(units),
        "queries": dict(
            sorted(Counter(f"{q['set']}/{q['split']}/{q['type']}" for q in queries).items())
        ),
        "empty_sets": sum(not s for s in sets),
        "results": results,
        "expectations": expectations(results[final][f"k{rc['primary_k']}"]),
    }
    layout.write_json(out / "metrics.json", metrics)
    with (out / "failures_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(f, sort_keys=True) + "\n" for f in sample)
    print(f"{run_id}: {headline(metrics)}")
