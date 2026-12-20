"""Acceptance tests for Task 1 (Rebuild the Word).

Written before the implementation; see task1/AGENTS.md for the spec they encode.
"""

import itertools
import random
import string
import time

import pytest

from solution import IMPOSSIBLE, solution

ALPHABET = string.ascii_uppercase


def chain_rules(word: str) -> list[str]:
    """Rules describing `word`, e.g. "ABC" -> ["A>B", "B>C"]."""
    return [f"{a}>{b}" for a, b in itertools.pairwise(word)]


# --- Examples from the brief -------------------------------------------------


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        (["P>E", "E>R", "R>U"], "PERU"),
        (["I>N", "A>I", "P>A", "S>P"], "SPAIN"),
        (["U>N", "G>A", "R>Y", "H>U", "N>G", "A>R"], "HUNGARY"),
        (["A>B", "B>A"], IMPOSSIBLE),
        (["A>B", "A>C"], IMPOSSIBLE),
        (["A>B", "C>D"], IMPOSSIBLE),
        (["A>B", "A>B"], "AB"),
    ],
    ids=["peru", "spain", "hungary", "cycle", "two-successors", "two-words", "duplicate"],
)
def test_examples_from_brief(rules, expected):
    assert solution(rules) == expected


# --- Valid words ----------------------------------------------------------------


def test_single_rule_gives_two_letter_word():
    assert solution(["Q>Z"]) == "QZ"


def test_rule_order_does_not_matter():
    rules = chain_rules(ALPHABET)
    random.Random(1).shuffle(rules)
    assert solution(rules) == ALPHABET


def test_full_alphabet_reversed():
    word = ALPHABET[::-1]
    assert solution(chain_rules(word)) == word


def test_many_duplicates_of_every_rule():
    rules = chain_rules("WORLD") * 50
    random.Random(2).shuffle(rules)
    assert solution(rules) == "WORLD"


def test_whitespace_around_letters_is_tolerated():
    assert solution([" A>B ", "B > C", "\tC>D\n"]) == "ABCD"


def test_input_list_is_not_mutated():
    rules = ["C>D", "A>B", "B>C"]
    snapshot = list(rules)
    assert solution(rules) == "ABCD"
    assert rules == snapshot


# --- Contradictions and ambiguity ---------------------------------------------------


@pytest.mark.parametrize(
    "rules",
    [
        [],
        ["A>A"],
        ["A>C", "B>C"],
        ["A>B", "B>C", "C>A"],
        ["A>B", "B>C", "C>B"],
        ["A>B", "C>D", "D>C"],
        ["A>B", "B>C", "X>Y", "Y>Z"],
        ["A>B"] * 5 + ["A>C"],
        ["A>B", "B>C", "C>D", "D>B"],
    ],
    ids=[
        "empty",
        "self-loop",
        "two-predecessors",
        "full-cycle",
        "back-edge-into-chain",
        "chain-plus-detached-cycle",
        "two-long-chains",
        "contradiction-after-duplicates",
        "cycle-at-the-end",
    ],
)
def test_impossible_rule_sets(rules):
    assert solution(rules) == IMPOSSIBLE


def test_none_is_impossible():
    assert solution(None) == IMPOSSIBLE


# --- Malformed input never raises ---------------------------------------------------


@pytest.mark.parametrize(
    "bad_rule",
    ["AB", "A>", ">B", "a>b", "A>b", "A>BC", "AB>C", "A>>B", "1>2", "A-B", "", ">", None, 42],
)
def test_malformed_rule_is_impossible(bad_rule):
    assert solution(["X>Y", bad_rule]) == IMPOSSIBLE


# --- Randomised check against a brute-force reference --------------------------------


def brute_force(rules: list[str]) -> str:
    """Try every candidate start letter and accept only a unique, complete, consistent word."""
    pairs = {(rule[0], rule[2]) for rule in rules}
    letters = {letter for pair in pairs for letter in pair}
    answers = set()
    for start in letters:
        word, current = start, start
        while True:
            nexts = [b for a, b in pairs if a == current]
            if len(nexts) != 1 or nexts[0] in word:
                break
            current = nexts[0]
            word += current
        word_pairs = set(itertools.pairwise(word))
        if set(word) == letters and word_pairs == pairs:
            answers.add(word)
    return answers.pop() if len(answers) == 1 else IMPOSSIBLE


def test_matches_brute_force_on_random_rule_sets():
    rng = random.Random(42)
    for _ in range(2000):
        letters = rng.sample(ALPHABET, rng.randint(2, 7))
        rules = chain_rules("".join(letters))
        for _ in range(rng.randint(0, 2)):  # sometimes break the word
            rules.append(f"{rng.choice(letters)}>{rng.choice(letters)}")
        rules += rng.sample(rules, rng.randint(0, len(rules)))  # duplicates
        rng.shuffle(rules)
        assert solution(rules) == brute_force(rules), rules


# --- Complexity -------------------------------------------------------------------


def test_ten_thousand_rules_run_in_linear_time():
    rules = chain_rules(ALPHABET) * 400  # 10,000 rules
    random.Random(3).shuffle(rules)
    start = time.perf_counter()
    assert solution(rules) == ALPHABET
    assert time.perf_counter() - start < 0.5
