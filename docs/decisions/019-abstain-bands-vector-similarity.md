# ADR-019: Three confidence bands on vector top-1 similarity
- **Status:** Accepted, provisional. Re-tune on the 60-question golden set and whenever the embedding model changes.
- **Date:** 2026-12-02, **revised 2026-12-03** (q14 was mislabelled; upper cut 0.59 → 0.55)

## Context
The widget needs three behaviours (grilling Q2/Q3): **answer**, **answer + email follow-up card**, **abstain + card**. Two free signals come out of the ADR-018 pipeline for every question:
- the cosine similarity of the best vector match (`vec_top1`);
- the MiniLM reranker score of the best of the 20 hybrid candidates (`rerank_top1`).

Measured on g20-v1 after relabelling q14 (it was marked unanswerable, but two pages say the Community edition is "100% free"; F29): 15 answerable and 5 no-answer questions (2 in-domain unanswerable, 2 off-topic, 1 injection). Full table in `docs/experiments.md` (Day 5).

| Signal | Answerable min / median | No-answer max | Misordered pairs (of 75) |
|---|---|---|---|
| vec_top1 | 0.433 / 0.616 | 0.496 (q17) | **4** |
| rerank_top1 | −3.63 / +5.97 | +0.22 (q04) | 5 |

(With the wrong q14 label: 10/84 vs 13/84 pairs, and q14 looked like an unanswerable question no threshold could catch.)

## Options
1. **Reranker score.** Very confident at the extremes, but correct table rows score low (q10 −0.30, q11 −1.00).
2. **Vector similarity.** Fewer misordered pairs, no table-row penalty.
3. **Both combined.** More tuning knobs on 20 questions means more overfitting; revisit on 60.

## Decision
Option 2, with these bands:

| vec_top1 | Behaviour |
|---|---|
| < 0.35 | abstain + email card (no LLM call) |
| 0.35 – 0.55 | answer + email card |
| ≥ 0.55 | answer |

- **Lower cut 0.35:** the middle of the gap between the off-topic questions (≤ 0.25) and the lowest answerable one (0.433), so a new question has room on both sides.
- **Upper cut 0.55:** every no-answer question is at or below 0.496; 0.55 leaves a 0.054 margin above it, because **a wrong answer is worse than an extra card**. The card doesn't hide the answer; it only offers a human follow-up. (0.50 was rejected: 0.004 above q17, overfit. The first version's 0.59 existed only to catch the mislabelled q14.)

## Trade-offs and consequences
- **On g20:** 0 answerable questions refused; all 5 no-answer questions abstain or get the card. Cost: 5 of 15 good answers also show the card (q06, q10, q11, q19, q20).
- **The groups overlap between 0.433 and 0.496** (q11 answerable vs q04, q03, q17). Scores can't separate that zone; the card covers it.
- **Scores only measure relevance, not whether the answer is there.** In-domain no-answer questions (q04, q03) land in the card band, not the abstain band. The grounded prompt and citation check (Day 5 part 2) are the real defence; the bands are the first layer (F28).
- **Tied to the embedding model.** Changing from OpenAI text-embedding-3-small changes every score, so the bands must be re-tuned (index drift).
- **follow-up questions are scored raw here.** q19 (0.496) will change once query rewriting lands.

## How I'd explain it to a client
"Before the bot answers, we check how close the best matching passage is to the question. If nothing in your docs is close, it doesn't guess: it offers an email follow-up. If the match is only moderate, it answers but also offers the follow-up. We set those lines on a test set, leaning towards caution, because a confident wrong answer costs you more than an extra 'want us to email you?'."
