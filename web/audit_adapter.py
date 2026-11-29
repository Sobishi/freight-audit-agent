"""Connect staged browser uploads to the freight audit controller."""

from pathlib import Path

from services.audit_controller import execute_workspace_audit
from services.audit_service import AuditResult
from web.upload_adapter import StagedAudit
from web.workspace_ownership import authorize_workspace_access


def execute_staged_audit(
    *,
    staged: StagedAudit,
    config_dir: Path,
    carrier: str,
    guest_session_id: str,
    weight_tolerance: float | None = None,
    package_count_verified: bool = False,
) -> AuditResult:
    """Execute an audit within an authorized browser workspace."""

    authorize_workspace_access(
        workspace=staged.workspace,
        guest_session_id=guest_session_id,
    )

    invoice = staged.files.get("invoice")

    if invoice is None:
        raise ValueError("A staged carrier invoice is required.")

    if not carrier:
        raise ValueError("A carrier must be selected.")

    try:
        return execute_workspace_audit(
            workspace=staged.workspace,
            invoice_file=invoice,
            config_dir=config_dir,
            carrier=carrier,
            auto_detect_layout=True,
            rates=staged.files.get("rates"),
            contract_rates=staged.files.get("contract_rates"),
            delivery_evidence=staged.files.get("delivery_evidence"),
            surcharge_evidence=staged.files.get("surcharge_evidence"),
            tax_evidence=staged.files.get("tax_evidence"),
            weight_tolerance=weight_tolerance,
            package_count_verified=package_count_verified,
        )
    except SystemExit as exc:
        raise RuntimeError(
            "Freight audit could not complete. "
            "Check the invoice format and carrier selection."
        ) from exc
