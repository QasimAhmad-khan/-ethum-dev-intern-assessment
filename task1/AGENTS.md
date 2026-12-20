# Task 1 - Rebuild the Word

Read the root `AGENTS.md` first. Acceptance tests: `task1/test_rebuild_word.py`.

## Problem

Each rule is a string like `"P>E"`: letter `P` is immediately followed by `E` in a hidden
word. Every letter in the word appears exactly once and appears in at least one rule.
Return the hidden word, or `"IMPOSSIBLE"` if the rules contradict each other or do not
describe exactly one word. Up to 26 distinct uppercase letters, up to 10,000 rules
(duplicates possible). Must run in O(n).

## Deliverable

`task1/solution.py` (the only file you create):

```python
IMPOSSIBLE = "IMPOSSIBLE"


def solution(rules: list[str]) -> str: ...
```

## Exact behaviour

| Input | Result |
|---|---|
| `[]` or `None` | `IMPOSSIBLE` |
| Duplicate identical rules | fine, count once |
| Self-loop `"A>A"` | `IMPOSSIBLE` |
| A letter with two different successors (`A>B`, `A>C`) | `IMPOSSIBLE` |
| A letter with two different predecessors (`A>C`, `B>C`) | `IMPOSSIBLE` |
| No letter without a predecessor (everything is a cycle) | `IMPOSSIBLE` |
| More than one letter without a predecessor (separate chains) | `IMPOSSIBLE` |
| A chain plus a detached cycle (`A>B`, `C>D`, `D>C`) | `IMPOSSIBLE` |
| Malformed rule (see parsing) | `IMPOSSIBLE` - never raise |

**Parsing a rule:** it must be a `str`. Split on the first `>` (`str.partition`), strip
whitespace from both sides, and each side must be exactly one uppercase ASCII letter
`A`-`Z`. So `" A > B "` is valid; `"a>b"`, `"AB"`, `"A>"`, `">B"`, `"A>BC"`, `"A>>B"`,
`"1>2"`, `""` and non-strings are malformed. Put this in a small helper
`_parse_rule(rule) -> tuple[str, str] | None`.

## Algorithm (implement exactly this)

1. One pass over the rules building two dicts: `successor[a] = b` and `predecessor[b] = a`.
   Before storing, if `a == b`, or `successor` already maps `a` to a *different* letter, or
   `predecessor` already maps `b` to a *different* letter -> `IMPOSSIBLE`.
   (Tip: `successor.get(a, b) != b` covers "missing or same" in one check.)
2. `letters = successor.keys() | predecessor.keys()`;
   `starts = letters - predecessor.keys()`. Exactly one start, else `IMPOSSIBLE`.
3. Walk from the start following `successor`. The word is valid only if the walk visits
   every letter: `len(word) == len(letters)`. Otherwise `IMPOSSIBLE` (detached cycle).
   The walk always terminates: every letter has at most one predecessor, so the chain
   from the start can never enter a cycle.

Complexity: O(n) time for n rules (the walk is at most 26 steps), O(1) extra space since
there are at most 26 letters. No sorting, no recursion, no rescanning the rule list,
do not mutate the input.

## Done when

`pytest task1` is green, ruff is clean, and the module docstring states the approach and
complexity in 2-4 lines.
