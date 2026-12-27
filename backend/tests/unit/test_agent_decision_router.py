
import pytest
from pydantic import ValidationError
from uuid import uuid4

from app.agents.orchestration.decision_router import (
    AgentDecisionKind,
    AgentDecisionRouter,
)
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)
from app.schemas.agent_tool import (
    AgentToolName,
    GetAccountsArguments,
    GetAccountBalanceArguments,
    GetBeneficiariesArguments,
    GetTransactionHistoryArguments,
    GetTransactionStatusArguments,
    InitiateTransferArguments,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def router():
    return AgentDecisionRouter()


def test_general_response_routes_without_tool(router):
    output = AgentOutput(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.GREETING,
    )

    decision = router.route(output)

    assert decision.kind is AgentDecisionKind.RESPOND
    assert decision.tool_name is None
    assert decision.arguments is None


@pytest.mark.parametrize(
    "response_type,message_code,tool_name,arguments,expected_model",
    [
        (
            AgentResponseType.ACCOUNT_INFORMATION,
            AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            AgentToolName.GET_ACCOUNTS,
            {},
            GetAccountsArguments,
        ),
        (
            AgentResponseType.ACCOUNT_INFORMATION,
            AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            AgentToolName.GET_ACCOUNT_BALANCE,
            {"account_id": str(uuid4())},
            GetAccountBalanceArguments,
        ),
        (
            AgentResponseType.ACCOUNT_INFORMATION,
            AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            AgentToolName.GET_BENEFICIARIES,
            {},
            GetBeneficiariesArguments,
        ),
        (
            AgentResponseType.TRANSACTION_INFORMATION,
            AgentMessageCode.TRANSACTION_DETAILS_AVAILABLE,
            AgentToolName.GET_TRANSACTION_HISTORY,
            {"limit": 10, "offset": 0},
            GetTransactionHistoryArguments,
        ),
        (
            AgentResponseType.TRANSACTION_INFORMATION,
            AgentMessageCode.TRANSACTION_DETAILS_AVAILABLE,
            AgentToolName.GET_TRANSACTION_STATUS,
            {"transaction_id": str(uuid4())},
            GetTransactionStatusArguments,
        ),
        (
            AgentResponseType.CONFIRMATION_REQUIRED,
            AgentMessageCode.CONFIRM_TRANSFER,
            AgentToolName.INITIATE_TRANSFER,
            {
                "source_account_id": str(uuid4()),
                "beneficiary_id": str(uuid4()),
                "amount": "100.00",
                "description": "Test transfer",
            },
            InitiateTransferArguments,
        ),
    ],
)
def test_valid_tool_proposals(
    router,
    response_type,
    message_code,
    tool_name,
    arguments,
    expected_model,
):
    output = AgentOutput(
        response_type=response_type,
        message_code=message_code,
        tool_call={
            "name": tool_name,
            "arguments": arguments,
        },
    )

    decision = router.route(output)

    assert decision.kind is AgentDecisionKind.CALL_TOOL
    assert decision.tool_name is tool_name
    assert type(decision.arguments) is expected_model


def test_invalid_tool_arguments_rejected(router):
    output = AgentOutput(
        response_type=AgentResponseType.ACCOUNT_INFORMATION,
        message_code=AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
        tool_call={
            "name": AgentToolName.GET_ACCOUNT_BALANCE,
            "arguments": {"account_id": "invalid-uuid"},
        },
    )

    with pytest.raises(AgentException) as error:
        router.route(output)

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_tool_not_allowed_for_response_type():
    with pytest.raises(ValidationError):
        AgentOutput(
            response_type=AgentResponseType.GENERAL_RESPONSE,
            message_code=AgentMessageCode.GREETING,
            tool_call={
                "name": AgentToolName.GET_ACCOUNTS,
                "arguments": {},
            },
        )


def test_transfer_tool_not_allowed_for_account_response():
    with pytest.raises(ValidationError):
        AgentOutput(
            response_type=AgentResponseType.ACCOUNT_INFORMATION,
            message_code=AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            tool_call={
                "name": AgentToolName.INITIATE_TRANSFER,
                "arguments": {},
            },
        )


def test_invalid_tool_name_rejected():
    with pytest.raises(ValidationError):
        AgentOutput(
            response_type=AgentResponseType.ACCOUNT_INFORMATION,
            message_code=AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            tool_call={
                "name": "execute_transfer",
                "arguments": {},
            },
        )


def test_non_agent_output_rejected(router):
    with pytest.raises(AgentException) as error:
        router.route({"response_type": "GENERAL_RESPONSE"})

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_existing_output_without_tool_call_remains_valid():
    output = AgentOutput(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.BANKING_HELP,
    )

    assert output.tool_call is None


def test_tool_call_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        AgentOutput(
            response_type=AgentResponseType.ACCOUNT_INFORMATION,
            message_code=AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            tool_call={
                "name": AgentToolName.GET_ACCOUNTS,
                "arguments": {},
                "approved": True,
            },
        )
