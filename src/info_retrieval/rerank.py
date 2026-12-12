"""E2-rerank: a cross-encoder reorders BM25's top candidates for E2's pair test, and E3b's
resolver is run on the reordered list. Rules in experiments/e2_rerank.yaml (registered before
the first run).

torch and sentence-transformers are imported only inside ``load``, as in dense.py.
"""

import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from info_retrieval import dense, layout, pairtest, resolver

RERANK_ID = "e2_rerank"
BELOW = -1.0e9  # the score of a unit the reranker did not see


def config() -> dict[str, Any]:
    params = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))
    return {"rerank": params["rerank"], "census": params["census"], "pairs": params["pairs"]}


def load(spec: dict[str, Any], device: str | None = None) -> tuple[Any, dict[str, Any]]:
    """The cross-encoder at its revision (fp16 on the GPU) and a record of what was loaded. A
    revision left null is resolved to the Hub's current commit, and that commit is recorded."""
    import torch
    from huggingface_hub import snapshot_download
    from sentence_transformers import CrossEncoder

    revision = spec.get("revision") or dense.resolve(spec["model"])
    if len(revision) != dense.REVISION:
        raise SystemExit(f"{spec['model']}: revision {revision!r} is not a full commit hash")
    if device is None:
        dense.require_cuda()
        device = "cuda"
    wanted = torch.float16 if device == "cuda" else torch.float32
    print(f"rerank: downloading {spec['model']}@{revision[:7]}", flush=True)
    folder = Path(snapshot_download(spec["model"], revision=revision))
    model = CrossEncoder(
        str(folder), device=device, max_length=spec["max_tokens"], model_kwargs={"dtype": wanted}
    )
    loaded = next(model.parameters()).dtype
    if loaded != wanted:
        raise SystemExit(f"rerank: asked for {wanted}, the weights loaded as {loaded}")
    record = {
        "model": spec["model"],
        "revision": revision,
        "revision_pinned_in_params": bool(spec.get("revision")),
        "device": device,
        "gpu": torch.cuda.get_device_name(0) if device == "cuda" else None,
        "dtype": str(wanted).replace("torch.", ""),
        "max_tokens": spec["max_tokens"],
        "files_sha256": {
            p.relative_to(folder).as_posix(): dense._sha256(p)
            for p in sorted(folder.rglob("*"))
            if p.is_file()
        },
        "versions": dense._versions(),
    }
    return model, record


def scratch(name: str, key: str) -> Path:
    """Where a reranker's scores are kept between runs on the runner (outside the checkout,
    which each job cleans): ``$IR_SCRATCH`` or ``~/.cache/info-retrieval/scratch``."""
    root = Path(os.environ.get("IR_SCRATCH", Path.home() / ".cache/info-retrieval/scratch"))
    return root / "rerank" / name / key


