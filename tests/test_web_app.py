"""Browser acceptance tests for the Streamlit audit interface."""

from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / "web" / "app.py"
MIB = 1024 * 1024

INVOICE_LABEL = "Carrier invoice (required)"


@dataclass
class SimulatedUpload:
    name: str = "invoice.csv"
    size: int = 100
    file_id: str = "invoice-001"
    type: str = "text/csv"

    def getvalue(self):
        raise AssertionError(
            "Upload content must not be extracted during preflight."
        )


@pytest.fixture(autouse=True)
def local_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("FREIGHT_AUDIT_MODE", "local")
    monkeypatch.setenv(
        "FREIGHT_AUDIT_WORKSPACE_ROOT", str(tmp_path)
    )


def new_app():
    return AppTest.from_file(
        str(APP_PATH), default_timeout=30
    )


def run_button(app):
    return next(
        button for button in app.button
        if button.label == "Run freight audit"
    )


def assert_healthy(app):
    assert not app.exception
    assert not app.error


def simulated_uploader(uploads):
    return patch(
        "streamlit.file_uploader",
        side_effect=lambda label, *args, **kwargs: uploads.get(label),
    )


def test_browser_upload_widget_configuration():
    app = new_app().run()
    assert_healthy(app)

    expected = {
        INVOICE_LABEL: {"csv", "xlsx"},
        "Rate card": {"csv", "xlsx"},
        "Contract rates": {"csv", "xlsx"},
        "Delivery evidence": {"xlsx"},
        "Surcharge evidence": {"csv", "xlsx"},
        "Tax evidence": {"csv", "xlsx"},
    }

    widgets = app.get("file_uploader")

    assert len(widgets) == 6

    for widget in widgets:
        proto = widget.proto

        assert proto.label in expected
        assert set(
            extension.lstrip(".")
            for extension in proto.type
        ) == expected[proto.label]

        assert proto.max_upload_size_mb == 25
        assert not proto.multiple_files

    assert st.get_option("server.maxUploadSize") == 25
    assert st.get_option("server.maxMessageSize") == 30
    assert run_button(app).disabled


def test_browser_requires_invoice():
    with simulated_uploader({}):
        app = new_app().run()

    assert_healthy(app)
    assert run_button(app).disabled


@pytest.mark.parametrize("size", [100, 25 * MIB])
def test_browser_accepts_valid_invoice_size(size):
    uploads = {
        INVOICE_LABEL: SimulatedUpload(size=size)
    }

    with simulated_uploader(uploads):
        app = new_app().run()

    assert_healthy(app)
    assert not run_button(app).disabled


@pytest.mark.parametrize(
    "size", [0, -1, 25 * MIB + 1, "100", True]
)
def test_browser_blocks_invalid_invoice_size(size):
    uploads = {
        INVOICE_LABEL: SimulatedUpload(size=size)
    }

    with simulated_uploader(uploads):
        app = new_app().run()

    assert_healthy(app)
    assert run_button(app).disabled
    assert app.warning


def test_browser_accepts_exact_aggregate_limit():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(size=25 * MIB),
        "Rate card": SimulatedUpload(
            name="rates.csv", size=25 * MIB
        ),
        "Surcharge evidence": SimulatedUpload(
            name="surcharge.csv", size=25 * MIB
        ),
    }

    with simulated_uploader(uploads):
        app = new_app().run()

    assert_healthy(app)
    assert not run_button(app).disabled


def test_browser_blocks_aggregate_overflow_and_recovers():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(size=25 * MIB),
        "Rate card": SimulatedUpload(
            name="rates.csv", size=25 * MIB
        ),
        "Surcharge evidence": SimulatedUpload(
            name="surcharge.csv", size=25 * MIB
        ),
        "Tax evidence": SimulatedUpload(
            name="tax.csv", size=1
        ),
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        assert_healthy(app)
        assert run_button(app).disabled
        assert any(
            "75 MiB" in warning.value
            for warning in app.warning
        )

        del uploads["Tax evidence"]
        app.run()

        assert_healthy(app)
        assert not run_button(app).disabled
        assert not any(
            "75 MiB" in warning.value
            for warning in app.warning
        )


def test_browser_blocks_empty_supporting_file():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(),
        "Rate card": SimulatedUpload(
            name="rates.csv", size=0
        ),
    }

    with simulated_uploader(uploads):
        app = new_app().run()

    assert_healthy(app)
    assert run_button(app).disabled
    assert app.warning


