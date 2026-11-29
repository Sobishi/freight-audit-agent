"""Regression tests for CSV resource validation."""

import csv

import pytest

from services import csv_validation as validation


@pytest.mark.parametrize(
    "content",
    [
        b"Reference,Amount\nTEST001,100\n",
        b"Reference,Amount\r\nTEST001,100\r\n",
        b"\xef\xbb\xbfReference,Amount\nTEST001,100\n",
        b'Reference,Description\nTEST001,"Item, fragile"\n',
        b'Reference,Description\nTEST001,"Line 1\nLine 2"\n',
        b'Reference,Description\nTEST001,"Item ""A"""\n',
        b"Reference,Amount\n",
        b"Reference,Description\nTEST001,\\x00\n",
        "Reference,Description\nTEST001,Café\n".encode("utf-8"),
    ],
)
def test_accepts_valid_csv(content):
    validation.validate_csv_content(content)


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\n",
        b",,\n",
        b" , , \n",
        b"\xef\xbb\xbf",
    ],
)
def test_rejects_missing_header(content):
    with pytest.raises(ValueError, match="missing header"):
        validation.validate_csv_content(content)


@pytest.mark.parametrize(
    "content",
    [
        b"\x00Reference,Amount\n",
        b"Reference,Amount\nTEST\x00001,100\n",
        b"Reference,Amount\nTEST001,100\x00",
    ],
)
def test_rejects_actual_nul(content):
    with pytest.raises(ValueError, match="NUL character"):
        validation.validate_csv_content(content)


def test_rejects_invalid_utf8():
    with pytest.raises(ValueError, match="Invalid CSV"):
        validation.validate_csv_content(b"Header\n\xff\xfe\n")


@pytest.mark.parametrize("rows", [2, 3])
def test_accepts_row_boundary(monkeypatch, rows):
    monkeypatch.setattr(validation, "MAX_CSV_ROWS", 3)

    content = b"Header\n" + b"value\n" * (rows - 1)

    validation.validate_csv_content(content)


def test_rejects_row_overflow(monkeypatch):
    monkeypatch.setattr(validation, "MAX_CSV_ROWS", 3)

    with pytest.raises(ValueError, match="row count"):
        validation.validate_csv_content(
            b"Header\none\ntwo\nthree\n"
        )


@pytest.mark.parametrize("columns", [2, 3])
def test_accepts_column_boundary(monkeypatch, columns):
    monkeypatch.setattr(validation, "MAX_CSV_COLUMNS", 3)

    content = b",".join([b"value"] * columns) + b"\n"

    validation.validate_csv_content(content)


@pytest.mark.parametrize(
    "content",
    [
        b"A,B,C,D\n",
        b"A,B,C\n1,2,3,4\n",
    ],
)
def test_rejects_column_overflow(monkeypatch, content):
    monkeypatch.setattr(validation, "MAX_CSV_COLUMNS", 3)

    with pytest.raises(ValueError, match="column count"):
        validation.validate_csv_content(content)


@pytest.mark.parametrize("cells", [5, 6])
def test_accepts_cell_boundary(monkeypatch, cells):
    monkeypatch.setattr(validation, "MAX_CSV_CELLS", 6)

    content = b"A,B,C\n" + b",".join(
        [b"value"] * (cells - 3)
    ) + b"\n"

    validation.validate_csv_content(content)


def test_rejects_cell_overflow(monkeypatch):
    monkeypatch.setattr(validation, "MAX_CSV_CELLS", 6)

    with pytest.raises(ValueError, match="total cell count"):
        validation.validate_csv_content(
            b"A,B,C\n1,2,3\n4\n"
        )


@pytest.mark.parametrize("length", [7, 8])
def test_accepts_field_boundary(monkeypatch, length):
    monkeypatch.setattr(validation, "MAX_CSV_FIELD_CHARS", 8)

    content = b"Header\n" + b"x" * length + b"\n"

    validation.validate_csv_content(content)


def test_rejects_field_overflow(monkeypatch):
    monkeypatch.setattr(validation, "MAX_CSV_FIELD_CHARS", 8)

    with pytest.raises(ValueError, match="field length"):
        validation.validate_csv_content(
            b"Header\nxxxxxxxxx\n"
        )


def test_accepts_actual_field_limit():
    content = (
        b"Header\n"
        + b"x" * validation.MAX_CSV_FIELD_CHARS
        + b"\n"
    )

    validation.validate_csv_content(content)


def test_rejects_actual_field_limit_overflow():
    content = (
        b"Header\n"
        + b"x" * (validation.MAX_CSV_FIELD_CHARS + 1)
        + b"\n"
    )

    with pytest.raises(ValueError, match="Invalid CSV"):
        validation.validate_csv_content(content)


def test_multiline_field_counts_as_one_record(monkeypatch):
    monkeypatch.setattr(validation, "MAX_CSV_ROWS", 2)

    validation.validate_csv_content(
        b'Header\n"line one\nline two\nline three"\n'
    )


def test_preserves_global_csv_parser_limit():
    original = csv.field_size_limit()

    validation.validate_csv_content(b"Header\nvalue\n")

    assert csv.field_size_limit() == original


