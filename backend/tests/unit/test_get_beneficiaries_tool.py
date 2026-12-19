from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from app.agents.tools.get_beneficiaries import get_beneficiaries
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import AgentToolName, GetBeneficiariesArguments
from app.schemas.agent_tool_result import BeneficiariesSuccess, ToolFailure, ToolErrorCode
from app.schemas.beneficiary import BeneficiaryListResponse, BeneficiaryResponse
from app.services.beneficiary_service import BeneficiaryService

pytestmark = pytest.mark.unit


@pytest.fixture
def context():
    return AgentExecutionContext(uuid4(), uuid4(), uuid4())


@pytest.fixture
def beneficiary():
    return BeneficiaryResponse(id=uuid4(), nickname='Private nickname',
                               masked_account_number='********9012', is_active=True,
                               created_at=datetime.now(timezone.utc))


@pytest.fixture
def service(beneficiary):
    mock = Mock(spec=BeneficiaryService)
    mock.list_beneficiaries.return_value = BeneficiaryListResponse(beneficiaries=(beneficiary,))
    return mock


def invoke(context, service, arguments=GetBeneficiariesArguments()):
    return get_beneficiaries(context=context, service=service, arguments=arguments)


def test_success(context, service, beneficiary):
    result = invoke(context, service)
    assert isinstance(result, BeneficiariesSuccess)
    assert result.request_id == context.request_id
    assert result.tool_name == AgentToolName.GET_BENEFICIARIES
    summary = result.data.beneficiaries[0]
    assert summary.beneficiary_id == beneficiary.id
    assert summary.masked_account_number == beneficiary.masked_account_number
    assert summary.is_active is True
    assert set(summary.model_dump()) == {'beneficiary_id', 'masked_account_number', 'is_active'}
    assert beneficiary.nickname not in result.model_dump_json()
    assert str(context.user_id) not in result.model_dump_json()
    service.list_beneficiaries.assert_called_once_with(user_id=context.user_id)


def test_empty(context, service):
    service.list_beneficiaries.return_value = BeneficiaryListResponse(beneficiaries=())
    assert invoke(context, service).data.beneficiaries == ()


@pytest.mark.parametrize('count', [2, 100])
def test_multiple(context, service, beneficiary, count):
    service.list_beneficiaries.return_value = BeneficiaryListResponse(beneficiaries=tuple(
        beneficiary.model_copy(update={'id': uuid4()}) for _ in range(count)))
    assert len(invoke(context, service).data.beneficiaries) == count


@pytest.mark.parametrize('arguments', [{}, {'user_id': 'other'}, None, True, 'invalid',
                                       GetBeneficiariesArguments.model_construct().model_copy(update={'user_id': 'other'})])
def test_invalid_arguments(context, service, arguments):
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.list_beneficiaries.assert_not_called()


def test_invalid_context(service):
    with pytest.raises(AgentException):
        invoke({}, service)
    service.list_beneficiaries.assert_not_called()


def test_permission_denied(context, service, monkeypatch):
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', lambda *args: False)
    assert invoke(context, service).error_code == ToolErrorCode.ACCESS_DENIED
    service.list_beneficiaries.assert_not_called()


def test_service_failure(context, service):
    service.list_beneficiaries.side_effect = RuntimeError('private database information')
    result = invoke(context, service)
    assert isinstance(result, ToolFailure)
    assert result.error_code == ToolErrorCode.INTERNAL_ERROR
    assert 'private database information' not in result.model_dump_json()


@pytest.mark.parametrize('changes', [{'masked_account_number': '123456789012'},
    {'masked_account_number': '****abcd'}, {'masked_account_number': ''},
    {'is_active': False}, {'is_active': 1}, {'id': UUID(int=0)}])
def test_invalid_beneficiary(context, service, beneficiary, changes):
    service.list_beneficiaries.return_value = BeneficiaryListResponse.model_construct(
        beneficiaries=(beneficiary.model_copy(update=changes),))
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_fully_masked_short_number(context, service, beneficiary):
    service.list_beneficiaries.return_value = BeneficiaryListResponse(beneficiaries=(
        beneficiary.model_copy(update={'masked_account_number': '****'}),))
    assert invoke(context, service).data.beneficiaries[0].masked_account_number == '****'


def test_duplicate(context, service, beneficiary):
    service.list_beneficiaries.return_value = BeneficiaryListResponse(beneficiaries=(beneficiary, beneficiary))
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_oversized(context, service, beneficiary):
    service.list_beneficiaries.return_value = BeneficiaryListResponse(beneficiaries=tuple(
        beneficiary.model_copy(update={'id': uuid4()}) for _ in range(101)))
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


@pytest.mark.parametrize('response', [{'beneficiaries': []},
    BeneficiaryListResponse.model_construct(beneficiaries=[]),
    BeneficiaryListResponse.model_construct(beneficiaries=({},))])
def test_wrong_response(context, service, response):
    service.list_beneficiaries.return_value = response
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR
