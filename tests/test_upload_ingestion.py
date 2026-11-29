"""Tests for browser-upload ingestion into an audit workspace."""

import pytest

from services.upload_ingestion import ingest_uploaded_file
from services.workspace import create_audit_workspace


def test_ingests_uploaded_csv_bytes(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    content = b"invoice_id,amount\nINV001,100\n"

    destination = ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.csv",
        content=content,
    )

    assert destination == workspace.inputs_dir / "invoice.csv"
    assert destination.is_file()
    assert destination.read_bytes() == content


@pytest.mark.parametrize(
    "filename",
    [
        "../invoice.csv",
        "folder/invoice.csv",
        r"folder\invoice.csv",
        "/tmp/invoice.csv",
        "",
        ".",
        "..",
    ],
)
def test_rejects_unsafe_filenames(tmp_path, filename):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError):
        ingest_uploaded_file(
            workspace=workspace,
            filename=filename,
            content=b"test",
        )


def test_rejects_unsupported_extension(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.exe",
            content=b"test",
        )


def test_rejects_oversized_upload(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"x" * (25 * 1024 * 1024 + 1),
        )


def test_rejects_existing_destination(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    destination = workspace.inputs_dir / "invoice.csv"
    destination.write_bytes(b"original")

    with pytest.raises(FileExistsError):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"replacement",
        )

    assert destination.read_bytes() == b"original"


def test_rejects_symlink_destination(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    outside = tmp_path / "outside.csv"
    outside.write_bytes(b"protected")

    destination = workspace.inputs_dir / "invoice.csv"
    destination.symlink_to(outside)

    with pytest.raises((ValueError, FileExistsError)):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"replacement",
        )

    assert outside.read_bytes() == b"protected"


def test_uploaded_file_has_private_permissions(tmp_path):
    import stat

    workspace = create_audit_workspace(tmp_path)

    destination = ingest_uploaded_file(
        workspace=workspace,
        filename="private.csv",
        content=b"invoice_id,amount\nINV001,100\n",
    )

    permissions = stat.S_IMODE(destination.stat().st_mode)

    assert permissions == 0o600


def test_empty_upload_is_handled_explicitly(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="cannot be empty"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="empty.csv",
            content=b"",
        )

    assert not (workspace.inputs_dir / "empty.csv").exists()


def test_partial_write_failure_removes_destination(tmp_path, monkeypatch):
    import builtins

    workspace = create_audit_workspace(tmp_path)

    original_fdopen = __import__("os").fdopen

    class FailingWriter:
        def __init__(self, wrapped):
            self.wrapped = wrapped

        def __enter__(self):
            self.wrapped.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self.wrapped.__exit__(exc_type, exc, tb)

        def fileno(self):
            return self.wrapped.fileno()

        def write(self, data):
            self.wrapped.write(data[:3])
            raise OSError("Simulated interrupted upload")

    def failing_fdopen(fd, mode, **kwargs):
        return FailingWriter(
            original_fdopen(fd, mode, **kwargs)
        )

    monkeypatch.setattr(
        "services.upload_ingestion.os.fdopen",
        failing_fdopen,
    )

    with pytest.raises(OSError, match="Simulated interrupted upload"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="interrupted.csv",
            content=b"invoice_id,amount\nINV001,100\n",
        )

    assert not (workspace.inputs_dir / "interrupted.csv").exists()


def test_rejects_invalid_xlsx_content(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="Invalid XLSX"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invalid.xlsx",
            content=b"This is not an Excel workbook",
        )

    assert not (workspace.inputs_dir / "invalid.xlsx").exists()


def test_rejects_invalid_xls_content(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="Invalid XLS"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invalid.xls",
            content=b"This is not an Excel workbook",
        )

    assert not (workspace.inputs_dir / "invalid.xls").exists()


