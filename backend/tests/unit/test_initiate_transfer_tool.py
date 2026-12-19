from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from app.agents.tools.initiate_transfer import initiate_transfer
from app.core.exceptions import (BadRequestException, ConflictException, ForbiddenException,
    NotFoundException, UnauthorizedException, ServiceUnavailableException)
from app.models import TransactionStatus
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import InitiateTransferArguments
from app.schemas.agent_tool_result import InitiateTransferSuccess, ToolErrorCode
from app.schemas.transaction import TransactionResponse
from app.services.transfer_idempotency_service import IdempotencyResult
from app.services.transfer_service import TransferService

pytestmark = pytest.mark.unit


@pytest.fixture
def setup():
    context = AgentExecutionContext(uuid4(), uuid4(), uuid4())
    args = InitiateTransferArguments(source_account_id=str(uuid4()),
        beneficiary_id=str(uuid4()), amount='500.25', description='Private description')
    now = datetime.now(timezone.utc)
    response = TransactionResponse(id=uuid4(), source_account_id=args.source_account_id,
        beneficiary_id=args.beneficiary_id, amount=args.amount, currency='INR',
        status=TransactionStatus.PENDING, description=args.description,
        created_at=now, updated_at=now)
    service = Mock(spec=TransferService)
    service.initiate_transfer.return_value = IdempotencyResult(transaction=response, created=True)
    return dict(context=context, arguments=args, service=service, idempotency_key=uuid4())


def test_success(setup):
    result = initiate_transfer(**setup)
    assert isinstance(result, InitiateTransferSuccess)
    assert result.request_id == setup['context'].request_id
    assert result.data.transaction.amount == Decimal('500.25')
    call = setup['service'].initiate_transfer.call_args.kwargs
    assert call['user_id'] == setup['context'].user_id
    assert call['request_id'] == setup['context'].request_id
    assert call['request'].idempotency_key == setup['idempotency_key']
    assert call['request'].source_account_id == setup['arguments'].source_account_id
    assert call['request'].beneficiary_id == setup['arguments'].beneficiary_id
    assert call['request'].description == setup['arguments'].description
    assert 'Private description' not in result.model_dump_json()
    assert str(setup['idempotency_key']) not in result.model_dump_json()
    assert len(setup['service'].mock_calls) == 1


@pytest.mark.parametrize('status', list(TransactionStatus))
def test_replay_status(setup, status):
    service = setup['service']
    response = service.initiate_transfer.return_value.transaction.model_copy(update={'status': status})
    service.initiate_transfer.return_value = IdempotencyResult(transaction=response, created=False)
    assert initiate_transfer(**setup).data.transaction.status == status
    assert service.initiate_transfer.call_count == 1


def test_same_operation_key_forwarded(setup):
    first = initiate_transfer(**setup)
    second = initiate_transfer(**setup)
    assert first == second
    calls = setup['service'].initiate_transfer.call_args_list
    assert calls[0].kwargs['request'] == calls[1].kwargs['request']


@pytest.mark.parametrize('field,value', [
    ('source_account_id', UUID(int=0)), ('beneficiary_id', 'bad'),
    ('amount', Decimal('NaN')), ('amount', Decimal('Infinity')),
    ('amount', Decimal('-1')), ('amount', Decimal('0')),
    ('amount', Decimal('1.001')), ('amount', 1.5), ('amount', True),
    ('amount', Decimal('10000000000000000')),
    ('description', 'bad\ntext'), ('description', ' '), ('description', 'x'*256),
    ('description', 123), ('user_id', uuid4()), ('idempotency_key', uuid4()),
    ('confirmed', True), ('risk_score', 0), ('human_review_approved', True),
])
def test_forged_arguments(setup, field, value):
    setup['arguments'] = setup['arguments'].model_copy(update={field: value})
    assert initiate_transfer(**setup).error_code == ToolErrorCode.INVALID_ARGUMENTS
    setup['service'].initiate_transfer.assert_not_called()


@pytest.mark.parametrize('key', [None, 'bad', UUID(int=0)])
def test_invalid_key(setup, key):
    setup['idempotency_key'] = key
    assert initiate_transfer(**setup).error_code == ToolErrorCode.INTERNAL_ERROR
    setup['service'].initiate_transfer.assert_not_called()


def test_invalid_context(setup):
    setup['context'] = {}
    with pytest.raises(AgentException):
        initiate_transfer(**setup)
    setup['service'].initiate_transfer.assert_not_called()


def test_permission_denied(setup, monkeypatch):
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', lambda *args: False)
    assert initiate_transfer(**setup).error_code == ToolErrorCode.ACCESS_DENIED
    setup['service'].initiate_transfer.assert_not_called()


@pytest.mark.parametrize('error,code', [
    (BadRequestException, ToolErrorCode.INVALID_ARGUMENTS),
    (ForbiddenException, ToolErrorCode.ACCESS_DENIED),
    (UnauthorizedException, ToolErrorCode.ACCESS_DENIED),
    (NotFoundException, ToolErrorCode.NOT_FOUND),
    (ConflictException, ToolErrorCode.CONFLICT),
    (ServiceUnavailableException, ToolErrorCode.TOOL_UNAVAILABLE),
    (RuntimeError, ToolErrorCode.INTERNAL_ERROR),
])
def test_service_error_no_retry(setup, error, code):
    setup['service'].initiate_transfer.side_effect = error('private failure')
    result = initiate_transfer(**setup)
    assert result.error_code == code
    assert 'private failure' not in result.model_dump_json()
    assert setup['service'].initiate_transfer.call_count == 1


@pytest.mark.parametrize('field,value', [
    ('source_account_id', uuid4()), ('beneficiary_id', uuid4()),
    ('amount', Decimal('1')), ('description', 'different'),
    ('id', UUID(int=0)), ('currency', 'USD'), ('status', 'invented'),
])
def test_mismatched_response(setup, field, value):
    service = setup['service']
    response = service.initiate_transfer.return_value.transaction.model_copy(update={field: value})
    service.initiate_transfer.return_value = IdempotencyResult(transaction=response, created=True)
    assert initiate_transfer(**setup).error_code == ToolErrorCode.INTERNAL_ERROR
    assert service.initiate_transfer.call_count == 1


def test_wrong_response(setup):
    setup['service'].initiate_transfer.return_value = {}
    assert initiate_transfer(**setup).error_code == ToolErrorCode.INTERNAL_ERROR
