"""Day 4 reranking. Scaffold (🟩) = loading the models and scoring. YOURS (🟥) = `rerank()` at the bottom.

A cross-encoder reads (question, passage) TOGETHER and returns one relevance score per passage (higher = better;
the scale is arbitrary and differs per model, so only compare scores from the same model and the same question).

Models (both run locally on CPU via fastembed/ONNX, cached in spikes/out/models, licenses OK for commercial use):
  minilm  Xenova/ms-marco-MiniLM-L-6-v2   ~80 MB, Apache-2.0
  bge     BAAI/bge-reranker-base          ~1 GB,  MIT
Both read at most 512 tokens of (question + passage); our chunks are <= 400 cl100k tokens, so little is cut.

Decision rule (agreed 2026-11-25, before measuring): bge must find >= 2 more golden questions than minilm AND keep
p95 <= ~1 s for 50 passages on the Mac. Otherwise minilm.
"""

from __future__ import annotations

from functools import cache

import numpy as np
import psycopg

from corpus import ROOT
from search import hybrid_search

MODELS = {"minilm": "Xenova/ms-marco-MiniLM-L-6-v2", "bge": "BAAI/bge-reranker-base"}


@cache
def _model(name: str):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    return TextCrossEncoder(MODELS[name], cache_dir=str(ROOT / "spikes" / "out" / "models"))


def score(model: str, question: str, passages: list[str]) -> list[float]:
    """One relevance score per passage, same order as `passages`. Higher = more relevant."""
    return [float(s) for s in _model(model).rerank(question, passages, batch_size=64)]


def texts(conn: psycopg.Connection, ids: list[int]) -> list[str]:
    """Chunk texts for these ids, in the same order (heading path is the first line of each)."""
    by_id = dict(conn.execute("SELECT id, text FROM chunks WHERE id = ANY(%s)", (ids,)).fetchall())
    return [by_id[i] for i in ids]


def rerank(conn: psycopg.Connection, question: str, qvec: np.ndarray, k: int, model: str,
           candidates: int = 50) -> list[int]:
    """🟥 Retrieve `candidates` chunks with your hybrid search, rescore them with `score()`, return the top k ids.

    Use search.hybrid_search, texts() and score() above. Think about:
      - how many candidates to ask hybrid_search for (and what its own `candidates` argument should be);
      - keeping each id paired with its score while you sort.
    """
    # Use a hybrid search

    hybrid_rrf_ranking = hybrid_search(conn,question,qvec,candidates,candidates)
    chunks = texts(conn,hybrid_rrf_ranking)
    score_result = score(model,question,chunks)
    dict_of_scores = dict(zip(hybrid_rrf_ranking,score_result))
    sorted_chunks: list[int] = sorted(dict_of_scores,key=dict_of_scores.get,reverse=True)
    return sorted_chunks[:k]
    # raise NotImplementedError
