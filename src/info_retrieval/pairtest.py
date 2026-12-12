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
    # Recorded beside H3 (followup_dense): the same difference on the pairs whose first
    # difference lies inside 512 tokens of both members for that dense model.
    out["H3_in_span"] = {}
    base_f = found.get("bm25_stem__plain", {}).get("followup", {}).get("replicates", {})
    for name, metrics in sorted(found.items()):
        retriever, units = name.split("__")
        config = metrics["config"]
        if units != "plain" or config.get("kind") != "dense" or config.get("max_tokens") != 512:
            continue
        key = f"content_in_span:{config['model']}"
        mine = metrics.get("followup", {}).get("replicates", {}).get(key)
        if mine and key in base_f:
            diff = np.array(base_f[key]["paired"]) - np.array(mine["paired"])
            lo, hi = interval(diff)
            out["H3_in_span"][retriever] = {
                "ci": [lo, hi],
                "reading": reading(lo, hi, False, 0.10),
            }
    return out


# ── Follow-up: truncation, conditional accuracy, chunks (followup_dense in the record) ─────

LENGTHS = [512, 2048, 8192]
DIRECTIONAL = ["content", "address_release", "address_version", "address_clause", "address_primary"]


def _load_tokenizer(spec: dict[str, Any]) -> Any:
    from tokenizers import Tokenizer

    return Tokenizer.from_pretrained(spec["model"], revision=spec["revision"])


def tokenizer(spec: dict[str, Any]) -> Any:
    """A dense model's own tokenizer at its pinned revision (special tokens added on encode)."""
    found = _load_tokenizer(spec)
    # Count tokens, never pad or cut: some tokenizer.json files (OTel's) pad every input.
    found.no_padding()
    found.no_truncation()
    return found


def _diff_end(unit: Unit, lo: int, hi: int) -> int:
    """Character offset in a unit's text just after the first token of its side of the
    difference; for an empty side, the gap (where the twin's tokens would be)."""
    tokens = unit["tokens"]
    if hi > lo:
        return int(tokens[lo][3])
    return int(tokens[lo][2]) if lo < len(tokens) else len(unit["text"])


def spans(
    units: list[Unit], queries: list[Query], tokenizers: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Per model (a model id) and unit variant: each pair's token position of its first
    substantive difference in both members, and the units' lengths in tokens."""
    pairs = {q["pair"]: (q["a"], q["b"], q["tier"]) for q in queries}
    ends: dict[str, tuple[int, int]] = {}
    for pair, (a, b, tier) in sorted(pairs.items()):
        found = substantive(units[a], units[b], _opcodes(units[a], units[b]), tier)
        if found is not None:
            (i1, i2, j1, j2), _ = found
            ends[pair] = (_diff_end(units[a], i1, i2), _diff_end(units[b], j1, j2))
    rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for model, tok in tokenizers.items():
        for variant in ("plain", "addressed"):
            full = texts(units, variant)
            shift = [len(full[i]) - len(u["text"]) for i, u in enumerate(units)]
            lengths = np.array([len(e.ids) for e in tok.encode_batch(full)])
            names = sorted(ends)
            prefixes = []
            for pair in names:
                a, b, _ = pairs[pair]
                prefixes += [
                    full[a][: shift[a] + ends[pair][0]],
                    full[b][: shift[b] + ends[pair][1]],
                ]
            counts = [len(e.ids) for e in tok.encode_batch(prefixes)]
            for k, pair in enumerate(names):
                rows.append(
                    {
                        "pair": pair,
                        "model": model,
                        "variant": variant,
                        "a": counts[2 * k],
                        "b": counts[2 * k + 1],
                    }
                )
            far = {n: max(counts[2 * k], counts[2 * k + 1]) for k, n in enumerate(names)}
            primary = {p for p, (_, _, t) in pairs.items() if t == "primary"}
            summary.setdefault(model, {})[variant] = {
                "units": len(units),
                "length_tokens": {f"p{q}": int(np.percentile(lengths, q)) for q in (50, 90, 99)}
                | {"max": int(lengths.max())},
                "units_truncated": {str(n): int((lengths > n).sum()) for n in LENGTHS},
                "primary_pairs_beyond": {
                    str(n): sum(far[p] > n for p in primary if p in far) for n in LENGTHS
                },
                "primary_pairs": len(primary & set(far)),
            }
    return rows, summary


def span_index(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], tuple[int, int]]:
    return {(r["pair"], r["model"], r["variant"]): (r["a"], r["b"]) for r in rows}


