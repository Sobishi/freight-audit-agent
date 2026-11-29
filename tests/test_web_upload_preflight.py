"""Regression tests for browser upload size preflight."""

from dataclasses import dataclass

import pytest

from services.upload_ingestion import MAX_UPLOAD_BYTES
from web.upload_adapter import MAX_SUBMISSION_BYTES
from web.upload_preflight import validate_browser_upload_sizes


@dataclass
class SimulatedUpload:
    size: int

    def getvalue(self):
        raise AssertionError(
            "Preflight must not extract uploaded content."
        )


def test_empty_submission():
    assert validate_browser_upload_sizes({}) == 0


def test_optional_uploads_are_skipped():
    uploads = {
        "invoice": SimulatedUpload(100),
        "rates": None,
        "contract_rates": None,
    }

    assert validate_browser_upload_sizes(uploads) == 100


@pytest.mark.parametrize(
    "size",
    [1, MAX_UPLOAD_BYTES - 1, MAX_UPLOAD_BYTES],
)
def test_individual_size_accepted(size):
    assert validate_browser_upload_sizes({
        "invoice": SimulatedUpload(size),
    }) == size


def test_individual_size_exceeded():
    with pytest.raises(ValueError, match="25 MiB"):
        validate_browser_upload_sizes({
            "invoice": SimulatedUpload(MAX_UPLOAD_BYTES + 1),
        })


def test_aggregate_limit_accepted():
    uploads = {
        "invoice": SimulatedUpload(MAX_UPLOAD_BYTES),
        "rates": SimulatedUpload(MAX_UPLOAD_BYTES),
        "contract_rates": SimulatedUpload(MAX_UPLOAD_BYTES),
    }

    assert (
        validate_browser_upload_sizes(uploads)
        == MAX_SUBMISSION_BYTES
    )


def test_aggregate_limit_exceeded():
    uploads = {
        "invoice": SimulatedUpload(MAX_UPLOAD_BYTES),
        "rates": SimulatedUpload(MAX_UPLOAD_BYTES),
        "contract_rates": SimulatedUpload(MAX_UPLOAD_BYTES),
        "tax_evidence": SimulatedUpload(1),
    }

    with pytest.raises(ValueError, match="75 MiB"):
        validate_browser_upload_sizes(uploads)


def test_aggregate_below_limit():
    uploads = {
        "invoice": SimulatedUpload(MAX_UPLOAD_BYTES),
        "rates": SimulatedUpload(MAX_UPLOAD_BYTES),
        "contract_rates": SimulatedUpload(MAX_UPLOAD_BYTES - 1),
    }

    assert (
        validate_browser_upload_sizes(uploads)
        == MAX_SUBMISSION_BYTES - 1
    )


@pytest.mark.parametrize("size", [None, True, False, "100", 1.5])
def test_invalid_size_metadata(size):
    with pytest.raises(TypeError, match="Invalid upload size"):
        validate_browser_upload_sizes({
            "invoice": SimulatedUpload(size),
        })


def test_missing_size_metadata():
    with pytest.raises(TypeError, match="Invalid upload size"):
        validate_browser_upload_sizes({
            "invoice": object(),
        })


def test_negative_size_rejected():
    with pytest.raises(ValueError, match="negative"):
        validate_browser_upload_sizes({
            "invoice": SimulatedUpload(-1),
        })


def test_empty_file_rejected():
    with pytest.raises(ValueError, match="cannot be empty"):
        validate_browser_upload_sizes({
            "invoice": SimulatedUpload(0),
        })


@pytest.mark.parametrize(
    "role",
    ["unknown", "Invoice", "../invoice"],
)
def test_unsupported_role_rejected(role):
    with pytest.raises(ValueError, match="Unsupported upload role"):
        validate_browser_upload_sizes({
            role: SimulatedUpload(100),
        })


def test_non_mapping_rejected():
    with pytest.raises(TypeError, match="mapping"):
        validate_browser_upload_sizes([])


def test_all_six_roles_accepted():
    uploads = {
        "invoice": SimulatedUpload(100),
        "rates": SimulatedUpload(100),
        "contract_rates": SimulatedUpload(100),
        "delivery_evidence": SimulatedUpload(100),
        "surcharge_evidence": SimulatedUpload(100),
        "tax_evidence": SimulatedUpload(100),
    }

    assert validate_browser_upload_sizes(uploads) == 600


def test_preflight_does_not_extract_content():
    upload = SimulatedUpload(100)

    assert validate_browser_upload_sizes({
        "invoice": upload,
    }) == 100
