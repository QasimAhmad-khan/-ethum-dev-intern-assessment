# Task 3 - Messy Contact Data Pipeline

Read the root `AGENTS.md` first. Acceptance tests: `task3/test_pipeline.py`.
Sample input: `task3/contacts.csv` (do not edit it).

## Problem

CLI: `python pipeline.py contacts.csv` reads a CSV with header
`id,full_name,email,company,updated_at` and writes two files:

- `clean.csv` with columns `full_name,email,domain,company,updated_at`
- `rejected.csv` with columns `id,reason`, reason one of
  `missing_email`, `invalid_email`, `invalid_date`

Trim whitespace everywhere, lowercase emails, names in Title Case. Reject rows with a
missing/invalid email or an invalid date. Deduplicate by email: the most recent row wins
field by field, but an empty field in the newer row is filled from the older row. `domain`
is the part of the email after `@`. Never crash on a malformed row: reject it and go on.

## Deliverable

`task3/pipeline.py` (the only file you create). Standard library only (`csv`, `re`,
`argparse`, `datetime`, `pathlib`, `sys`). Public API, exactly these names:

```python
CLEAN_COLUMNS = ["full_name", "email", "domain", "company", "updated_at"]
REJECTED_COLUMNS = ["id", "reason"]


class RejectedRow(ValueError):
    """Raised by clean_row; .reason is missing_email | invalid_email | invalid_date."""

    def __init__(self, reason: str) -> None: ...  # store as self.reason


def normalize_name(raw: str | None) -> str: ...
def normalize_email(raw: str | None) -> str: ...
def is_valid_email(email: str) -> bool: ...
def is_valid_date(raw: str) -> bool: ...
def clean_row(row: dict[str | None, object]) -> dict[str, str]: ...
def merge(older: dict[str, str], newer: dict[str, str]) -> dict[str, str]: ...
def dedupe(contacts: Iterable[dict[str, str]]) -> list[dict[str, str]]: ...
def run(input_path: Path, out_dir: Path) -> tuple[int, int]: ...
def main(argv: list[str] | None = None) -> int: ...


if __name__ == "__main__":
    sys.exit(main())
```

## Exact behaviour

**Normalisation**
- Any value may be `None` (short row) -> treat as `""`. Trim every value.
- `normalize_name`: collapse runs of whitespace to one space, then capitalise each word;
  inside a word, capitalise each hyphen-separated part.
  `" john SMITH "` -> `"John Smith"`, `"mary-jane WATSON"` -> `"Mary-Jane Watson"`,
  `None` -> `""`. (Do not use `str.title()`: it turns `"o'neil"` into `"O'Neil"` but also
  `"john's"` into `"John'S"`.)
- `normalize_email`: trim + lowercase. `None` -> `""`.

**Validation** (`clean_row` checks in this order and raises `RejectedRow` on the first hit)
1. normalised email empty -> `missing_email`
2. `is_valid_email` false -> `invalid_email`. Use this pragmatic pattern (compiled once as a
   module constant, matched with `fullmatch`):
   `[a-z0-9._%+-]+@(?:[a-z0-9-]+\.)+[a-z]{2,}` applied to the *normalised* email.
   So `sara@@globex.io`, `tom.hardy@gmail`, `a@.com`, `a@acme..com`, `john smith@acme.com`
   are invalid.
3. `is_valid_date` false (including empty) -> `invalid_date`. Valid means exactly
   `YYYY-MM-DD` (regex `\d{4}-\d{2}-\d{2}`) **and** a real calendar date
   (`datetime.date.fromisoformat` succeeds). `2026-02-30`, `2026/11/01`, `2026-1-1`,
   `not-a-date` are invalid. Do not rely on `fromisoformat` alone: on 3.11+ it also
   accepts `20261101`.
- Empty `full_name` and empty `company` are allowed.
- `clean_row` returns a dict with exactly the `CLEAN_COLUMNS` keys; `domain` is the
  part after `@`.

**Malformed rows** (read with `csv.DictReader`, file opened with
`encoding="utf-8-sig", errors="replace", newline=""`)
- Too few fields -> missing values are `None` -> normal validation decides the reason.
- Too many fields -> extras land under the `None` key and are ignored; normal validation
  decides. (An unquoted comma inside a name shifts the email column, which then fails
  validation - that is the intended outcome.)
- Undecodable bytes are replaced, not fatal. Blank lines are skipped by `DictReader`.
- **Parse each physical line on its own** (`next(csv.reader([line]), [])`, zipped onto the
  header), not with one reader over the whole file. Otherwise one unterminated `"` makes csv
  read every later line into a single quoted field and those rows vanish from both outputs.
  The cost is no multi-line quoted fields, which contact data never needs. Blank lines
  (`[]`) are skipped.
- `main` also catches `csv.Error` (e.g. a field over csv's 128 KB limit): one-line stderr
  message, return `1`, no traceback.
- `id` in `rejected.csv` is the trimmed `id` value (empty string if missing).

**Merge / dedupe**
- `merge(older, newer)`: for each column, the newer value if non-empty, else the older.
- `dedupe`: group by email keeping **first-seen order of emails**; inside each group,
  `sorted(group, key=updated_at)` (stable, so on a date tie the row later in the file
  counts as newer), then fold left with `merge`. ISO dates sort correctly as strings.
- Why sort first: folding in file order is wrong when duplicates arrive out of date order.
  Example: rows dated 01-01 (company `Old`), 03-01 (company empty), 02-01 (company `Mid`)
  must give company `Mid` (newest non-empty), not `Old`. There is a test for this.

**Files and CLI**
- `run` writes `clean.csv` and `rejected.csv` into `out_dir` with `csv.writer`/`DictWriter`,
  `newline=""` and `lineterminator="\n"`, header always written (even with zero rows).
  Rejected rows in input order. Returns `(clean_count, rejected_count)`.
- `main`: `argparse` with positional `input` and optional `--out-dir` (default `.`).
  Prints one summary line, e.g. `3 clean rows -> clean.csv, 4 rejected rows -> rejected.csv`.
  Returns `0`. If the input file does not exist or cannot be read (`OSError`), print a
  one-line error to stderr and return `1` - no traceback.

## Expected result for `contacts.csv`

`clean.csv`
```
full_name,email,domain,company,updated_at
John Smith,john.smith@acme.com,acme.com,Acme Inc,2026-11-20
Ali Raza,ali.raza@initech.co,initech.co,Initech LLC,2026-12-01
Maria Lopez,maria@umbrella.org,umbrella.org,Umbrella Corp,2026-11-05
```

`rejected.csv`
```
id,reason
2,invalid_email
7,invalid_email
9,invalid_date
10,missing_email
```

## Done when

`pytest task3` is green, ruff is clean, `python task3/pipeline.py task3/contacts.csv
--out-dir task3` produces exactly the two files above.
