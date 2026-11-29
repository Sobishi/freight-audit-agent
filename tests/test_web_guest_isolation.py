"""Cross-layer browser guest workspace isolation tests."""

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest

from web.guest_session import SESSION_ID_KEY

from web.audit_adapter import execute_staged_audit
from web.upload_adapter import (
    UploadPayload,
    stage_browser_uploads,
)
from web.workspace_ownership import (
    OWNER_FILENAME,
    OWNER_PENDING_FILENAME,
    authorize_workspace_access,
    guest_owner_digest,
    read_workspace_ownership,
)

GUEST_A = "a" * 64
GUEST_B = "b" * 64

CONTENT_A = b"Reference,Amount\\nGUEST-A-001,100\\n"
CONTENT_B = b"Reference,Amount\\nGUEST-B-001,200\\n"


@pytest.fixture
def guest_workspaces(tmp_path):
    staged = {}

    for guest, content in (
        (GUEST_A, CONTENT_A),
        (GUEST_B, CONTENT_B),
    ):
        staged[guest] = stage_browser_uploads(
            workspace_base=tmp_path,
            guest_session_id=guest,
            uploads={
                "invoice": UploadPayload(
                    filename="invoice.csv",
                    content=content,
                )
            },
        )

    return staged


@pytest.fixture
def controller(monkeypatch):
    mocked = Mock()

    monkeypatch.setattr(
        "web.audit_adapter.execute_workspace_audit",
        mocked,
    )

    return mocked


def test_identical_filenames_remain_isolated(guest_workspaces):
    staged_a = guest_workspaces[GUEST_A]
    staged_b = guest_workspaces[GUEST_B]

    assert staged_a.workspace.workspace_id != (
        staged_b.workspace.workspace_id
    )

    assert staged_a.workspace.root != staged_b.workspace.root

    invoice_a = staged_a.files["invoice"]
    invoice_b = staged_b.files["invoice"]

    assert invoice_a.name == invoice_b.name
    assert invoice_a != invoice_b

    assert invoice_a.read_bytes() == CONTENT_A
    assert invoice_b.read_bytes() == CONTENT_B


@pytest.mark.parametrize("guest", [GUEST_A, GUEST_B])
def test_staging_binds_persistent_guest_ownership(
    guest_workspaces, guest
):
    staged = guest_workspaces[guest]

    ownership = read_workspace_ownership(
        workspace=staged.workspace,
    )

    assert ownership.workspace_id == (
        staged.workspace.workspace_id
    )

    assert ownership.owner_digest == guest_owner_digest(guest)

    authorize_workspace_access(
        workspace=staged.workspace,
        guest_session_id=guest,
    )


@pytest.mark.parametrize("guest", [GUEST_A, GUEST_B])
def test_owner_can_execute_only_own_staged_audit(
    guest_workspaces, controller, guest
):
    staged = guest_workspaces[guest]

    result = execute_staged_audit(
        staged=staged,
        guest_session_id=guest,
        config_dir=Path("config"),
        carrier="northbridge_express",
    )

    assert result is controller.return_value

    controller.assert_called_once()

    kwargs = controller.call_args.kwargs

    assert kwargs["workspace"] == staged.workspace
    assert kwargs["invoice_file"] == staged.files["invoice"]
    assert "guest_session_id" not in kwargs


@pytest.mark.parametrize(
    "owner,requester",
    [
        (GUEST_A, GUEST_B),
        (GUEST_B, GUEST_A),
    ],
)
def test_cross_guest_execution_is_denied_before_engine(
    guest_workspaces, controller, owner, requester
):
    staged = guest_workspaces[owner]

    with pytest.raises(PermissionError) as error:
        execute_staged_audit(
            staged=staged,
            guest_session_id=requester,
            config_dir=Path("config"),
            carrier="northbridge_express",
        )

    assert str(error.value) == "Workspace access denied."

    controller.assert_not_called()


def test_denied_execution_preserves_both_guest_workspaces(
    guest_workspaces, controller
):
    snapshots = {}

    for guest, staged in guest_workspaces.items():
        snapshots[guest] = {
            file.relative_to(staged.workspace.root):
                file.read_bytes()
            for file in staged.workspace.root.rglob("*")
            if file.is_file()
        }

    for owner, requester in (
        (GUEST_A, GUEST_B),
        (GUEST_B, GUEST_A),
    ):
        with pytest.raises(PermissionError):
            execute_staged_audit(
                staged=guest_workspaces[owner],
                guest_session_id=requester,
                config_dir=Path("config"),
                carrier="northbridge_express",
            )

    controller.assert_not_called()

    for guest, staged in guest_workspaces.items():
        current = {
            file.relative_to(staged.workspace.root):
                file.read_bytes()
            for file in staged.workspace.root.rglob("*")
            if file.is_file()
        }

        assert current == snapshots[guest]

        assert not list(staged.workspace.reports_dir.iterdir())
        assert not list(staged.workspace.logs_dir.iterdir())

        authorize_workspace_access(
            workspace=staged.workspace,
            guest_session_id=guest,
        )