def chunk(
    units: list[Unit], variant: str, tok: Any, size: int = 512, overlap: int = 64
) -> tuple[list[str], np.ndarray]:
    """Windows of at most ``size`` tokens (the tokenizer's own, special tokens counted) with
    ``overlap`` tokens shared between neighbours; in ``addressed_chunked`` every window starts
    with the address line. Returns the window texts and, for each, its unit's index."""
    special = len(tok.encode("").ids)
    found: list[str] = []
    owners: list[int] = []
    for i, unit in enumerate(units):
        head = f"{header(unit)}\n" if variant == "addressed_chunked" else ""
        budget = (
            size - special - (len(tok.encode(head, add_special_tokens=False).ids) if head else 0)
        )
        offsets = tok.encode(unit["text"], add_special_tokens=False).offsets
        if not offsets:
            found.append(head + unit["text"])
            owners.append(i)
            continue
        start = 0
        while True:
            end = min(start + budget, len(offsets))
            found.append(head + unit["text"][offsets[start][0] : offsets[end - 1][1]])
            owners.append(i)
            if end == len(offsets):
                break
            start = end - overlap
    return found, np.array(owners)


def best_window(
    scores: Callable[[int, int], np.ndarray], owners: np.ndarray, n_units: int
) -> Callable[[int, int], np.ndarray]:
    """A unit's score is its best window's (windows of a unit are contiguous, in unit order)."""
    starts = np.flatnonzero(np.r_[True, owners[1:] != owners[:-1]])
    assert len(starts) == n_units and (owners[starts] == np.arange(n_units)).all()

    def reduced(lo: int, hi: int) -> np.ndarray:
        return np.maximum.reduceat(np.asarray(scores(lo, hi)), starts, axis=1)

    return reduced


def followup(
    queries: list[Query],
    rows: list[dict[str, Any]],
    index: dict[tuple[str, str, str], tuple[int, int]],
    variant: str,
    own: tuple[str, int] | None,
    config: dict[str, Any],
) -> dict[str, Any]:
    """The follow-up measures of one configuration (primary tier): conditional pairwise
    accuracy, every cell split in / beyond each model's encoded span, the gold's rank
    distribution for Q_content, and bootstrap replicates of the in-span Q_content cells."""
    top, ci, w0 = config["top"], config["bootstrap"], config["primary_window"]
    base = "addressed" if variant.startswith("addressed") else "plain"
    models = sorted({m for (_, m, _) in index})

    def limit(model: str) -> int:
        return own[1] if own and own[0] == model else 512

    def inside(q: Query, model: str) -> bool | None:
        found = index.get((q["pair"], model, base))
        return None if found is None else max(found) <= limit(model)

    out: dict[str, Any] = {"lengths": {m: limit(m) for m in models}, "variant": base}
    groups: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    for i, q in enumerate(queries):
        if q["tier"] == "primary" and q["type"] in DIRECTIONAL:
            groups[(q["W"], q["type"], q["split"])].append(i)
    replicates: dict[str, Any] = {}
    for (width, qtype, part), members in sorted(groups.items()):
        with_ci = ci if width == w0 and part == "held_out" else None

        def cell(picked: list[int], with_ci: dict[str, Any] | None = with_ci) -> dict[str, Any]:
            return _cell([queries[i] for i in picked], [rows[i] for i in picked], with_ci)

        gold = {i: rows[i]["gold_rank"] for i in members}
        twin = {i: rows[i]["twin_rank"] for i in members}
        entry: dict[str, Any] = {
            "conditional_any": cell([i for i in members if min(gold[i], twin[i]) <= top]),
            "conditional_both": cell([i for i in members if max(gold[i], twin[i]) <= top]),
            "by_span": {},
        }
        for model in models:
            side = {i: inside(queries[i], model) for i in members}
            entry["by_span"][model] = {
                "in": cell([i for i in members if side[i] is True]),
                "beyond": cell([i for i in members if side[i] is False]),
            }
            if qtype != "content":
                continue
            entry.setdefault("gold_rank", {})[model] = {
                "in": _rank_distribution([gold[i] for i in members if side[i] is True], top),
                "beyond": _rank_distribution([gold[i] for i in members if side[i] is False], top),
            }
            if with_ci is not None:
                by_pair: dict[str, list[bool]] = defaultdict(list)
                for i in members:
                    if side[i] is True:
                        by_pair[queries[i]["pair"]].append(rows[i]["outcome"] == "correct")
                if by_pair:
                    replicates[f"content_in_span:{model}"] = bootstrap(by_pair, ci, keep=True)[
                        "replicates"
                    ]
        if qtype == "content":
            entry.setdefault("gold_rank", {})["all"] = _rank_distribution(list(gold.values()), top)
        out.setdefault(f"W{width}", {}).setdefault(qtype, {})[part] = entry
    out["replicates"] = replicates
    return out