@pytest.mark.parametrize(
    "content, accepted",
    [
        (b"A,B,C\n1,2,3\n", True),
        (b"A\n1\n2\n3\n", True),
        (b"A,B\n1\n2\n", True),
        (b"A,B,C\n1\n2\n3\n", False),
        (b"A\n1\n2,3,4\n", False),
        (b"A,B,C\n\n1\n", False),
        (b'A,B\n"1,2",3\n', True),
        (b'A,B\n"1\n2",3\n', True),
    ],
    ids=[
        "exact-rectangular-boundary",
        "narrow-csv",
        "ragged-within-budget",
        "ragged-over-budget",
        "late-column-expansion",
        "blank-row-expansion",
        "quoted-comma",
        "quoted-newline",
    ],
)
def test_csv_rectangular_cell_budget(
    monkeypatch, content, accepted
):
    from services import csv_validation

    monkeypatch.setattr(
        csv_validation, "MAX_CSV_CELLS", 6
    )

    if accepted:
        csv_validation.validate_csv_content(content)
    else:
        with pytest.raises(
            ValueError, match="rectangular cell count"
        ):
            csv_validation.validate_csv_content(content)


@pytest.mark.parametrize(
    "content",
    [
        b"A,B,C,D\n",
        b"A,B,C\n1,2,3,4\n",
        b"A,B,C\n1,,,\n",
        b'A,B\nx"y,2,3,4\n',
        b"," * 100000,
    ],
    ids=[
        "wide-header",
        "wide-data-row",
        "trailing-empty-fields",
        "unquoted-quote",
        "extremely-wide-record",
    ],
)
def test_csv_rejects_width_before_parser(
    monkeypatch, content
):
    from unittest.mock import patch
    from services import csv_validation

    monkeypatch.setattr(
        csv_validation, "MAX_CSV_COLUMNS", 3
    )

    with patch.object(
        csv_validation.csv, "reader"
    ) as reader:
        with pytest.raises(
            ValueError, match="column count exceeds limit"
        ):
            csv_validation.validate_csv_content(content)

        reader.assert_not_called()


@pytest.mark.parametrize(
    "content",
    [
        b"A,B,C\n1,2,3\n",
        b'A,B\n"1,2,3,4",5\n',
        b'A,B\n"a""b,c",2\n',
        b'A,B\n"1\n2,3",4\n',
        b"A,B,C\r\n1,2,3\r\n",
        b"A,B,C\r1,2,3\r",
        b"A,B\n\n1,2\n",
        b'A,B\n"1\r\n2,3",4\r\n',
        b'\xef\xbb\xbfA,B\n"1,2",3\n',
    ],
    ids=[
        "exact-column-boundary",
        "quoted-commas",
        "escaped-quotes",
        "multiline-field",
        "crlf-records",
        "cr-records",
        "blank-records",
        "quoted-crlf",
        "utf8-bom",
    ],
)
def test_csv_column_scanner_preserves_valid_content(
    monkeypatch, content
):
    from services import csv_validation

    monkeypatch.setattr(
        csv_validation, "MAX_CSV_COLUMNS", 3
    )

    csv_validation.validate_csv_content(content)


@pytest.mark.parametrize(
    "content, expected",
    [
        (b"A,B,C\n1,2,3\n", 6),
        (b"A\n1\n2\n3\n", 4),
        (b"A,B,C\n1\n2\n3\n", 12),
        (b"A\n1\n2,3,4\n", 9),
        (b"A,B,C\n\n1\n", 9),
        (b'A,B\n"1\n2",3\n', 4),
        (b"A,B,C\n", 3),
    ],
)
def test_csv_returns_rectangular_cell_count(
    content, expected
):
    from services.csv_validation import validate_csv_content

    assert validate_csv_content(content) == expected


@pytest.mark.parametrize("remaining", [6, 7, 100])
def test_csv_accepts_sufficient_remaining_budget(remaining):
    from services.csv_validation import validate_csv_content

    assert validate_csv_content(
        b"A,B,C\n1,2,3\n",
        remaining_cells=remaining,
    ) == 6


@pytest.mark.parametrize("remaining", [0, 1, 5])
def test_csv_rejects_insufficient_remaining_budget(remaining):
    from services.csv_validation import validate_csv_content

    with pytest.raises(
        ValueError, match="submission cell budget"
    ):
        validate_csv_content(
            b"A,B,C\n1,2,3\n",
            remaining_cells=remaining,
        )


def test_csv_budget_accounts_for_ragged_dimensions():
    from services.csv_validation import validate_csv_content

    with pytest.raises(
        ValueError, match="submission cell budget"
    ):
        validate_csv_content(
            b"A,B,C\n1\n2\n3\n",
            remaining_cells=6,
        )


@pytest.mark.parametrize(
    "remaining", [True, False, 6.0, "6", []]
)
def test_csv_rejects_invalid_remaining_budget(remaining):
    from services.csv_validation import validate_csv_content

    with pytest.raises(
        TypeError, match="must be an integer"
    ):
        validate_csv_content(
            b"A,B\n1,2\n",
            remaining_cells=remaining,
        )


def test_csv_rejects_negative_remaining_budget():
    from services.csv_validation import validate_csv_content

    with pytest.raises(
        ValueError, match="cannot be negative"
    ):
        validate_csv_content(
            b"A,B\n1,2\n",
            remaining_cells=-1,
        )


def test_remaining_budget_cannot_override_file_limit(
    monkeypatch,
):
    from services import csv_validation

    monkeypatch.setattr(
        csv_validation, "MAX_CSV_CELLS", 5
    )

    with pytest.raises(
        ValueError, match="total cell count exceeds limit"
    ):
        csv_validation.validate_csv_content(
            b"A,B,C\n1,2,3\n",
            remaining_cells=100,
        )
