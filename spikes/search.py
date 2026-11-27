"""Day 4 🟥 YOURS: the three retrieval functions. Each returns chunk ids (chunks.id), best first.

The harness (day4_eval.py) calls them and scores the result the same way as Day 3 (recall@5, MRR@10).
Run it with:  uv run spikes/day4_eval.py            (methods whose function still raises are skipped)

Table you're querying (see pg_index.py):
    chunks(id int, file text, pages int[], heading text, text text, embedding vector(1536), tsv tsvector)
    tsv = to_tsvector('english', text), already computed and indexed (GIN).

`conn` is a psycopg 3 connection with pgvector registered, so you can pass a numpy vector as a query parameter:
    conn.execute("SELECT ... WHERE x = %s LIMIT %s", (value, k)).fetchall()
"""

from __future__ import annotations

import numpy as np
import psycopg


def keyword_search(conn: psycopg.Connection, question: str, k: int) -> list[int]:
    """Top-k chunk ids by full-text match.

    Pieces you need (Postgres docs, "Text Search Functions"):
      - turn the question into a tsquery: plainto_tsquery('english', %s)   <- start with this one
      - match:  tsv @@ <tsquery>
      - rank:   ts_rank_cd(tsv, <tsquery>)   (higher = better)
    Keep the 'english' config on both sides, otherwise stems won't line up.
    """

    sql = """  
           SELECT id
           FROM chunks,
               (SELECT replace(plainto_tsquery('english', %s)::text, '&', '|')::tsquery AS q) AS sub
           WHERE tsv @@ sub.q
           ORDER BY ts_rank(tsv,sub.q) DESC
           LIMIT %s
          """
    rows = conn.execute(sql,(question,k)).fetchall()
    return [row[0] for row in rows]
    


def vector_search(conn: psycopg.Connection, qvec: np.ndarray, k: int) -> list[int]:
    """Top-k chunk ids by embedding similarity.

    pgvector operators: <=> cosine distance (0 = identical), <#> negative inner product, <-> L2 distance.
    Smaller distance = more similar, so think about the ORDER BY direction.
    """
    sql = """ 
          SELECT id
          FROM chunks
          ORDER BY embedding <=> %s::vector
          LIMIT %s
          
          """

    rows = conn.execute(sql,(qvec,k)).fetchall()
    return [row[0] for row in rows]
   


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    """Reciprocal Rank Fusion: merge several ranked id lists into one.

    Each id scores sum over lists of 1 / (k + rank), rank starting at 1. Ids missing from a list get nothing
    from it. Return ids sorted by score, best first. Pure Python, no SQL.
    Why ranks and not raw scores? Think about what a ts_rank_cd of 0.4 and a cosine distance of 0.4 mean.
    """
    score_by_chunk_id = {}
    for search_type_result in rankings:
        for rank,chunk_id in enumerate(search_type_result,1):
                    score_by_chunk_id[chunk_id] = score_by_chunk_id.get(chunk_id,0) + 1/(k + rank)
    return sorted(score_by_chunk_id, key=score_by_chunk_id.get, reverse=True)
   


def hybrid_search(conn: psycopg.Connection, question: str, qvec: np.ndarray, k: int, candidates: int = 50) -> list[int]:
    """Fuse keyword + vector results with rrf() and return the top k.

    Fetch more than k from each side first (`candidates`), otherwise fusion has almost nothing to work with.
    """

    key_word_search_result = keyword_search(conn,question,candidates)
    vector_search_result = vector_search(conn,qvec,candidates)
    result = rrf([key_word_search_result,vector_search_result])
    return result[:k]

    
