"""Read-only balance retrieval through the existing account service."""
from uuid import UUID

from app.core.exceptions import NotFoundException
from app.schemas.account import AccountBalanceResponse
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, GetAccountBalanceArguments
from app.schemas.agent_tool_result import (
    AccountSummary, BalanceSuccess, GetAccountBalanceResult,
    ToolErrorCode, ToolFailure,
)
from app.services.account_service import AccountService


def get_account_balance(*, context: AgentExecutionContext,
                        arguments: GetAccountBalanceArguments,
                        service: AccountService) -> BalanceSuccess | ToolFailure:
    """Internal handler; caller must authenticate and audit execution."""
    if type(context) is not AgentExecutionContext or any(
        type(value) is not UUID or value.int == 0
        for value in (context.user_id, context.request_id, context.conversation_id)
    ):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def failure(code: ToolErrorCode) -> ToolFailure:
        return ToolFailure(request_id=context.request_id,
                           tool_name=AgentToolName.GET_ACCOUNT_BALANCE,
                           error_code=code)

    try:
        if context.allows_tool(AgentToolName.GET_ACCOUNT_BALANCE) is not True:
            return failure(ToolErrorCode.ACCESS_DENIED)
        if (type(arguments) is not GetAccountBalanceArguments
                or set(vars(arguments)) != {'account_id'}
                or arguments.model_extra
                or type(arguments.account_id) is not UUID
                or arguments.account_id.int == 0):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        account_id = arguments.account_id
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)

    try:
        response = service.get_balance(user_id=context.user_id, account_id=account_id)
    except NotFoundException:
        return failure(ToolErrorCode.NOT_FOUND)
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)

    try:
        if type(response) is not AccountBalanceResponse or response.id != account_id:
            return failure(ToolErrorCode.INTERNAL_ERROR)
        number = response.account_number
        if (type(number) is not str or not number.isascii()
                or not number.isdigit() or not 5 <= len(number) <= 20):
            return failure(ToolErrorCode.INTERNAL_ERROR)
        summary = AccountSummary(
            account_id=response.id, masked_account_number='****' + number[-4:],
            account_type=response.account_type, status=response.status,
            balance=response.balance, currency=response.currency,
        )
        return BalanceSuccess(request_id=context.request_id,
                            tool_name=AgentToolName.GET_ACCOUNT_BALANCE,
                            data=GetAccountBalanceResult(account=summary))
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
