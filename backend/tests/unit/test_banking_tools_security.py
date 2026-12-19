from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.agents.tools.get_accounts import get_accounts
from app.agents.tools.get_beneficiaries import get_beneficiaries
from app.agents.tools.get_transaction_history import get_transaction_history
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_tool import (GetAccountsArguments, GetBeneficiariesArguments,
                                    GetTransactionHistoryArguments)
from app.schemas.agent_tool_result import ToolErrorCode

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('handler,schema', [
    (get_accounts, GetAccountsArguments),
    (get_beneficiaries, GetBeneficiariesArguments),
    (get_transaction_history, GetTransactionHistoryArguments),
])
@pytest.mark.parametrize('field', ['user_id', 'permissions', 'confirmed', 'idempotency_key'])
def test_forged_extra_metadata(handler, schema, field):
    arguments = schema()
    object.__setattr__(arguments, '__pydantic_extra__', {field: str(uuid4())})
    service = Mock()
    result = handler(context=AgentExecutionContext(uuid4(), uuid4(), uuid4()),
                    arguments=arguments, service=service)
    assert result.error_code == ToolErrorCode.INVALID_ARGUMENTS
    assert service.mock_calls == []
