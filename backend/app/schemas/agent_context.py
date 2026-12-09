from dataclasses import dataclass, field
from types import MappingProxyType
from uuid import UUID

from app.core.permissions import Permission, has_all_permissions
from app.models import User, UserRole
from app.schemas.agent_tool import AgentToolName, validate_uuid

_TOOL_PERMISSIONS = MappingProxyType({
    AgentToolName.GET_ACCOUNTS: Permission.ACCOUNT_READ,
    AgentToolName.GET_ACCOUNT_BALANCE: Permission.ACCOUNT_READ,
    AgentToolName.GET_BENEFICIARIES: Permission.BENEFICIARY_READ,
    AgentToolName.GET_TRANSACTION_HISTORY: Permission.TRANSACTION_READ,
    AgentToolName.GET_TRANSACTION_STATUS: Permission.TRANSACTION_READ,
    AgentToolName.INITIATE_TRANSFER: Permission.TRANSFER_INITIATE,
})


@dataclass(frozen=True, slots=True)
class AgentExecutionContext:
    """Internal context; never construct from client or model payloads."""
    user_id: UUID = field(repr=False)
    request_id: UUID = field(repr=False)
    conversation_id: UUID = field(repr=False)

    def __post_init__(self) -> None:
        for value in (self.user_id, self.request_id, self.conversation_id):
            if type(value) is not UUID or value.int == 0:
                raise ValueError("Invalid execution context identifier.")

    @classmethod
    def from_authenticated_user(
        cls, *, user: User, request_id: str, conversation_id: UUID
    ) -> "AgentExecutionContext":
        # Caller must authenticate the user and verify conversation ownership.
        if (not isinstance(user, User) or user.is_active is not True
                or user.role != UserRole.CUSTOMER
                or not has_all_permissions(user.role, Permission.AGENT_USE)):
            raise PermissionError("Agent access denied.")
        return cls(user_id=user.id, request_id=validate_uuid(request_id),
                conversation_id=conversation_id)

    def allows_tool(self, tool_name: AgentToolName) -> bool:
        if not isinstance(tool_name, AgentToolName):
            return False
        permission = _TOOL_PERMISSIONS.get(tool_name)
        return permission is not None and has_all_permissions(
            UserRole.CUSTOMER, Permission.AGENT_USE, permission)
