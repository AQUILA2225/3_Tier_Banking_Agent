"""Read-only transaction status through the existing history service."""
from uuid import UUID

from app.core.exceptions import NotFoundException
from app.schemas.transaction import TransactionResponse
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, GetTransactionStatusArguments
from app.schemas.agent_tool_result import (
    TransactionSummary, TransactionStatusSuccess, GetTransactionStatusResult,
    ToolErrorCode, ToolFailure,
)
from app.services.transaction_history_service import TransactionHistoryService


def get_transaction_status(*, context: AgentExecutionContext,
                        arguments: GetTransactionStatusArguments,
                        service: TransactionHistoryService) -> TransactionStatusSuccess | ToolFailure:
    """Internal handler; caller must authenticate and audit execution."""
    if type(context) is not AgentExecutionContext or any(
        type(value) is not UUID or value.int == 0
        for value in (context.user_id, context.request_id, context.conversation_id)
    ):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def failure(code: ToolErrorCode) -> ToolFailure:
        return ToolFailure(request_id=context.request_id,
                           tool_name=AgentToolName.GET_TRANSACTION_STATUS,
                           error_code=code)

    try:
        if context.allows_tool(AgentToolName.GET_TRANSACTION_STATUS) is not True:
            return failure(ToolErrorCode.ACCESS_DENIED)
        if (type(arguments) is not GetTransactionStatusArguments
                or set(vars(arguments)) != {'transaction_id'}
                or arguments.model_extra
                or type(arguments.transaction_id) is not UUID
                or arguments.transaction_id.int == 0):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        transaction_id = arguments.transaction_id
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)

    try:
        response = service.get_transaction(user_id=context.user_id, transaction_id=transaction_id)
    except NotFoundException:
        return failure(ToolErrorCode.NOT_FOUND)
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)

    try:
        if type(response) is not TransactionResponse or response.id != transaction_id:
            return failure(ToolErrorCode.INTERNAL_ERROR)
        summary = TransactionSummary(
            transaction_id=response.id, amount=response.amount,
            currency=response.currency, status=response.status,
        )
        return TransactionStatusSuccess(request_id=context.request_id,
                            tool_name=AgentToolName.GET_TRANSACTION_STATUS,
                            data=GetTransactionStatusResult(transaction=summary))
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
