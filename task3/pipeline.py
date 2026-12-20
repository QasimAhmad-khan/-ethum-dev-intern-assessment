"""Clean and deduplicate contacts from a CSV file.

1. Read with csv.DictReader using BOM-safe UTF-8 decoding.
2. Normalize and validate each record with clean_row. The first failure wins.
3. Group by email in dedupe, sort each group by updated_at, and fold with merge.
4. Write clean.csv and rejected.csv.

The per-group sorts yield O(n log n) worst-case time, and the pipeline uses O(n) memory.
This loads the whole file into memory. The README describes the 5 GB plan.
"""

import argparse
import csv
import re
import sys
from collections.abc import Iterable
from datetime import date
from pathlib import Path

CLEAN_COLUMNS = ["full_name", "email", "domain", "company", "updated_at"]
REJECTED_COLUMNS = ["id", "reason"]

_EMAIL_PATTERN = re.compile(r"[a-z0-9._%+-]+@(?:[a-z0-9-]+\.)+[a-z]{2,}")
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


class RejectedRow(ValueError):
    """Report the first clean_row failure as missing_email, invalid_email, or invalid_date."""

    def __init__(self, reason: str) -> None:
        """Store the rejection code for the caller."""
        super().__init__(reason)
        self.reason = reason


def normalize_name(raw: str | None) -> str:
    """Collapse whitespace and capitalize each word and hyphen-separated part.

    Args:
        raw: Name from the input row, or None if missing.

    Returns:
        The normalized name, or an empty string if missing.
    """
    return " ".join(
        "-".join(part.capitalize() for part in word.split("-")) for word in (raw or "").split()
    )


def normalize_email(raw: str | None) -> str:
    """Trim and lowercase an email.

    Args:
        raw: Email from the input row, or None if missing.

    Returns:
        The normalized email, or an empty string if missing.
    """
    return (raw or "").strip().lower()


def is_valid_email(email: str) -> bool:
    """Check a normalized email address.

    Args:
        email: Trimmed, lowercase email to validate.

    Returns:
        True if the entire address matches the email pattern.
    """
    return _EMAIL_PATTERN.fullmatch(email) is not None


def is_valid_date(raw: str) -> bool:
    """Check a date string.

    Args:
        raw: Date text to validate.

    Returns:
        True if the text is a real calendar date in YYYY-MM-DD format.
    """
    if _DATE_PATTERN.fullmatch(raw) is None:
        return False
    try:
        date.fromisoformat(raw)
    except ValueError:
        return False
    return True


def _field_text(row: dict[str | None, object], column: str) -> str:
    """Return a field's text, defaulting to an empty string."""
    # DictReader fills missing trailing fields with None and puts extras in a list
    # under the None key, so only strings count as field text.
    value = row.get(column)
    return value if isinstance(value, str) else ""


def clean_row(row: dict[str | None, object]) -> dict[str, str]:
    """Normalize one CSV record and validate its required fields.

    Args:
        row: Raw record from csv.DictReader.

    Returns:
        A contact with exactly the clean output columns.

    Raises:
        RejectedRow: If the email is missing or invalid, or the date is invalid.
    """
    email = normalize_email(_field_text(row, "email"))
    if not email:
        raise RejectedRow("missing_email")
    if not is_valid_email(email):
        raise RejectedRow("invalid_email")

    updated_at = _field_text(row, "updated_at").strip()
    if not is_valid_date(updated_at):
        raise RejectedRow("invalid_date")

    return {
        "full_name": normalize_name(_field_text(row, "full_name")),
        "email": email,
        "domain": email.split("@", 1)[1],
        "company": _field_text(row, "company").strip(),
        "updated_at": updated_at,
    }


def merge(older: dict[str, str], newer: dict[str, str]) -> dict[str, str]:
    """Combine two cleaned contacts in chronological order.

    Args:
        older: Contact with fallback values.
        newer: Contact whose non-empty values take precedence.

    Returns:
        A contact with the newest non-empty value for each column.
    """
    return {column: newer[column] or older[column] for column in CLEAN_COLUMNS}


def dedupe(contacts: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Merge cleaned contacts by email.

    Args:
        contacts: Cleaned contacts in input order, which breaks date ties.

    Returns:
        One merged contact per email, in first-seen email order.
    """
    groups: dict[str, list[dict[str, str]]] = {}
    for contact in contacts:
        groups.setdefault(contact["email"], []).append(contact)

    unique: list[dict[str, str]] = []
    for group in groups.values():
        # ISO YYYY-MM-DD strings sort chronologically without parsing. The stable
        # sort preserves file order on ties, so the later row wins.
        group.sort(key=lambda contact: contact["updated_at"])
        rows = iter(group)
        merged = next(rows)
        for contact in rows:
            merged = merge(merged, contact)
        unique.append(merged)
    return unique


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(input_path: Path, out_dir: Path) -> tuple[int, int]:
    """Process a contacts CSV and write clean.csv and rejected.csv into out_dir.

    Args:
        input_path: Path to the source CSV.
        out_dir: Directory for both output files.

    Returns:
        The number of deduplicated contacts and the number of rejected rows.

    Raises:
        OSError: If an input or output file cannot be opened or processed.
    """
    contacts: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    # Strip a BOM so the first header matches, and keep reading past undecodable bytes.
    with input_path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                contacts.append(clean_row(row))
            except RejectedRow as error:
                rejected.append({"id": _field_text(row, "id").strip(), "reason": error.reason})

    clean = dedupe(contacts)
    _write_csv(out_dir / "clean.csv", CLEAN_COLUMNS, clean)
    _write_csv(out_dir / "rejected.csv", REJECTED_COLUMNS, rejected)
    return len(clean), len(rejected)


def main(argv: list[str] | None = None) -> int:
    """Run the contacts pipeline from the command line.

    Args:
        argv: Arguments excluding the program name, or None to use sys.argv.

    Returns:
        0 on success or 1 on an I/O error.

    Raises:
        SystemExit: If argparse displays help or reports invalid arguments.
    """
    parser = argparse.ArgumentParser(description="Clean and deduplicate a contacts CSV.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("."))
    args = parser.parse_args(argv)

    try:
        clean_count, rejected_count = run(args.input, args.out_dir)
    except OSError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"{clean_count} clean rows -> clean.csv, {rejected_count} rejected rows -> rejected.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