def _rank_distribution(found: list[int], top: int) -> dict[str, Any]:
    if not found:
        return {"n": 0}
    values = np.array(found)
    return {
        "n": len(found),
        "median": float(np.median(values)),
        "at_1": _share(int((values == 1).sum()), len(found)),
        "top_10": _share(int((values <= 10).sum()), len(found)),
        "top_100": _share(int((values <= top).sum()), len(found)),
    }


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
    for variant in config["embed"][model].get("chunks", []):  # windows by the model's tokenizer
        windows, owners = chunk(units, variant, tokenizer(spec), **config["chunk"])
        np.save(out / f"{variant}_owners.npy", owners)
        inputs[variant] = (windows, spec["document_prompt"])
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
    variant = run["units"]
    if spec["kind"] == "bm25" and variant.endswith("chunked"):
        chunker = config["retrievers"][run["chunker"]]
        windows, owners = chunk(units, variant, tokenizer(chunker), **config["chunk"])
        scores = best_window(
            bm25_scores(windows, [q["text"] for q in queries], spec), owners, len(units)
        )
    elif spec["kind"] == "bm25":
        scores = bm25_scores(texts(units, variant), [q["text"] for q in queries], spec)
    elif spec["kind"] == "dense":
        folder = layout.RESULTS / PAIRS_ID / "embeddings" / run["retriever"]
        scores = matrix_scores(np.load(folder / "queries.npy"), np.load(folder / f"{variant}.npy"))
        if variant.endswith("chunked"):
            scores = best_window(scores, np.load(folder / f"{variant}_owners.npy"), len(units))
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
        "followup": followup(queries, rows, _spans(), variant, own_span(config, spec), config),
    }
    layout.write_json(out / "metrics.json", metrics)
    sample = failures(queries, rows, units, config["failures"], config["primary_window"])
    with (out / "failures_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(f, sort_keys=True) + "\n" for f in sample)
    print(f"{name}: {headline(metrics, config['primary_window'])}")


def own_span(config: dict[str, Any], spec: dict[str, Any]) -> tuple[str, int] | None:
    """The model whose encoded span a configuration sees, and its length (hybrids: their
    dense member's); None for BM25."""
    if spec["kind"] == "hybrid":
        dense = [config["retrievers"][r] for r in spec["of"]]
        spec = next((d for d in dense if d["kind"] == "dense"), spec)
    return (spec["model"], spec["max_tokens"]) if spec["kind"] == "dense" else None


def _spans() -> dict[tuple[str, str, str], tuple[int, int]]:
    return span_index(layout.read_jsonl(layout.RESULTS / PAIRS_ID / "spans.jsonl"))


def pairs_spans(run_id: str) -> None:
    """followup_dense: where each pair's first difference lies in every dense model's tokens."""
    config = pairs_config()
    units = pair_units(config)
    queries = layout.read_jsonl(layout.RESULTS / run_id / "queries.jsonl")
    models = {
        spec["model"]: spec for spec in config["retrievers"].values() if spec["kind"] == "dense"
    }
    rows, summary = spans(units, queries, {m: tokenizer(spec) for m, spec in models.items()})
    out = layout.RESULTS / run_id
    layout.write_json(out / "spans.json", summary)
    with (out / "spans.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    for model, variants in summary.items():
        print(f"{model}: {variants['plain']['units_truncated']} units beyond 512/2048/8192")


def pairs_followup(name: str) -> None:
    """followup_dense for a configuration already run: the follow-up measures from its
    committed rankings, into followup.json beside its metrics.json."""
    config = pairs_config()
    run = (config["runs"] | config["gpu_runs"] | config["hybrid_runs"])[name]
    spec = config["retrievers"][run["retriever"]]
    queries = layout.read_jsonl(layout.RESULTS / PAIRS_ID / "queries.jsonl")
    folder = layout.RESULTS / PAIRS_ID / name
    ranked = dict(np.load(folder / "rankings.npz"))
    rows = outcomes(queries, ranked, config["top"])
    found = followup(queries, rows, _spans(), run["units"], own_span(config, spec), config)
    layout.write_json(folder / "followup.json", found)
    content = found[f"W{config['primary_window']}"]["content"]["held_out"]
    print(
        f"{name}: held-out content pairwise, both members in the top 100:"
        f" {content['conditional_both'].get('pairwise')}"
    )


def _check_sample(config: dict[str, Any]) -> tuple[list[Unit], list[Query]]:
    """About 300 units (the members of 100 Q_content queries, then every n-th unit) and those
    100 queries renumbered against them: the sample of the dense checks."""
    units = pair_units(config)
    queries, _ = build(units, layout.read_jsonl(Path(config["pairs"])), config)
    chosen = [q for q in queries if q["type"] == "content" and q["W"] == config["primary_window"]]
    chosen = chosen[:100]
    members = sorted({q["a"] for q in chosen} | {q["b"] for q in chosen})
    filler = [i for i in range(0, len(units), max(len(units) // 300, 1)) if i not in members]
    keep = sorted(members + filler[: max(300 - len(members), 0)])
    where = {old: new for new, old in enumerate(keep)}
    small = [{**q, "qid": n, "a": where[q["a"]], "b": where[q["b"]]} for n, q in enumerate(chosen)]
    return [units[i] for i in keep], small


def precision_check(model: str) -> None:
    """followup_dense sanity (3): the same 300 units and 100 queries embedded on the GPU in fp16
    and in fp32; top-10 overlap and agreement of the pairwise outcome. Reported, not a gate."""
    from info_retrieval import dense

    config = pairs_config()
    spec = config["retrievers"][model]
    sample, small = _check_sample(config)
    a = np.array([q["a"] for q in small])
    b = np.array([q["b"] for q in small])
    found = {}
    for dtype in ("float16", "float32"):
        loaded, _ = dense.load(spec, dtype=dtype)
        docs, _, _ = dense.encode(loaded, texts(sample, "plain"), spec["document_prompt"], 8)
        asked, _, _ = dense.encode(loaded, [q["text"] for q in small], spec["query_prompt"], 8)
        ranked = rank(matrix_scores(asked, docs), len(small), a, b, 10)
        found[dtype] = (ranked, outcomes(small, ranked, 10))
        del loaded
    (r16, o16), (r32, o32) = found["float16"], found["float32"]
    overlap = np.mean(
        [len(set(x) & set(y)) / 10 for x, y in zip(r16["top"], r32["top"], strict=True)]
    )
    agree = np.mean([x["outcome"] == y["outcome"] for x, y in zip(o16, o32, strict=True)])
    print(
        f"{model}: fp16 vs fp32 on {len(sample)} units: top-10 overlap {overlap:.3f},"
        f" same pairwise outcome {agree:.3f} of {len(small)} queries"
    )


def pairs_check(model: str) -> None:
    """Exercise the dense path on CPU: 300 units, a small model, the real measures. Prints the
    current commit of every dense model in params.yaml. Writes nothing under results/."""
    from info_retrieval import dense

    config = pairs_config()
    for key, spec in config["retrievers"].items():
        if spec["kind"] == "dense":
            print(f"{key}: {spec['model']} head {dense.resolve(spec['model'])}")
            loaded, record = dense.load(spec, device="cpu")
            probe = [
                "The UE shall start timer T3510.",
                "The UE shall not start timer T3510.",
                "Paris is the capital of France.",
            ]
            asked, _, _ = dense.encode(loaded, probe[:1], spec["query_prompt"], 2)
            docs, _, _ = dense.encode(loaded, probe, spec["document_prompt"], 2)
            print(
                f"{key}: loads at {record['revision'][:7]} with {record['versions']},"
                f" {record['dimension']} dims; cosine of the query (with its prompt) to the same"
                f" sentence, its negation and an unrelated one: {(asked @ docs.T).round(6)};"
                f" norms {np.linalg.norm(np.vstack([asked, docs]), axis=1).round(6)}"
            )
            for role, prompt in (
                ("query", spec["query_prompt"]),
                ("document", spec["document_prompt"]),
            ):
                ids = loaded.tokenize([prompt + probe[0]])["input_ids"][0].tolist()
                first = loaded.tokenizer.convert_ids_to_tokens(ids[:14])
                print(f"{key}: first tokens fed for a {role}: {first} ({len(ids)} in all)")
            del loaded
    spec = dict(config["retrievers"][model])
    spec["revision"] = spec["revision"] or dense.resolve(spec["model"])
    sample, small = _check_sample(config)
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
