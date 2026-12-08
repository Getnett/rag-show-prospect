# Spend ledger

Budget: **$5–10 total paid credit**, for final eval runs and demos only. Every paid call is approved first and logged here.
Cost is estimated from token counts; check the OpenAI usage page for the exact figure.
Guardrails: a hard usage limit is set in the provider dashboard **and** the in-app daily/total cap.
- 2026-11-05: OpenAI dashboard hard limit set to **$5** (done by me; not visible to the assistant).

| Date | Provider | Model | Purpose | Calls | Input tok | Output tok | Cost ($) | Running total ($) | Approved by |
|---|---|---|---|---|---|---|---|---|---|
| — | — | — | — | — | — | — | 0.00 | 0.00 | — |
| 2026-11-16 | OpenAI | text-embedding-3-small | Day 3: embed corpus with 3 chunkers + 20 golden questions x3 | 25 batches | ~1,471,000 (estimate from tiktoken) | — | ~0.029 | ~0.029 | user, in chat ("Yes, run it") |
| 2026-11-22 | OpenAI | text-embedding-3-small | Day 4: embed the 20 golden questions once (cached in spikes/out/emb/queries__openai-3-small.json) | 1 | 195 (API usage) | — | ~0.000004 | ~0.029 | user, in chat ("Yes, run it") |
| 2026-12-08 | OpenAI | text-embedding-3-small | Day 5: embed the rewritten q19 "Can the public link be set to expire?" (cached in the same query file) | 1 | ~9 (cl100k count; API usage line not captured) | — | ~0.0000002 | ~0.029 | user, in chat ("Yes, run it") |

## Prices used (verify before each paid run)
| Date checked | Model | $/M input | $/M output | Source |
|---|---|---|---|---|
| 2026-11-04 | text-embedding-3-small | 0.02 | — | developers.openai.com/api/docs/pricing |
| 2026-11-04 | gpt-5-nano | 0.05 | 0.40 | same |
| 2026-11-04 | gpt-4o-mini | 0.15 | 0.60 | same |
