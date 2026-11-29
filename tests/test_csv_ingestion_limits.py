"""Verify CSV resource limits at the upload ingestion boundary."""

import pytest

from services import csv_validation
from services.upload_ingestion import ingest_uploaded_file
from services.workspace import create_audit_workspace


@pytest.mark.parametrize(
    "limit_name,limit,content,message",
    [
        (
            "MAX_CSV_ROWS",
            3,
            b"Header\none\ntwo\nthree\n",
            "row count",
        ),
        (
            "MAX_CSV_COLUMNS",
            3,
            b"A,B,C,D\n",
            "column count",
        ),
        (
            "MAX_CSV_COLUMNS",
            3,
            b"A,B,C\n1,2,3,4\n",
            "column count",
        ),
        (
            "MAX_CSV_CELLS",
            6,
            b"A,B,C\n1,2,3\n4\n",
            "total cell count",
        ),
        (
            "MAX_CSV_FIELD_CHARS",
            8,
            b"Header\nxxxxxxxxx\n",
            "field length",
        ),
    ],
)
def test_resource_violation_prevents_publication(
    tmp_path,
    monkeypatch,
    limit_name,
    limit,
    content,
    message,
):
    monkeypatch.setattr(
        csv_validation,
        limit_name,
        limit,
    )

    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match=message):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=content,
        )

    assert not (
        workspace.inputs_dir / "invoice.csv"
    ).exists()

    assert list(workspace.inputs_dir.iterdir()) == []


def test_accepts_csv_at_all_resource_boundaries(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        csv_validation, "MAX_CSV_ROWS", 3
    )
    monkeypatch.setattr(
        csv_validation, "MAX_CSV_COLUMNS", 2
    )
    monkeypatch.setattr(
        csv_validation, "MAX_CSV_CELLS", 6
    )
    monkeypatch.setattr(
        csv_validation, "MAX_CSV_FIELD_CHARS", 8
    )

    workspace = create_audit_workspace(tmp_path)

    content = b"Header,A\n12345678,1\n12345678,2\n"

    destination = ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.csv",
        content=content,
    )

    assert destination.read_bytes() == content
    assert destination.stat().st_mode & 0o777 == 0o600


def test_rejected_csv_does_not_prevent_valid_retry(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        csv_validation, "MAX_CSV_ROWS", 2
    )

    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="row count"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"Header\none\ntwo\n",
        )

    assert list(workspace.inputs_dir.iterdir()) == []

    valid_content = b"Header\none\n"

    destination = ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.csv",
        content=valid_content,
    )

    assert destination.read_bytes() == valid_content
