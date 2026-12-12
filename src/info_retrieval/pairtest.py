"""E2 pair test: given a query about one member of a near-identical pair, is it ranked above
its twin? Rules in experiments/e2_pair_test.yaml (registered before the first run).

``build`` turns E1's pairs into queries (mechanically, verbatim windows of the specification
text); ``rank`` scores every query against every unit (BM25, dense or a fusion of rankings);
``measure`` turns the ranks of the two members into the registered measures.
"""

import difflib
import hashlib
import json
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import bm25s
import numpy as np
import Stemmer
import yaml

from info_retrieval import census, layout

Unit = dict[str, Any]
Query = dict[str, Any]
TIERS = ["primary", "strict_only", "registered_only"]
STRATA = [
    "RELEASE_aligned",
    "RELEASE_moved_sibling",
    "RELEASE_moved_renumbered",
    "SPEC",
    "SCOPE",
]
CLASSES = ["number", "modal", "identifier"]
CUES = ["release", "version", "clause"]
PRIMARY_CUE = {"SCOPE": "clause"}  # every other stratum: version
TYPES = ["content", "address_release", "address_version", "address_clause", "address_primary"]


# ── Corpus ──────────────────────────────────────────────────────────────────────────────────


def corpus(clauses: list[dict[str, Any]], min_tokens: int) -> list[Unit]:
    """E1's in-scope clause units, in address order, each with its clause title."""
    titles = {c["_id"]: c["title"] for c in clauses}
    found, _ = census.units(clauses, [], min_tokens)
    for unit in found:
        unit["title"] = titles[unit["id"]]
        unit["clause"] = unit["id"].split("#", 1)[1].split("~")[0]
    return sorted(found, key=lambda u: u["id"])


def header(unit: Unit) -> str:
    return (
        f"TS {unit['spec']} version {unit['version']} (Release {unit['release']})"
        f" clause {unit['clause']} {unit['title']}"
    )


def texts(units: list[Unit], variant: str) -> list[str]:
    """The indexed text of each unit: ``plain`` or ``addressed`` (header line, then text)."""
    if variant == "plain":
        return [u["text"] for u in units]
    if variant == "addressed":
        return [f"{header(u)}\n{u['text']}" for u in units]
    raise ValueError(f"unknown unit variant {variant!r}")


def cue(unit: Unit, form: str) -> str:
    if form == "release":
        return f"Release {unit['release']}"
    if form == "version":
        return f"TS {unit['spec']} version {unit['version']}"
    return f"TS {unit['spec']} clause {unit['clause']}"


