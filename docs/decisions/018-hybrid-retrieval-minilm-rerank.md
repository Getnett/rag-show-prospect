# ADR-018: Hybrid retrieval (FTS OR + pgvector, RRF) with a MiniLM reranker on 20 candidates
- **Status:** Accepted for Week 0 Day 5 and build week 1. Re-check on the 60-question golden set.
- **Date:** 2026-11-27

## Context
Day 4 compared four ways of finding chunks, on the ADR-017 index (3,405 heading_aware chunks, OpenAI text-embedding-3-small, Postgres 17 + pgvector). Golden set g20-v1, 14 scored questions; one question = 0.07 recall. Numbers and commands are in `docs/experiments.md`.

| Retriever | recall@5 | MRR@10 | p95 latency (Mac M2 Max) |
|---|---|---|---|
| keyword FTS, all words required (AND) | 0.43 | 0.35 | ~1 ms |
| keyword FTS, any word (OR) | 0.57 | 0.45 | ~17 ms |
| vector | 0.57 | 0.52 | ~16 ms |
| hybrid RRF (keyword OR + vector) | 0.64 | 0.57 | ~22 ms |
| hybrid → MiniLM rerank, 50 candidates | 0.79 | 0.69 | ~2.0 s |
| **hybrid → MiniLM rerank, 20 candidates** | **0.79** | **0.73** | **~0.68 s** |
| hybrid → bge-reranker-base, 50 candidates | 0.79 | 0.56 | ~10.3 s |

Constraint: the production VM is 2 vCPU / 2 GB (ADR-014), and the widget shows time to first token, so retrieval latency is visible to every visitor.

## Options
1. **Vector only.** Simplest. Misses exact terms and rare words (q09 at rank 7).
2. **Hybrid RRF, no reranker.** +1 question, ~20 ms. Still misses table rows and two-part answers.
3. **Hybrid + MiniLM-L-6 reranker (80 MB) on 20 candidates.** +3 questions vs vector, best MRR, ~0.7 s on the Mac.
4. **Hybrid + bge-reranker-base (1 GB).** Rule set before measuring (2026-11-25): it must find ≥ 2 more questions than MiniLM **and** keep p95 ≤ ~1 s for 50 passages. Result: 0 more questions, lower MRR, 10–12 s. Rejected on both counts.

## Decision
Option 3.
- **Keyword side:** `plainto_tsquery('english', q)` with `&` replaced by `|`, ranked by `ts_rank`. `plainto_tsquery` cleans visitor text first (stop words, stems, punctuation), so the OR query never fails on odd input. Empty or stop-word-only questions give 0 keyword results, and vector search carries them.
- **Fusion:** RRF with k = 60, 50 candidates from each side. RRF uses ranks, not scores, because `ts_rank` and cosine distance are on unrelated scales.
- **Rerank:** the top 20 fused chunks are scored by `Xenova/ms-marco-MiniLM-L-6-v2` (Apache-2.0, ONNX on CPU via fastembed). The top k go to the LLM.

## Trade-offs and consequences
- **Latency.** Reranking is ~97% of retrieval time. On the 2-vCPU VM it will be slower than on the Mac: measure there (Day 7 / build week 1). If p95 is too high, the levers are fewer candidates (10–15), shorter passages for the reranker (heading + first N tokens), or the int8 model.
- **Small eval set.** 0.64 → 0.79 is 2 questions. 50 vs 20 candidates is equal on recall; the MRR gain is small. All of this is re-checked on 60 questions.
- **Not like-for-like with ADR-017's baseline.** fixed_512 was never run through hybrid + rerank. ADR-017's switch rule is met (0.79 > 0.71); a full re-run of fixed_512 through this pipeline goes on the 60-question check list.
- **What this does not fix.** Follow-up questions with pronouns (q19: query rewriting, Day 5). Answers spread over separate chunks (q06, q13: neighbour expansion, next).
- **`ts_rank` favours long chunks that repeat common words.** `ts_rank_cd` (proximity) or length normalization is an untested lever.
- **No vector index yet** (exact scan of 3,405 rows, ~8 ms). The platform adds HNSW and measures its recall separately, so ANN misses don't hide inside retrieval numbers.

## How I'd explain it to a client
"We search two ways, by exact words and by meaning, and merge the results, because each catches what the other misses. Then a small model rereads the 20 best passages next to the question and puts the real answer on top. On our test set that took us from finding 8 of 14 answers to 11 of 14, for about half a second."