def test_rejects_binary_content_disguised_as_csv(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="Invalid CSV"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invalid.csv",
            content=b"\x00\x01\x02\x03\xff",
        )

    assert not (workspace.inputs_dir / "invalid.csv").exists()


def test_accepts_valid_xlsx_content(tmp_path):
    from io import BytesIO
    from openpyxl import Workbook

    workspace = create_audit_workspace(tmp_path)

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["invoice_id", "amount"])
    sheet.append(["INV001", 100])

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()

    content = buffer.getvalue()

    destination = ingest_uploaded_file(
        workspace=workspace,
        filename="valid.xlsx",
        content=content,
    )

    assert destination.is_file()
    assert destination.read_bytes() == content


def test_rejects_symlinked_inputs_directory(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    outside = tmp_path / "outside"
    outside.mkdir()

    workspace.inputs_dir.rmdir()
    workspace.inputs_dir.symlink_to(
        outside,
        target_is_directory=True,
    )

    with pytest.raises((ValueError, OSError)):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"invoice_id,amount\nINV001,100\n",
        )

    assert not (outside / "invoice.csv").exists()


def test_rejects_replaced_inputs_directory(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    original_inputs = workspace.inputs_dir
    moved_inputs = tmp_path / "moved_inputs"

    original_inputs.rename(moved_inputs)
    original_inputs.mkdir()

    with pytest.raises((ValueError, OSError)):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"invoice_id,amount\nINV001,100\n",
        )

    assert not (original_inputs / "invoice.csv").exists()


def test_final_filename_is_not_visible_during_upload(tmp_path, monkeypatch):
    import os

    workspace = create_audit_workspace(tmp_path)
    filename = "atomic_invoice.csv"
    content = b"invoice_id,amount\nINV001,100\n"

    original_fdopen = os.fdopen
    observed = {"checked": False}

    class ObservingWriter:
        def __init__(self, wrapped):
            self.wrapped = wrapped

        def __enter__(self):
            self.wrapped.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self.wrapped.__exit__(exc_type, exc, tb)

        def fileno(self):
            return self.wrapped.fileno()

        def write(self, data):
            assert not (workspace.inputs_dir / filename).exists(), (
                "Final filename became visible before upload completed."
            )
            observed["checked"] = True
            return self.wrapped.write(data)

        def flush(self):
            return self.wrapped.flush()

    def observing_fdopen(fd, mode, **kwargs):
        return ObservingWriter(
            original_fdopen(fd, mode, **kwargs)
        )

    monkeypatch.setattr(
        "services.upload_ingestion.os.fdopen",
        observing_fdopen,
    )

    result = ingest_uploaded_file(
        workspace=workspace,
        filename=filename,
        content=content,
    )

    assert observed["checked"]
    assert result.read_bytes() == content


def test_cleanup_failure_after_publication_is_reported(
    tmp_path, monkeypatch
):
    import os

    from services.workspace import PublishedFileCleanupError

    workspace = create_audit_workspace(tmp_path)
    content = b"invoice_id,amount\nINV001,100\n"
    filename = "cleanup_failure.csv"

    original_unlink = os.unlink

    def failing_unlink(path, *args, **kwargs):
        if isinstance(path, str) and path.startswith(".upload_"):
            raise OSError("Simulated temporary cleanup failure")

        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(
        "services.upload_ingestion.os.unlink",
        failing_unlink,
    )

    with pytest.raises(PublishedFileCleanupError):
        ingest_uploaded_file(
            workspace=workspace,
            filename=filename,
            content=content,
        )

    assert (workspace.inputs_dir / filename).read_bytes() == content


@pytest.mark.parametrize(
    "content",
    [
        b"invoice\x00_id,amount\nINV001,100\n",
        b"invoice_id,amount\nINV\x00001,100\n",
        b"invoice_id,amount\nINV001,100\n\x00",
    ],
    ids=["nul-in-header", "nul-in-data", "nul-at-end"],
)
def test_rejects_csv_with_actual_nul_character(tmp_path, content):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="NUL character detected"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="nul.csv",
            content=content,
        )

    assert list(workspace.inputs_dir.iterdir()) == []


