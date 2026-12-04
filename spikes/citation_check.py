# /// script
# requires-python = ">=3.11"
# dependencies = ["pypdfium2>=4.30", "pyyaml>=6.0", "tiktoken", "numpy", "psycopg[binary]>=3.2", "pgvector>=0.3",
#                 "fastembed>=0.4"]
# ///
"""Day 5 citation check. Scaffold (🟩) = the test cases + harness at the bottom. YOURS (🟥) = the two functions.

Goal: after the LLM answers, decide for every sentence whether the page(s) it cites really SUPPORT it.
Tool: nli.nli(page, sentence) -> {"entailment", "neutral", "contradiction"} probabilities (see spikes/nli.py).

Already measured (2026-12-04), read this before you start:
  - Short premise "Community: Community-supported (peer-to-peer help), 100% free."
        vs "The Community edition is free."               -> entailment 0.99   (works)
  - The WHOLE chunk 2821 (663 chars: heading + 6 sentences)
        vs "The Community edition of Nextcloud is 100% free."  -> neutral 0.95 (!)
    Same fact, word for word. The model was trained on one-sentence premises; a long page drowns the one line that
    matters. So "nli(whole_page, sentence)" calls almost everything unsupported. Your design has to deal with that.

Run:  uv run spikes/citation_check.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).parent))
from nli import nli  # noqa: E402
from pg_index import DSN  # noqa: E402

CITE = re.compile(r"\[c(\d+)\]")


# Written by Claude at the user's request (2026-12-04) to save time; 🟥 logic, so read the comments before a client demo.

# One answer sentence = some text that ends in . ! or ?, followed by an OPTIONAL group of citations that the model
# put after the full stop ("... field. [c1]"). The lookahead (?=\s|$) means a full stop only ends a sentence when a
# space or the end of the text follows, so "100.5" or "v35.0" doesn't split. Known gap: an abbreviation such as
# "e.g. " splits a sentence in two, and the first half loses the citations at the end -> a false "uncited" flag.
# Fix later with an exception list if it shows up in real answers.
_ANSWER_SENTENCE = re.compile(r"(.+?[.!?])((?:\s*\[c\d+\])*)(?=\s|$)", re.S)


def split_cited(answer: str) -> list[tuple[str, list[str]]]:
    """Split an LLM answer into (sentence_without_citations, ["c1", "c2", ...]) pairs, in order.

    Rules (each one is a decision, written down so it can be defended):
      1. Citations INSIDE the sentence ("free [c2].") and right AFTER its full stop ("field. [c1]") both belong to
         that sentence. Models do both; treating them the same avoids punishing a style difference.
      2. A citation group after the LAST sentence belongs to the last sentence ONLY, not to every sentence before.
         Why strict: the prompt asks for per-sentence citations, and "a wrong answer is worse than an extra card"
         (ADR-019). Guessing that [c1] covers three sentences would let an unsupported earlier sentence hide behind
         a citation that was never meant for it. Cost: a correct answer that cites only at the end gets its earlier
         sentences flagged as "uncited". That's a prompt or model problem we want to SEE, not hide.
      3. A sentence with no citation gets []: the caller decides what to do (e.g. "Yes." is fine, a fact is not).
      4. Duplicates are removed but order is kept ("[c2][c2]" -> ["c2"]).
    Text after the last . ! ? (a sentence with no full stop) is kept as a final sentence, so nothing is dropped.
    """
    pairs: list[tuple[str, list[str]]] = []
    end = 0
    for m in _ANSWER_SENTENCE.finditer(answer):
        body, trailing = m.group(1), m.group(2)
        cites = CITE.findall(body) + CITE.findall(trailing)           # rule 1: inside + right after the full stop
        text = " ".join(CITE.sub("", body).split())                   # drop the [cN] markers, tidy spaces
        if text:
            pairs.append((text, list(dict.fromkeys(f"c{n}" for n in cites))))  # rule 4: dedupe, keep order
        end = m.end()
    rest = answer[end:]                                                # a final sentence without a full stop
    if CITE.sub("", rest).strip():
        pairs.append((" ".join(CITE.sub("", rest).split()), list(dict.fromkeys(f"c{n}" for n in CITE.findall(rest)))))
    elif CITE.findall(rest) and pairs:                                 # rule 2: a bare group at the very end ->
        last_text, last_cites = pairs[-1]                              #         the last sentence only
        pairs[-1] = (last_text, list(dict.fromkeys(last_cites + [f"c{n}" for n in CITE.findall(rest)])))
    return pairs


# --- is_supported -----------------------------------------------------------------------------------------------
# The measurement in the module docstring is the whole design: the NLI model is right on a ONE-sentence premise and
# wrong on a whole page. So we never give it the whole page. We cut the page into small "windows" and ask about
# each one; the sentence is supported if ANY window supports it.

ENTAIL_MIN = 0.5   # a window must score entailment >= this. 0.5 = "the model's top label is entailment" in a
                   # 3-way softmax that's a clear majority. Set BEFORE looking at the test results, re-tune on data.
WINDOW = 2         # windows of 1 AND 2 consecutive page sentences: one sentence is often enough ("100% free"), but
                   # some facts need the sentence before it ("you can schedule it." + "Just select the date...").

# Page sentences: split after . ! ? followed by a space, and at bullet points (the PDF text uses "•").
_PAGE_SPLIT = re.compile(r"(?<=[.!?])\s+|\s*•\s*")


def _page_sentences(page: str) -> list[str]:
    """The page minus its heading path, as a list of sentences.

    - Line 1 of every chunk is the heading path ("TALK > 7.1 Chat > ... > Scheduling messages"). It is split off
      here and added back IN FRONT of every window in is_supported() (see there for the measured reason).
    - PDF text has a newline at every wrapped line, in the MIDDLE of sentences, so lines are joined with spaces
      before splitting. Splitting on newlines would cut sentences in half and the NLI model would see fragments.
    """
    body = " ".join(page.split("\n")[1:])
    return [s.strip() for s in _PAGE_SPLIT.split(body) if len(s.strip()) > 3]


def is_supported(page: str, sentence: str) -> tuple[bool, float]:
    """Does `page` support `sentence`? Returns (verdict, best entailment score over all windows).

    How it works:
      1. Cut the page into sentences, then build windows of 1..WINDOW consecutive sentences.
         Each window is prefixed with the page's FULL heading path: "TALK > 7.1 Chat > ... > Scheduling messages: ".
         Measured 2026-12-04 on the 10 test cases (best entailment, no heading / last heading level / full path):
           "You can schedule a CHAT message ..."  0.06 / 0.12 / 0.996  -> the page only says "schedule it"; the word
                                                  "Chat" exists only in the heading path, so without it: false alarm.
           "Nextcloud is open-source software."   0.496 / 0.19 / 0.20  -> without the heading it was caught by 0.004.
         All other cases unchanged (within 0.03). Full path: 10/10, the widest margins.
      2. Ask the NLI model: "if this window is true, must `sentence` be true?" for every window.
      3. Keep the HIGHEST entailment probability. One window that clearly states the fact is enough;
         averaging would punish a page for its other, unrelated sentences (the exact bug we measured).
      4. Supported if that best score >= ENTAIL_MIN.
    We look at ENTAILMENT only. "Neutral" (page doesn't say) and "contradiction" (page says the opposite) both mean
    "not supported" for a citation; telling them apart is useful for the admin log later, not for the verdict.

    Cost: a 400-token page is ~10-20 sentences -> ~20-40 NLI calls of ~20 ms each on the M2 = about 0.5 s per cited
    page, after the answer has streamed (grilling Q20: the "verified" event comes after the text).
    Failure modes this does NOT fix: a fact spread over sentences more than WINDOW apart, a fact split across TWO
    cited pages ("X [c1][c2]" where only both together say X), and numbers/negations the small model misreads.
    """
    heading = page.split("\n")[0].strip()          # e.g. "TALK > 7.1 Chat > 7.1.1 Sending messages > Scheduling messages"
    sents = _page_sentences(page)
    windows = [f"{heading}: " + " ".join(sents[i:i + n])
               for n in range(1, WINDOW + 1) for i in range(len(sents) - n + 1)]
    best = max((nli(w, sentence)["entailment"] for w in windows), default=0.0)
    return best >= ENTAIL_MIN, best


# ---------------------------------------------------------------- scaffold: test cases and harness (don't edit)
# (chunk id, sentence, should it count as supported?)  Chunks: 2821 = Editions intro, 332 = scheduling messages,
# 379 = "During a call" (shows elapsed call time; no maximum duration anywhere).
SUPPORT_CASES = [
    (2821, "The Community edition of Nextcloud is 100% free.", True),            # verbatim fact
    (2821, "The Community edition costs nothing.", True),                        # paraphrase
    (2821, "Both editions contain the same functionality and source code.", True),
    (2821, "Nextcloud is open-source software.", False),                         # 120b's extra claim (q14)
    (2821, "The Enterprise edition is free.", False),                            # contradicts the page
    (332, "You can schedule a chat message by choosing a date and time in the quick actions next to the input field.", True),
    (332, "Scheduled messages can be edited, rescheduled or deleted from the clock icon.", True),
    (332, "Scheduled messages are sent even if your device is offline.", False),  # plausible, not on the page
    (379, "The call view shows the elapsed call time.", True),
    (379, "Video calls are limited to 60 minutes.", False),                      # made-up limit (q03)
]

SPLIT_CASES = [  # real answers from the Day 5 runs
    ("Yes. Nextcloud is open-source software and its Community edition is 100 % free [c2]. Both the Community and "
     "Enterprise editions contain the same functionality and source code, but the Enterprise edition adds paid "
     "support, official packaging and other services [c2].",
     [["c2"], ["c2"]]),   # expected citations per sentence that HAS content beyond "Yes."
    ("Yes. You can schedule a chat message by selecting the desired date and time in the quick actions next to the "
     "input field. The scheduled messages can be viewed, edited, rescheduled, or deleted by clicking the clock icon "
     "next to the input field. [c1]",
     None),               # no single right answer: decide what a trailing group means, and say why
]


def main() -> None:
    try:
        print("## split_cited")
        for answer, expected in SPLIT_CASES:
            got = split_cited(answer)
            for s, c in got:
                print(f"  {c!s:14} {s[:90]!r}")
            if expected is not None:
                content = [c for s, c in got if s.strip().rstrip(".!").lower() not in {"yes", "no"}]
                print("  ->", "OK" if content == expected else f"EXPECTED {expected}")
            print()
    except NotImplementedError:
        print("split_cited: not implemented yet\n")

    with psycopg.connect(DSN) as conn:
        text = dict(conn.execute("SELECT id, text FROM chunks WHERE id = ANY(%s)",
                                 ([c for c, _, _ in SUPPORT_CASES],)).fetchall())
    try:
        right = 0
        print("## is_supported\n| ok | expected | got | score | sentence |\n|---|---|---|---|---|")
        for cid, sentence, want in SUPPORT_CASES:
            got, score = is_supported(text[cid], sentence)
            right += got == want
            print(f"| {'✅' if got == want else '❌'} | {want} | {got} | {score:.2f} | {sentence[:70]} |")
        tp = sum(1 for (c, s, w) in SUPPORT_CASES if not w and not is_supported(text[c], s)[0])
        print(f"\n{right}/{len(SUPPORT_CASES)} right; unsupported claims caught: "
              f"{tp}/{sum(1 for *_, w in SUPPORT_CASES if not w)}")
    except NotImplementedError:
        print("is_supported: not implemented yet")
    _ = nli  # imported for you


if __name__ == "__main__":
    main()
