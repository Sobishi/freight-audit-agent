"""Resource-bounded validation of uploaded CSV files."""

import csv
import io


MAX_CSV_ROWS = 250_000
MAX_CSV_COLUMNS = 256
MAX_CSV_FIELD_CHARS = 131_072
MAX_CSV_CELLS = 5_000_000


def _validate_column_width(text: str) -> None:
    """Reject excessively wide records before CSV row allocation."""
    columns = 1
    state = "start"

    for char in text:
        if state == "quoted":
            if char == '"':
                state = "after_quote"
            continue

        if state == "after_quote":
            if char == '"':
                state = "quoted"
                continue
            state = "unquoted"

        if char in "\r\n":
            columns = 1
            state = "start"
        elif char == ",":
            columns += 1
            if columns > MAX_CSV_COLUMNS:
                raise ValueError(
                    "Invalid CSV: column count exceeds limit."
                )
            state = "start"
        elif char == '"' and state == "start":
            state = "quoted"
        else:
            state = "unquoted"


def validate_csv_content(
    content: bytes,
    *,
    remaining_cells: int | None = None,
) -> int:
    """Validate CSV content and return rectangular cell consumption."""

    if remaining_cells is not None:
        if type(remaining_cells) is not int:
            raise TypeError("Remaining CSV cells must be an integer.")
        if remaining_cells < 0:
            raise ValueError("Remaining CSV cells cannot be negative.")

    try:
        decoded = content.decode("utf-8-sig")

        if "\x00" in decoded:
            raise ValueError(
                "Invalid CSV: NUL character detected."
            )

        _validate_column_width(decoded)

        rows = csv.reader(io.StringIO(decoded, newline=""))

        row_count = 0
        cell_count = 0
        max_columns_seen = 0

        for row in rows:
            row_count += 1

            if row_count > MAX_CSV_ROWS:
                raise ValueError(
                    "Invalid CSV: row count exceeds limit."
                )

            if len(row) > MAX_CSV_COLUMNS:
                raise ValueError(
                    "Invalid CSV: column count exceeds limit."
                )

            cell_count += len(row)

            if cell_count > MAX_CSV_CELLS:
                raise ValueError(
                    "Invalid CSV: total cell count exceeds limit."
                )

            max_columns_seen = max(
                max_columns_seen, len(row)
            )

            if row_count * max_columns_seen > MAX_CSV_CELLS:
                raise ValueError(
                    "Invalid CSV: rectangular cell count exceeds limit."
                )

            if (
                remaining_cells is not None
                and row_count * max_columns_seen > remaining_cells
            ):
                raise ValueError(
                    "Combined CSV uploads exceed the submission cell budget."
                )

            for field in row:
                if len(field) > MAX_CSV_FIELD_CHARS:
                    raise ValueError(
                        "Invalid CSV: field length exceeds limit."
                    )

            if row_count == 1 and (
                not row
                or not any(cell.strip() for cell in row)
            ):
                raise ValueError(
                    "Invalid CSV: missing header row."
                )

        if row_count == 0:
            raise ValueError(
                "Invalid CSV: missing header row."
            )

        return row_count * max_columns_seen

    except (UnicodeError, csv.Error) as exc:
        raise ValueError("Invalid CSV content.") from exc