def test_accepts_csv_with_literal_nul_escape_text(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    content = b"invoice_id,description\nINV001,Reference\\x00\n"

    destination = ingest_uploaded_file(
        workspace=workspace,
        filename="literal_escape.csv",
        content=content,
    )

    assert destination.read_bytes() == content


@pytest.mark.parametrize(
    "limit_name,limit_value,error_message",
    [
        (
            "MAX_XLSX_MEMBER_BYTES",
            32,
            "member exceeds size limit",
        ),
        (
            "MAX_XLSX_EXPANDED_BYTES",
            32,
            "expanded archive exceeds",
        ),
        (
            "MAX_XLSX_MEMBERS",
            2,
            "too many archive members",
        ),
    ],
)
def test_xlsx_resource_rejection_prevents_publication(
    tmp_path,
    monkeypatch,
    limit_name,
    limit_value,
    error_message,
):
    from io import BytesIO
    from openpyxl import Workbook
    from services import xlsx_validation

    workbook = Workbook()
    workbook.active.append(["Invoice", "Amount"])
    workbook.active.append(["INV001", 100])

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()

    workspace = create_audit_workspace(tmp_path)

    monkeypatch.setattr(
        xlsx_validation,
        limit_name,
        limit_value,
    )

    with pytest.raises(ValueError, match=error_message):
        ingest_uploaded_file(
            workspace=workspace,
            filename="limited.xlsx",
            content=buffer.getvalue(),
        )

    assert list(workspace.inputs_dir.iterdir()) == []


def test_duplicate_xlsx_members_prevent_publication(tmp_path):
    from io import BytesIO
    from zipfile import ZipFile

    buffer = BytesIO()

    with ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "types")
        archive.writestr("xl/workbook.xml", "workbook")

        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("xl/workbook.xml", "duplicate")

    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="duplicate archive member"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="duplicate.xlsx",
            content=buffer.getvalue(),
        )

    assert list(workspace.inputs_dir.iterdir()) == []


def make_budget_test_workbook():
    from io import BytesIO
    from zipfile import ZipFile
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append(["Invoice", "Amount"])
    workbook.active.append(["INV001", 100])

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()

    content = buffer.getvalue()

    with ZipFile(BytesIO(content)) as archive:
        expanded_bytes = sum(
            member.file_size for member in archive.infolist()
        )

    return content, expanded_bytes


def test_xlsx_ingestion_consumes_expansion_budget(tmp_path):
    from services.upload_ingestion import XlsxExpansionBudget

    content, expanded_bytes = make_budget_test_workbook()
    budget = XlsxExpansionBudget(expanded_bytes + 100)
    workspace = create_audit_workspace(tmp_path)

    result = ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.xlsx",
        content=content,
        expansion_budget=budget,
    )

    assert result.read_bytes() == content
    assert budget.remaining_bytes == 100


def test_multiple_xlsx_uploads_share_expansion_budget(tmp_path):
    from services.upload_ingestion import XlsxExpansionBudget

    content, expanded_bytes = make_budget_test_workbook()
    budget = XlsxExpansionBudget(expanded_bytes * 2)
    workspace = create_audit_workspace(tmp_path)

    for filename in ["invoice.xlsx", "rates.xlsx"]:
        ingest_uploaded_file(
            workspace=workspace,
            filename=filename,
            content=content,
            expansion_budget=budget,
        )

    assert budget.remaining_bytes == 0
    assert len(list(workspace.inputs_dir.iterdir())) == 2