def test_execution_revalidates_before_extracting_payloads():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        assert_healthy(app)
        assert not run_button(app).disabled

        with (
            patch(
                "web.upload_preflight.validate_browser_upload_sizes",
                side_effect=[
                    100,
                    ValueError(
                        "Combined uploads exceed the 75 MiB "
                        "submission limit."
                    ),
                ],
            ) as preflight,
            patch(
                "web.upload_adapter.stage_browser_uploads"
            ) as stage,
            patch(
                "web.audit_adapter.execute_staged_audit"
            ) as execute,
        ):
            run_button(app).click().run()

            assert preflight.call_count == 2
            stage.assert_not_called()
            execute.assert_not_called()

        assert not app.exception
        assert len(app.error) == 1
        assert "75 MiB" in app.error[0].value


def test_execution_blocks_upload_that_becomes_oversized():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        assert_healthy(app)
        assert not run_button(app).disabled

        uploads[INVOICE_LABEL].size = 25 * MIB + 1

        with (
            patch(
                "web.upload_adapter.stage_browser_uploads"
            ) as stage,
            patch(
                "web.audit_adapter.execute_staged_audit"
            ) as execute,
        ):
            run_button(app).click().run()

            stage.assert_not_called()
            execute.assert_not_called()

        assert_healthy(app)
        assert run_button(app).disabled
        assert any(
            "25 MiB" in warning.value
            for warning in app.warning
        )


def test_execution_blocks_removed_invoice():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        assert_healthy(app)
        assert not run_button(app).disabled

        del uploads[INVOICE_LABEL]

        with (
            patch(
                "web.upload_adapter.stage_browser_uploads"
            ) as stage,
            patch(
                "web.audit_adapter.execute_staged_audit"
            ) as execute,
        ):
            run_button(app).click().run()

            stage.assert_not_called()
            execute.assert_not_called()

        assert_healthy(app)
        assert run_button(app).disabled


def test_weight_validation_is_disabled_by_default():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()

    assert_healthy(app)
    assert not app.checkbox(
        key="enable_weight_validation"
    ).value
    assert not app.number_input
    assert not run_button(app).disabled


def test_weight_validation_requires_explicit_settings():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        assert_healthy(app)
        assert app.number_input(
            key="weight_tolerance_kg"
        ).value is None

        assert not app.checkbox(
            key="package_count_verified"
        ).value

        assert run_button(app).disabled

        assert any(
            "explicit weight tolerance" in warning.value
            for warning in app.warning
        )

        assert any(
            "Independent package-count verification"
            in warning.value
            for warning in app.warning
        )


@pytest.mark.parametrize("tolerance", [0.0, 0.01, 1.0])
def test_weight_validation_accepts_explicit_tolerance(
    tolerance,
):
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        app.number_input(
            key="weight_tolerance_kg"
        ).set_value(tolerance).run()

        assert run_button(app).disabled

        app.checkbox(
            key="package_count_verified"
        ).check().run()

        assert_healthy(app)
        assert not run_button(app).disabled


def test_contract_pricing_requires_weight_validation():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(),
        "Contract rates": SimulatedUpload(
            name="contract_rates.csv",
            file_id="contract-001",
        ),
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        assert_healthy(app)
        assert run_button(app).disabled

        assert any(
            "Contract pricing requires weight validation"
            in warning.value
            for warning in app.warning
        )

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        assert run_button(app).disabled

        app.number_input(
            key="weight_tolerance_kg"
        ).set_value(0.01).run()

        assert run_button(app).disabled

        app.checkbox(
            key="package_count_verified"
        ).check().run()

        assert_healthy(app)
        assert not run_button(app).disabled

        app.checkbox(
            key="package_count_verified"
        ).uncheck().run()

        assert run_button(app).disabled


def test_contract_pricing_blocks_disabled_weight_validation():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(),
        "Contract rates": SimulatedUpload(
            name="contract_rates.csv",
            file_id="contract-001",
        ),
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        app.number_input(
            key="weight_tolerance_kg"
        ).set_value(0.01).run()

        app.checkbox(
            key="package_count_verified"
        ).check().run()

        assert not run_button(app).disabled

        app.checkbox(
            key="enable_weight_validation"
        ).uncheck().run()

        assert_healthy(app)
        assert run_button(app).disabled

        del uploads["Contract rates"]
        app.run()

        assert_healthy(app)
        assert not run_button(app).disabled


