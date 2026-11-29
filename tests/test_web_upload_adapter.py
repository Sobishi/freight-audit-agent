"""Tests for browser-independent upload staging."""

import pytest

from web.upload_adapter import UploadPayload, stage_browser_uploads


def csv_upload(name="invoice.csv"):
    return UploadPayload(
        filename=name,
        content=b"invoice_id,amount\nINV001,100\n",
    )


def test_invoice_is_staged_in_private_workspace(tmp_path):
    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": csv_upload()},
    )

    invoice = result.files["invoice"]

    assert invoice.is_file()
    assert invoice.read_bytes() == csv_upload().content
    assert invoice.parent == result.workspace.inputs_dir
    assert invoice.stat().st_mode & 0o777 == 0o600
    assert result.workspace.root.stat().st_mode & 0o777 == 0o700


def test_each_submission_creates_unique_workspace(tmp_path):
    first = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": csv_upload()},
    )

    second = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": csv_upload()},
    )

    assert first.workspace.workspace_id != second.workspace.workspace_id
    assert first.files["invoice"] != second.files["invoice"]


def test_missing_invoice_is_rejected_without_workspace(tmp_path):
    with pytest.raises(ValueError, match="invoice is required"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={"invoice": None},
        )

    assert list(tmp_path.iterdir()) == []


def test_optional_supporting_file_is_staged(tmp_path):
    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": csv_upload(),
            "rates": csv_upload("rates.csv"),
        },
    )

    assert set(result.files) == {"invoice", "rates"}
    assert result.files["rates"].is_file()


def test_duplicate_filenames_are_rejected(tmp_path):
    with pytest.raises(FileExistsError):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("same.csv"),
                "rates": csv_upload("same.csv"),
            },
        )


def test_invalid_upload_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": UploadPayload(
                    filename="invoice.csv",
                    content=b"",
                ),
            },
        )


def test_failed_supporting_upload_retains_workspace(tmp_path):
    """Failed submissions retain valid files for controlled cleanup."""

    invoice = csv_upload("invoice.csv")

    with pytest.raises(ValueError):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": invoice,
                "rates": UploadPayload(
                    filename="invalid.csv",
                    content=b"",
                ),
            },
        )

    workspaces = list(tmp_path.iterdir())

    assert len(workspaces) == 1

    inputs = workspaces[0] / "inputs"

    assert inputs.is_dir()
    assert (inputs / "invoice.csv").read_bytes() == invoice.content
    assert not (inputs / "invalid.csv").exists()

def test_failed_upload_preserves_existing_staged_invoice(tmp_path):
    """Failed uploads must not silently delete staged invoice data."""

    from web.upload_adapter import UploadPayload, stage_browser_uploads

    with pytest.raises(ValueError):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                "rates": UploadPayload(
                    filename="invalid.csv",
                    content=b"",
                ),
            },
        )

    workspaces = list(tmp_path.iterdir())

    assert len(workspaces) == 1

    staged_invoice = workspaces[0] / "inputs" / "invoice.csv"

    assert staged_invoice.is_file()
    assert staged_invoice.read_bytes() == csv_upload().content


def test_submission_limit_has_expected_default():
    from web.upload_adapter import MAX_SUBMISSION_BYTES

    assert MAX_SUBMISSION_BYTES == 75 * 1024 * 1024


@pytest.mark.parametrize("remaining_bytes", [0, 1])
def test_accepts_submission_at_or_below_limit(
    tmp_path, monkeypatch, remaining_bytes
):
    from web import upload_adapter

    invoice = csv_upload("invoice.csv")
    rates = csv_upload("rates.csv")

    total = len(invoice.content) + len(rates.content)

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_BYTES",
        total + remaining_bytes,
    )

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": invoice,
            "rates": rates,
        },
    )

    assert set(result.files) == {"invoice", "rates"}


