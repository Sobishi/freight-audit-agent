"""Tests for resource-bounded XLSX archive validation."""

import io
import zipfile

import pytest
from openpyxl import Workbook

from services import xlsx_validation as validation


def make_archive(
    entries=None,
    compression=zipfile.ZIP_DEFLATED,
):
    if entries is None:
        entries = [
            ("[Content_Types].xml", b"types"),
            ("xl/workbook.xml", b"workbook"),
        ]

    buffer = io.BytesIO()

    with zipfile.ZipFile(
        buffer,
        "w",
        compression=compression,
    ) as archive:
        for name, content in entries:
            archive.writestr(name, content)

    return buffer.getvalue()


def test_accepts_real_xlsx_workbook():
    workbook = Workbook()
    workbook.active.append(["Invoice", "Amount"])
    workbook.active.append(["INV001", 100])

    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()

    validation.validate_xlsx_archive(buffer.getvalue())


@pytest.mark.parametrize(
    "compression",
    [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED],
)
def test_accepts_supported_compression(compression):
    validation.validate_xlsx_archive(
        make_archive(compression=compression)
    )


@pytest.mark.parametrize(
    "compression",
    [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA],
)
def test_rejects_unsupported_compression(compression):
    with pytest.raises(ValueError, match="unsupported compression"):
        validation.validate_xlsx_archive(
            make_archive(compression=compression)
        )


@pytest.mark.parametrize(
    "content",
    [b"", b"not an archive"],
)
def test_rejects_invalid_archive(content):
    with pytest.raises(ValueError, match="Invalid XLSX"):
        validation.validate_xlsx_archive(content)


@pytest.mark.parametrize(
    "missing",
    ["[Content_Types].xml", "xl/workbook.xml"],
)
def test_rejects_missing_required_member(missing):
    entries = [
        (name, b"data")
        for name in validation.REQUIRED_MEMBERS
        if name != missing
    ]

    with pytest.raises(ValueError, match="workbook structure"):
        validation.validate_xlsx_archive(
            make_archive(entries)
        )


def test_rejects_duplicate_members():
    entries = [
        ("[Content_Types].xml", b"types"),
        ("xl/workbook.xml", b"workbook"),
        ("xl/workbook.xml", b"duplicate"),
    ]

    with pytest.warns(UserWarning, match="Duplicate name"):
        content = make_archive(entries)

    with pytest.raises(ValueError, match="duplicate archive member"):
        validation.validate_xlsx_archive(content)


def test_rejects_excessive_member_count(monkeypatch):
    monkeypatch.setattr(validation, "MAX_XLSX_MEMBERS", 2)

    content = make_archive([
        ("[Content_Types].xml", b"types"),
        ("xl/workbook.xml", b"workbook"),
        ("xl/extra.xml", b"extra"),
    ])

    with pytest.raises(ValueError, match="too many archive members"):
        validation.validate_xlsx_archive(content)


def test_rejects_oversized_member(monkeypatch):
    monkeypatch.setattr(
        validation,
        "MAX_XLSX_MEMBER_BYTES",
        32,
    )

    content = make_archive([
        ("[Content_Types].xml", b"types"),
        ("xl/workbook.xml", b"workbook"),
        ("xl/large.xml", b"x" * 33),
    ])

    with pytest.raises(ValueError, match="member exceeds size limit"):
        validation.validate_xlsx_archive(content)


def test_rejects_excessive_expanded_size(monkeypatch):
    monkeypatch.setattr(
        validation,
        "MAX_XLSX_EXPANDED_BYTES",
        32,
    )

    content = make_archive([
        ("[Content_Types].xml", b"x" * 16),
        ("xl/workbook.xml", b"x" * 17),
    ])

    with pytest.raises(ValueError, match="expanded archive exceeds"):
        validation.validate_xlsx_archive(content)


def test_accepts_exact_member_size_limit(monkeypatch):
    monkeypatch.setattr(
        validation,
        "MAX_XLSX_MEMBER_BYTES",
        32,
    )

    content = make_archive([
        ("[Content_Types].xml", b"x" * 32),
        ("xl/workbook.xml", b"x" * 32),
    ])

    validation.validate_xlsx_archive(content)


def test_accepts_exact_expanded_size_limit(monkeypatch):
    monkeypatch.setattr(
        validation,
        "MAX_XLSX_EXPANDED_BYTES",
        32,
    )

    content = make_archive([
        ("[Content_Types].xml", b"x" * 16),
        ("xl/workbook.xml", b"x" * 16),
    ])

    validation.validate_xlsx_archive(content)


def test_accepts_exact_member_count_limit(monkeypatch):
    monkeypatch.setattr(validation, "MAX_XLSX_MEMBERS", 2)

    validation.validate_xlsx_archive(make_archive())


def test_reads_members_across_multiple_chunks(monkeypatch):
    monkeypatch.setattr(
        validation,
        "XLSX_READ_CHUNK_BYTES",
        4,
    )

    validation.validate_xlsx_archive(make_archive())


def test_rejects_encrypted_archive_member():
    import struct

    content = bytearray(make_archive())

    offset = content.index(bytes.fromhex("504b0102"))

    flags = struct.unpack_from(
        "<H", content, offset + 8
    )[0]

    struct.pack_into(
        "<H", content, offset + 8, flags | 1
    )

    with pytest.raises(ValueError, match="encrypted archive member"):
        validation.validate_xlsx_archive(bytes(content))


