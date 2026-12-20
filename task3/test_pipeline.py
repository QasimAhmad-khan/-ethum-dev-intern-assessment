"""Acceptance tests for Task 3 (Messy Contact Data Pipeline).

Written before the implementation; see task3/AGENTS.md for the spec they encode.
"""

import csv
from pathlib import Path

import pytest

from pipeline import (
    CLEAN_COLUMNS,
    RejectedRow,
    clean_row,
    dedupe,
    is_valid_date,
    is_valid_email,
    main,
    merge,
    normalize_email,
    normalize_name,
    run,
)

SAMPLE_CSV = Path(__file__).with_name("contacts.csv")

EXPECTED_CLEAN = [
    ["full_name", "email", "domain", "company", "updated_at"],
    ["John Smith", "john.smith@acme.com", "acme.com", "Acme Inc", "2026-11-20"],
    ["Ali Raza", "ali.raza@initech.co", "initech.co", "Initech LLC", "2026-12-01"],
    ["Maria Lopez", "maria@umbrella.org", "umbrella.org", "Umbrella Corp", "2026-11-05"],
]
EXPECTED_REJECTED = [
    ["id", "reason"],
    ["2", "invalid_email"],
    ["7", "invalid_email"],
    ["9", "invalid_date"],
    ["10", "missing_email"],
]


def read_rows(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def contact(email="a@b.co", full_name="", company="", updated_at="2026-01-01"):
    return {
        "full_name": full_name,
        "email": email,
        "domain": email.split("@")[1],
        "company": company,
        "updated_at": updated_at,
    }


def raw_row(**overrides):
    row = {
        "id": "1",
        "full_name": "Jane Doe",
        "email": "jane@doe.com",
        "company": "Doe Co",
        "updated_at": "2026-01-01",
    }
    row.update(overrides)
    return row


# --- Normalisation ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" john SMITH ", "John Smith"),
        ("ALI   raza", "Ali Raza"),
        ("mary-jane WATSON", "Mary-Jane Watson"),
        ("\tnina\npatel ", "Nina Patel"),
        ("", ""),
        ("   ", ""),
        (None, ""),
    ],
)
def test_normalize_name(raw, expected):
    assert normalize_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("John.Smith@Acme.com", "john.smith@acme.com"),
        ("  MARIA@umbrella.org ", "maria@umbrella.org"),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize_email(raw, expected):
    assert normalize_email(raw) == expected


# --- Validation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "email",
    ["john.smith@acme.com", "first+tag@sub.example.co.uk", "user_name@domain.io", "a@b.co"],
)
def test_valid_emails(email):
    assert is_valid_email(email)


@pytest.mark.parametrize(
    "email",
    [
        "sara@@globex.io",
        "tom.hardy@gmail",
        "no-at-sign.com",
        "john smith@acme.com",
        "@acme.com",
        "a@",
        "a@.com",
        "a@acme..com",
        "a@acme.c",
        "",
    ],
)
def test_invalid_emails(email):
    assert not is_valid_email(email)


@pytest.mark.parametrize("value", ["2026-11-01", "2024-02-29", "2026-12-31"])
def test_valid_dates(value):
    assert is_valid_date(value)


@pytest.mark.parametrize(
    "value",
    [
        "not-a-date",
        "2026-02-30",
        "2025-02-29",
        "2026/11/01",
        "2026-1-1",
        "20261101",
        "",
        "2026-13-01",
    ],
)
def test_invalid_dates(value):
    assert not is_valid_date(value)


def test_clean_row_normalises_every_field():
    row = raw_row(full_name=" john SMITH ", email=" John.Smith@Acme.com ", company=" Acme Inc ")
    row["updated_at"] = " 2026-11-01 "
    assert clean_row(row) == {
        "full_name": "John Smith",
        "email": "john.smith@acme.com",
        "domain": "acme.com",
        "company": "Acme Inc",
        "updated_at": "2026-11-01",
    }


def test_clean_row_allows_empty_name_and_company():
    cleaned = clean_row(raw_row(full_name="", company=""))
    assert cleaned["full_name"] == ""
    assert cleaned["company"] == ""
    assert list(cleaned) == CLEAN_COLUMNS


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"email": ""}, "missing_email"),
        ({"email": "   "}, "missing_email"),
        ({"email": None}, "missing_email"),
        ({"email": "sara@@globex.io"}, "invalid_email"),
        ({"updated_at": "not-a-date"}, "invalid_date"),
        ({"updated_at": None}, "invalid_date"),
        # Email is checked before the date.
        ({"email": "", "updated_at": "bad"}, "missing_email"),
        ({"email": "bad", "updated_at": "bad"}, "invalid_email"),
    ],
)
def test_clean_row_rejection_reasons(overrides, reason):
    with pytest.raises(RejectedRow) as excinfo:
        clean_row(raw_row(**overrides))
    assert excinfo.value.reason == reason


def test_rejected_row_is_a_value_error():
    assert issubclass(RejectedRow, ValueError)


# --- Merge and dedupe -----------------------------------------------------------------


def test_merge_newer_non_empty_fields_win():
    older = contact(full_name="Old Name", company="Old Co", updated_at="2026-01-01")
    newer = contact(full_name="New Name", company="New Co", updated_at="2026-02-01")
    assert merge(older, newer) == newer


def test_merge_fills_empty_newer_fields_from_older():
    older = contact(full_name="Maria Lopez", company="", updated_at="2026-10-01")
    newer = contact(full_name="", company="Umbrella Corp", updated_at="2026-11-05")
    assert merge(older, newer) == contact(
        full_name="Maria Lopez", company="Umbrella Corp", updated_at="2026-11-05"
    )


