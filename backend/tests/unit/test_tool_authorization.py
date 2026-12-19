from dataclasses import FrozenInstanceError, replace
from uuid import UUID, uuid4

import pytest

import app.agents.tools.tool_authorization as authorization
from app.agents.tools.tool_registry import get_tool_definition
from app.core.permissions import Permission, has_all_permissions
from app.core.security import DISABLED_PASSWORD_HASH
from app.models import User, UserRole
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName

pytestmark = pytest.mark.unit

@pytest.fixture
def customer():
    return User(
        id=uuid4(), full_name="Test Customer", email="tool-auth@example.com",
        password_hash="test-only-hash", role=UserRole.CUSTOMER.value,
        is_active=True,
    )


def build(customer, **overrides):
    values = {
        "authenticated_user": customer,
        "request_id": str(uuid4()),
        "conversation_id": uuid4(),
        "conversation_owner_id": customer.id,
    }
    values.update(overrides)
    return authorization.ToolAuthorization(**values)


def assert_error(exc, code=AgentErrorCode.ACCESS_DENIED):
    assert exc.value.code == code.value


def test_context_bound_to_authenticated_user(customer):
    request_id, conversation_id = uuid4(), uuid4()
    authority = build(customer, request_id=str(request_id),
                      conversation_id=conversation_id)
    ctx = authority.context
    assert type(ctx) is AgentExecutionContext
    assert ctx.user_id == customer.id
    assert ctx.request_id == request_id
    assert ctx.conversation_id == conversation_id
    assert authority.validate_context(ctx) is None
    for value in (customer.id, request_id, conversation_id):
        assert str(value) not in repr(authority)
    assert not hasattr(authority, "__dict__")


@pytest.mark.parametrize("tool", list(AgentToolName))
def test_customer_can_resolve_approved_tool(customer, tool):
    authority = build(customer)
    assert authority.authorize_tool(
        context=authority.context, tool_name=tool,
    ) is get_tool_definition(tool)


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.REVIEWER, "unknown"])
def test_staff_and_unknown_roles_denied(customer, role):
    customer.role = role
    with pytest.raises(AgentException) as exc:
        build(customer)
    assert_error(exc)


def test_inactive_customer_denied(customer):
    customer.is_active = False
    with pytest.raises(AgentException) as exc:
        build(customer)
    assert_error(exc)


def test_disabled_customer_denied(customer):
    customer.password_hash = DISABLED_PASSWORD_HASH
    with pytest.raises(AgentException) as exc:
        build(customer)
    assert_error(exc)


@pytest.mark.parametrize("value", [None, {}, "customer", 1])
def test_fake_authenticated_user_denied(customer, value):
    with pytest.raises(AgentException) as exc:
        build(customer, authenticated_user=value)
    assert_error(exc)


@pytest.mark.parametrize("field", ["id", "conversation_id", "conversation_owner_id"])
@pytest.mark.parametrize("value", [None, UUID(int=0), "invalid", True])
def test_malformed_identifiers_denied(customer, field, value):
    with pytest.raises(AgentException) as exc:
        if field == "id":
            customer.id = value
            build(customer)
        else:
            build(customer, **{field: value})
    assert_error(exc)


@pytest.mark.parametrize("value", [None, "", "bad", UUID(int=0), str(UUID(int=0)),
                                   "AAAAAAAA-AAAA-4AAA-AAAA-AAAAAAAAAAAA"])
def test_malformed_request_id_denied(customer, value):
    with pytest.raises(AgentException) as exc:
        build(customer, request_id=value)
    assert_error(exc)


def test_foreign_conversation_denied(customer):
    with pytest.raises(AgentException) as exc:
        build(customer, conversation_owner_id=uuid4())
    assert_error(exc)


def test_missing_agent_permission_at_entry(customer, monkeypatch):
    monkeypatch.setattr(authorization, "has_all_permissions", lambda *args: False)
    with pytest.raises(AgentException) as exc:
        build(customer)
    assert_error(exc)


def test_permission_rechecked_before_lookup(customer, monkeypatch):
    authority = build(customer)
    monkeypatch.setattr(authorization, "has_all_permissions", lambda *args: False)
    def forbidden(*args):
        pytest.fail("Registry must not resolve a denied request.")
    monkeypatch.setattr(authorization, "get_tool_definition", forbidden)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context,
                                 tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc)


@pytest.mark.parametrize("tool", list(AgentToolName))
def test_tool_specific_permission_enforced(customer, tool, monkeypatch):
    authority = build(customer)
    denied = get_tool_definition(tool).permission
    def check(role, *permissions):
        return denied not in permissions and has_all_permissions(role, *permissions)
    monkeypatch.setattr(authorization, "has_all_permissions", check)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context, tool_name=tool)
    assert_error(exc)


def test_existing_context_policy_denial(customer, monkeypatch):
    authority = build(customer)
    monkeypatch.setattr(AgentExecutionContext, "allows_tool", lambda *args: False)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context,
                                 tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc)


@pytest.mark.parametrize("field", ["user_id", "request_id", "conversation_id"])
def test_substituted_context_rejected(customer, field):
    authority = build(customer)
    forged = replace(authority.context, **{field: uuid4()})
    with pytest.raises(AgentException) as exc:
        authority.validate_context(forged)
    assert_error(exc)


