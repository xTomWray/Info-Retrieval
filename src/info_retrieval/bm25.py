"""BM25 retrieval with bm25s. The variant and parameters are part of the record."""

import bm25s
import Stemmer

from info_retrieval.collection import Run

TIE_MARGIN = 100


def retrieve(
    corpus: dict[str, str],
    queries: dict[str, str],
    *,
    k: int,
    k1: float,
    b: float,
    method: str,
    stopwords: str | None,
    stemmer: str | None = None,
) -> Run:
    """Rank ``corpus`` for each query; ``stemmer`` is a Snowball language such as english."""
    stem = Stemmer.Stemmer(stemmer) if stemmer else None
    doc_ids = list(corpus)
    retriever = bm25s.BM25(k1=k1, b=b, method=method)
    retriever.index(
        bm25s.tokenize(
            [corpus[d] for d in doc_ids], stopwords=stopwords, stemmer=stem, show_progress=False
        ),
        show_progress=False,
    )
    query_ids = list(queries)
    # Over-fetch, then cut after a total ordering: equal scores at the cut-off would
    # otherwise let the library decide which of several tied passages is returned.
    indices, scores = retriever.retrieve(
        bm25s.tokenize(
            [queries[q] for q in query_ids], stopwords=stopwords, stemmer=stem, show_progress=False
        ),
        k=min(k + TIE_MARGIN, len(doc_ids)),
        show_progress=False,
    )
    run: Run = {}
    for row, qid in enumerate(query_ids):
        scored = [
            (doc_ids[int(i)], float(s)) for i, s in zip(indices[row], scores[row], strict=True)
        ]
        ranked = sorted(scored, key=lambda item: (-item[1], item[0]))
        if (
            len(ranked) == k + TIE_MARGIN
            and len(ranked) < len(doc_ids)
            and ranked[k - 1][1] == ranked[-1][1]
        ):
            raise ValueError(f"query {qid}: more than {TIE_MARGIN} documents tie at rank {k}")
        run[qid] = dict(ranked[:k])
    return run
