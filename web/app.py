"""Local Streamlit interface for the Freight Audit Agent."""

import math
from pathlib import Path

import streamlit as st
import yaml

from services.upload_ingestion import MAX_UPLOAD_BYTES
from web.audit_adapter import execute_staged_audit
from web.guest_session import get_or_create_guest_session
from web.runtime_config import load_runtime_config
from web.upload_adapter import (
    UploadPayload,
    stage_browser_uploads,
)
from web.upload_policy import UPLOAD_ROLE_FORMATS
from web.upload_preflight import validate_browser_upload_sizes
from web.workspace_ownership import authorize_workspace_access


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
CARRIER_DIR = CONFIG_DIR / "carriers"

st.set_page_config(
    page_title="Freight Audit Agent",
    page_icon="📦",
    layout="wide",
)


def browser_upload_types(role: str) -> list[str]:
    """Return Streamlit file extensions from the central upload policy."""

    return sorted(
        extension.lstrip(".")
        for extension in UPLOAD_ROLE_FORMATS[role]
    )


def discover_carriers() -> dict[str, str]:
    """Discover configured carriers with matching invoice mappings."""
    carriers = {}

    for path in sorted(CARRIER_DIR.glob("*.yaml")):
        mapping = CONFIG_DIR / "mappings" / f"{path.stem}_invoice.yaml"

        if not mapping.is_file():
            continue

        with path.open(encoding="utf-8") as handle:
            data = yaml.safe_load(handle)

        if not isinstance(data, dict):
            continue

        carrier_id = data.get("carrier_id")
        carrier_name = data.get("carrier_name")

        if carrier_id == path.stem and isinstance(carrier_name, str):
            carriers[carrier_id] = carrier_name

    return carriers


try:
    runtime_config = load_runtime_config()
except (ValueError, OSError):
    st.error("Application storage configuration is invalid.")
    st.stop()

if runtime_config.is_hosted:
    st.error("Hosted pilot access is not enabled yet.")
    st.stop()


try:
    guest_session_id = get_or_create_guest_session(
        st.session_state
    )
except (ValueError, TypeError):
    st.error("Unable to initialize a secure guest session.")
    st.stop()


st.title("Freight Audit Agent")
st.caption("Controlled local audit interface | W1 Pilot")

st.write(
    "Upload a carrier invoice, select its configuration, "
    "and run a freight audit."
)

carriers = discover_carriers()

if not carriers:
    st.error("No valid carrier configurations were found.")
    st.stop()

st.subheader("1. Carrier configuration")

carrier = st.selectbox(
    "Select carrier",
    options=list(carriers),
    format_func=lambda value: carriers[value],
)

st.subheader("2. Upload files")

invoice = st.file_uploader(
    "Carrier invoice (required)",
    type=browser_upload_types("invoice"),
    max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
)

with st.expander("Optional supporting files"):
    rates = st.file_uploader(
        "Rate card",
        type=browser_upload_types("rates"),
        max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
    )

    contract_rates = st.file_uploader(
        "Contract rates",
        type=browser_upload_types("contract_rates"),
        max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
    )

    delivery_evidence = st.file_uploader(
        "Delivery evidence",
        type=browser_upload_types("delivery_evidence"),
        max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
    )

    surcharge_evidence = st.file_uploader(
        "Surcharge evidence",
        type=browser_upload_types("surcharge_evidence"),
        max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
    )

    tax_evidence = st.file_uploader(
        "Tax evidence",
        type=browser_upload_types("tax_evidence"),
        max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
    )

uploads = {
    "invoice": invoice,
    "rates": rates,
    "contract_rates": contract_rates,
    "delivery_evidence": delivery_evidence,
    "surcharge_evidence": surcharge_evidence,
    "tax_evidence": tax_evidence,
}

upload_errors = []

try:
    validate_browser_upload_sizes(uploads)
except (ValueError, TypeError) as exc:
    upload_errors.append(str(exc))

