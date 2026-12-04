# How to answer client questions

Built from the drills (CLAUDE.md §2, step 7). Each answer is short enough to say out loud.
**Rule:** say "we measured" only for what is in `docs/experiments.md`. Anything else is "we will" or "the design does".

## Ingestion

### "Your system says a document is 'Indexed'. How do I know the bot can actually read it?"
*Drill 2026-11-05. Status: the checks below are **designed, not built** (Day 2 / build week 1).*

> "'Indexed' doesn't just mean 'the file was processed'. For every page we check that real text came out: enough characters, and words that aren't glued together or garbled. Pages with no text, like scans, go through OCR. If a page still can't be read, the document is marked **Failed** with a plain reason like 'page 4 is an unreadable scan', so it never looks fine when it isn't. Then we prove it end to end: our test question set includes questions about scanned pages and tables, and you can open any source in the admin to see exactly the text the bot sees."

Why it works: it names the silent failure, gives the check, and gives the proof.
- **The silent failure:** a scan returns empty text with no error (we saw it on Day 1).
- **The check:** per-page text-quality signals.
- **The proof:** eval questions plus visible extracted text.

Evidence to point at:
- Day 1: a scanned page gave **0 characters and no error** with a naive parser.
- Day 1: the naive parser glued words together on **113 of 333 pages** of a *clean* manual; our chosen extractor had 0% (experiments.md).

Traps to avoid: don't say "OCR fixes it". OCR can produce garbage too (F03), and that's why there's a quality check *after* OCR.

### "Why don't you just run OCR on every page, to be safe?"
*Drill 2026-11-09. Status: **measured** in Day 2 (`docs/experiments.md`).*

My first answer: "OCR doesn't create reliable output; it can add unintended things, so even normal text gets read incorrectly." The core point is right; it lacked numbers and the time cost.

> "Because OCR is a guess, and the text inside a normal PDF is exact. On our tests, even a good scan came back about 99% right and a slightly damaged one about 88%, while the PDF's own text is 100%. So OCR'ing everything would make clean pages *worse*. It's also slow: about 1.5 seconds a page on a laptop, so a 300-page manual goes from seconds to about 8 minutes, and longer on a small server. So we OCR only the pages that are photos of text, and we check the readability of every page either way."

Why it works:
- **Quality:** OCR makes exact text worse.
- **Cost:** time per page, scaled to a real document.
- **What we do instead:** route only the pages that need it, and verify every page.

Evidence to point at:
- CER 0.008 on the real scan and 0.12 on light synthetic scans, vs exact native text.
- Median 1.5 s/page for OCR (Mac).
- Routing: 44/44, 0 needless OCR (ADR-016).

Traps to avoid:
- Don't say "OCR is unreliable" in general. It's very good on a clean scan, which is why we use it for scans.
- Don't promise speed numbers for the server until Day 7 measures them on the VM.

## Retrieval

### "Your own numbers show fixed-size chunking scored higher. Why did you pick the lower one?"
*Drill 2026-11-17. Status: **measured** in Day 3 (`docs/experiments.md`, ADR-017).*

My first answer: the set is only 20 questions, so we can't conclude fixed-size is better; fixed-size chunks lose structure, so citations are unclear; and chunks cut at random points can give incomplete answers or hallucinations. Right on the sample size and the citations. It lacked the numbers and a switch rule, and it claimed hallucination we haven't measured.

> "Because the gap is two questions out of fourteen, and that's noise, not a result. Both setups miss the same hard cases. What decides it is what the client sees: our chunks follow your document's sections, so every answer can cite 'Sharing > Public link shares, page 64' and show you the exact passage. Fixed-size chunks start and stop mid-sentence, so the citation points at an arbitrary slice. We haven't closed the door, though: we wrote down in advance that if the structured version is still behind after we add keyword search and reranking, we switch. And the test set grows to 60 questions before anything ships."

Why it works:
- **Puts the number in proportion:** 2 of 14 questions.
- **Names the client benefit:** clear citations and a readable source passage.
- **Shows it's a decision, not a preference:** a rule written down in advance, then re-checked on a bigger set.

Evidence to point at:
- recall@5 0.71 (fixed_512) vs 0.57 (heading_aware) with OpenAI embeddings; one question = 0.07.
- q20's list across pages 64–65 is one chunk with its heading in heading_aware.
- The switch rule is in ADR-017.

Traps to avoid:
- Don't say fixed-size chunks "cause hallucinations". We haven't measured generation yet (Day 5). Say "the citation points at an arbitrary slice", which is true and visible.
- Don't call fixed-size chunks "random". They're cut at fixed positions; the problem is that the positions ignore the content.