def test_weight_settings_do_not_override_upload_limits():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(
            size=25 * MIB + 1
        )
    }

    with simulated_uploader(uploads):
        app = new_app().run()

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        app.number_input(
            key="weight_tolerance_kg"
        ).set_value(0.01).run()

        app.checkbox(
            key="package_count_verified"
        ).check().run()

        assert_healthy(app)
        assert run_button(app).disabled

        assert any(
            "25 MiB" in warning.value
            for warning in app.warning
        )


def enable_verified_weight_settings(app):
    app.checkbox(
        key="enable_weight_validation"
    ).check().run()

    app.number_input(
        key="weight_tolerance_kg"
    ).set_value(0.01).run()

    app.checkbox(
        key="package_count_verified"
    ).check().run()

    assert_healthy(app)
    assert not run_button(app).disabled


def test_same_invoice_preserves_verification():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        app.run()

        assert_healthy(app)
        assert app.checkbox(
            key="package_count_verified"
        ).value
        assert not run_button(app).disabled


def test_supporting_upload_preserves_invoice_verification():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        uploads["Rate card"] = SimulatedUpload(
            name="rates.csv",
            file_id="rates-001",
        )

        app.run()

        assert_healthy(app)
        assert app.checkbox(
            key="package_count_verified"
        ).value
        assert not run_button(app).disabled


def test_replacement_invoice_requires_fresh_verification():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        uploads[INVOICE_LABEL] = SimulatedUpload(
            name="invoice.csv",
            size=100,
            file_id="invoice-002",
        )

        app.run()

        assert_healthy(app)
        assert not app.checkbox(
            key="package_count_verified"
        ).value
        assert run_button(app).disabled

        assert app.number_input(
            key="weight_tolerance_kg"
        ).value == 0.01

        app.checkbox(
            key="package_count_verified"
        ).check().run()

        assert_healthy(app)
        assert not run_button(app).disabled


def test_invoice_removal_clears_verification():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        del uploads[INVOICE_LABEL]
        app.run()

        assert_healthy(app)
        assert not app.checkbox(
            key="package_count_verified"
        ).value
        assert run_button(app).disabled

        uploads[INVOICE_LABEL] = SimulatedUpload()
        app.run()

        assert_healthy(app)
        assert not app.checkbox(
            key="package_count_verified"
        ).value
        assert run_button(app).disabled


def test_weight_reactivation_requires_fresh_verification():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        app.checkbox(
            key="enable_weight_validation"
        ).uncheck().run()

        assert_healthy(app)
        assert not run_button(app).disabled

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        assert_healthy(app)
        assert not app.checkbox(
            key="package_count_verified"
        ).value
        assert run_button(app).disabled


def test_invoice_replacement_while_weight_validation_disabled():
    uploads = {
        INVOICE_LABEL: SimulatedUpload()
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        app.checkbox(
            key="enable_weight_validation"
        ).uncheck().run()

        uploads[INVOICE_LABEL] = SimulatedUpload(
            file_id="invoice-002"
        )

        app.run()

        app.checkbox(
            key="enable_weight_validation"
        ).check().run()

        assert_healthy(app)
        assert not app.checkbox(
            key="package_count_verified"
        ).value
        assert run_button(app).disabled


def test_contract_pricing_blocks_replaced_unverified_invoice():
    uploads = {
        INVOICE_LABEL: SimulatedUpload(),
        "Contract rates": SimulatedUpload(
            name="contract_rates.csv",
            file_id="contract-001",
        ),
    }

    with simulated_uploader(uploads):
        app = new_app().run()
        enable_verified_weight_settings(app)

        uploads[INVOICE_LABEL] = SimulatedUpload(
            file_id="invoice-002"
        )

        # The previously rendered button is still enabled.
        # Replacement must invalidate verification on execution.
        assert not run_button(app).disabled

        with (
            patch(
                "web.upload_adapter.stage_browser_uploads"
            ) as stage,
            patch(
                "web.audit_adapter.execute_staged_audit"
            ) as execute,
        ):
            run_button(app).click().run()

            stage.assert_not_called()
            execute.assert_not_called()

        assert_healthy(app)
        assert not app.checkbox(
            key="package_count_verified"
        ).value
        assert run_button(app).disabled
