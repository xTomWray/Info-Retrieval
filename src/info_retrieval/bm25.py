"""BM25 retrieval with bm25s. The variant and parameters are part of the record."""

import bm25s

from info_retrieval.collection import Run


def retrieve(
    corpus: dict[str, str],
    queries: dict[str, str],
    *,
    k: int,
    k1: float,
    b: float,
    method: str,
    stopwords: str | None,
) -> Run:
    doc_ids = list(corpus)
    retriever = bm25s.BM25(k1=k1, b=b, method=method)
    retriever.index(
        bm25s.tokenize([corpus[d] for d in doc_ids], stopwords=stopwords, show_progress=False),
        show_progress=False,
    )
    query_ids = list(queries)
    indices, scores = retriever.retrieve(
        bm25s.tokenize([queries[q] for q in query_ids], stopwords=stopwords, show_progress=False),
        k=min(k, len(doc_ids)),
        show_progress=False,
    )
    return {
        qid: {doc_ids[int(i)]: float(s) for i, s in zip(indices[row], scores[row], strict=True)}
        for row, qid in enumerate(query_ids)
    }
