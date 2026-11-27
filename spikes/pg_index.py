# /// script
# requires-python = ">=3.11"
# dependencies = ["pypdfium2>=4.30", "tiktoken", "numpy", "psycopg[binary]>=3.2", "pgvector>=0.3"]
# ///
"""Day 4: load the heading_aware chunks + their cached OpenAI embeddings into Postgres (pgvector + full-text).

Never calls the OpenAI API: it reuses the Day 3 embedding cache in spikes/out/emb/. If the chunks changed since
Day 3 (different hash), it stops and tells you to re-embed with retrieval_eval.py (which asks before paying).

Usage:  docker compose -f spikes/pg/docker-compose.yml up -d --wait
        uv run spikes/pg_index.py            # (re)creates the table and loads everything
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import psycopg
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).parent))
from chunkers import Chunk, heading_aware  # noqa: E402
from corpus import ROOT  # noqa: E402
from doc_lines import all_docs  # noqa: E402

DSN = "postgresql://spike:spike@127.0.0.1:5435/rag"
EMBEDDER = "openai-3-small"
DIM = 1536

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
DROP TABLE IF EXISTS chunks;
CREATE TABLE chunks (
    id        integer PRIMARY KEY,          -- position in the Day 3 chunk list (= row of the embedding cache)
    file      text    NOT NULL,
    pages     int[]   NOT NULL,
    heading   text    NOT NULL,
    text      text    NOT NULL,             -- what was embedded; heading path is its first line
    embedding vector({DIM}) NOT NULL,       -- OpenAI vectors are unit length, so cosine = dot product
    -- Full-text: 'english' config = lowercase, drop stop words (the, a, to...), stem (members -> member).
    tsv       tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
-- No vector index on purpose: ~10k rows is a fast exact scan, and an approximate index (HNSW) would add its
-- own misses to the numbers we are trying to measure. The platform adds HNSW and measures its recall separately.
"""


def load_chunks() -> list[Chunk]:
    chunks: list[Chunk] = []
    for file, lines in all_docs().items():  # same order as Day 3, so row i == embedding i
        chunks += heading_aware(file, lines)
    return chunks


def main() -> None:
    chunks = load_chunks()
    h = hashlib.sha256("\x00".join(c.text for c in chunks).encode()).hexdigest()[:16]
    cache = ROOT / "spikes" / "out" / "emb" / f"heading_aware__{EMBEDDER}__{h}.npy"
    if not cache.exists():
        sys.exit(f"No cached embeddings for these chunks ({cache.name}). The chunker output changed since Day 3.\n"
                 f"Re-embed with: uv run spikes/retrieval_eval.py -c heading_aware -e {EMBEDDER} --paid-ok")
    vecs = np.load(cache)
    assert len(vecs) == len(chunks), "cache and chunk list disagree"

    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(SCHEMA)
        register_vector(conn)
        with conn.cursor().copy("COPY chunks (id, file, pages, heading, text, embedding) FROM STDIN WITH (FORMAT BINARY)") as cp:
            cp.set_types(["int4", "text", "int4[]", "text", "text", "vector"])
            for i, (c, v) in enumerate(zip(chunks, vecs)):
                # Postgres text can't hold NUL. pdfium returns U+0000 for glyphs its font can't map (emojis, F25).
                cp.write_row((i, c.file, c.pages, c.heading.replace("\x00", ""), c.text.replace("\x00", ""),
                              v.astype(np.float32)))
        n = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        size = conn.execute("SELECT pg_size_pretty(pg_total_relation_size('chunks'))").fetchone()[0]
    print(f"loaded {n} chunks ({size}) from {cache.name}")


if __name__ == "__main__":
    main()