def test_identical_but_unbound_context_rejected(customer):
    authority = build(customer)
    cloned = replace(authority.context)
    assert cloned == authority.context
    with pytest.raises(AgentException) as exc:
        authority.validate_context(cloned)
    assert_error(exc)


def test_other_request_context_rejected(customer):
    first, second = build(customer), build(customer)
    with pytest.raises(AgentException) as exc:
        first.validate_context(second.context)
    assert_error(exc)


@pytest.mark.parametrize("value", [None, {}, "context", 0])
def test_non_context_rejected(customer, value):
    authority = build(customer)
    with pytest.raises(AgentException) as exc:
        authority.validate_context(value)
    assert_error(exc)


@pytest.mark.parametrize("field", ["user_id", "request_id", "conversation_id"])
@pytest.mark.parametrize("value", [UUID(int=0), "malformed", uuid4()])
def test_binding_detects_tampered_context(customer, field, value):
    authority = build(customer)
    object.__setattr__(authority.context, field, value)
    with pytest.raises(AgentException) as exc:
        authority.validate_context(authority.context)
    assert_error(exc)


def test_authority_is_frozen(customer):
    authority = build(customer)
    with pytest.raises(FrozenInstanceError):
        authority.context = build(customer).context


@pytest.mark.parametrize("name", [None, {}, True, "get_accounts",
                                  "execute_transfer", "approve_transfer",
                                  "confirm_transfer", "execute_sql"])
def test_unvalidated_tool_names_denied(customer, name, monkeypatch):
    authority = build(customer)
    def forbidden(*args):
        pytest.fail("Unvalidated names must not resolve.")
    monkeypatch.setattr(authorization, "get_tool_definition", forbidden)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context, tool_name=name)
    assert_error(exc)


def test_registry_failure_is_safe(customer, monkeypatch):
    authority = build(customer)
    def failure(*args):
        raise RuntimeError("PRIVATE_REGISTRY_ERROR")
    monkeypatch.setattr(authorization, "get_tool_definition", failure)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context,
                                 tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc, AgentErrorCode.INTERNAL_ERROR)
    assert "PRIVATE_REGISTRY_ERROR" not in str(exc.value)


def test_wrong_registry_definition_denied(customer, monkeypatch):
    authority = build(customer)
    monkeypatch.setattr(authorization, "get_tool_definition",
                        lambda name: get_tool_definition(AgentToolName.INITIATE_TRANSFER))
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context,
                                 tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc, AgentErrorCode.INTERNAL_ERROR)


@pytest.mark.parametrize("stage", ["entry", "validation", "tool"])
def test_permission_backend_error_fails_closed(customer, monkeypatch, stage):
    authority = build(customer)
    def fail(role, *permissions):
        if stage != "tool" or len(permissions) > 1:
            raise RuntimeError("PRIVATE_PERMISSION_ERROR")
        return True
    monkeypatch.setattr(authorization, "has_all_permissions", fail)
    with pytest.raises(AgentException) as exc:
        if stage == "entry":
            build(customer)
        elif stage == "validation":
            authority.validate_context(authority.context)
        else:
            authority.authorize_tool(context=authority.context,
                                     tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc, AgentErrorCode.INTERNAL_ERROR)
    assert "PRIVATE_PERMISSION_ERROR" not in str(exc.value)


def test_missing_context_fields_denied(customer):
    authority = build(customer)
    object.__delattr__(authority.context, "request_id")
    with pytest.raises(AgentException) as exc:
        authority.validate_context(authority.context)
    assert_error(exc)


@pytest.mark.parametrize("value", [None, False, 1, "allowed"])
def test_non_true_permission_result_denied(customer, monkeypatch, value):
    monkeypatch.setattr(authorization, "has_all_permissions", lambda *args: value)
    with pytest.raises(AgentException) as exc:
        build(customer)
    assert_error(exc)


@pytest.mark.parametrize("error", [PermissionError, ValueError, TypeError])
def test_existing_context_factory_rejection_mapped(customer, monkeypatch, error):
    def fail(**kwargs):
        raise error("PRIVATE_CONTEXT_ERROR")
    monkeypatch.setattr(AgentExecutionContext, "from_authenticated_user", fail)
    with pytest.raises(AgentException) as exc:
        build(customer)
    assert_error(exc)
    assert "PRIVATE_CONTEXT_ERROR" not in str(exc.value)


@pytest.mark.parametrize("definition", [None, object()])
def test_invalid_registry_type_denied(customer, monkeypatch, definition):
    authority = build(customer)
    monkeypatch.setattr(authorization, "get_tool_definition", lambda name: definition)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context,
                                tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc, AgentErrorCode.INTERNAL_ERROR)


def test_invalid_registry_permission_denied(customer, monkeypatch):
    authority = build(customer)
    definition = replace(get_tool_definition(AgentToolName.GET_ACCOUNTS),
                        permission="account:read")
    monkeypatch.setattr(authorization, "get_tool_definition", lambda name: definition)
    with pytest.raises(AgentException) as exc:
        authority.authorize_tool(context=authority.context,
                                tool_name=AgentToolName.GET_ACCOUNTS)
    assert_error(exc, AgentErrorCode.INTERNAL_ERROR)
