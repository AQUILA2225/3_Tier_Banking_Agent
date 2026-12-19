"""Check the six approved banking tool contracts without executing services."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.agent_tool import (
    AgentToolName, GetAccountsArguments, GetAccountBalanceArguments,
    GetBeneficiariesArguments, GetTransactionHistoryArguments,
    GetTransactionStatusArguments, InitiateTransferArguments,
)
from app.schemas.agent_tool_result import (
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    TransactionStatusSuccess, InitiateTransferSuccess,
)

pytestmark = pytest.mark.unit

CASES = (
    ("get_accounts", GetAccountsArguments, AccountsSuccess, ()),
    ("get_account_balance", GetAccountBalanceArguments, BalanceSuccess, ("account_id",)),
    ("get_beneficiaries", GetBeneficiariesArguments, BeneficiariesSuccess, ()),
    ("get_transaction_history", GetTransactionHistoryArguments, HistorySuccess, ("limit", "offset")),
    ("get_transaction_status", GetTransactionStatusArguments, TransactionStatusSuccess, ("transaction_id",)),
    ("initiate_transfer", InitiateTransferArguments, InitiateTransferSuccess,
     ("source_account_id", "beneficiary_id", "amount", "description")),
)


def test_exact_banking_tool_names():
    assert {tool.value for tool in AgentToolName} == {case[0] for case in CASES}


@pytest.mark.parametrize("name,arguments,success,fields", CASES, ids=[c[0] for c in CASES])
def test_contract(name, arguments, success, fields):
    assert set(arguments.model_fields) == set(fields)
    assert arguments.model_config["extra"] == "forbid"
    assert arguments.model_config["frozen"] is True
    assert success.model_json_schema()["properties"]["tool_name"]["const"] == name
    assert set(success.model_fields) == {"request_id", "tool_name", "status", "data"}


@pytest.mark.parametrize("name,arguments,success,fields", CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("field", [
    "user_id", "customer_id", "request_id", "conversation_id", "permissions",
    "idempotency_key", "confirmed", "human_review_approved", "risk_score",
])
def test_backend_controlled_fields_rejected(name, arguments, success, fields, field):
    payload = {key: str(uuid4()) for key in fields if key.endswith("_id")}
    if "amount" in fields:
        payload["amount"] = "500.00"
    # Establish that the original input is valid before adding a forbidden field.
    arguments.model_validate(payload)
    with pytest.raises(ValidationError) as caught:
        arguments.model_validate({**payload, field: "unexpected"})
    assert any(
        error["type"] == "extra_forbidden" and error["loc"] == (field,)
        for error in caught.value.errors(include_input=False)
    )
