from dataclasses import FrozenInstanceError
from uuid import UUID, uuid4

import pytest

from app.models import User, UserRole
from app.core.permissions import Permission
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_context import AgentExecutionContext


@pytest.fixture
def user():
    return User(id=uuid4(), full_name="Test Customer",
                email="context@example.com", password_hash="test-only",
                role=UserRole.CUSTOMER.value, is_active=True)


def build(user, **kwargs):
    values = dict(user=user, request_id=str(uuid4()), conversation_id=uuid4())
    values.update(kwargs)
    return AgentExecutionContext.from_authenticated_user(**values)


def test_context(user):
    request_id, conversation_id = uuid4(), uuid4()
    context = build(user, request_id=str(request_id), conversation_id=conversation_id)
    assert (context.user_id, context.request_id, context.conversation_id) == (
        user.id, request_id, conversation_id)
    assert str(user.id) not in repr(context)
    assert str(request_id) not in repr(context)
    assert str(conversation_id) not in repr(context)


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.REVIEWER, "unknown"])
def test_wrong_role(user, role):
    user.role = role
    with pytest.raises(PermissionError):
        build(user)


def test_inactive(user):
    user.is_active = False
    with pytest.raises(PermissionError):
        build(user)


def test_fake_user():
    with pytest.raises(PermissionError):
        build({"role": "CUSTOMER", "is_active": True})


@pytest.mark.parametrize("value", ["-", "", "invalid", UUID(int=0), str(UUID(int=0)), "AAAAAAAA-AAAA-4AAA-AAAA-AAAAAAAAAAAA"])
def test_invalid_request_id(user, value):
    with pytest.raises(ValueError):
        build(user, request_id=value)


@pytest.mark.parametrize("name", ["user_id", "request_id", "conversation_id"])
@pytest.mark.parametrize("value", [None, UUID(int=0), "not-a-uuid"])
def test_invalid_context_id(name, value):
    values = dict(user_id=uuid4(), request_id=uuid4(), conversation_id=uuid4())
    values[name] = value
    with pytest.raises(ValueError):
        AgentExecutionContext(**values)


@pytest.mark.parametrize("tool", list(AgentToolName))
def test_allowed_tools(user, tool):
    assert build(user).allows_tool(tool)


@pytest.mark.parametrize("tool", ["get_accounts", "execute_transfer", None])
def test_unknown_tool(user, tool):
    assert not build(user).allows_tool(tool)


def test_immutable(user):
    context = build(user)
    with pytest.raises(FrozenInstanceError):
        context.user_id = uuid4()


def test_permission_denied(user, monkeypatch):
    import app.schemas.agent_context as module
    monkeypatch.setattr(module, "has_all_permissions", lambda *args: False)
    with pytest.raises(PermissionError):
        build(user)


def test_tool_permission_denied(user, monkeypatch):
    import app.schemas.agent_context as module
    context = build(user)
    monkeypatch.setattr(module, "has_all_permissions", lambda role, *permissions: Permission.TRANSFER_INITIATE not in permissions)
    assert not context.allows_tool(AgentToolName.INITIATE_TRANSFER)
    assert context.allows_tool(AgentToolName.GET_ACCOUNTS)