def test_rejects_combined_uploads_above_limit(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    invoice = csv_upload("invoice.csv")
    rates = csv_upload("rates.csv")

    total = len(invoice.content) + len(rates.content)

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_BYTES",
        total - 1,
    )

    with pytest.raises(ValueError, match="Combined uploads exceed"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": invoice,
                "rates": rates,
            },
        )

    assert list(tmp_path.iterdir()) == []


def test_submission_limit_ignores_missing_optional_files(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    invoice = csv_upload()

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_BYTES",
        len(invoice.content),
    )

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": invoice,
            "rates": None,
            "delivery_evidence": None,
        },
    )

    assert set(result.files) == {"invoice"}


@pytest.mark.parametrize(
    "invalid_payload",
    ["invalid", 123, b"invalid", {}],
)
def test_rejects_invalid_payload_before_workspace_creation(
    tmp_path, invalid_payload
):
    with pytest.raises(TypeError, match="Invalid upload payload"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload(),
                "rates": invalid_payload,
            },
        )

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "invalid_content",
    ["text", bytearray(b"data"), None],
)
def test_rejects_nonbytes_content_before_workspace_creation(
    tmp_path, invalid_content
):
    with pytest.raises(TypeError, match="Uploaded content must be bytes"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload(),
                "rates": UploadPayload(
                    filename="rates.csv",
                    content=invalid_content,
                ),
            },
        )

    assert list(tmp_path.iterdir()) == []


def test_oversized_submission_never_creates_workspace(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_BYTES",
        1,
    )

    def unexpected_workspace_creation(*args, **kwargs):
        pytest.fail("Workspace created before size validation.")

    monkeypatch.setattr(
        upload_adapter,
        "create_audit_workspace",
        unexpected_workspace_creation,
    )

    with pytest.raises(ValueError, match="Combined uploads exceed"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={"invoice": csv_upload()},
        )

    assert list(tmp_path.iterdir()) == []


def make_expansion_test_upload(filename):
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

    return (
        UploadPayload(filename=filename, content=content),
        expanded_bytes,
    )


def test_submission_expansion_limit_has_expected_default():
    from web.upload_adapter import MAX_SUBMISSION_EXPANDED_BYTES

    assert MAX_SUBMISSION_EXPANDED_BYTES == 500 * 1024 * 1024


@pytest.mark.parametrize("remaining_bytes", [0, 1])
def test_accepts_combined_xlsx_expansion_at_or_below_limit(
    tmp_path, monkeypatch, remaining_bytes
):
    from web import upload_adapter

    invoice, invoice_size = make_expansion_test_upload("invoice.xlsx")
    rates, rates_size = make_expansion_test_upload("rates.xlsx")

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_EXPANDED_BYTES",
        invoice_size + rates_size + remaining_bytes,
    )

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": invoice,
            "rates": rates,
        },
    )

    assert set(result.files) == {"invoice", "rates"}
    assert result.files["invoice"].read_bytes() == invoice.content
    assert result.files["rates"].read_bytes() == rates.content


def test_rejects_combined_xlsx_expansion_above_limit(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    invoice, invoice_size = make_expansion_test_upload("invoice.xlsx")
    rates, rates_size = make_expansion_test_upload("rates.xlsx")

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_EXPANDED_BYTES",
        invoice_size + rates_size - 1,
    )

    with pytest.raises(
        ValueError,
        match="Combined XLSX expansion exceeds",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": invoice,
                "rates": rates,
            },
        )

    workspaces = list(tmp_path.iterdir())

    assert len(workspaces) == 1
    assert sorted(
        item.name
        for item in (workspaces[0] / "inputs").iterdir()
    ) == ["invoice.xlsx"]


def test_expansion_budget_is_independent_per_submission(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    invoice, expanded_size = make_expansion_test_upload("invoice.xlsx")

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_EXPANDED_BYTES",
        expanded_size,
    )

    first = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": invoice},
    )

    second = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": invoice},
    )

    assert first.workspace.root != second.workspace.root
    assert first.files["invoice"].read_bytes() == invoice.content
    assert second.files["invoice"].read_bytes() == invoice.content


