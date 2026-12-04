# /// script
# requires-python = ">=3.11"
# dependencies = ["pypdfium2>=4.30", "pyyaml>=6.0", "tiktoken", "numpy", "psycopg[binary]>=3.2", "pgvector>=0.3",
#                 "openai>=1.40", "fastembed>=0.4"]
# ///
"""Day 5 part 2 (scaffold): run a grounded prompt on a few golden questions and show what the model does.

Pipeline per question: ADR-018 retrieval (hybrid -> MiniLM rerank, top 5) -> ADR-019 band from vector top-1 ->
pages formatted as "[c1] heading\\ntext" blocks -> LLM with your prompt file as the system message.
Prints the band, the pages (ID, file, page, first words), the answer, and which [cN] IDs it cited (and any IDs that
don't exist). Whether a cited page really SUPPORTS the sentence is not checked here: that check is yours (next step).

Model: Groq free tier (zero data retention), openai/gpt-oss-20b by default. Only golden questions / public docs go to
it (ADR-005: no real visitor chats on free tiers). Free, but rate limited.

Usage:
  uv run spikes/ground_test.py                                  # q14 q03 q17 q12 with prompts/grounded_v1.txt
  uv run spikes/ground_test.py -i q14 q19 -p spikes/prompts/grounded_v2.txt
  uv run spikes/ground_test.py --no-band                        # call the LLM even when the band says abstain
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import psycopg
import yaml
from openai import OpenAI
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).parent))
import rerank  # noqa: E402
from corpus import ROOT  # noqa: E402
from day4_eval import query_vectors  # noqa: E402
from pg_index import DSN  # noqa: E402
from retrieval_eval import GOLDEN, _env  # noqa: E402

TOP_K = 5
ABSTAIN_BELOW, CARD_BELOW = 0.35, 0.55  # ADR-019 (revised 2026-12-03)
CITE = re.compile(r"\[c(\d+)\]")


def band(vec_top1: float) -> str:
    return "abstain" if vec_top1 < ABSTAIN_BELOW else "answer+card" if vec_top1 < CARD_BELOW else "answer"


def pages(conn, ids: list[int]) -> list[dict]:
    rows = {r[0]: r for r in conn.execute("SELECT id, file, pages, heading, text FROM chunks WHERE id = ANY(%s)", (ids,))}
    return [{"cid": f"c{n}", "id": i, "file": rows[i][1].split("/")[-1], "pages": rows[i][2], "text": rows[i][4]}
            for n, i in enumerate(ids, 1)]


def user_message(question: str, ctx: list[dict]) -> str:
    blocks = "\n\n".join(f"[{p['cid']}] {p['text']}" for p in ctx)  # text already starts with its heading path
    return f"Pages:\n\n{blocks}\n\nQuestion: {question}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-i", "--ids", nargs="+", default=["q14", "q03", "q17", "q12"])
    ap.add_argument("-p", "--prompt", default=str(ROOT / "spikes" / "prompts" / "grounded_v1.txt"))
    ap.add_argument("-m", "--model", default="openai/gpt-oss-20b")
    ap.add_argument("--no-band", action="store_true", help="call the LLM even in the abstain band")
    args = ap.parse_args()

    system = Path(args.prompt).read_text()
    qs = {q["id"]: q for q in yaml.safe_load(Path(GOLDEN).read_text())["questions"]}
    chosen = [qs[i] for i in args.ids]
    qvecs = query_vectors([q["question"] for q in chosen], paid_ok=False)
    llm = OpenAI(api_key=_env("GROQ_API_KEY"), base_url="https://api.groq.com/openai/v1", timeout=60)

    with psycopg.connect(DSN) as conn:
        register_vector(conn)
        for q in chosen:
            qv = qvecs[q["question"]]
            vec = conn.execute("SELECT 1 - (embedding <=> %s::vector) FROM chunks ORDER BY embedding <=> %s::vector LIMIT 1",
                               (qv, qv)).fetchone()[0]
            b = band(vec)
            ctx = pages(conn, rerank.rerank(conn, q["question"], qv, TOP_K, "minilm", candidates=20))
            print(f"\n{'=' * 100}\n{q['id']} ({q['category']}): {q['question']}\nvector top-1 {vec:.3f} -> band: {b}")
            for p in ctx:
                print(f"  [{p['cid']}] {p['file']} p{p['pages']}  {' '.join(p['text'].split())[:90]!r}")
            if b == "abstain" and not args.no_band:
                print("\nANSWER: (no LLM call: abstain band, show the email card)")
                continue
            t0 = time.perf_counter()
            r = llm.chat.completions.create(model=args.model, temperature=0,
                                            messages=[{"role": "system", "content": system},
                                                      {"role": "user", "content": user_message(q["question"], ctx)}])
            answer = r.choices[0].message.content or ""
            cited = sorted({f"c{n}" for n in CITE.findall(answer)}, key=lambda c: int(c[1:]))
            unknown = [c for c in cited if c not in {p["cid"] for p in ctx}]
            print(f"\nANSWER ({(time.perf_counter() - t0):.1f} s, {r.usage.prompt_tokens} in / {r.usage.completion_tokens} out):\n{answer}")
            print(f"\ncited: {cited or 'none'}" + (f"   UNKNOWN IDs: {unknown}" if unknown else ""))


if __name__ == "__main__":
    main()