def test_dedupe_sorts_by_date_before_merging():
    # File order is not date order. The newest non-empty company is "Mid" (02-01).
    rows = [
        contact(full_name="Old Name", company="Old", updated_at="2026-01-01"),
        contact(full_name="Newest Name", company="", updated_at="2026-03-01"),
        contact(full_name="", company="Mid", updated_at="2026-02-01"),
    ]
    assert dedupe(rows) == [
        contact(full_name="Newest Name", company="Mid", updated_at="2026-03-01")
    ]


def test_dedupe_date_tie_later_row_wins():
    rows = [
        contact(company="First", updated_at="2026-05-05"),
        contact(company="Second", updated_at="2026-05-05"),
    ]
    assert dedupe(rows)[0]["company"] == "Second"


def test_dedupe_keeps_first_seen_order_of_emails():
    rows = [
        contact(email="b@x.io", updated_at="2026-01-01"),
        contact(email="a@x.io", updated_at="2026-01-01"),
        contact(email="b@x.io", updated_at="2026-02-01"),
        contact(email="c@x.io", updated_at="2026-01-01"),
    ]
    assert [row["email"] for row in dedupe(rows)] == ["b@x.io", "a@x.io", "c@x.io"]


def test_dedupe_does_not_mutate_input():
    older = contact(company="Old", updated_at="2026-01-01")
    newer = contact(company="", updated_at="2026-02-01")
    dedupe([older, newer])
    assert newer["company"] == ""


# --- End to end -----------------------------------------------------------------------


def test_sample_file_end_to_end(tmp_path):
    assert run(SAMPLE_CSV, tmp_path) == (3, 4)
    assert read_rows(tmp_path / "clean.csv") == EXPECTED_CLEAN
    assert read_rows(tmp_path / "rejected.csv") == EXPECTED_REJECTED


def test_cli_entry_point(tmp_path, capsys):
    assert main([str(SAMPLE_CSV), "--out-dir", str(tmp_path)]) == 0
    assert read_rows(tmp_path / "clean.csv") == EXPECTED_CLEAN
    assert capsys.readouterr().out.strip()


def test_cli_missing_file_returns_error_code(tmp_path, capsys):
    assert main([str(tmp_path / "nope.csv"), "--out-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().err.strip()


def test_output_files_use_unix_newlines(tmp_path):
    run(SAMPLE_CSV, tmp_path)
    assert b"\r\n" not in (tmp_path / "clean.csv").read_bytes()


def test_header_only_input_writes_header_only_outputs(tmp_path):
    source = tmp_path / "empty.csv"
    source.write_text("id,full_name,email,company,updated_at\n", encoding="utf-8")
    assert run(source, tmp_path) == (0, 0)
    assert read_rows(tmp_path / "clean.csv") == [CLEAN_COLUMNS]
    assert read_rows(tmp_path / "rejected.csv") == [["id", "reason"]]


def test_malformed_rows_are_rejected_and_processing_continues(tmp_path):
    source = tmp_path / "messy.csv"
    source.write_bytes(
        b"\xef\xbb\xbfid,full_name,email,company,updated_at\n"  # UTF-8 BOM
        b"1,Short Row\n"  # too few fields
        b"2,Doe, Jane,jane@doe.com,Doe Co,2026-01-01\n"  # unquoted comma shifts columns
        b"\n"  # blank line
        b"3,Bad \xff Bytes,bytes@x.io,X,2026-01-02\n"  # invalid UTF-8
        b"4,Extra Field,extra@x.io,X,2026-01-03,surprise\n"  # extra trailing field
        b'5,"Quoted, Name",quoted@x.io,"Comma, Inc",2026-01-04\n'
        b" 6 ,Last Row,LAST@x.io,,2026-01-05\n"
    )
    assert run(source, tmp_path) == (4, 2)
    assert read_rows(tmp_path / "rejected.csv") == [
        ["id", "reason"],
        ["1", "missing_email"],
        ["2", "invalid_email"],
    ]
    clean = read_rows(tmp_path / "clean.csv")
    assert [row[1] for row in clean[1:]] == ["bytes@x.io", "extra@x.io", "quoted@x.io", "last@x.io"]
    assert clean[3] == ["Quoted, Name", "quoted@x.io", "x.io", "Comma, Inc", "2026-01-04"]


# Regression tests added after the exhaustive review.


def test_unterminated_quote_only_rejects_its_own_row(tmp_path):
    # csv would otherwise read every later line into one quoted field and drop them silently.
    source = tmp_path / "in.csv"
    source.write_text(
        "id,full_name,email,company,updated_at\n"
        '1,"Bob,bob@a.com,A,2026-01-01\n'
        "2,Ann,ann@a.com,B,2026-01-02\n"
        "3,Cy,cy@a.com,C,2026-01-03\n",
        encoding="utf-8",
    )
    assert run(source, tmp_path) == (2, 1)
    assert [row[1] for row in read_rows(tmp_path / "clean.csv")[1:]] == ["ann@a.com", "cy@a.com"]
    assert read_rows(tmp_path / "rejected.csv")[1:] == [["1", "missing_email"]]


def test_oversized_field_exits_cleanly_without_traceback(tmp_path, capsys):
    source = tmp_path / "in.csv"
    source.write_text(
        f"id,full_name,email,company,updated_at\n1,{'x' * 200_000},a@b.co,A,2026-01-01\n",
        encoding="utf-8",
    )
    assert main([str(source), "--out-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().err.startswith("Error:")