def _lengths(model: Any, pairs: list[tuple[str, str]], limit: int) -> list[int]:
    """Each pair's length in the model's tokens (cut at ``limit``); characters / 4 if the model
    has no tokenizer."""
    tok = getattr(model, "tokenizer", None)
    if tok is None:
        return [min((len(q) + len(w)) // 4 + 1, limit) for q, w in pairs]
    found: list[int] = []
    for lo in range(0, len(pairs), 10000):
        part = pairs[lo : lo + 10000]
        ids = tok([q for q, _ in part], [w for _, w in part], truncation=True, max_length=limit)
        found += [len(x) for x in ids["input_ids"]]
    return found


def _batches(order: list[int], lengths: list[int], budget: int) -> list[list[int]]:
    """Consecutive pairs (in ascending length) grouped so that rows x longest <= budget."""
    out: list[list[int]] = []
    batch: list[int] = []
    for i in order:
        if batch and (len(batch) + 1) * lengths[i] > budget:
            out.append(batch)
            batch = []
        batch.append(i)
    return out + ([batch] if batch else [])


def score(
    model: Any,
    pairs: list[tuple[str, str]],
    budget: int,
    limit: int = 640,
    folder: Path | None = None,
    shard: int = 8192,
    probe: int = 2000,
) -> np.ndarray:
    """Scores of (query, window) pairs, returned in the given order. Pairs are sorted by length
    and batched by a token budget (rows x longest row <= ``budget``). A probe of ``probe``
    pairs spread over the lengths is timed first and the projected time printed. Scores are
    written in shards of ``shard`` pairs to ``folder``; a shard already there is read, not
    computed again, so a stopped run resumes."""
    import time

    def predict(batch: list[int]) -> np.ndarray:
        values = model.predict(
            [pairs[i] for i in batch],
            batch_size=len(batch),
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return np.asarray(values, dtype=np.float32).reshape(len(batch))

    lengths = _lengths(model, pairs, limit)
    order = sorted(range(len(pairs)), key=lambda i: (lengths[i], i))
    if probe and len(order) > probe:
        sample = order[:: max(len(order) // probe, 1)][:probe]
        started = time.monotonic()
        for batch in _batches(sample, lengths, budget):
            predict(batch)
        rate = len(sample) / max(time.monotonic() - started, 1e-9)
        print(
            f"rerank: probe {len(sample)} pairs at {rate:.0f} pairs/s; {len(order)} pairs"
            f" projected {len(order) / rate / 60:.0f} min",
            flush=True,
        )
    found = np.zeros(len(pairs), dtype=np.float32)
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
    started, computed = time.monotonic(), 0
    for n, lo in enumerate(range(0, len(order), shard)):
        part = order[lo : lo + shard]
        path = folder / f"{n:05d}.npy" if folder is not None else None
        if path is not None and path.exists() and len(saved := np.load(path)) == len(part):
            found[part] = saved
            continue
        values = np.zeros(len(part), dtype=np.float32)
        where = {i: k for k, i in enumerate(part)}
        for batch in _batches(part, lengths, budget):
            values[[where[i] for i in batch]] = predict(batch)
        found[part] = values
        if path is not None:
            np.save(path, values)
        computed += len(part)
        rate = computed / max(time.monotonic() - started, 1e-9)
        left = len(order) - lo - len(part)
        print(
            f"rerank: {lo + len(part)} of {len(order)} pairs, {rate:.0f}/s,"
            f" about {left / max(rate, 1e-9) / 60:.0f} min left",
            flush=True,
        )
    return found


def reorder(
    top: np.ndarray, owners: np.ndarray, windows: list[str], texts: list[str], scorer: Any
) -> tuple[np.ndarray, np.ndarray]:
    """Each query's candidates (``top``, n_queries x depth) reordered by the best score of
    their windows, ties kept in BM25's order; and the candidates' scores in the new order.
    ``scorer(pairs)`` scores (query, window) pairs."""
    starts = np.flatnonzero(np.r_[True, owners[1:] != owners[:-1]])
    ends = np.r_[starts[1:], len(owners)]
    span = {int(owners[s]): (int(s), int(e)) for s, e in zip(starts, ends, strict=True)}
    index: dict[tuple[str, int], int] = {}  # one score per distinct (query text, window)
    pairs: list[tuple[str, str]] = []
    where: list[tuple[int, int, int]] = []
    for qi, row in enumerate(top):
        for ci, unit in enumerate(row):
            lo, hi = span[int(unit)]
            for w in range(lo, hi):
                key = (texts[qi], w)
                if key not in index:
                    index[key] = len(pairs)
                    pairs.append((texts[qi], windows[w]))
                where.append((qi, ci, index[key]))
    found = scorer(pairs) if pairs else np.zeros(0)
    best = np.full(top.shape, BELOW, dtype=np.float64)
    for qi, ci, k in where:
        best[qi, ci] = max(best[qi, ci], float(found[k]))
    order = np.argsort(-best, axis=1, kind="stable")
    return np.take_along_axis(top, order, axis=1), np.take_along_axis(best, order, axis=1)


def ranked_from(
    order: np.ndarray, scores: np.ndarray, a: np.ndarray, b: np.ndarray
) -> dict[str, np.ndarray]:
    """E2's ranking record (pairtest.rank's shape) for the reordered lists: a member outside the
    list ranks below all of it (pessimistic: last)."""
    n, depth = order.shape
    out: dict[str, list[Any]] = {k: [] for k in ("a_rank", "b_rank", "a_score", "b_score")}
    for qi in range(n):
        place = {int(u): j for j, u in enumerate(order[qi])}
        for name, member in (("a", a[qi]), ("b", b[qi])):
            j = place.get(int(member))
            out[f"{name}_rank"].append(j + 1 if j is not None else 10**9)
            out[f"{name}_score"].append(scores[qi, j] if j is not None else BELOW)
    return {"top": order.astype(np.int32)} | {k: np.array(v) for k, v in out.items()}


def _difference(one: list[float], two: list[float]) -> list[float]:
    found = np.array(one) - np.array(two)
    return [round(float(x), 4) for x in np.percentile(found, [2.5, 97.5])]


def _reading(ci: list[float] | None, threshold: float) -> str:
    if not ci:
        return "no data"
    return "supported" if ci[0] >= threshold else "refuted" if ci[1] < threshold else "inconclusive"


def rerank_stage(name: str) -> None:
    """experiments/e2_rerank.yaml: one cross-encoder over BM25's top ``depth``."""
    cfg = config()
    rc, pc = cfg["rerank"], cfg["pairs"]
    spec = rc["models"][name]
    setting = {**rc, "ks": [rc["depth"]]}
    units, queries, bm25, _ = resolver.retrieve(f"{RERANK_ID}/{name}", setting, cfg)
    run = pc["runs"][rc["retrieval"]]
    windows, owners = pairtest.chunk(
        units, run["units"], pairtest.tokenizer(pc["retrievers"][run["chunker"]]), **pc["chunk"]
    )
    model, record = load(spec)
    texts = [q["text"] for q in queries]
    top = bm25["top"][:, : rc["depth"]]

    def scorer(found: list[tuple[str, str]]) -> np.ndarray:
        digest = hashlib.sha256(record["revision"].encode())
        digest.update(str(spec["max_tokens"]).encode())
        for q, w in found:
            digest.update(f"{q}\x1f{w}\x1e".encode())
        folder = scratch(name, digest.hexdigest()[:16])
        print(f"rerank: {len(found)} distinct pairs; shards in {folder}", flush=True)
        return score(model, found, spec["budget"], spec["max_tokens"], folder)

    order, scores = reorder(top, owners, windows, texts, scorer)
    a = np.array([q["a"] for q in queries])
    b = np.array([q["b"] for q in queries])
    reranked = ranked_from(order, scores, a, b)
    e2 = [q for q in queries if q["set"] == "e2"]
    measures = {}
    for label, ranked, depth in (("rerank", reranked, rc["depth"]), ("bm25", bm25, 100)):
        rows = pairtest.outcomes(e2, ranked, depth)
        measures[label] = pairtest.measure(e2, rows, {**pc, "top": depth})
    where = {u["id"]: u for u in units}
    pairs = resolver.Pairs(rc["near"])
    k = rc["resolver_k"]
    found: dict[str, Any] = {}
    for label, lists in (("rerank", order), ("bm25", top)):
        rows_b = []
        for i, q in enumerate(queries):
            chosen = [int(x) for x in lists[i, :k]]
            d = resolver.resolve(q["text"], [units[t] for t in chosen], rc["near"], pairs)
            rows_b.append(resolver.outcome_b(q, d, chosen, units, where))
        found[label] = resolver.measure_b(queries, rows_b, pc["bootstrap"])
    w0 = f"W{pc['primary_window']}"
    reps = {lab: m["replicates"] for lab, m in measures.items()}
    cell = measures["rerank"]["primary"][w0]
    expectations: dict[str, Any] = {}
    if "content_overall" in reps["rerank"] and "content_overall" in reps["bm25"]:
        ci = _difference(
            reps["rerank"]["content_overall"]["pairwise"],
            reps["bm25"]["content_overall"]["pairwise"],
        )
        expectations["R1"] = {
            "value": round(
                cell["content"]["held_out"]["overall"]["pairwise"]
                - measures["bm25"]["primary"][w0]["content"]["held_out"]["overall"]["pairwise"],
                4,
            ),
            "ci": ci,
            "reading": _reading(ci, 0.10),
        }
    address = cell["address_primary"]["held_out"]["overall"]
    if address.get("n_queries"):
        expectations["R2"] = {
            "value": address["pairwise"],
            "ci": address.get("pairwise_ci"),
            "reading": _reading(address.get("pairwise_ci"), 0.95),
        }
    b1 = found["rerank"].get("e2", {}).get("held_out", {}).get("address_primary", {})
    if b1:
        c = b1["gold_in_top"]
        ci = c.get("ci", {}).get("address_correct")
        expectations["R3"] = {
            "value": c["address_correct"],
            "ci": ci,
            "reading": _reading(ci, 0.90),
        }
    out = layout.RESULTS / RERANK_ID / name
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "rankings.npz", top=order, scores=scores.astype(np.float32))
    metrics = {
        "experiment": RERANK_ID,
        "configuration": name,
        "model": record,
        "depth": rc["depth"],
        "resolver_k": k,
        "queries": dict(
            sorted(Counter(f"{q['set']}/{q['split']}/{q['type']}" for q in queries).items())
        ),
        "pair_test": {
            lab: {kk: v for kk, v in m.items() if kk != "replicates"} for lab, m in measures.items()
        },
        "resolver": found,
        "expectations": expectations,
    }
    layout.write_json(out / "metrics.json", metrics)
    print(f"{RERANK_ID}/{name}: {headline(metrics)}")


def headline(metrics: dict[str, Any]) -> str:
    w = metrics["pair_test"]["rerank"]["primary"]
    w0 = next(iter(sorted(k for k in w if k.startswith("W"))), None)
    parts = []
    for label in ("rerank", "bm25"):
        cell = metrics["pair_test"][label]["primary"].get(w0 or "", {})
        held = {t: cell.get(t, {}).get("held_out", {}).get("overall", {}) for t in cell}
        parts.append(
            f"{label}: content={held.get('content', {}).get('pairwise')}"
            f" address={held.get('address_primary', {}).get('pairwise')}"
        )
    read = "  ".join(f"{k} {v['reading']} {v['value']}" for k, v in metrics["expectations"].items())
    return "  ".join(parts) + ("  " + read if read else "")


def status_rows(status: str) -> list[tuple[str, str, str, str]]:
    rows = []
    for path in sorted((layout.RESULTS / RERANK_ID).glob("*/metrics.json")):
        metrics = json.loads(path.read_text(encoding="utf-8"))
        rows.append((f"{RERANK_ID}/{path.parent.name}", status, "run", headline(metrics)))
    return rows
