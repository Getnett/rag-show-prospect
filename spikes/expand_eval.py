# /// script
# requires-python = ">=3.11"
# dependencies = ["pypdfium2>=4.30", "pyyaml>=6.0", "tiktoken", "numpy", "psycopg[binary]>=3.2", "pgvector>=0.3",
#                 "openai>=1.40", "fastembed>=0.4"]
# ///
"""Day 5 part 4 harness (🟩): does neighbour expansion put the WHOLE answer in front of the LLM, and at what size?

For every golden question with sources: ADR-018 retrieval top 5 -> context A = those 5 chunks;
context B = expand(top 5, budget). "Answer complete" = every needed evidence quote is somewhere in the context
(need_all questions need all of them, others need one). Size = cl100k tokens of the context (what the LLM reads).

Free: cached query vectors (q19 uses its raw text here, as on Day 4), local reranker.
Usage:  uv run spikes/expand_eval.py                 # budgets 300, 600, 1200
        uv run spikes/expand_eval.py -b 600 --show q13
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

import psycopg
import yaml
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).parent))
import rerank  # noqa: E402
from day4_eval import fetch, query_vectors  # noqa: E402
from expand import expand, tokens  # noqa: E402
from pg_index import DSN  # noqa: E402
from retrieval_eval import GOLDEN, score_question  # noqa: E402

TOP = 5


def complete(conn, q: dict, ids: list[int]) -> bool:
    ctx = fetch(conn, ids)
    return score_question(q, ctx, k_recall=len(ctx), k_mrr=len(ctx))[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-b", "--budgets", nargs="+", type=int, default=[300, 600, 1200])
    ap.add_argument("--show", nargs="*", default=[], help="print the expanded context ids/headings for these questions")
    args = ap.parse_args()

    qs = [q for q in yaml.safe_load(Path(GOLDEN).read_text())["questions"] if q.get("sources")]
    qvecs = query_vectors([q["question"] for q in qs], paid_ok=False)
    with psycopg.connect(DSN) as conn:
        register_vector(conn)
        text = lambda ids: [c.text for c in fetch(conn, ids)]  # noqa: E731
        hits = {q["id"]: rerank.rerank(conn, q["question"], qvecs[q["question"]], TOP, "minilm", candidates=20)
                for q in qs}
        base = {q["id"]: complete(conn, q, hits[q["id"]]) for q in qs}
        base_tok = [sum(map(tokens, text(hits[q["id"]]))) for q in qs]
        print(f"\n| Context | answer complete | median tokens | max tokens | newly complete | lost |")
        print("|---|---|---|---|---|---|")
        print(f"| top {TOP} only | {sum(base.values())}/{len(qs)} | {statistics.median(base_tok):.0f} | {max(base_tok)} | — | — |")
        for b in args.budgets:
            ctx = {q["id"]: expand(conn, hits[q["id"]], b) for q in qs}
            ok = {q["id"]: complete(conn, q, ctx[q["id"]]) for q in qs}
            tok = [sum(map(tokens, text(ctx[q["id"]]))) for q in qs]
            new = [i for i in ok if ok[i] and not base[i]]
            lost = [i for i in ok if base[i] and not ok[i]]
            print(f"| top {TOP} + expand({b}) | {sum(ok.values())}/{len(qs)} | {statistics.median(tok):.0f} | "
                  f"{max(tok)} | {', '.join(new) or '—'} | {', '.join(lost) or '—'} |")
            for qid in args.show:
                print(f"\n  {qid} @ budget {b}:")
                for c in fetch(conn, ctx[qid]):
                    mark = "HIT " if c.meta["id"] in hits[qid] else "    "
                    print(f"    {mark}{c.meta['id']:>5} {c.file.split('/')[-1]} [{c.heading[-70:]}]")


if __name__ == "__main__":
    main()
