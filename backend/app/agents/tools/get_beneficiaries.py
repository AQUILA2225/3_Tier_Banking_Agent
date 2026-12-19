"""Read-only beneficiary retrieval through the existing banking service."""
from uuid import UUID

from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, GetBeneficiariesArguments
from app.schemas.agent_tool_result import (
    BeneficiarySummary, BeneficiariesSuccess, GetBeneficiariesResult,
    ToolErrorCode, ToolFailure,
)
from app.schemas.beneficiary import BeneficiaryListResponse, BeneficiaryResponse
from app.services.beneficiary_service import BeneficiaryService


def get_beneficiaries(*, context: AgentExecutionContext,
                    arguments: GetBeneficiariesArguments,
                    service: BeneficiaryService) -> BeneficiariesSuccess | ToolFailure:
    """Internal handler; authentication and mandatory auditing belong to the executor."""
    if type(context) is not AgentExecutionContext or any(
        type(value) is not UUID or value.int == 0
        for value in (context.user_id, context.request_id, context.conversation_id)
    ):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def failure(code: ToolErrorCode) -> ToolFailure:
        return ToolFailure(request_id=context.request_id,
                           tool_name=AgentToolName.GET_BENEFICIARIES, error_code=code)

    try:
        if context.allows_tool(AgentToolName.GET_BENEFICIARIES) is not True:
            return failure(ToolErrorCode.ACCESS_DENIED)
        if type(arguments) is not GetBeneficiariesArguments or vars(arguments) or arguments.model_extra:
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        GetBeneficiariesArguments.model_validate(arguments)
        response = service.list_beneficiaries(user_id=context.user_id)
        if (type(response) is not BeneficiaryListResponse
                or type(response.beneficiaries) is not tuple
                or len(response.beneficiaries) > 100):
            return failure(ToolErrorCode.INTERNAL_ERROR)
        summaries = []
        for beneficiary in response.beneficiaries:
            if type(beneficiary) is not BeneficiaryResponse or beneficiary.is_active is not True:
                return failure(ToolErrorCode.INTERNAL_ERROR)
            summaries.append(BeneficiarySummary(
                beneficiary_id=beneficiary.id,
                masked_account_number=beneficiary.masked_account_number,
                is_active=beneficiary.is_active,
            ))
        return BeneficiariesSuccess(
            request_id=context.request_id, tool_name=AgentToolName.GET_BENEFICIARIES,
            data=GetBeneficiariesResult(beneficiaries=tuple(summaries)),
        )
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