### "11 of 14 means 1 in 5 customers gets a wrong answer? And why pay for a reranker instead of a better AI model?"
*Drill 2026-11-27. Status: **measured** in Day 4 (`docs/experiments.md`, ADR-018). The "miss → I don't know" part is **designed, not built** (Day 5 abstain).*

My first answer: only the second half. The reranker reads the question and each passage side by side, so the LLM gets the passages that actually answer; keyword search chases repeated words and vector search grabs look-alike topics; the reranker is "like a human verifier". Right on the core idea. It skipped the scarier first question, used search jargon a client doesn't need, gave no numbers or costs, and "verifier" overclaims.

> "No. A missed passage isn't a wrong answer. When we don't find the passage, the bot is built to say 'I couldn't find that in your docs' and offer an email follow-up, not to guess. And we know exactly why the three misses happen: two answers are spread across several sections, and one is a follow-up like 'can *it* expire?', and both have fixes in progress. As for the model: even the best AI can only answer from what we hand it. If the right page isn't in front of it, a smarter model just writes a more convincing wrong answer. The reranker is a small model that runs on our own server, costs nothing per question and adds about half a second. It took us from 9 to 11 of 14 found. A bigger model would add cost to every answer and fix none of those."

Why it works:
- **Defuses the scary reading first:** a miss leads to "I don't know" plus escalation, not to a wrong answer.
- **Shows the misses are understood:** named causes with named fixes, not bad luck.
- **"Garbage in" in one sentence:** a better generator can't use a passage it never sees.
- **Cost in the client's terms:** free per question, half a second; a bigger model costs on every answer.

Evidence to point at:
- recall@5: hybrid 0.64 → hybrid + MiniLM rerank 0.79 (9 → 11 of 14 questions); MRR 0.57 → 0.73.
- Rerank p95 0.68 s on 20 candidates (Mac); local model, $0 per question.
- Remaining misses: q06 and q13 (multi-part answers), q19 (follow-up pronoun).

Traps to avoid:
- Don't say "the reranker verifies" anything. It reorders passages by relevance; checking that the answer matches its source is the citation-verification step (Day 5).
- Don't promise the miss becomes "I don't know" until the abstain threshold is built and measured (Day 5). Say "is built to", and keep it true.
- Don't quote 14 questions as a success rate for real traffic. It's a small test set; the 60-question set comes before launch.
- Skip the keyword-vs-vector internals unless the client asks. They want the outcome, not the mechanism.

### "Your bot shows citations. Doesn't that already prove the answer is correct?"
*Drill 2026-12-04. Status: **measured on a small hand set** (citation check 10/10 on 10 cases, Day 5, `docs/experiments.md`). Not yet wired into the chat flow or measured on real labelled answers.*

My first answer: "No." Search picks passages with similar wording that may not actually answer, and the LLM uses them anyway; so we run a second model, natural language inference, to check that the page really supports each sentence. Right on the core idea (similar ≠ supports, and a separate check is needed). But it blamed the search, while the real case was the AI adding a claim next to a correct citation; it used jargon ("vector similarity search", "natural language inference"); it gave no example; it said "100% confidence", which no check gives; and it didn't say what happens when a sentence fails.

> "No, and that's exactly why we check them. A citation only shows where the AI *says* it got something. In testing, our bot answered 'Is Nextcloud free?' correctly and cited the right page, but in the same breath added 'Nextcloud is open-source software', and that page never says so. It looked perfectly sourced. So after every answer, a second small model rereads each sentence next to the page it cites and asks: does this page actually say that? If it doesn't, the sentence is flagged and the visitor is offered a human follow-up instead of an unverified claim. It catches every made-up claim in our test cases so far, and we keep measuring it on real conversations."

Why it works:
- **A concrete story** the client can repeat: correct answer, real citation, one extra claim the page never made.
- **Plain words:** "rereads each sentence next to the page" instead of model names.
- **Says what happens on failure:** flag plus human follow-up, which ties back to the escalation card.
- **Honest scope:** "in our test cases so far" and "we keep measuring", not "100%".

Evidence to point at:
- gpt-oss-120b, prompt v4: "Nextcloud is open-source software [c2]"; c2 says "100% free" and "source code", never "open-source". NLI check: 0.20 → unsupported.
- Citation check: 10/10 on hand cases, 4/4 unsupported claims caught (Claude-written cases, small set).

Traps to avoid:
- Don't say "100%" or "guaranteed". The check is a small model with its own errors (F31), measured on 10 cases.
- Don't blame retrieval for this one. The page was right; the AI added something. Different failure, different fix.
- Don't name "NLI" or "entailment" unless asked. The client wants "it rereads the source", not the model family.
- Don't claim the check is live in the product yet. Today it's a tested component; say "is built to" until it's wired in.
