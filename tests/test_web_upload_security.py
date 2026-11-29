"""Cross-layer browser upload security acceptance tests."""

import stat
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / "web" / "app.py"
INVOICE_LABEL = "Carrier invoice (required)"
VALID_CSV = b"Shipment ID,Amount\nS001,100\n"


@dataclass
class ContentUpload:
    name: str
    content: bytes
    file_id: str = "invoice-001"
    type: str = "text/csv"

    @property
    def size(self):
        return len(self.content)

    def getvalue(self):
        return self.content


@pytest.fixture
def workspace_base(monkeypatch, tmp_path):
    root = tmp_path / "workspaces"
    root.mkdir(mode=0o700)

    monkeypatch.setenv("FREIGHT_AUDIT_MODE", "local")
    monkeypatch.setenv(
        "FREIGHT_AUDIT_WORKSPACE_ROOT", str(root)
    )

    return root


def new_app():
    return AppTest.from_file(
        str(APP_PATH), default_timeout=30
    )


def run_button(app):
    return next(
        button for button in app.button
        if button.label == "Run freight audit"
    )


def simulated_uploader(uploads):
    return patch(
        "streamlit.file_uploader",
        side_effect=lambda label, *args, **kwargs: uploads.get(label),
    )


def assert_private_workspace(workspace):
    assert workspace.is_dir()
    assert not workspace.is_symlink()

    for directory in (
        workspace,
        workspace / "inputs",
        workspace / "reports",
        workspace / "logs",
    ):
        assert directory.is_dir()
        assert not directory.is_symlink()
        assert stat.S_IMODE(
            directory.stat().st_mode
        ) == 0o700


