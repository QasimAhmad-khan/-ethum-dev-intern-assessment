"""This module rebuilds a word from rules about adjacent letters.
It builds successor and predecessor maps in one pass, rejecting conflicts.
The walk starts at the sole letter with no predecessor and must cover every letter.
Time O(n), space O(1) (at most 26 letters).
"""

IMPOSSIBLE = "IMPOSSIBLE"


def _parse_rule(rule: object) -> tuple[str, str] | None:
    """Parse a rule describing two adjacent letters.

    Args:
        rule: The value to parse.

    Returns:
        The two uppercase ASCII letters if the rule is exactly "<letter> > <letter>",
        allowing optional whitespace around either letter, or None otherwise.
    """
    if not isinstance(rule, str):
        return None

    left, _, right = rule.partition(">")
    left = left.strip()
    right = right.strip()
    if len(left) == len(right) == 1 and "A" <= left <= "Z" and "A" <= right <= "Z":
        return left, right
    return None


def solution(rules: list[str]) -> str:
    """Rebuild the unique word described by the rules.

    Args:
        rules: The list of rules describing which letters are adjacent.

    Returns:
        The unique word, or IMPOSSIBLE for malformed input, None, empty rules,
        contradictions, cycles, or disconnected pieces.
    """
    if rules is None:
        return IMPOSSIBLE

    successor: dict[str, str] = {}
    predecessor: dict[str, str] = {}
    for rule in rules:
        pair = _parse_rule(rule)
        if pair is None:
            return IMPOSSIBLE
        left, right = pair
        # Identical rules can repeat. A different successor or predecessor is a contradiction.
        if left == right or successor.get(left, right) != right:
            return IMPOSSIBLE
        if predecessor.get(right, left) != left:
            return IMPOSSIBLE
        successor[left] = right
        predecessor[right] = left

    letters = successor.keys() | predecessor.keys()
    starts = letters - predecessor.keys()
    if len(starts) != 1:
        return IMPOSSIBLE

    # The start has no predecessor and no letter has two, so the walk cannot enter
    # a cycle and always ends. A detached cycle makes len(word) != len(letters).
    word: list[str] = []
    current: str | None = starts.pop()
    while current is not None:
        word.append(current)
        current = successor.get(current)

    if len(word) != len(letters):
        return IMPOSSIBLE
    return "".join(word)