def test_rejects_corrupted_member_content():
    import struct

    content = bytearray(
        make_archive(compression=zipfile.ZIP_STORED)
    )

    offset = content.index(bytes.fromhex("504b0304"))

    name_length, extra_length = struct.unpack_from(
        "<HH", content, offset + 26
    )

    data_offset = offset + 30 + name_length + extra_length

    content[data_offset] ^= 0xFF

    with pytest.raises(ValueError, match="Invalid XLSX archive content"):
        validation.validate_xlsx_archive(bytes(content))


def test_rejects_truncated_archive():
    content = make_archive()

    with pytest.raises(ValueError, match="Invalid XLSX"):
        validation.validate_xlsx_archive(content[:-10])


def test_rejects_declared_member_limit_before_reading(monkeypatch):
    content = make_archive()

    monkeypatch.setattr(
        validation,
        "MAX_XLSX_MEMBER_BYTES",
        4,
    )

    def unexpected_open(*args, **kwargs):
        pytest.fail("Archive member opened before metadata validation.")

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        unexpected_open,
    )

    with pytest.raises(ValueError, match="member exceeds size limit"):
        validation.validate_xlsx_archive(content)


def test_rejects_declared_total_limit_before_reading(monkeypatch):
    content = make_archive()

    monkeypatch.setattr(
        validation,
        "MAX_XLSX_EXPANDED_BYTES",
        10,
    )

    def unexpected_open(*args, **kwargs):
        pytest.fail("Archive member opened before metadata validation.")

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        unexpected_open,
    )

    with pytest.raises(ValueError, match="expanded archive exceeds"):
        validation.validate_xlsx_archive(content)


def test_enforces_streamed_member_limit(monkeypatch):
    content = make_archive()

    monkeypatch.setattr(
        validation,
        "MAX_XLSX_MEMBER_BYTES",
        16,
    )

    def oversized_stream(*args, **kwargs):
        return io.BytesIO(b"x" * 17)

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        oversized_stream,
    )

    with pytest.raises(ValueError, match="member exceeds size limit"):
        validation.validate_xlsx_archive(content)


def test_enforces_streamed_total_limit(monkeypatch):
    content = make_archive()

    monkeypatch.setattr(
        validation,
        "MAX_XLSX_EXPANDED_BYTES",
        16,
    )

    def oversized_stream(*args, **kwargs):
        return io.BytesIO(b"x" * 17)

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        oversized_stream,
    )

    with pytest.raises(ValueError, match="expanded archive exceeds"):
        validation.validate_xlsx_archive(content)


def test_rejects_streamed_member_size_mismatch(monkeypatch):
    content = make_archive()

    def truncated_stream(*args, **kwargs):
        return io.BytesIO(b"x")

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        truncated_stream,
    )

    with pytest.raises(ValueError, match="member size mismatch"):
        validation.validate_xlsx_archive(content)


def test_returns_validated_expanded_byte_count():
    content = make_archive()

    assert validation.validate_xlsx_archive(content) == 13


@pytest.mark.parametrize("budget", [13, 14])
def test_accepts_archive_at_or_below_remaining_budget(budget):
    content = make_archive()

    assert validation.validate_xlsx_archive(
        content,
        remaining_expanded_bytes=budget,
    ) == 13


@pytest.mark.parametrize("budget", [0, 12])
def test_rejects_archive_above_remaining_budget(budget):
    content = make_archive()

    with pytest.raises(
        ValueError,
        match="Combined XLSX expansion exceeds",
    ):
        validation.validate_xlsx_archive(
            content,
            remaining_expanded_bytes=budget,
        )


@pytest.mark.parametrize(
    "budget",
    [True, False, 13.0, "13"],
)
def test_rejects_invalid_expansion_budget_type(budget):
    with pytest.raises(
        TypeError,
        match="Expansion budget must be an integer",
    ):
        validation.validate_xlsx_archive(
            make_archive(),
            remaining_expanded_bytes=budget,
        )


def test_rejects_negative_expansion_budget():
    with pytest.raises(
        ValueError,
        match="Expansion budget cannot be negative",
    ):
        validation.validate_xlsx_archive(
            make_archive(),
            remaining_expanded_bytes=-1,
        )


def test_rejects_declared_budget_before_decompression(monkeypatch):
    content = make_archive()

    def unexpected_open(*args, **kwargs):
        pytest.fail("Archive opened before budget validation.")

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        unexpected_open,
    )

    with pytest.raises(
        ValueError,
        match="Combined XLSX expansion exceeds",
    ):
        validation.validate_xlsx_archive(
            content,
            remaining_expanded_bytes=12,
        )


def test_enforces_remaining_budget_during_streaming(monkeypatch):
    content = make_archive()

    def oversized_stream(*args, **kwargs):
        return io.BytesIO(b"x" * 14)

    monkeypatch.setattr(
        zipfile.ZipFile,
        "open",
        oversized_stream,
    )

    with pytest.raises(
        ValueError,
        match="Combined XLSX expansion exceeds",
    ):
        validation.validate_xlsx_archive(
            content,
            remaining_expanded_bytes=13,
        )


def test_remaining_budget_cannot_override_individual_limit(
    monkeypatch,
):
    monkeypatch.setattr(
        validation,
        "MAX_XLSX_EXPANDED_BYTES",
        12,
    )

    with pytest.raises(
        ValueError,
        match="expanded archive exceeds",
    ):
        validation.validate_xlsx_archive(
            make_archive(),
            remaining_expanded_bytes=100,
        )
