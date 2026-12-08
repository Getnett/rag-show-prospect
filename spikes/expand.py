"""Day 5 part 4. YOURS (🟥): neighbour expansion, "same heading, capped" (decided 2026-12-08).

After retrieval picks the top hits, add nearby chunks from the SAME document that sit under the SAME parent heading,
until a token budget per hit runs out. Measured by spikes/expand_eval.py (recall of the whole context + its size).

What you can rely on (see pg_index.py):
  - chunks.id follows document order within a file: id 181, 182, 183 ... are consecutive pieces of one manual.
    (Ids jump between files, so always check `file` too.)
  - chunks.heading is the full heading path, e.g. "GROUPWARE > 6.1 Using the Contacts app > 6.1.6 Teams > Moderator".
    The hit's PARENT heading = the path without its last level: "GROUPWARE > 6.1 Using the Contacts app > 6.1.6 Teams".
  - tokens(text) below counts tokens the same way as our chunker (cl100k).

q13 example: hit 181 "...6.1.6 Teams > Create a team"; the answer's other half is 184 "...6.1.6 Teams > Moderator".
183/185/... share the parent "...6.1.6 Teams"; 177 ("...6.1.3 Mark contacts as favorite") does not.
"""

from __future__ import annotations

import psycopg
import tiktoken

_ENC = tiktoken.get_encoding("cl100k_base")


def tokens(text: str) -> int:
    return len(_ENC.encode(text))


def parent(heading: str) -> str:
    """'A > B > C > D' -> 'A > B > C'. A top-level heading ('A') is its own parent."""
    parts = heading.split(" > ")
    return " > ".join(parts[:-1]) if len(parts) > 1 else heading

# Written by Claude at the user's request (2026-12-08) to save time; 🟥 logic, so read the comments before a demo.

# How far we look on each side of a hit. A hard cap on top of the token budget: even if a section had 50 tiny chunks,
# we never read more than this many rows per hit. It also keeps the SQL to one small range query per hit.
MAX_STEPS = 15


def expand(conn: psycopg.Connection, hit_ids: list[int], budget: int = 300) -> list[int]:  # 300 chosen 2026-12-08 (experiments.md)
    """Return the context chunk ids: every hit, plus neighbours that share its file AND parent heading.

    Rules (agreed 2026-12-08, option "same heading, capped"):
      1. Walk outwards from each hit, one step before and one step after, alternating. Alternating spends the budget
         on the CLOSEST chunks on both sides first, instead of filling it all with what comes after the hit.
         (q13: the hit can be the first half, 181, or the second half, 184; the other half may be on either side.)
      2. A neighbour is added only if it has the same `file` AND the same parent(heading) as the hit. The first chunk
         that fails this closes that direction for good: a different parent means we left the section, and anything
         beyond it is about something else even if a later chunk happens to match again.
      3. Budget: the neighbours' tokens (not the hit's own) may not exceed `budget` per hit. A neighbour that doesn't
         fit closes that direction too (we don't skip it to grab a smaller one further away, that would leave a gap in
         the middle of the section). The other direction can still continue if its next chunk fits.
      4. Output order: hits in their original rank order (the reranker's best first); each hit is replaced by its
         block (neighbours + hit) in document order, so the LLM reads the section as it is written. An id that's
         already in the output (two hits in the same section) is not added twice; it stays where it first appeared.

    Why not the whole section: "8.2 Configuration Parameters" has 290 chunks; the budget is what stops one hit there
    from flooding the prompt (cost, latency, and a distracted model).
    """
    out: list[int] = []
    seen: set[int] = set()
    for hit in hit_ids:
        # One query per hit: the hit and up to MAX_STEPS chunks on each side. Ids follow document order within a
        # file but jump between files, which rule 2 handles by comparing `file`.
        rows = conn.execute("SELECT id, file, heading, text FROM chunks WHERE id BETWEEN %s AND %s",
                            (hit - MAX_STEPS, hit + MAX_STEPS)).fetchall()
        by_id = {r[0]: r for r in rows}
        if hit not in by_id:          # defensive: an id that no longer exists (e.g. a re-index) is skipped, not fatal
            continue
        _, file, heading, _ = by_id[hit]
        section = parent(heading)

        block = {hit}                 # the hit + the neighbours we keep for it
        spent = 0                     # neighbour tokens used so far for this hit
        open_dirs = {-1: True, +1: True}   # -1 = walking backwards, +1 = forwards
        step = 1
        while step <= MAX_STEPS and any(open_dirs.values()):
            for d in (-1, +1):        # alternate: 1 before, 1 after, 2 before, 2 after, ...
                if not open_dirs[d]:
                    continue
                row = by_id.get(hit + d * step)
                # Rule 2: same file and same parent heading, otherwise this direction is finished.
                if row is None or row[1] != file or parent(row[2]) != section:
                    open_dirs[d] = False
                    continue
                cost = tokens(row[3])
                # Rule 3: doesn't fit in what's left of the budget -> this direction is finished.
                if spent + cost > budget:
                    open_dirs[d] = False
                    continue
                spent += cost
                block.add(row[0])
            step += 1

        # Rule 4: the block in document order, skipping ids an earlier (better-ranked) hit already brought in.
        for i in sorted(block):
            if i not in seen:
                seen.add(i)
                out.append(i)
    return out