for message in upload_errors:
    st.warning(message)

# Package-count verification belongs to the current invoice.
invoice_identity = (
    invoice.file_id if invoice is not None else None
)

if (
    st.session_state.get("_package_verification_invoice_id")
    != invoice_identity
):
    st.session_state["package_count_verified"] = False

st.session_state[
    "_package_verification_invoice_id"
] = invoice_identity

st.subheader("3. Audit settings")

weight_validation_enabled = st.checkbox(
    "Enable weight validation",
    value=False,
    key="enable_weight_validation",
)

weight_tolerance = None
package_count_verified = False
settings_errors = []

if weight_validation_enabled:
    weight_tolerance = st.number_input(
        "Weight tolerance (kg)",
        min_value=0.0,
        value=None,
        step=0.01,
        format="%.6f",
        placeholder="Enter tolerance in kilograms",
        help=(
            "Absolute permitted weight difference in kilograms. "
            "Use the tolerance applicable to your audit policy."
        ),
        key="weight_tolerance_kg",
    )

    package_count_verified = st.checkbox(
        "I confirm that invoice package counts have been "
        "independently verified.",
        value=False,
        key="package_count_verified",
    )

    if weight_tolerance is None:
        settings_errors.append(
            "Enter an explicit weight tolerance."
        )
    elif not math.isfinite(weight_tolerance) or weight_tolerance < 0:
        settings_errors.append(
            "Weight tolerance must be finite and nonnegative."
        )

    if not package_count_verified:
        settings_errors.append(
            "Independent package-count verification is required "
            "for weight validation."
        )

if contract_rates is not None and not weight_validation_enabled:
    settings_errors.append(
        "Contract pricing requires weight validation."
    )

for message in settings_errors:
    st.warning(message)

st.subheader("4. Audit execution")

if invoice is None:
    st.info("Upload a carrier invoice to continue.")

run_clicked = st.button(
    "Run freight audit",
    type="primary",
    disabled=(
        invoice is None
        or bool(settings_errors)
        or bool(upload_errors)
    ),
)

if (
    run_clicked
    and invoice is not None
    and not settings_errors
    and not upload_errors
):
    try:
        validate_browser_upload_sizes(uploads)

        workspace_base = runtime_config.workspace_root

        payloads = {
            label: (
                UploadPayload(
                    filename=uploaded.name,
                    content=uploaded.getvalue(),
                )
                if uploaded is not None
                else None
            )
            for label, uploaded in uploads.items()
        }

        staged = stage_browser_uploads(
            workspace_base=workspace_base,
            uploads=payloads,
            guest_session_id=guest_session_id,
        )

        with st.spinner("Running freight audit..."):
            result = execute_staged_audit(
                staged=staged,
                config_dir=CONFIG_DIR,
                carrier=carrier,
                guest_session_id=guest_session_id,
                weight_tolerance=weight_tolerance,
                package_count_verified=package_count_verified,
            )

        authorize_workspace_access(
            workspace=staged.workspace,
            guest_session_id=guest_session_id,
        )

    except PermissionError:
        st.error("Workspace access denied.")
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        st.error(f"Freight audit failed: {exc}")
    else:
        st.write("Workspace ID:", staged.workspace.workspace_id)
        st.write("Selected carrier:", carriers[carrier])
        st.write("Audit run ID:", result.run_id)
        st.write("Audit status:", result.status)

        st.subheader("Audit summary")
        st.json(result.summary)

        if (
            result.status == "succeeded"
            and result.report_path is not None
            and result.report_path.is_file()
        ):
            st.success("Audit report generated successfully.")

            st.download_button(
                label="Download Excel Report",
                data=result.report_path.read_bytes(),
                file_name="audit_report.xlsx",
                mime=(
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
                key=f"download_{result.run_id}",
            )
        else:
            st.warning("No downloadable audit report was returned.")

        st.caption(
            "Controlled local pilot. Audit results are not "
            "authorization to pay carrier invoices."
        )
