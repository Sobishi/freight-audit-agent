"""Supported upload roles and formats for browser audit submissions."""

from types import MappingProxyType


DATA_FORMATS = frozenset({".csv", ".xlsx"})
DELIVERY_FORMATS = frozenset({".xlsx"})

UPLOAD_ROLE_FORMATS = MappingProxyType({
    "invoice": DATA_FORMATS,
    "rates": DATA_FORMATS,
    "contract_rates": DATA_FORMATS,
    "delivery_evidence": DELIVERY_FORMATS,
    "surcharge_evidence": DATA_FORMATS,
    "tax_evidence": DATA_FORMATS,
})

ALLOWED_UPLOAD_ROLES = frozenset(UPLOAD_ROLE_FORMATS)
MAX_SUBMISSION_FILES = len(ALLOWED_UPLOAD_ROLES)