# ── Pairs ───────────────────────────────────────────────────────────────────────────────────


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def groups(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Each address in ``pairs`` -> its connected component's smallest address."""
    parent: dict[str, str] = {}

    def root(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        ra, rb = root(a), root(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    return {x: root(x) for x in parent}


def split(group: str) -> str:
    return "dev" if _sha(group)[0] in "01234567" else "held_out"


def _opcodes(a: Unit, b: Unit) -> list[tuple[str, int, int, int, int]]:
    sa, sb = census.sequence(a, True), census.sequence(b, True)
    return list(difflib.SequenceMatcher(None, sa, sb, autojunk=False).get_opcodes())


def _klass(token: tuple[str, str, int, int]) -> str:
    return census._class(token)


def substantive(
    a: Unit, b: Unit, ops: list[tuple[str, int, int, int, int]], tier: str
) -> tuple[tuple[int, int, int, int], str] | None:
    """The first opcode that qualifies for the tier, and the class of the difference."""
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            continue
        one = [(a["tokens"][k][0], _klass(a["tokens"][k])) for k in range(i1, i2)]
        two = [(b["tokens"][k][0], _klass(b["tokens"][k])) for k in range(j1, j2)]
        if tier == "primary":
            if any(t == "not" for t, _ in one) != any(t == "not" for t, _ in two):
                return (i1, i2, j1, j2), "modal"
            for x, y in zip(one, two, strict=False):
                if x[1] == y[1] and x[1] in census.SUBSTITUTED and x[0] != y[0]:
                    return (i1, i2, j1, j2), _name(x[1])
            continue
        if tier == "strict_only":
            kinds, wanted = [k for _, k in one + two], census.SUBSTITUTED
        else:  # registered_only: E1's own classes
            kinds = [t[1] for t in a["tokens"][i1:i2] + b["tokens"][j1:j2]]
            wanted = census.HARMFUL
        for kind in kinds:
            if kind in wanted:
                return (i1, i2, j1, j2), _name(kind)
    return None


def _name(kind: str) -> str:
    return {"NUMBER": "number", "MODAL": "modal"}.get(kind, "identifier")


def stratum(
    a: Unit, b: Unit, axis: str, sim: float, where: dict[tuple[str, str, str], Unit]
) -> str:
    """The pair's axis; RELEASE_moved split into sibling and renumbered as in E1's robustness."""
    if axis != "RELEASE_moved":
        return axis
    for x, y in ((a, b), (b, a)):
        twin = where.get((x["spec"], y["version"], x["clause"]))
        if twin is not None and _sim(x, twin) >= sim:
            return "RELEASE_moved_sibling"
    return "RELEASE_moved_renumbered"


def _sim(a: Unit, b: Unit) -> float:
    sa, sb = census.sequence(a, True), census.sequence(b, True)
    matched = sum(
        m.size for m in difflib.SequenceMatcher(None, sa, sb, autojunk=False).get_matching_blocks()
    )
    return round(2 * matched / max(len(sa) + len(sb), 1), 4)


def tier_of(row: dict[str, Any], a: Unit, b: Unit) -> str:
    if row["minimal"]:
        return "primary"
    return "strict_only" if census.compare(a, b, True).get("strict") else "registered_only"


# ── Queries ─────────────────────────────────────────────────────────────────────────────────


def _span_text(unit: Unit, start: int, end: int) -> str:
    """The unit's text from token ``start`` to token ``end - 1``, whitespace collapsed."""
    tokens = unit["tokens"]
    return " ".join(unit["text"][tokens[start][2] : tokens[end - 1][3]].split())


def content_window(
    gold: Unit, twin: Unit, span: tuple[int, int], width: int
) -> tuple[str | None, str]:
    """Q_content for ``gold``: W of its tokens holding its side ``span`` of the difference."""
    n = len(gold["tokens"])
    lo, hi = span
    if n < width:
        return None, "short"
    if hi - lo > width:
        return None, "difference longer than window"
    centre = (lo + hi) // 2
    start = min(max(centre - width // 2, 0), n - width)
    start = min(start, lo)
    start = max(start, hi - width, 0)
    window = census.sequence(gold, True)[start : start + width]
    if f" {' '.join(window)} " in f" {' '.join(census.sequence(twin, True))} ":
        return None, "window also in twin"
    return _span_text(gold, start, start + width), ""


def shared_window(
    a: Unit, b: Unit, ops: list[tuple[str, int, int, int, int]], centre: int, width: int
) -> str | None:
    """The W tokens nearest ``centre`` (a's positions) that both members share verbatim."""
    shared = [
        i
        for tag, i1, i2, j1, _ in ops
        if tag == "equal"
        for i in range(i1, i2)
        if a["tokens"][i][0] == b["tokens"][j1 + i - i1][0]
    ]
    if len(shared) < width:
        return None
    nearest = sorted(sorted(shared, key=lambda i: (abs(i - centre), i))[:width])
    return " ".join(a["text"][a["tokens"][i][2] : a["tokens"][i][3]] for i in nearest)


def build(
    units: list[Unit], rows: list[dict[str, Any]], config: dict[str, Any]
) -> tuple[list[Query], dict[str, Any]]:
    """Queries for every kept pair, and the counts of pairs kept and dropped."""
    index = {u["id"]: i for i, u in enumerate(units)}
    where = {(u["spec"], u["version"], u["clause"]): u for u in units}
    clause_rows = [r for r in rows if r["kind"] == "clause"]
    group = groups((r["a"], r["b"]) for r in clause_rows)
    missing = [r for r in clause_rows if r["a"] not in index or r["b"] not in index]
    by_tier: dict[str, dict[str, list[dict[str, Any]]]] = {t: defaultdict(list) for t in TIERS}
    for r in clause_rows:
        if r["a"] in index and r["b"] in index:
            a, b = units[index[r["a"]]], units[index[r["b"]]]
            by_tier[tier_of(r, a, b)][group[r["a"]]].append(r)
    summary: dict[str, Any] = {
        "units": len(units),
        "units_sha256": _sha("\n".join(u["id"] for u in units)),
        "pairs_in_file": len(clause_rows),
        "pairs_missing_unit": len(missing),
        "tiers": {},
    }
    queries: list[Query] = []
    cap, widths = config["cap_per_group"], config["windows"]
    for tier in TIERS:
        before = sum(len(v) for v in by_tier[tier].values())
        kept = [
            r
            for members in by_tier[tier].values()
            for r in sorted(members, key=lambda r: _sha(f"{r['a']}|{r['b']}"))[:cap]
        ]
        drops: Counter[str] = Counter()
        built: Counter[str] = Counter()
        strata: Counter[str] = Counter()
        tally: Counter[str] = Counter()
        tier_widths = widths if tier == "primary" else [config["primary_window"]]
        for r in sorted(kept, key=lambda r: (r["a"], r["b"])):
            a, b = units[index[r["a"]]], units[index[r["b"]]]
            ops = _opcodes(a, b)
            found = substantive(a, b, ops, tier)
            if found is None:
                drops["no qualifying difference"] += 1
                continue
            (i1, i2, j1, j2), klass = found
            name = group[r["a"]]
            meta = {
                "pair": f"{r['a']}|{r['b']}",
                "a": index[r["a"]],
                "b": index[r["b"]],
                "tier": tier,
                "group": name,
                "split": split(name),
                "stratum": stratum(a, b, r["axis"], r["sim"], where),
                "class": klass,
            }
            strata[f"{meta['stratum']}/{meta['class']}/{meta['split']}"] += 1
            for width in tier_widths:
                made = _pair_queries(a, b, ops, (i1, i2, j1, j2), width, meta, drops)
                queries.extend(made)
                tally.update(f"W{width}/{q['type']}" for q in made)
            built["pairs"] += 1
        summary["tiers"][tier] = {
            "pairs_before_cap": before,
            "groups": len(by_tier[tier]),
            "pairs_after_cap": len(kept),
            "pairs_with_queries": built["pairs"],
            "dropped": dict(sorted(drops.items())),
            "pairs_by_stratum_class_split": dict(sorted(strata.items())),
            "queries": dict(sorted(tally.items())),
        }
    for n, q in enumerate(queries):
        q["qid"] = n
    return queries, summary


def _pair_queries(
    a: Unit,
    b: Unit,
    ops: list[tuple[str, int, int, int, int]],
    span: tuple[int, int, int, int],
    width: int,
    meta: dict[str, Any],
    drops: Counter[str],
) -> list[Query]:
    i1, i2, j1, j2 = span
    made: list[Query] = []
    base = {**meta, "W": width}
    for gold, twin, side, other in ((a, b, (i1, i2), "b"), (b, a, (j1, j2), "a")):
        text, reason = content_window(gold, twin, side, width)
        g = "a" if other == "b" else "b"
        if text is None:
            drops[f"W{width} content: {reason}"] += 1
        else:
            made.append({**base, "type": "content", "gold": g, "text": text})
    shared = shared_window(a, b, ops, (i1 + i2) // 2, width)
    if shared is None:
        drops[f"W{width} shared: fewer than W shared tokens"] += 1
        return made
    made.append({**base, "type": "ambiguous", "gold": None, "text": shared})
    primary = PRIMARY_CUE.get(meta["stratum"], "version")
    for form in CUES:
        if cue(a, form) == cue(b, form):
            drops[f"W{width} cue {form}: does not distinguish"] += 1
            continue
        for gold, g in ((a, "a"), (b, "b")):
            q = {
                **base,
                "type": f"address_{form}",
                "gold": g,
                "text": f"{cue(gold, form)} {shared}",
            }
            made.append(q)
            if form == primary:
                made.append({**q, "type": "address_primary", "cue": form})
    return made


# ── Ranking ─────────────────────────────────────────────────────────────────────────────────


Ranked = dict[str, np.ndarray]


def rank(
    scores: Callable[[int, int], np.ndarray],
    n_queries: int,
    a: np.ndarray,
    b: np.ndarray,
    top: int,
    chunk: int = 512,
) -> Ranked:
    """Top ``top`` units and the pessimistic rank and score of both members, per query.
    ``scores(lo, hi)`` gives the score matrix of queries lo..hi-1 against every unit."""
    out: dict[str, list[np.ndarray]] = defaultdict(list)
    for lo in range(0, n_queries, chunk):
        hi = min(lo + chunk, n_queries)
        s = np.asarray(scores(lo, hi), dtype=np.float64)
        rows = np.arange(hi - lo)
        for name, member in (("a", a[lo:hi]), ("b", b[lo:hi])):
            mine = s[rows, member]
            out[f"{name}_score"].append(mine.astype(np.float32))
            out[f"{name}_rank"].append((s >= mine[:, None]).sum(axis=1).astype(np.int32))
        order = np.lexsort((np.broadcast_to(np.arange(s.shape[1]), s.shape), -s), axis=1)
        out["top"].append(order[:, :top].astype(np.int32))
    return {k: np.concatenate(v) for k, v in out.items()}


def bm25_scores(
    corpus_texts: list[str], query_texts: list[str], params: dict[str, Any]
) -> Callable[[int, int], np.ndarray]:
    stem = Stemmer.Stemmer(params["stemmer"]) if params.get("stemmer") else None
    model = bm25s.BM25(k1=params["k1"], b=params["b"], method=params["method"])
    model.index(
        bm25s.tokenize(
            corpus_texts, stopwords=params["stopwords"], stemmer=stem, show_progress=False
        ),
        show_progress=False,
    )
    tokens = bm25s.tokenize(
        query_texts,
        stopwords=params["stopwords"],
        stemmer=stem,
        return_ids=False,
        show_progress=False,
    )
    n = len(corpus_texts)

    def scores(lo: int, hi: int) -> np.ndarray:
        rows = []
        for q in tokens[lo:hi]:
            known = [t for t in q if t in model.vocab_dict]
            rows.append(model.get_scores(known) if known else np.zeros(n))
        return np.vstack(rows)

    return scores


def matrix_scores(queries: np.ndarray, docs: np.ndarray) -> Callable[[int, int], np.ndarray]:
    def scores(lo: int, hi: int) -> np.ndarray:
        return np.asarray(queries[lo:hi] @ docs.T)

    return scores


def fuse(
    rankings: list[Ranked], n_units: int, k: int, top: int
) -> Callable[[int, int], np.ndarray]:
    """Reciprocal rank fusion of the top lists of several rankings (a unit outside every list
    scores 0)."""

    def scores(lo: int, hi: int) -> np.ndarray:
        out = np.zeros((hi - lo, n_units))
        for ranked in rankings:
            lists = ranked["top"][lo:hi, :top]
            np.add.at(
                out,
                (np.repeat(np.arange(hi - lo), lists.shape[1]), lists.ravel()),
                np.tile(1.0 / (k + np.arange(1, lists.shape[1] + 1)), hi - lo),
            )
        return out

    return scores


# ── Measures ────────────────────────────────────────────────────────────────────────────────


def outcomes(queries: list[Query], ranked: Ranked, top: int) -> list[dict[str, Any]]:
    """Per query: ranks of gold and twin and the outcome (correct / wrong / tie / both absent)."""
    found = []
    for q in queries:
        i = q["qid"]
        ra, rb = int(ranked["a_rank"][i]), int(ranked["b_rank"][i])
        sa, sb = float(ranked["a_score"][i]), float(ranked["b_score"][i])
        row = {"qid": i, "a_rank": ra, "b_rank": rb}
        if q["gold"] is not None:
            g, t = ("a", "b") if q["gold"] == "a" else ("b", "a")
            rg, rt = row[f"{g}_rank"], row[f"{t}_rank"]
            sg, st = (sa, sb) if g == "a" else (sb, sa)
            row |= {"gold_rank": rg, "twin_rank": rt}
            row["outcome"] = (
                "both_absent"
                if rg > top and rt > top
                else "tie"
                if sg == st
                else "correct"
                if rg <= top and sg > st
                else "wrong"
            )
        found.append(row)
    return found


def _cell(qs: list[Query], rows: list[dict[str, Any]], ci: dict[str, Any] | None) -> dict[str, Any]:
    if not qs:
        return {"n_pairs": 0, "n_queries": 0}
    if qs[0]["gold"] is None:
        n = len(qs)
        first: Counter[str] = Counter()
        for r in rows:
            best = min(r["a_rank"], r["b_rank"])
            first[
                "neither"
                if best > 100
                else "a"
                if r["a_rank"] < r["b_rank"]
                else "b"
                if r["b_rank"] < r["a_rank"]
                else "tie"
            ] += 1
        return {
            "n_pairs": n,
            "both_top5": _share(sum(max(r["a_rank"], r["b_rank"]) <= 5 for r in rows), n),
            "both_top10": _share(sum(max(r["a_rank"], r["b_rank"]) <= 10 for r in rows), n),
            "member_at_1": _share(sum(min(r["a_rank"], r["b_rank"]) == 1 for r in rows), n),
            "first": {k: _share(first[k], n) for k in ("a", "b", "tie", "neither")},
        }
    n = len(qs)
    count = Counter(r["outcome"] for r in rows)
    by_pair: dict[str, list[bool]] = defaultdict(list)
    for q, r in zip(qs, rows, strict=True):
        by_pair[q["pair"]].append(r["outcome"] == "correct")
    both = [all(v) for v in by_pair.values() if len(v) == 2]
    cell = {
        "n_pairs": len(by_pair),
        "n_queries": n,
        "pairwise": _share(count["correct"], n),
        "ties": _share(count["tie"], n),
        "both_absent": _share(count["both_absent"], n),
        "n_paired": len(both),
        "paired": _share(sum(both), len(both)),
        "success1": _share(sum(r["gold_rank"] == 1 for r in rows), n),
        "mrr10": round(sum(1 / r["gold_rank"] for r in rows if r["gold_rank"] <= 10) / n, 4),
        "twin_at_1": _share(sum(r["twin_rank"] == 1 for r in rows), n),
    }
    if ci is not None:
        cell |= bootstrap(by_pair, ci)
    return cell


def _share(k: int, n: int) -> float | None:
    return round(k / n, 4) if n else None


def bootstrap(
    by_pair: dict[str, list[bool]], ci: dict[str, Any], keep: bool = False
) -> dict[str, Any]:
    """95% percentile intervals over pairs. The resample indices depend only on the seed and
    the sorted pair names, so two configurations resample the same pairs."""
    names = sorted(by_pair)
    rng = np.random.default_rng([ci["seed"], zlib.crc32("|".join(names).encode())])
    idx = rng.integers(0, len(names), size=(ci["samples"], len(names)))
    hits = np.array([sum(by_pair[p]) for p in names], dtype=float)
    counts = np.array([len(by_pair[p]) for p in names], dtype=float)
    pairwise = hits[idx].sum(axis=1) / counts[idx].sum(axis=1)
    whole = np.array([float(len(v) == 2 and all(v)) for p, v in sorted(by_pair.items())])
    has = np.array([float(len(by_pair[p]) == 2) for p in names])
    paired = whole[idx].sum(axis=1) / np.maximum(has[idx].sum(axis=1), 1)
    out: dict[str, Any] = {
        "pairwise_ci": [round(float(x), 4) for x in np.percentile(pairwise, [2.5, 97.5])],
        "paired_ci": [round(float(x), 4) for x in np.percentile(paired, [2.5, 97.5])],
    }
    if keep:
        out["replicates"] = {
            "pairwise": [round(float(x), 4) for x in pairwise],
            "paired": [round(float(x), 4) for x in paired],
        }
    return out


def measure(
    queries: list[Query], rows: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    """The registered measures: primary tier per W, query type, split, overall / stratum /
    class (CIs at the primary W); secondary tiers at the primary W, overall and per stratum;
    bootstrap replicates of the cells the expectations are read on."""
    ci = config["bootstrap"]
    w0 = config["primary_window"]
    cells: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    for i, q in enumerate(queries):
        cells[(q["tier"], q["W"], q["type"], q["split"])].append(i)

    def cell(key: tuple[Any, ...], where: tuple[str, str] | None, with_ci: bool) -> dict[str, Any]:
        members = [
            i for i in cells.get(key, []) if where is None or queries[i][where[0]] == where[1]
        ]
        return _cell(
            [queries[i] for i in members], [rows[i] for i in members], ci if with_ci else None
        )

    out: dict[str, Any] = {}
    for tier in TIERS:
        tier_out: dict[str, Any] = {}
        for width in sorted({q["W"] for q in queries if q["tier"] == tier}):
            by_type: dict[str, Any] = {}
            for qtype in [*TYPES, "ambiguous"]:
                by_split: dict[str, Any] = {}
                for part in ("dev", "held_out"):
                    key = (tier, width, qtype, part)
                    headline = tier == "primary" and width == w0
                    entry: dict[str, Any] = {"overall": cell(key, None, headline)}
                    entry["by_stratum"] = {s: cell(key, ("stratum", s), headline) for s in STRATA}
                    if tier == "primary":
                        entry["by_class"] = {c: cell(key, ("class", c), False) for c in CLASSES}
                    by_split[part] = entry
                by_type[qtype] = by_split
            tier_out[f"W{width}"] = by_type
        out[tier] = tier_out
    out["replicates"] = _replicates(queries, rows, cells, (w0, ci))
    return out


def _replicates(
    queries: list[Query],
    rows: list[dict[str, Any]],
    cells: dict[tuple[Any, ...], list[int]],
    setting: tuple[int, dict[str, Any]],
) -> dict[str, Any]:
    """Bootstrap replicates of the cells H1-H3 are read on (held-out, primary tier, W0)."""
    w0, ci = setting
    wanted = {
        "address_primary_RELEASE_aligned": ("address_primary", "RELEASE_aligned"),
        "content_overall": ("content", None),
    }
    out = {}
    for name, (qtype, stratum_name) in wanted.items():
        by_pair: dict[str, list[bool]] = defaultdict(list)
        for i in cells.get(("primary", w0, qtype, "held_out"), []):
            if stratum_name is None or queries[i]["stratum"] == stratum_name:
                by_pair[queries[i]["pair"]].append(rows[i]["outcome"] == "correct")
        if by_pair:
            out[name] = bootstrap(by_pair, ci, keep=True)["replicates"]
    return out


def failures(
    queries: list[Query], rows: list[dict[str, Any]], units: list[Unit], n: int, w0: int
) -> list[dict[str, Any]]:
    """``n`` wrong answers of the primary tier at W0, by hash, spread over query types."""
    wrong = [
        (q, r)
        for q, r in zip(queries, rows, strict=True)
        if q["tier"] == "primary"
        and q["W"] == w0
        and r.get("outcome") not in (None, "correct")
        and q["type"] != "address_primary"
    ]
    by_type: dict[str, list[tuple[Query, dict[str, Any]]]] = defaultdict(list)
    for q, r in sorted(wrong, key=lambda x: _sha(str(x[0]["qid"]))):
        by_type[q["type"]].append((q, r))
    picked: list[tuple[Query, dict[str, Any]]] = []
    while len(picked) < n and any(by_type.values()):
        for t in sorted(by_type):
            if by_type[t] and len(picked) < n:
                picked.append(by_type[t].pop(0))
    out = []
    for q, r in picked:
        gold, twin = (q["a"], q["b"]) if q["gold"] == "a" else (q["b"], q["a"])
        out.append(
            {
                "gold": units[gold]["id"],
                "twin": units[twin]["id"],
                "type": q["type"],
                "stratum": q["stratum"],
                "class": q["class"],
                "query": q["text"][:200],
                "gold_rank": r["gold_rank"],
                "twin_rank": r["twin_rank"],
                "outcome": r["outcome"],
            }
        )
    return out


def headline(metrics: dict[str, Any], w0: int = 24) -> str:
    """One line for ``ir status``: held-out pairwise accuracy (primary tier, W0)."""
    cells = metrics["results"]["primary"][f"W{w0}"]
    parts = []
    for qtype, label in (
        ("content", "content"),
        ("address_primary", "address"),
        ("ambiguous", "ambig both@10"),
    ):
        overall = cells[qtype]["held_out"]["overall"]
        value = overall.get("both_top10") if qtype == "ambiguous" else overall.get("pairwise")
        parts.append(f"{label}={value}")
    return "held-out pairwise " + "  ".join(parts)


def hypotheses(found: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """H1-H3 from the committed metrics of every configuration (name -> metrics.json)."""

    def interval(values: np.ndarray) -> list[float]:
        return [round(float(x), 4) for x in np.percentile(values, [2.5, 97.5])]

    def reading(lo: float, hi: float, below: bool, threshold: float) -> str:
        if (hi < threshold) if below else (lo >= threshold):
            return "supported"
        if (lo >= threshold) if below else (hi < threshold):
            return "refuted"
        return "inconclusive"

    out: dict[str, Any] = {"H1": {}, "H2": {}, "H3": {}}
    reps = {k: v["results"]["replicates"] for k, v in found.items()}
    for name, r in sorted(reps.items()):
        retriever, units = name.split("__")
        cell = r.get("address_primary_RELEASE_aligned")
        if units == "plain" and cell:
            lo, hi = interval(np.array(cell["pairwise"]))
            out["H1"][retriever] = {"ci": [lo, hi], "reading": reading(lo, hi, True, 0.70)}
            other = reps.get(f"{retriever}__addressed", {}).get("address_primary_RELEASE_aligned")
            if other:
                diff = np.array(other["pairwise"]) - np.array(cell["pairwise"])
                lo, hi = interval(diff)
                out["H2"][retriever] = {"ci": [lo, hi], "reading": reading(lo, hi, False, 0.20)}
        content = r.get("content_overall")
        base = reps.get("bm25_stem__plain", {}).get("content_overall")
        dense = found[name]["config"].get("kind") == "dense"
        if units == "plain" and dense and content and base:
            diff = np.array(base["paired"]) - np.array(content["paired"])
            lo, hi = interval(diff)
            out["H3"][retriever] = {"ci": [lo, hi], "reading": reading(lo, hi, False, 0.10)}
    return out


PAIRS_ID = "e2_pair_test"


def pairs_config() -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))["pairs"]
    return config


def pair_units(config: dict[str, Any]) -> list[Unit]:
    data = Path("data") / config["source"]
    return corpus(layout.read_jsonl(data / "corpus.jsonl"), config["min_tokens"])


def pairs_build(run_id: str) -> None:
    """experiments/e2_pair_test.yaml: E1's pairs -> queries (DVC cache) and their counts."""
    config = pairs_config()
    units = pair_units(config)
    rows = layout.read_jsonl(Path(config["pairs"]))
    queries, summary = build(units, rows, config)
    out = layout.RESULTS / run_id
    layout.write_json(out / "pairs.json", summary)
    with (out / "queries.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(q, sort_keys=True) + "\n" for q in queries)
    kept = {t: v["pairs_with_queries"] for t, v in summary["tiers"].items()}
    print(f"{run_id}: {len(units)} units, pairs with queries {kept}, {len(queries)} queries")


def pairs_embed(model: str) -> None:
    """Embeddings of both unit variants and of every query, for one dense model (GPU)."""
    from info_retrieval import dense

    config = pairs_config()
    spec = config["retrievers"][model]
    units = pair_units(config)
    queries = layout.read_jsonl(layout.RESULTS / PAIRS_ID / "queries.jsonl")
    loaded, record = dense.load(spec)
    out = layout.RESULTS / PAIRS_ID / "embeddings" / model
    out.mkdir(parents=True, exist_ok=True)
    record["encoded"] = {}
    inputs = {
        "plain": (texts(units, "plain"), spec["document_prompt"]),
        "addressed": (texts(units, "addressed"), spec["document_prompt"]),
        "queries": ([q["text"] for q in queries], spec["query_prompt"]),
    }
    for name, (inputs_text, prompt) in inputs.items():
        found, truncated, seconds = dense.encode(loaded, inputs_text, prompt, spec["batch"])
        np.save(out / f"{name}.npy", found)
        record["encoded"][name] = {
            "n": len(inputs_text),
            "truncated": truncated,
            "seconds": seconds,
        }
    layout.write_json(out.with_suffix(".json"), record)
    print(f"{model}: {record['encoded']}")


def pairs_run(name: str) -> None:
    """Rank every query of the pair test with one configuration and measure it."""
    config = pairs_config()
    run = (config["runs"] | config["gpu_runs"] | config["hybrid_runs"])[name]
    spec = config["retrievers"][run["retriever"]]
    units = pair_units(config)
    summary = json.loads((layout.RESULTS / PAIRS_ID / "pairs.json").read_text(encoding="utf-8"))
    ids = "\n".join(u["id"] for u in units)
    if hashlib.sha256(ids.encode()).hexdigest() != summary["units_sha256"]:
        raise SystemExit(f"{name}: the units differ from those the queries were built on")
    queries = layout.read_jsonl(layout.RESULTS / PAIRS_ID / "queries.jsonl")
    a = np.array([q["a"] for q in queries])
    b = np.array([q["b"] for q in queries])
    top = config["top"]
    if spec["kind"] == "bm25":
        scores = bm25_scores(texts(units, run["units"]), [q["text"] for q in queries], spec)
    elif spec["kind"] == "dense":
        folder = layout.RESULTS / PAIRS_ID / "embeddings" / run["retriever"]
        scores = matrix_scores(
            np.load(folder / "queries.npy"), np.load(folder / f"{run['units']}.npy")
        )
    else:
        parts = [
            dict(np.load(layout.RESULTS / PAIRS_ID / f"{r}__{run['units']}" / "rankings.npz"))
            for r in spec["of"]
        ]
        scores = fuse(parts, len(units), config["rrf_k"], top)
    ranked = rank(scores, len(queries), a, b, top)
    out = layout.RESULTS / PAIRS_ID / name
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / "rankings.npz",
        top=ranked["top"],
        a_rank=ranked["a_rank"],
        b_rank=ranked["b_rank"],
        a_score=ranked["a_score"],
        b_score=ranked["b_score"],
    )
    rows = outcomes(queries, ranked, top)
    metrics = {
        "experiment": PAIRS_ID,
        "configuration": name,
        "config": {**spec, "units": run["units"]},
        "units": len(units),
        "queries": len(queries),
        "results": measure(queries, rows, config),
    }
    layout.write_json(out / "metrics.json", metrics)
    sample = failures(queries, rows, units, config["failures"], config["primary_window"])
    with (out / "failures_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(f, sort_keys=True) + "\n" for f in sample)
    print(f"{name}: {headline(metrics, config['primary_window'])}")


def pairs_check(model: str) -> None:
    """Exercise the dense path on CPU: 300 units, a small model, the real measures. Prints the
    current commit of every dense model in params.yaml. Writes nothing under results/."""
    from info_retrieval import dense

    config = pairs_config()
    for key, spec in config["retrievers"].items():
        if spec["kind"] == "dense":
            print(f"{key}: {spec['model']} head {dense.resolve(spec['model'])}")
            loaded, record = dense.load(spec, device="cpu")
            probe = ["The UE shall start timer T3510.", "The UE shall not start timer T3510."]
            asked, _, _ = dense.encode(loaded, probe[:1], spec["query_prompt"], 2)
            docs, _, _ = dense.encode(loaded, probe, spec["document_prompt"], 2)
            print(
                f"{key}: loads at {record['revision'][:7]} with {record['versions']},"
                f" {record['dimension']} dims, query-document scores {(asked @ docs.T).round(4)}"
            )
            del loaded
    spec = dict(config["retrievers"][model])
    spec["revision"] = spec["revision"] or dense.resolve(spec["model"])
    units = pair_units(config)
    queries, _ = build(units, layout.read_jsonl(Path(config["pairs"])), config)
    chosen = [q for q in queries if q["type"] == "content" and q["W"] == config["primary_window"]]
    chosen = chosen[:100]
    members = sorted({q["a"] for q in chosen} | {q["b"] for q in chosen})
    filler = [i for i in range(0, len(units), max(len(units) // 300, 1)) if i not in members]
    keep = sorted(members + filler[: max(300 - len(members), 0)])
    where = {old: new for new, old in enumerate(keep)}
    sample = [units[i] for i in keep]
    small = [{**q, "qid": n, "a": where[q["a"]], "b": where[q["b"]]} for n, q in enumerate(chosen)]
    loaded, record = dense.load(spec, device="cpu")
    docs, cut, seconds = dense.encode(loaded, texts(sample, "plain"), "", spec["batch"])
    asked, _, _ = dense.encode(loaded, [q["text"] for q in small], spec["query_prompt"], 16)
    ranked = rank(
        matrix_scores(asked, docs),
        len(small),
        np.array([q["a"] for q in small]),
        np.array([q["b"] for q in small]),
        config["top"],
    )
    rows = outcomes(small, ranked, config["top"])
    found = Counter(r["outcome"] for r in rows)
    print(
        f"check {model} ({record['dimension']} dims, {record['device']}, {seconds} s,"
        f" {cut} of {len(sample)} units truncated): {len(small)} queries {dict(found)}"
    )