def test_owner_execution_recovers_after_cross_guest_denial(
    guest_workspaces, controller
):
    staged = guest_workspaces[GUEST_A]

    with pytest.raises(PermissionError):
        execute_staged_audit(
            staged=staged,
            guest_session_id=GUEST_B,
            config_dir=Path("config"),
            carrier="northbridge_express",
        )

    controller.assert_not_called()

    result = execute_staged_audit(
        staged=staged,
        guest_session_id=GUEST_A,
        config_dir=Path("config"),
        carrier="northbridge_express",
    )

    assert result is controller.return_value
    controller.assert_called_once()

    assert controller.call_args.kwargs["workspace"] == (
        staged.workspace
    )


class SessionUpload:
    name = "invoice.csv"
    type = "text/csv"

    def __init__(self, content, file_id):
        self.content = content
        self.file_id = file_id
        self.size = len(content)

    def getvalue(self):
        return self.content


def session_run_button(app):
    return next(
        button for button in app.button
        if button.label == "Run freight audit"
    )


def assert_session_healthy(app):
    assert not app.exception
    assert not app.error


@pytest.fixture
def browser_sessions(tmp_path, monkeypatch, controller):
    monkeypatch.setenv("FREIGHT_AUDIT_MODE", "local")
    monkeypatch.setenv(
        "FREIGHT_AUDIT_WORKSPACE_ROOT",
        str(tmp_path),
    )

    controller.return_value = SimpleNamespace(
        run_id="session-isolation-test",
        status="succeeded",
        summary={"test": "session-isolation"},
        report_path=None,
    )

    app_path = (
        Path(__file__).resolve().parents[1]
        / "web"
        / "app.py"
    )

    sessions = []

    for content, file_id in (
        (CONTENT_A, "session-a"),
        (CONTENT_B, "session-b"),
    ):
        app = AppTest.from_file(
            str(app_path), default_timeout=30
        )

        upload = SessionUpload(content, file_id)

        with patch(
            "streamlit.file_uploader",
            side_effect=lambda label, *args, **kwargs: (
                upload
                if label == "Carrier invoice (required)"
                else None
            ),
        ):
            app.run()
            assert_session_healthy(app)

            guest = app.session_state[SESSION_ID_KEY]

            assert re.fullmatch(r"[0-9a-f]{64}", guest)

            app.run()
            assert_session_healthy(app)

            assert app.session_state[SESSION_ID_KEY] == guest
            assert not session_run_button(app).disabled

            session_run_button(app).click().run()
            assert_session_healthy(app)

            assert app.session_state[SESSION_ID_KEY] == guest

        sessions.append((app, guest))

    assert controller.call_count == 2
    assert len(list(tmp_path.iterdir())) == 2

    return sessions, controller.call_args_list


def test_browser_sessions_generate_independent_identities(
    browser_sessions
):
    sessions, _ = browser_sessions

    (app_a, guest_a), (app_b, guest_b) = sessions

    assert guest_a != guest_b

    assert app_a.session_state[SESSION_ID_KEY] == guest_a
    assert app_b.session_state[SESSION_ID_KEY] == guest_b


def test_browser_sessions_isolate_uploaded_invoice_data(
    browser_sessions
):
    _, calls = browser_sessions

    call_a, call_b = calls

    workspace_a = call_a.kwargs["workspace"]
    workspace_b = call_b.kwargs["workspace"]

    assert workspace_a.root != workspace_b.root

    assert workspace_a.workspace_id != (
        workspace_b.workspace_id
    )

    invoice_a = call_a.kwargs["invoice_file"]
    invoice_b = call_b.kwargs["invoice_file"]

    assert invoice_a.name == invoice_b.name
    assert invoice_a != invoice_b

    assert invoice_a.read_bytes() == CONTENT_A
    assert invoice_b.read_bytes() == CONTENT_B


def test_browser_sessions_bind_correct_workspace_ownership(
    browser_sessions
):
    sessions, calls = browser_sessions

    for (_, guest), call in zip(sessions, calls):
        workspace = call.kwargs["workspace"]

        ownership = read_workspace_ownership(
            workspace=workspace,
        )

        assert ownership.owner_digest == (
            guest_owner_digest(guest)
        )

        assert ownership.workspace_id == (
            workspace.workspace_id
        )

        authorize_workspace_access(
            workspace=workspace,
            guest_session_id=guest,
        )

        assert "guest_session_id" not in call.kwargs


