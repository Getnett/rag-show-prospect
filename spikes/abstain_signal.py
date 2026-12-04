# /// script
# requires-python = ">=3.11"
# dependencies = ["pypdfium2>=4.30", "pyyaml>=6.0", "tiktoken", "numpy", "psycopg[binary]>=3.2", "pgvector>=0.3",
#                 "openai>=1.40", "fastembed>=0.4"]
# ///
"""Day 5 part 1 (scaffold): which retrieval score separates answerable from unanswerable questions?

For every golden question it logs two "confidence" signals from the ADR-018 pipeline:
  vec_top1     cosine similarity of the best vector match (1 - distance; higher = closer)
  rerank_top1  MiniLM score of the best of the 20 hybrid candidates (raw logit; higher = more relevant)
and whether the top-ranked chunk is actually the right one (answerable questions only).

Free: query embeddings come from the Day 4 cache, MiniLM runs locally. Writes spikes/out/day5_abstain.json.
Usage:  uv run spikes/abstain_signal.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import psycopg
import yaml
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).parent))
import rerank  # noqa: E402
import search  # noqa: E402
from corpus import ROOT  # noqa: E402
from day4_eval import fetch, query_vectors  # noqa: E402
from pg_index import DSN  # noqa: E402
from retrieval_eval import GOLDEN, score_question  # noqa: E402

CANDIDATES = 20  # ADR-018


def signals(conn, question: str, qvec) -> tuple[float, float, list[int]]:
    vec = conn.execute("SELECT 1 - (embedding <=> %s::vector) FROM chunks ORDER BY embedding <=> %s::vector LIMIT 1",
                       (qvec, qvec)).fetchone()[0]
    ids = search.hybrid_search(conn, question, qvec, CANDIDATES, CANDIDATES)
    scores = rerank.score("minilm", question, rerank.texts(conn, ids))
    ranked = [i for _, i in sorted(zip(scores, ids), reverse=True)]
    return float(vec), max(scores), ranked


def misordered(pos: list[float], neg: list[float]) -> int:
    """Pairs (answerable, no-answer) where the no-answer question scores >= the answerable one. 0 = perfect split."""
    return sum(n >= p for p in pos for n in neg)


def main() -> None:
    questions = yaml.safe_load(Path(GOLDEN).read_text())["questions"]
    qvecs = query_vectors([q["question"] for q in questions], paid_ok=False)
    rows = []
    with psycopg.connect(DSN) as conn:
        register_vector(conn)
        rerank.score("minilm", "warm-up", ["warm-up"])
        for q in questions:
            vec, rr, ranked = signals(conn, q["question"], qvecs[q["question"]])
            answerable = bool(q.get("sources"))
            right_at = score_question(q, fetch(conn, ranked[:10]))[2] if answerable else None
            rows.append({"id": q["id"], "category": q["category"], "answerable": answerable, "vec_top1": vec,
                         "rerank_top1": rr, "rerank_prob": 1 / (1 + math.exp(-rr)), "right_chunk_rank": right_at,
                         "question": q["question"]})

    rows.sort(key=lambda r: r["rerank_top1"], reverse=True)
    print("\n| id | category | answerable | right chunk at | vec_top1 | rerank_top1 (logit) | rerank prob |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        at = "-" if r["right_chunk_rank"] is None and not r["answerable"] else (r["right_chunk_rank"] or "miss")
        print(f"| {r['id']} | {r['category']} | {'yes' if r['answerable'] else 'NO'} | {at} | {r['vec_top1']:.3f} | "
              f"{r['rerank_top1']:+.2f} | {r['rerank_prob']:.3f} |")

    for name in ("vec_top1", "rerank_top1"):
        pos = [r[name] for r in rows if r["answerable"]]
        neg = [r[name] for r in rows if not r["answerable"]]
        print(f"\n{name}: answerable min {min(pos):.3f} / median {sorted(pos)[len(pos)//2]:.3f}; "
              f"no-answer max {max(neg):.3f}; misordered pairs {misordered(pos, neg)} of {len(pos) * len(neg)}")
    (ROOT / "spikes" / "out" / "day5_abstain.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
