"""Resource-bounded validation of uploaded XLSX archives."""

import io
import zipfile
import zlib


MAX_XLSX_EXPANDED_BYTES = 250 * 1024 * 1024
MAX_XLSX_MEMBER_BYTES = 100 * 1024 * 1024
MAX_XLSX_MEMBERS = 5000
XLSX_READ_CHUNK_BYTES = 64 * 1024

ALLOWED_COMPRESSION = frozenset({
    zipfile.ZIP_STORED,
    zipfile.ZIP_DEFLATED,
})

REQUIRED_MEMBERS = frozenset({
    "[Content_Types].xml",
    "xl/workbook.xml",
})


def validate_xlsx_archive(
    content: bytes,
    *,
    remaining_expanded_bytes: int | None = None,
) -> int:
    """Validate an XLSX archive and return its expanded byte count."""

    if remaining_expanded_bytes is not None:
        if type(remaining_expanded_bytes) is not int:
            raise TypeError("Expansion budget must be an integer.")

        if remaining_expanded_bytes < 0:
            raise ValueError("Expansion budget cannot be negative.")

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()

            if len(members) > MAX_XLSX_MEMBERS:
                raise ValueError(
                    "Invalid XLSX: too many archive members."
                )

            names = set()
            declared_total = 0

            for member in members:
                if member.filename in names:
                    raise ValueError(
                        "Invalid XLSX: duplicate archive member."
                    )

                names.add(member.filename)

                if member.flag_bits & 1:
                    raise ValueError(
                        "Invalid XLSX: encrypted archive member."
                    )

                if member.compress_type not in ALLOWED_COMPRESSION:
                    raise ValueError(
                        "Invalid XLSX: unsupported compression."
                    )

                if member.file_size > MAX_XLSX_MEMBER_BYTES:
                    raise ValueError(
                        "Invalid XLSX: archive member exceeds size limit."
                    )

                declared_total += member.file_size

                if declared_total > MAX_XLSX_EXPANDED_BYTES:
                    raise ValueError(
                        "Invalid XLSX: expanded archive exceeds size limit."
                    )

            if (
                remaining_expanded_bytes is not None
                and declared_total > remaining_expanded_bytes
            ):
                raise ValueError(
                    "Combined XLSX expansion exceeds submission limit."
                )

            if not REQUIRED_MEMBERS.issubset(names):
                raise ValueError(
                    "Invalid XLSX workbook structure."
                )

            actual_total = 0

            for member in members:
                actual_member_size = 0

                with archive.open(member) as source:
                    while True:
                        chunk = source.read(XLSX_READ_CHUNK_BYTES)

                        if not chunk:
                            break

                        actual_member_size += len(chunk)
                        actual_total += len(chunk)

                        if actual_member_size > MAX_XLSX_MEMBER_BYTES:
                            raise ValueError(
                                "Invalid XLSX: archive member exceeds size limit."
                            )

                        if actual_total > MAX_XLSX_EXPANDED_BYTES:
                            raise ValueError(
                                "Invalid XLSX: expanded archive exceeds size limit."
                            )

                        if (
                            remaining_expanded_bytes is not None
                            and actual_total > remaining_expanded_bytes
                        ):
                            raise ValueError(
                                "Combined XLSX expansion exceeds submission limit."
                            )

                if actual_member_size != member.file_size:
                    raise ValueError(
                        "Invalid XLSX: archive member size mismatch."
                    )

            return actual_total

    except (
        zipfile.BadZipFile,
        OSError,
        EOFError,
        RuntimeError,
        NotImplementedError,
        zlib.error,
    ) as exc:
        raise ValueError("Invalid XLSX archive content.") from exc