def test_mixed_csv_and_xlsx_submission_expansion_budget(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    rates, expanded_size = make_expansion_test_upload("rates.xlsx")

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_EXPANDED_BYTES",
        expanded_size,
    )

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": csv_upload("invoice.csv"),
            "rates": rates,
            "delivery_evidence": None,
        },
    )

    assert set(result.files) == {"invoice", "rates"}


def test_failed_submission_does_not_consume_next_submission_budget(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    invoice, expanded_size = make_expansion_test_upload("invoice.xlsx")

    rates = UploadPayload(
        filename="rates.xlsx",
        content=invoice.content,
    )

    monkeypatch.setattr(
        upload_adapter,
        "MAX_SUBMISSION_EXPANDED_BYTES",
        expanded_size,
    )

    with pytest.raises(
        ValueError,
        match="Combined XLSX expansion exceeds",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": invoice,
                "rates": rates,
            },
        )

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": invoice},
    )

    assert result.files["invoice"].read_bytes() == invoice.content
    assert len(list(tmp_path.iterdir())) == 2


def test_accepts_all_six_approved_upload_roles(tmp_path):
    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": csv_upload("invoice.csv"),
            "rates": None,
            "contract_rates": None,
            "delivery_evidence": None,
            "surcharge_evidence": None,
            "tax_evidence": None,
        },
    )

    assert set(result.files) == {"invoice"}


@pytest.mark.parametrize(
    "role",
    ["unknown", "Invoice", "rate_card", "../invoice", ""],
)
def test_rejects_unknown_upload_roles(tmp_path, role):
    with pytest.raises(ValueError, match="Unsupported upload role"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                role: csv_upload("extra.csv"),
            },
        )

    assert list(tmp_path.iterdir()) == []


def test_rejects_unknown_role_with_empty_payload(tmp_path):
    with pytest.raises(ValueError, match="Unsupported upload role"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                "unknown": None,
            },
        )

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("role", [1, None, True])
def test_rejects_non_string_upload_roles(tmp_path, role):
    with pytest.raises(TypeError, match="Upload role must be a string"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                role: None,
            },
        )

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("uploads", [None, [], "invoice", 123])
def test_rejects_non_mapping_submissions(tmp_path, uploads):
    with pytest.raises(TypeError, match="Uploads must be a mapping"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads=uploads,
        )

    assert list(tmp_path.iterdir()) == []


def test_rejects_more_than_six_upload_role_entries(tmp_path):
    with pytest.raises(
        ValueError,
        match="maximum of six upload roles",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                "rates": None,
                "contract_rates": None,
                "delivery_evidence": None,
                "surcharge_evidence": None,
                "tax_evidence": None,
                "extra": None,
            },
        )

    assert list(tmp_path.iterdir()) == []


def test_invalid_role_prevents_workspace_creation(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    def unexpected_workspace_creation(*args, **kwargs):
        pytest.fail("Workspace must not be created.")

    monkeypatch.setattr(
        upload_adapter,
        "create_audit_workspace",
        unexpected_workspace_creation,
    )

    with pytest.raises(ValueError, match="Unsupported upload role"):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                "unsupported": None,
            },
        )


@pytest.mark.parametrize(
    "role",
    [
        "invoice",
        "rates",
        "contract_rates",
        "surcharge_evidence",
        "tax_evidence",
    ],
)
def test_accepts_csv_for_supported_upload_roles(tmp_path, role):
    uploads = {
        "invoice": csv_upload("invoice.csv"),
    }

    uploads[role] = csv_upload(f"{role}.csv")

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads=uploads,
    )

    assert role in result.files