def test_rejects_xlsx_when_remaining_budget_is_insufficient(tmp_path):
    from services.upload_ingestion import XlsxExpansionBudget

    content, expanded_bytes = make_budget_test_workbook()
    budget = XlsxExpansionBudget(expanded_bytes * 2 - 1)
    workspace = create_audit_workspace(tmp_path)

    ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.xlsx",
        content=content,
        expansion_budget=budget,
    )

    remaining = budget.remaining_bytes

    with pytest.raises(
        ValueError,
        match="Combined XLSX expansion exceeds",
    ):
        ingest_uploaded_file(
            workspace=workspace,
            filename="rates.xlsx",
            content=content,
            expansion_budget=budget,
        )

    assert budget.remaining_bytes == remaining
    assert sorted(
        item.name for item in workspace.inputs_dir.iterdir()
    ) == ["invoice.xlsx"]


def test_invalid_xlsx_does_not_consume_expansion_budget(tmp_path):
    from services.upload_ingestion import XlsxExpansionBudget

    budget = XlsxExpansionBudget(10000)
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(ValueError, match="Invalid XLSX"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invalid.xlsx",
            content=b"not an archive",
            expansion_budget=budget,
        )

    assert budget.remaining_bytes == 10000
    assert list(workspace.inputs_dir.iterdir()) == []


def test_csv_does_not_consume_xlsx_expansion_budget(tmp_path):
    from services.upload_ingestion import XlsxExpansionBudget

    budget = XlsxExpansionBudget(0)
    workspace = create_audit_workspace(tmp_path)

    result = ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.csv",
        content=b"Invoice,Amount" + bytes([10]) + b"INV001,100",
        expansion_budget=budget,
    )

    assert result.is_file()
    assert budget.remaining_bytes == 0


@pytest.mark.parametrize(
    "invalid_budget",
    [True, False, 100.0, "100", None],
)
def test_expansion_budget_rejects_invalid_types(invalid_budget):
    from services.upload_ingestion import XlsxExpansionBudget

    with pytest.raises(
        TypeError,
        match="Expansion budget must be an integer",
    ):
        XlsxExpansionBudget(invalid_budget)


def test_expansion_budget_rejects_negative_values():
    from services.upload_ingestion import XlsxExpansionBudget

    with pytest.raises(
        ValueError,
        match="Expansion budget cannot be negative",
    ):
        XlsxExpansionBudget(-1)


def test_ingestion_rejects_invalid_expansion_budget_object(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(
        TypeError,
        match="Invalid XLSX expansion budget",
    ):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"Invoice,Amount",
            expansion_budget=100,
        )

    assert list(workspace.inputs_dir.iterdir()) == []


def test_publication_failure_retains_consumed_budget(tmp_path):
    from services.upload_ingestion import XlsxExpansionBudget

    content, expanded_bytes = make_budget_test_workbook()
    budget = XlsxExpansionBudget(expanded_bytes * 2)
    workspace = create_audit_workspace(tmp_path)

    ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.xlsx",
        content=content,
        expansion_budget=budget,
    )

    with pytest.raises(FileExistsError):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.xlsx",
            content=content,
            expansion_budget=budget,
        )

    assert budget.remaining_bytes == 0
    assert len(list(workspace.inputs_dir.iterdir())) == 1


def test_csv_ingestion_consumes_cell_budget(tmp_path):
    from services.upload_ingestion import CsvCellBudget

    workspace = create_audit_workspace(tmp_path)
    budget = CsvCellBudget(10)

    staged = ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.csv",
        content=b"A,B,C\n1,2,3\n",
        csv_budget=budget,
    )

    assert staged.is_file()
    assert budget.remaining_cells == 4


def test_multiple_csv_uploads_share_cell_budget(tmp_path):
    from services.upload_ingestion import CsvCellBudget

    workspace = create_audit_workspace(tmp_path)
    budget = CsvCellBudget(12)

    for filename in ("invoice.csv", "rates.csv"):
        ingest_uploaded_file(
            workspace=workspace,
            filename=filename,
            content=b"A,B,C\n1,2,3\n",
            csv_budget=budget,
        )

    assert budget.remaining_cells == 0


