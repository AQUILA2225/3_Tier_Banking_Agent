"""Request-scoped authorization for the backend-only banking executor.

Only a trusted API/orchestration entry point may construct this object.
Authentication and conversation lookup must already have succeeded.
No banking service invocation, guardrail audit or model access occurs here.
"""
from dataclasses import dataclass, field
from uuid import UUID

from app.agents.tools.tool_registry import ToolDefinition, get_tool_definition
from app.core.permissions import Permission, has_all_permissions
from app.core.security import DISABLED_PASSWORD_HASH
from app.models import User, UserRole
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName


def _valid_uuid(value: object) -> bool:
    return type(value) is UUID and value.int != 0


@dataclass(frozen=True, slots=True, init=False)
class ToolAuthorization:
    """One authorization binding per authenticated application request.

    The caller supplies the User from the authentication dependency and the
    ID/owner from the same server-verified conversation record. Neither the
    request body nor the LLM can supply the owner or the request ID. The
    caller also checks that the record is the requested/created conversation
    and is eligible for use (conversation persistence is a later step).

    This is an in-process boundary, not a cryptographic credential or a new
    authentication mechanism. It retains no ORM User or database session.
    """

    context: AgentExecutionContext = field(repr=False)
    _binding: tuple[UUID, UUID, UUID] = field(repr=False)

    def __init__(
        self,
        *,
        authenticated_user: User,
        request_id: str,
        conversation_id: UUID,
        conversation_owner_id: UUID,
    ) -> None:
        try:
            if (
                not isinstance(authenticated_user, User)
                or authenticated_user.is_active is not True
                or authenticated_user.role != UserRole.CUSTOMER
                or authenticated_user.password_hash == DISABLED_PASSWORD_HASH
                or not _valid_uuid(authenticated_user.id)
                or not _valid_uuid(conversation_id)
                or not _valid_uuid(conversation_owner_id)
                or conversation_owner_id != authenticated_user.id
                or has_all_permissions(UserRole.CUSTOMER, Permission.AGENT_USE)
                is not True
            ):
                raise AgentException(AgentErrorCode.ACCESS_DENIED)

            context = AgentExecutionContext.from_authenticated_user(
                user=authenticated_user,
                request_id=request_id,
                conversation_id=conversation_id,
            )
        except AgentException:
            raise
        except (PermissionError, ValueError, TypeError):
            raise AgentException(AgentErrorCode.ACCESS_DENIED) from None
        except Exception:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR) from None

        object.__setattr__(self, "context", context)
        object.__setattr__(
            self, "_binding",
            (context.user_id, context.request_id, context.conversation_id),
        )

    def validate_context(self, context: AgentExecutionContext) -> None:
        """Reject absent, substituted, malformed or foreign request contexts."""
        try:
            if (
                type(context) is not AgentExecutionContext
                or context is not self.context
                or not all(_valid_uuid(value) for value in (
                    context.user_id, context.request_id, context.conversation_id,
                ))
                or (context.user_id, context.request_id, context.conversation_id)
                != self._binding
                or has_all_permissions(UserRole.CUSTOMER, Permission.AGENT_USE)
                is not True
            ):
                raise AgentException(AgentErrorCode.ACCESS_DENIED)
        except AgentException:
            raise
        except AttributeError:
            raise AgentException(AgentErrorCode.ACCESS_DENIED) from None
        except Exception:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR) from None

    def authorize_tool(
        self,
        *,
        context: AgentExecutionContext,
        tool_name: AgentToolName,
    ) -> ToolDefinition:
        """Resolve an already validated name after enforcing permissions.

        A returned definition is not sufficient to dispatch a service:
        the executor must also enforce attempt limits, guardrails, mandatory
        audit, ownership checks and the financial mutation policy.
        """
        self.validate_context(context)

        if type(tool_name) is not AgentToolName:
            raise AgentException(AgentErrorCode.ACCESS_DENIED)

        try:
            definition = get_tool_definition(tool_name)
            if (
                type(definition) is not ToolDefinition
                or definition.name is not tool_name
                or type(definition.permission) is not Permission
                or Permission.AGENT_USE not in definition.required_permissions
            ):
                raise AgentException(AgentErrorCode.INTERNAL_ERROR)

            # Existing context rules and registry metadata must both allow it.
            if (
                context.allows_tool(tool_name) is not True
                or has_all_permissions(
                    UserRole.CUSTOMER, *definition.required_permissions,
                ) is not True
            ):
                raise AgentException(AgentErrorCode.ACCESS_DENIED)

            return definition
        except AgentException:
            raise
        except Exception:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR) from None