@pytest.mark.parametrize(
    "role",
    [
        "invoice",
        "rates",
        "contract_rates",
        "delivery_evidence",
        "surcharge_evidence",
        "tax_evidence",
    ],
)
def test_accepts_xlsx_for_all_upload_roles(tmp_path, role):
    uploaded, _ = make_expansion_test_upload(f"{role}.xlsx")

    uploads = {
        "invoice": csv_upload("invoice.csv"),
    }

    uploads[role] = uploaded

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads=uploads,
    )

    assert result.files[role].read_bytes() == uploaded.content


@pytest.mark.parametrize(
    "role",
    [
        "invoice",
        "rates",
        "contract_rates",
        "delivery_evidence",
        "surcharge_evidence",
        "tax_evidence",
    ],
)
def test_rejects_legacy_xls_for_all_upload_roles(tmp_path, role):
    uploads = {
        "invoice": csv_upload("invoice.csv"),
    }

    uploads[role] = UploadPayload(
        filename=f"{role}.xls",
        content=bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1"),
    )

    with pytest.raises(
        ValueError,
        match=f"Unsupported file format for {role}",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads=uploads,
        )

    assert list(tmp_path.iterdir()) == []


def test_rejects_csv_delivery_evidence_before_workspace(tmp_path):
    with pytest.raises(
        ValueError,
        match="Unsupported file format for delivery_evidence",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                "delivery_evidence": csv_upload("delivery.csv"),
            },
        )

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "filename",
    [
        "invoice.pdf",
        "invoice.zip",
        "invoice.xlsm",
        "invoice.exe",
        "invoice",
        "invoice.xlsx.exe",
    ],
)
def test_rejects_unsupported_invoice_extensions(tmp_path, filename):
    with pytest.raises(
        ValueError,
        match="Unsupported file format for invoice",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": UploadPayload(
                    filename=filename,
                    content=b"Invoice,Amount",
                ),
            },
        )

    assert list(tmp_path.iterdir()) == []


def test_accepts_uppercase_csv_extension(tmp_path):
    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": csv_upload("INVOICE.CSV")},
    )

    assert result.files["invoice"].name == "INVOICE.CSV"


def test_accepts_uppercase_xlsx_extension(tmp_path):
    invoice, _ = make_expansion_test_upload("INVOICE.XLSX")

    result = stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": invoice},
    )

    assert result.files["invoice"].name == "INVOICE.XLSX"


@pytest.mark.parametrize("filename", [None, 123, b"invoice.csv"])
def test_rejects_non_string_upload_filenames(tmp_path, filename):
    with pytest.raises(
        TypeError,
        match="Uploaded filename must be a string",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": UploadPayload(
                    filename=filename,
                    content=b"Invoice,Amount",
                ),
            },
        )

    assert list(tmp_path.iterdir()) == []


def test_invalid_format_prevents_workspace_creation(
    tmp_path, monkeypatch
):
    from web import upload_adapter

    def unexpected_workspace_creation(*args, **kwargs):
        pytest.fail("Workspace must not be created.")

    monkeypatch.setattr(
        upload_adapter,
        "create_audit_workspace",
        unexpected_workspace_creation,
    )

    with pytest.raises(
        ValueError,
        match="Unsupported file format for delivery_evidence",
    ):
        stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": csv_upload("invoice.csv"),
                "delivery_evidence": csv_upload("delivery.csv"),
            },
        )


def test_default_submission_csv_cell_limit():
    from web.upload_adapter import MAX_SUBMISSION_CSV_CELLS

    assert MAX_SUBMISSION_CSV_CELLS == 10_000_000


@pytest.mark.parametrize("limit", [12, 13])
def test_submission_accepts_combined_csv_budget(
    tmp_path, monkeypatch, limit
):
    from web import upload_adapter as adapter

    monkeypatch.setattr(
        adapter, "MAX_SUBMISSION_CSV_CELLS", limit
    )

    staged = adapter.stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": adapter.UploadPayload(
                "invoice.csv", b"A,B,C\n1,2,3\n"
            ),
            "rates": adapter.UploadPayload(
                "rates.csv", b"A,B,C\n4,5,6\n"
            ),
        },
    )

    assert set(staged.files) == {"invoice", "rates"}
    assert all(
        path.is_file() for path in staged.files.values()
    )


