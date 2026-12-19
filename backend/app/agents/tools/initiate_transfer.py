"""Internal initiation-only handler. Never expose directly to the model."""
from decimal import Decimal
from uuid import UUID

from app.core.exceptions import (
    BadRequestException, ConflictException, ForbiddenException,
    NotFoundException, UnauthorizedException, ServiceUnavailableException,
)
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, InitiateTransferArguments
from app.schemas.agent_tool_result import (
    InitiateTransferSuccess, InitiateTransferResult, TransactionSummary,
    ToolFailure, ToolErrorCode,
)
from app.schemas.transaction import TransferRequest, TransactionResponse
from app.services.transfer_idempotency_service import IdempotencyResult
from app.services.transfer_service import TransferService

def initiate_transfer(*, context: AgentExecutionContext,
                    arguments: InitiateTransferArguments,
                    service: TransferService,
                    idempotency_key: UUID) -> InitiateTransferSuccess | ToolFailure:
    """Caller must authorize intent, audit and supply a stable operation key.

    A failure after service invocation is not proof of rollback. Never retry
    an uncertain mutation automatically; recover through trusted records.
    """
    if type(context) is not AgentExecutionContext or any(
        type(value) is not UUID or value.int == 0
        for value in (context.user_id, context.request_id, context.conversation_id)
    ):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def failure(code: ToolErrorCode) -> ToolFailure:
        return ToolFailure(request_id=context.request_id,
                           tool_name=AgentToolName.INITIATE_TRANSFER, error_code=code)

    try:
        if context.allows_tool(AgentToolName.INITIATE_TRANSFER) is not True:
            return failure(ToolErrorCode.ACCESS_DENIED)
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
    if type(idempotency_key) is not UUID or idempotency_key.int == 0:
        return failure(ToolErrorCode.INTERNAL_ERROR)
    try:
        if (type(arguments) is not InitiateTransferArguments
                or set(vars(arguments)) != {'source_account_id', 'beneficiary_id', 'amount', 'description'}
                or arguments.model_extra):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        if any(type(v) is not UUID or v.int == 0 for v in
               (arguments.source_account_id, arguments.beneficiary_id)):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        amount = arguments.amount
        if (type(amount) is not Decimal or not amount.is_finite()
                or not Decimal('0') < amount <= Decimal('9999999999999999.99')
                or amount.as_tuple().exponent < -2):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        description = arguments.description
        if description is not None and (type(description) is not str
                or not 1 <= len(description) <= 255
                or description != description.strip() or not description.isprintable()):
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        request = TransferRequest(source_account_id=arguments.source_account_id,
                                  beneficiary_id=arguments.beneficiary_id,
                                  amount=amount, description=description,
                                  idempotency_key=idempotency_key)
    except Exception:
        return failure(ToolErrorCode.INVALID_ARGUMENTS)

    try:
        result = service.initiate_transfer(user_id=context.user_id, request=request,
                                           request_id=context.request_id)
    except BadRequestException:
        return failure(ToolErrorCode.INVALID_ARGUMENTS)
    except (ForbiddenException, UnauthorizedException):
        return failure(ToolErrorCode.ACCESS_DENIED)
    except NotFoundException:
        return failure(ToolErrorCode.NOT_FOUND)
    except ConflictException:
        return failure(ToolErrorCode.CONFLICT)
    except ServiceUnavailableException:
        return failure(ToolErrorCode.TOOL_UNAVAILABLE)
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)

    try:
        if type(result) is not IdempotencyResult or type(result.created) is not bool:
            return failure(ToolErrorCode.INTERNAL_ERROR)
        response = result.transaction
        if (type(response) is not TransactionResponse
                or response.source_account_id != request.source_account_id
                or response.beneficiary_id != request.beneficiary_id
                or response.amount != request.amount
                or response.description != request.description):
            return failure(ToolErrorCode.INTERNAL_ERROR)
        summary = TransactionSummary(transaction_id=response.id, amount=response.amount,
                                    currency=response.currency, status=response.status)
        return InitiateTransferSuccess(request_id=context.request_id,
                                    tool_name=AgentToolName.INITIATE_TRANSFER,
                                    data=InitiateTransferResult(transaction=summary))
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