@pytest.mark.parametrize(
    "owner_index,requester_index",
    [(0, 1), (1, 0)],
)
def test_browser_cross_session_authorization_is_denied(
    browser_sessions, owner_index, requester_index
):
    sessions, calls = browser_sessions

    workspace = calls[owner_index].kwargs["workspace"]

    owner = sessions[owner_index][1]
    requester = sessions[requester_index][1]

    with pytest.raises(PermissionError) as error:
        authorize_workspace_access(
            workspace=workspace,
            guest_session_id=requester,
        )

    assert str(error.value) == "Workspace access denied."

    authorize_workspace_access(
        workspace=workspace,
        guest_session_id=owner,
    )


@pytest.mark.parametrize(
    "ownership_failure",
    [
        "missing",
        "corrupted",
        "different_guest",
        "pending",
    ],
)
def test_browser_blocks_results_after_ownership_failure(
    tmp_path, monkeypatch, controller, ownership_failure
):
    """Invalid post-execution ownership must prevent disclosure."""

    import json

    monkeypatch.setenv("FREIGHT_AUDIT_MODE", "local")
    monkeypatch.setenv(
        "FREIGHT_AUDIT_WORKSPACE_ROOT",
        str(tmp_path),
    )

    secret_marker = "PRIVATE-AUDIT-RESULT-96"
    run_id = "private-audit-run-96"
    report_content = secret_marker.encode("utf-8")

    captured = {}
    report_reads = []

    upload = SessionUpload(
        CONTENT_A,
        "authorization-containment",
    )

    def simulated_engine(**kwargs):
        workspace = kwargs["workspace"]

        captured["workspace"] = workspace

        report = workspace.report_path
        report.write_bytes(report_content)

        captured["report"] = report

        owner = workspace.root / OWNER_FILENAME

        assert owner.is_file()

        if ownership_failure == "missing":
            owner.unlink()

        elif ownership_failure == "corrupted":
            owner.write_bytes(b"invalid ownership record")

        elif ownership_failure == "different_guest":
            record = json.loads(owner.read_text())

            original_digest = record["owner_digest"]

            replacement_digest = guest_owner_digest(GUEST_B)

            assert replacement_digest != original_digest

            record["owner_digest"] = replacement_digest

            owner.write_text(json.dumps(record))

        elif ownership_failure == "pending":
            pending = workspace.root / OWNER_PENDING_FILENAME
            pending.touch(mode=0o600)

        else:
            raise AssertionError("Unknown failure scenario.")

        return SimpleNamespace(
            run_id=run_id,
            status="succeeded",
            summary={"private_result": secret_marker},
            report_path=report,
        )

    controller.side_effect = simulated_engine

    original_read_bytes = Path.read_bytes

    def guarded_read_bytes(path):
        if path == captured.get("report"):
            report_reads.append(path)

            raise AssertionError(
                "Unauthorized report read attempted."
            )

        return original_read_bytes(path)

    app_path = (
        Path(__file__).resolve().parents[1]
        / "web"
        / "app.py"
    )

    with (
        patch(
            "streamlit.file_uploader",
            side_effect=lambda label, *args, **kwargs: (
                upload
                if label == "Carrier invoice (required)"
                else None
            ),
        ),
        patch.object(
            Path,
            "read_bytes",
            guarded_read_bytes,
        ),
    ):
        app = AppTest.from_file(
            str(app_path), default_timeout=30
        ).run()

        assert_session_healthy(app)

        assert not session_run_button(app).disabled

        session_run_button(app).click().run()

        controller.assert_called_once()

        assert not app.exception

        assert len(app.error) == 1

        assert app.error[0].value == (
            "Workspace access denied."
        )

        assert not app.get("download_button")
        assert not app.success
        assert not app.json
        assert not report_reads

        visible_text = "\\n".join(
            str(element.value)
            for element_type in (
                "markdown",
                "text",
                "caption",
                "error",
                "warning",
                "success",
                "subheader",
                "header",
            )
            for element in app.get(element_type)
        )

        assert secret_marker not in visible_text
        assert run_id not in visible_text

        workspace = captured["workspace"]

        assert str(workspace.root) not in visible_text
        assert workspace.workspace_id not in visible_text

    report = captured["report"]

    assert report.is_file()
    assert report.read_bytes() == report_content

    assert len(list(tmp_path.iterdir())) == 1
