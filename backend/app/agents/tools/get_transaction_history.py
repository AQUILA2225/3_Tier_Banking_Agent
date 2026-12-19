"""Read-only customer-initiated transaction history."""
from uuid import UUID

from pydantic import ValidationError

from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, GetTransactionHistoryArguments
from app.schemas.agent_tool_result import (
    GetTransactionHistoryResult, HistorySuccess, TransactionSummary,
    ToolErrorCode, ToolFailure,
)
from app.schemas.transaction import TransactionListResponse, TransactionResponse
from app.services.transaction_history_service import TransactionHistoryService


def get_transaction_history(*, context: AgentExecutionContext,
                            arguments: GetTransactionHistoryArguments,
                            service: TransactionHistoryService) -> HistorySuccess | ToolFailure:
    """Internal handler; caller must authenticate and audit before execution."""
    if type(context) is not AgentExecutionContext or any(
        type(value) is not UUID or value.int == 0
        for value in (context.user_id, context.request_id, context.conversation_id)
    ):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def failure(code: ToolErrorCode) -> ToolFailure:
        return ToolFailure(request_id=context.request_id,
                           tool_name=AgentToolName.GET_TRANSACTION_HISTORY,
                           error_code=code)

    try:
        if context.allows_tool(AgentToolName.GET_TRANSACTION_HISTORY) is not True:
            return failure(ToolErrorCode.ACCESS_DENIED)
        if (type(arguments) is not GetTransactionHistoryArguments
                or set(vars(arguments)) != {'limit', 'offset'}
                or arguments.model_extra):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        try:
            page = GetTransactionHistoryArguments.model_validate(dict(vars(arguments)))
        except ValidationError:
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        response = service.list_transactions(user_id=context.user_id,
                                             limit=page.limit, offset=page.offset)
        if (type(response) is not TransactionListResponse
                or type(response.transactions) is not tuple
                or type(response.limit) is not int
                or type(response.offset) is not int
                or response.limit != page.limit or response.offset != page.offset
                or len(response.transactions) > page.limit):
            return failure(ToolErrorCode.INTERNAL_ERROR)
        summaries = []
        for transaction in response.transactions:
            if type(transaction) is not TransactionResponse:
                return failure(ToolErrorCode.INTERNAL_ERROR)
            summaries.append(TransactionSummary(transaction_id=transaction.id,
                amount=transaction.amount, currency=transaction.currency,
                status=transaction.status))
        return HistorySuccess(request_id=context.request_id,
            tool_name=AgentToolName.GET_TRANSACTION_HISTORY,
            data=GetTransactionHistoryResult(transactions=tuple(summaries),
                total=response.total, limit=response.limit, offset=response.offset))
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