def test_csv_rejects_insufficient_shared_budget(tmp_path):
    from services.upload_ingestion import CsvCellBudget

    workspace = create_audit_workspace(tmp_path)
    budget = CsvCellBudget(11)

    ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.csv",
        content=b"A,B,C\n1,2,3\n",
        csv_budget=budget,
    )

    with pytest.raises(
        ValueError, match="submission cell budget"
    ):
        ingest_uploaded_file(
            workspace=workspace,
            filename="rates.csv",
            content=b"A,B,C\n1,2,3\n",
            csv_budget=budget,
        )

    assert budget.remaining_cells == 5
    assert (workspace.inputs_dir / "invoice.csv").is_file()
    assert not (workspace.inputs_dir / "rates.csv").exists()
    assert not list(workspace.inputs_dir.glob(".upload_*"))


def test_invalid_csv_does_not_consume_cell_budget(tmp_path):
    from services.upload_ingestion import CsvCellBudget

    workspace = create_audit_workspace(tmp_path)
    budget = CsvCellBudget(100)

    with pytest.raises(ValueError, match="NUL"):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invalid.csv",
            content=b"A,B\n1,\x00\n",
            csv_budget=budget,
        )

    assert budget.remaining_cells == 100
    assert not list(workspace.inputs_dir.iterdir())


def test_xlsx_does_not_consume_csv_cell_budget(tmp_path):
    from services.upload_ingestion import (
        CsvCellBudget,
        XlsxExpansionBudget,
    )

    workspace = create_audit_workspace(tmp_path)
    content, expanded_bytes = make_budget_test_workbook()

    csv_budget = CsvCellBudget(0)
    expansion_budget = XlsxExpansionBudget(expanded_bytes)

    ingest_uploaded_file(
        workspace=workspace,
        filename="invoice.xlsx",
        content=content,
        csv_budget=csv_budget,
        expansion_budget=expansion_budget,
    )

    assert csv_budget.remaining_cells == 0
    assert expansion_budget.remaining_bytes == 0


@pytest.mark.parametrize(
    "invalid_budget", [True, False, 10.0, "10", None]
)
def test_csv_cell_budget_rejects_invalid_types(
    invalid_budget,
):
    from services.upload_ingestion import CsvCellBudget

    with pytest.raises(
        TypeError, match="CSV cell budget must be an integer"
    ):
        CsvCellBudget(invalid_budget)


def test_csv_cell_budget_rejects_negative_values():
    from services.upload_ingestion import CsvCellBudget

    with pytest.raises(
        ValueError, match="CSV cell budget cannot be negative"
    ):
        CsvCellBudget(-1)


def test_ingestion_rejects_invalid_csv_budget_object(tmp_path):
    workspace = create_audit_workspace(tmp_path)

    with pytest.raises(
        TypeError, match="Invalid CSV cell budget"
    ):
        ingest_uploaded_file(
            workspace=workspace,
            filename="invoice.csv",
            content=b"A,B\n1,2\n",
            csv_budget=100,
        )

    assert not list(workspace.inputs_dir.iterdir())


def test_csv_publication_failure_retains_consumed_budget(
    tmp_path,
):
    from services.upload_ingestion import CsvCellBudget

    workspace = create_audit_workspace(tmp_path)
    budget = CsvCellBudget(12)

    for attempt in range(2):
        if attempt == 0:
            ingest_uploaded_file(
                workspace=workspace,
                filename="invoice.csv",
                content=b"A,B,C\n1,2,3\n",
                csv_budget=budget,
            )
        else:
            with pytest.raises(FileExistsError):
                ingest_uploaded_file(
                    workspace=workspace,
                    filename="invoice.csv",
                    content=b"A,B,C\n1,2,3\n",
                    csv_budget=budget,
                )

    assert budget.remaining_cells == 0
    assert not list(workspace.inputs_dir.glob(".upload_*"))