@pytest.mark.parametrize(
    "filename,content,error_fragment",
    [
        (
            "invoice.csv",
            b"Shipment ID,Amount\nS001,\x00100\n",
            "NUL",
        ),
        (
            "invoice.csv",
            b"Shipment ID,Amount\nS001,\xff\n",
            "Invalid CSV content",
        ),
        (
            "invoice.csv",
            b"\n",
            "missing header",
        ),
        (
            "invoice.xlsx",
            b"not a valid Excel archive",
            "XLSX",
        ),
        (
            "../escaped.csv",
            VALID_CSV,
            "filename",
        ),
        (
            "/tmp/escaped.csv",
            VALID_CSV,
            "filename",
        ),
        (
            "folder\\escaped.csv",
            VALID_CSV,
            "filename",
        ),
    ],
)
def test_hostile_invoice_is_rejected_before_audit(
    workspace_base,
    filename,
    content,
    error_fragment,
):
    uploads = {
        INVOICE_LABEL: ContentUpload(
            name=filename,
            content=content,
        )
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert not app.exception
    assert len(app.error) == 1

    assert error_fragment.lower() in (
        app.error[0].value.lower()
    )

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 1

    workspace = workspaces[0]
    assert_private_workspace(workspace)

    assert not list((workspace / "inputs").iterdir())
    assert not list((workspace / "reports").iterdir())
    assert not list((workspace / "logs").iterdir())

    assert not list(workspace_base.rglob("escaped.csv"))


def test_unsupported_format_rejected_before_workspace_creation(
    workspace_base,
):
    uploads = {
        INVOICE_LABEL: ContentUpload(
            name="invoice.xls",
            content=VALID_CSV,
        )
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert not app.exception
    assert len(app.error) == 1
    assert "Unsupported file format" in app.error[0].value
    assert not list(workspace_base.iterdir())


@dataclass
class MisreportedUpload(ContentUpload):
    reported_size: int = 1

    @property
    def size(self):
        return self.reported_size


def assert_rejected_submission(app, error_fragment):
    assert not app.exception
    assert len(app.error) == 1
    assert error_fragment.lower() in (
        app.error[0].value.lower()
    )


def test_actual_file_size_limit_survives_metadata_mismatch(
    workspace_base,
    monkeypatch,
):
    monkeypatch.setattr(
        "services.upload_ingestion.MAX_UPLOAD_BYTES",
        64,
    )

    uploads = {
        INVOICE_LABEL: MisreportedUpload(
            name="invoice.csv",
            content=b"Header\n" + b"A" * 100,
        )
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert_rejected_submission(app, "25 MiB")

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 1

    assert_private_workspace(workspaces[0])
    assert not list(
        (workspaces[0] / "inputs").iterdir()
    )


def test_actual_aggregate_limit_survives_metadata_mismatch(
    workspace_base,
    monkeypatch,
):
    monkeypatch.setattr(
        "web.upload_adapter.MAX_SUBMISSION_BYTES",
        64,
    )

    content = b"Header\n" + b"A" * 30

    uploads = {
        INVOICE_LABEL: MisreportedUpload(
            name="invoice.csv",
            content=content,
        ),
        "Rate card": MisreportedUpload(
            name="rates.csv",
            content=content,
            file_id="rates-001",
        ),
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert_rejected_submission(app, "75 MiB")
    assert not list(workspace_base.iterdir())


def test_browser_enforces_combined_csv_cell_budget(
    workspace_base,
    monkeypatch,
):
    monkeypatch.setattr(
        "web.upload_adapter.MAX_SUBMISSION_CSV_CELLS",
        7,
    )

    content = b"A,B\n1,2\n"

    uploads = {
        INVOICE_LABEL: ContentUpload(
            name="invoice.csv",
            content=content,
        ),
        "Rate card": ContentUpload(
            name="rates.csv",
            content=content,
            file_id="rates-001",
        ),
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert_rejected_submission(
        app, "submission cell budget"
    )

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 1

    workspace = workspaces[0]
    assert_private_workspace(workspace)

    inputs = workspace / "inputs"

    assert {path.name for path in inputs.iterdir()} == {
        "invoice.csv"
    }

    assert (inputs / "invoice.csv").read_bytes() == content
    assert not list((workspace / "reports").iterdir())


def test_browser_enforces_combined_xlsx_expansion_budget(
    workspace_base,
    monkeypatch,
):
    from io import BytesIO
    from zipfile import ZipFile

    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append(["Shipment ID", "Amount"])
    workbook.active.append(["S001", 100])

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()

    content = buffer.getvalue()

    with ZipFile(BytesIO(content)) as archive:
        expanded_bytes = sum(
            member.file_size
            for member in archive.infolist()
        )

    monkeypatch.setattr(
        "web.upload_adapter.MAX_SUBMISSION_EXPANDED_BYTES",
        expanded_bytes * 2 - 1,
    )

    uploads = {
        INVOICE_LABEL: ContentUpload(
            name="invoice.xlsx",
            content=content,
        ),
        "Rate card": ContentUpload(
            name="rates.xlsx",
            content=content,
            file_id="rates-001",
        ),
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert_rejected_submission(app, "submission")

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 1

    workspace = workspaces[0]
    assert_private_workspace(workspace)

    inputs = workspace / "inputs"

    assert {path.name for path in inputs.iterdir()} == {
        "invoice.xlsx"
    }

    assert (inputs / "invoice.xlsx").read_bytes() == content
    assert not list((workspace / "reports").iterdir())


@pytest.mark.parametrize(
    "label,filename,content,error_fragment",
    [
        (
            "Rate card",
            "rates.csv",
            b"Rate\n\x00\n",
            "NUL",
        ),
        (
            "Delivery evidence",
            "delivery.xlsx",
            b"invalid Excel archive",
            "XLSX",
        ),
        (
            "Surcharge evidence",
            "surcharge.csv",
            b"Amount\n\xff\n",
            "Invalid CSV content",
        ),
        (
            "Tax evidence",
            "tax.csv",
            b"\n",
            "missing header",
        ),
        (
            "Rate card",
            "invoice.csv",
            b"Different,Content\n1,2\n",
            "already exists",
        ),
    ],
)
def test_failed_supporting_upload_is_contained(
    workspace_base,
    label,
    filename,
    content,
    error_fragment,
):
    uploads = {
        INVOICE_LABEL: ContentUpload(
            name="invoice.csv",
            content=VALID_CSV,
        ),
        label: ContentUpload(
            name=filename,
            content=content,
            file_id="supporting-001",
        ),
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert_rejected_submission(app, error_fragment)

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 1

    workspace = workspaces[0]
    assert_private_workspace(workspace)

    inputs = workspace / "inputs"

    assert {path.name for path in inputs.iterdir()} == {
        "invoice.csv"
    }

    invoice = inputs / "invoice.csv"

    assert invoice.read_bytes() == VALID_CSV
    assert not invoice.is_symlink()
    assert stat.S_IMODE(invoice.stat().st_mode) == 0o600

    assert not list((workspace / "reports").iterdir())
    assert not list((workspace / "logs").iterdir())
    assert not list(workspace.rglob(".upload_*"))
    assert not app.get("download_button")


def test_invalid_supporting_format_prevents_all_staging(
    workspace_base,
):
    uploads = {
        INVOICE_LABEL: ContentUpload(
            name="invoice.csv",
            content=VALID_CSV,
        ),
        "Delivery evidence": ContentUpload(
            name="delivery.csv",
            content=VALID_CSV,
            file_id="delivery-001",
        ),
    }

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit"
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        execute.assert_not_called()

    assert_rejected_submission(
        app, "Unsupported file format"
    )

    assert not list(workspace_base.iterdir())
    assert not app.get("download_button")


@pytest.mark.parametrize(
    "failure_mode",
    ["malformed_invoice", "malformed_supporting", "cell_budget"],
)
def test_valid_submission_recovers_after_rejection(
    workspace_base,
    monkeypatch,
    failure_mode,
):
    from types import SimpleNamespace

    uploads = {
        INVOICE_LABEL: ContentUpload(
            name="invoice.csv",
            content=VALID_CSV,
        )
    }

    if failure_mode == "malformed_invoice":
        uploads[INVOICE_LABEL] = ContentUpload(
            name="invoice.csv",
            content=b"Header\n\x00\n",
        )
        expected_error = "NUL"

    elif failure_mode == "malformed_supporting":
        uploads["Rate card"] = ContentUpload(
            name="rates.csv",
            content=b"Rate\n\xff\n",
            file_id="rates-001",
        )
        expected_error = "Invalid CSV content"

    else:
        monkeypatch.setattr(
            "web.upload_adapter.MAX_SUBMISSION_CSV_CELLS",
            7,
        )

        uploads["Rate card"] = ContentUpload(
            name="rates.csv",
            content=VALID_CSV,
            file_id="rates-001",
        )
        expected_error = "submission cell budget"

    result = SimpleNamespace(
        run_id="security-recovery-test",
        status="succeeded",
        summary={"test": "recovery"},
        report_path=None,
    )

    with (
        simulated_uploader(uploads),
        patch(
            "web.audit_adapter.execute_staged_audit",
            return_value=result,
        ) as execute,
    ):
        app = new_app().run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        assert_rejected_submission(app, expected_error)
        execute.assert_not_called()

        failed_workspaces = list(workspace_base.iterdir())
        assert len(failed_workspaces) == 1

        failed_workspace = failed_workspaces[0]
        assert_private_workspace(failed_workspace)

        original_files = {
            path.name: path.read_bytes()
            for path in (
                failed_workspace / "inputs"
            ).iterdir()
        }

        uploads.clear()

        uploads[INVOICE_LABEL] = ContentUpload(
            name="invoice.csv",
            content=VALID_CSV,
            file_id="invoice-recovery-002",
        )

        app.run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        run_button(app).click().run()

        assert not app.exception
        assert not app.error

        execute.assert_called_once()

        staged = execute.call_args.kwargs["staged"]

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 2

    recovered_workspace = staged.workspace.root

    assert recovered_workspace != failed_workspace
    assert recovered_workspace in workspaces

    assert_private_workspace(recovered_workspace)

    assert set(staged.files) == {"invoice"}

    invoice = staged.files["invoice"]

    assert invoice.parent == recovered_workspace / "inputs"
    assert invoice.read_bytes() == VALID_CSV
    assert stat.S_IMODE(invoice.stat().st_mode) == 0o600

    assert {
        path.name: path.read_bytes()
        for path in (
            failed_workspace / "inputs"
        ).iterdir()
    } == original_files

    assert not list(workspace_base.rglob(".upload_*"))
    assert not list(
        (failed_workspace / "reports").iterdir()
    )


def test_real_audit_recovers_after_hostile_submission(
    workspace_base,
):
    from openpyxl import load_workbook

    fixture = (
        APP_PATH.parent.parent
        / "tests"
        / "fixtures"
        / "carriers"
        / "northbridge_express_invoice.csv"
    )

    valid_content = fixture.read_bytes()

    uploads = {
        INVOICE_LABEL: ContentUpload(
            name=fixture.name,
            content=valid_content + b"\x00",
            file_id="hostile-invoice-001",
        )
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        assert not app.exception
        assert not app.error

        app.selectbox[0].select(
            "northbridge_express"
        ).run()

        assert not app.exception
        assert not app.error
        assert app.selectbox[0].value == "northbridge_express"
        assert not run_button(app).disabled

        # Reject hostile content through real ingestion.
        run_button(app).click().run()

        assert_rejected_submission(app, "NUL")
        assert not app.get("download_button")

        failed_workspaces = list(workspace_base.iterdir())
        assert len(failed_workspaces) == 1

        failed_workspace = failed_workspaces[0]

        assert_private_workspace(failed_workspace)
        assert not list(
            (failed_workspace / "inputs").iterdir()
        )
        assert not list(
            (failed_workspace / "reports").iterdir()
        )
        assert not list(
            (failed_workspace / "logs").iterdir()
        )

        # Replace the rejected invoice in the same session.
        uploads[INVOICE_LABEL] = ContentUpload(
            name=fixture.name,
            content=valid_content,
            file_id="corrected-invoice-002",
        )

        app.run()

        assert not app.exception
        assert not app.error
        assert not run_button(app).disabled

        # Execute the actual freight audit engine.
        run_button(app).click().run(timeout=60)

        assert not app.exception
        assert not app.error

        assert any(
            "Audit report generated successfully."
            in message.value
            for message in app.success
        )

        downloads = app.get("download_button")
        assert len(downloads) == 1

        assert (
            downloads[0].proto.label
            == "Download Excel Report"
        )

    workspaces = list(workspace_base.iterdir())
    assert len(workspaces) == 2

    successful_workspace = next(
        workspace
        for workspace in workspaces
        if workspace != failed_workspace
    )

    assert_private_workspace(successful_workspace)

    invoice = (
        successful_workspace
        / "inputs"
        / fixture.name
    )

    assert invoice.is_file()
    assert not invoice.is_symlink()
    assert invoice.read_bytes() == valid_content
    assert stat.S_IMODE(invoice.stat().st_mode) == 0o600

    report = (
        successful_workspace
        / "reports"
        / "audit_report.xlsx"
    )

    assert report.is_file()
    assert not report.is_symlink()
    assert report.stat().st_size > 0

    workbook = load_workbook(
        report,
        read_only=True,
        data_only=True,
    )

    try:
        assert workbook.sheetnames
        print("Report sheets:", workbook.sheetnames)
    finally:
        workbook.close()

    # Confirm the rejected workspace remains untouched.
    assert not list(
        (failed_workspace / "inputs").iterdir()
    )
    assert not list(
        (failed_workspace / "reports").iterdir()
    )
    assert not list(
        (failed_workspace / "logs").iterdir()
    )

    assert not list(workspace_base.rglob(".upload_*"))

    print("Real audit recovery: PASSED")
    print("Report size:", report.stat().st_size, "bytes")