def test_submission_rejects_combined_csv_budget_overflow(
    tmp_path, monkeypatch
):
    from web import upload_adapter as adapter

    monkeypatch.setattr(
        adapter, "MAX_SUBMISSION_CSV_CELLS", 11
    )

    with pytest.raises(
        ValueError, match="submission cell budget"
    ):
        adapter.stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": adapter.UploadPayload(
                    "invoice.csv", b"A,B,C\n1,2,3\n"
                ),
                "rates": adapter.UploadPayload(
                    "rates.csv", b"A,B,C\n4,5,6\n"
                ),
            },
        )

    assert len(list(tmp_path.rglob("invoice.csv"))) == 1
    assert not list(tmp_path.rglob("rates.csv"))


def test_csv_budget_is_independent_per_submission(
    tmp_path, monkeypatch
):
    from web import upload_adapter as adapter

    monkeypatch.setattr(
        adapter, "MAX_SUBMISSION_CSV_CELLS", 6
    )

    uploads = {
        "invoice": adapter.UploadPayload(
            "invoice.csv", b"A,B,C\n1,2,3\n"
        )
    }

    first = adapter.stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads=uploads,
    )

    second = adapter.stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads=uploads,
    )

    assert first.workspace.root != second.workspace.root
    assert first.files["invoice"].is_file()
    assert second.files["invoice"].is_file()


def test_failed_csv_submission_does_not_affect_next(
    tmp_path, monkeypatch
):
    from web import upload_adapter as adapter

    monkeypatch.setattr(
        adapter, "MAX_SUBMISSION_CSV_CELLS", 6
    )

    invoice = adapter.UploadPayload(
        "invoice.csv", b"A,B,C\n1,2,3\n"
    )

    with pytest.raises(
        ValueError, match="submission cell budget"
    ):
        adapter.stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": invoice,
                "rates": adapter.UploadPayload(
                    "rates.csv", b"A\n1\n"
                ),
            },
        )

    staged = adapter.stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={"invoice": invoice},
    )

    assert staged.files["invoice"].is_file()


def test_submission_csv_budget_counts_ragged_dimensions(
    tmp_path, monkeypatch
):
    from web import upload_adapter as adapter

    monkeypatch.setattr(
        adapter, "MAX_SUBMISSION_CSV_CELLS", 13
    )

    with pytest.raises(
        ValueError, match="submission cell budget"
    ):
        adapter.stage_browser_uploads(
            guest_session_id="a" * 64,
            workspace_base=tmp_path,
            uploads={
                "invoice": adapter.UploadPayload(
                    "invoice.csv", b"A,B,C\n1\n2\n3\n"
                ),
                "rates": adapter.UploadPayload(
                    "rates.csv", b"A\n1\n"
                ),
            },
        )


def test_mixed_submission_keeps_csv_and_xlsx_budgets_separate(
    tmp_path, monkeypatch
):
    from io import BytesIO
    from openpyxl import Workbook
    from web import upload_adapter as adapter

    monkeypatch.setattr(
        adapter, "MAX_SUBMISSION_CSV_CELLS", 6
    )

    workbook = Workbook()
    workbook.active.append(["A", "B"])
    workbook.active.append([1, 2])

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()

    staged = adapter.stage_browser_uploads(
        guest_session_id="a" * 64,
        workspace_base=tmp_path,
        uploads={
            "invoice": adapter.UploadPayload(
                "invoice.csv", b"A,B,C\n1,2,3\n"
            ),
            "rates": adapter.UploadPayload(
                "rates.xlsx", buffer.getvalue()
            ),
        },
    )

    assert set(staged.files) == {"invoice", "rates"}
    assert all(
        path.is_file() for path in staged.files.values()
    )
