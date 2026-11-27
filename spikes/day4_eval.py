# /// script
# requires-python = ">=3.11"
# dependencies = ["pypdfium2>=4.30", "pyyaml>=6.0", "tiktoken", "numpy", "psycopg[binary]>=3.2", "pgvector>=0.3",
#                 "openai>=1.40", "fastembed>=0.4"]
# ///
"""Day 4 harness: score each retrieval method in search.py on the golden set (heading_aware + OpenAI chunks in
Postgres). Same scoring as Day 3 (evidence text, recall@5, MRR@10), plus query latency.

Usage:
  uv run spikes/day4_eval.py                         # every method that's implemented
  uv run spikes/day4_eval.py -m keyword --show-misses
  uv run spikes/day4_eval.py -q "notificationRefreshInterval" -m keyword vector   # try one ad-hoc query

Query embeddings are cached in spikes/out/emb/queries__openai-3-small.json. A question not in the cache needs one
OpenAI call (fractions of a cent): the script stops unless --paid-ok is given.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import psycopg
import yaml
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).parent))
import rerank  # noqa: E402
import search  # noqa: E402
from chunkers import Chunk  # noqa: E402
from corpus import ROOT  # noqa: E402
from pg_index import DSN  # noqa: E402
from retrieval_eval import GOLDEN, _env, score_question  # noqa: E402

QCACHE = ROOT / "spikes" / "out" / "emb" / "queries__openai-3-small.json"
K = 10  # retrieve top 10: recall@5 and MRR@10 both come from this list

METHODS = {
    "keyword": lambda conn, q, v: search.keyword_search(conn, q, K),
    "vector": lambda conn, q, v: search.vector_search(conn, v, K),
    "hybrid": lambda conn, q, v: search.hybrid_search(conn, q, v, K),
    "rerank-minilm": lambda conn, q, v: rerank.rerank(conn, q, v, K, "minilm"),
    "rerank-bge": lambda conn, q, v: rerank.rerank(conn, q, v, K, "bge"),
    "rerank-minilm-20": lambda conn, q, v: rerank.rerank(conn, q, v, K, "minilm", candidates=20),
}


def bench(conn, questions: list[dict], qvecs: dict) -> None:
    """Rerank latency alone (model time, no SQL): p50/p95 over the golden questions for 20 and 50 passages."""
    print("\n| Reranker | passages | p50 ms | p95 ms |\n|---|---|---|---|")
    for model in rerank.MODELS:
        rerank.score(model, "warm-up", ["warm-up"])  # first call loads the model; don't time that
        for n in (20, 50):
            lat = []
            for q in questions:
                passages = rerank.texts(conn, search.hybrid_search(conn, q["question"], qvecs[q["question"]], n, n))
                t0 = time.perf_counter()
                rerank.score(model, q["question"], passages)
                lat.append((time.perf_counter() - t0) * 1000)
            print(f"| {model} | {n} | {statistics.median(lat):.0f} | {statistics.quantiles(lat, n=20)[-1]:.0f} |")


def query_vectors(texts: list[str], paid_ok: bool) -> dict[str, np.ndarray]:
    cache = json.loads(QCACHE.read_text()) if QCACHE.exists() else {}
    missing = [t for t in texts if t not in cache]
    if missing:
        if not paid_ok:
            sys.exit(f"{len(missing)} queries need an OpenAI embedding call (~${sum(len(t) for t in missing) / 4 / 1e6 * 0.02:.6f}). "
                     "Re-run with --paid-ok after approval.")
        from openai import OpenAI
        r = OpenAI(api_key=_env("OPENAI_API_KEY")).embeddings.create(model="text-embedding-3-small", input=missing)
        cache.update({t: d.embedding for t, d in zip(missing, r.data)})
        QCACHE.parent.mkdir(parents=True, exist_ok=True)
        QCACHE.write_text(json.dumps(cache))
        print(f"embedded {len(missing)} queries ({r.usage.total_tokens} tokens) - log it in docs/spend-ledger.md")
    return {t: np.array(cache[t], dtype=np.float32) for t in texts}


def fetch(conn: psycopg.Connection, ids: list[int]) -> list[Chunk]:
    rows = {r[0]: r for r in conn.execute("SELECT id, file, pages, heading, text FROM chunks WHERE id = ANY(%s)", (ids,))}
    return [Chunk(rows[i][1], rows[i][2], rows[i][4], rows[i][3], {"id": i}) for i in ids if i in rows]


def implemented(conn, name: str, qvec: np.ndarray) -> bool:
    try:
        METHODS[name](conn, "test", qvec)
        return True
    except NotImplementedError:
        return False


def evaluate(conn, name: str, questions: list[dict], qvecs: dict, show_misses: bool) -> dict:
    per_cat: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    lat, misses = [], []
    for q in questions:
        t0 = time.perf_counter()
        ids = METHODS[name](conn, q["question"], qvecs[q["question"]])
        lat.append((time.perf_counter() - t0) * 1000)
        if not q.get("sources"):
            continue
        ranked = fetch(conn, ids)
        hit, rr, rank = score_question(q, ranked)
        per_cat[q["category"]].append((hit, rr))
        if not hit:
            misses.append((q, ranked, rank))
    scored = [x for v in per_cat.values() for x in v]
    if show_misses:
        print(f"\n### Misses: {name}")
        for q, ranked, rank in misses:
            top = ranked[0] if ranked else None
            where = f"rank {rank}" if rank else "not in top 10"
            print(f"- {q['id']} ({q['category']}, {where}, {len(ranked)} results): {q['question']!r}")
            if top:
                print(f"    top: {top.file.split('/')[-1]} p{top.pages} [{top.heading[:70]}] {' '.join(top.text.split())[:100]!r}")
    return {
        "method": name, "n": len(scored),
        "recall5": sum(h for h, _ in scored) / len(scored), "mrr10": sum(r for _, r in scored) / len(scored),
        "per_cat": {c: sum(h for h, _ in v) / len(v) for c, v in per_cat.items()},
        "p50_ms": statistics.median(lat), "p95_ms": statistics.quantiles(lat, n=20)[-1],
        "misses": [q["id"] for q, _, _ in misses],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-m", "--methods", nargs="+", choices=list(METHODS), default=list(METHODS))
    ap.add_argument("-q", "--query", help="run one ad-hoc query and print the top 5 per method")
    ap.add_argument("--show-misses", action="store_true")
    ap.add_argument("--bench", action="store_true", help="time the rerankers on 20 and 50 passages")
    ap.add_argument("--paid-ok", action="store_true", help="allow the (tiny) OpenAI query-embedding call")
    args = ap.parse_args()

    questions = yaml.safe_load(Path(GOLDEN).read_text())["questions"]
    texts = [args.query] if args.query else [q["question"] for q in questions]
    qvecs = query_vectors(texts, args.paid_ok)

    with psycopg.connect(DSN) as conn:
        register_vector(conn)
        anyvec = next(iter(qvecs.values()))
        methods = [m for m in args.methods if implemented(conn, m, anyvec)]
        skipped = set(args.methods) - set(methods)
        if skipped:
            print(f"skipped (not implemented yet): {', '.join(sorted(skipped))}")
        if args.bench:
            return bench(conn, questions, qvecs)
        if args.query:
            for m in methods:
                print(f"\n## {m}")
                for c in fetch(conn, METHODS[m](conn, args.query, qvecs[args.query])[:5]):
                    print(f"  {c.meta['id']:>5} {c.file.split('/')[-1]} p{c.pages} [{c.heading[:60]}] {' '.join(c.text.split())[:90]!r}")
            return
        results = [evaluate(conn, m, questions, qvecs, args.show_misses) for m in methods]

    if not results:
        return
    cats = sorted({c for r in results for c in r["per_cat"]})
    print(f"\n| Method | recall@5 | MRR@10 | p50 ms | p95 ms | " + " | ".join(cats) + " |")
    print("|---|---|---|---|---|" + "---|" * len(cats))
    for r in results:
        print(f"| {r['method']} | {r['recall5']:.2f} | {r['mrr10']:.2f} | {r['p50_ms']:.0f} | {r['p95_ms']:.0f} | "
              + " | ".join(f"{r['per_cat'].get(c, 0):.2f}" for c in cats) + " |")
    print("\nMissed:")
    for r in results:
        print(f"- {r['method']}: {r['misses']}")
    (ROOT / "spikes" / "out" / "day4_results.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
