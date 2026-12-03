import pytest

from app.models import TransactionStatus

from app.workflows.transaction_states import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    InvalidTransactionTransition,
    TransactionStateMachine
)


pytestmark = pytest.mark.unit


VALID_TRANSITIONS = {
    (
        TransactionStatus.PENDING,
        TransactionStatus.PENDING_REVIEW
    ),
    (
        TransactionStatus.PENDING,
        TransactionStatus.APPROVED
    ),
    (
        TransactionStatus.PENDING,
        TransactionStatus.REJECTED
    ),
    (
        TransactionStatus.PENDING,
        TransactionStatus.FAILED
    ),
    (
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.APPROVED
    ),
    (
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.REJECTED
    ),
    (
        TransactionStatus.APPROVED,
        TransactionStatus.COMPLETED
    ),
    (
        TransactionStatus.APPROVED,
        TransactionStatus.FAILED
    )
}


# --------------------------------------------------
# Complete state transition matrix
# --------------------------------------------------

@pytest.mark.parametrize(
    "current",
    list(TransactionStatus)
)
@pytest.mark.parametrize(
    "target",
    list(TransactionStatus)
)
def test_transition_matrix(current, target):

    expected = (
        current, target
    ) in VALID_TRANSITIONS

    assert (
        TransactionStateMachine.can_transition(
            current,
            target
        )
        is expected
    )

    if expected:

        result = (
            TransactionStateMachine.validate_transition(
                current,
                target
            )
        )

        assert result == target

    else:

        with pytest.raises(
            InvalidTransactionTransition
        ) as exc_info:

            TransactionStateMachine.validate_transition(
                current,
                target
            )

        assert exc_info.value.status_code == 409

        assert exc_info.value.message == (
            "Invalid transaction state transition."
        )


# --------------------------------------------------
# Terminal state validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    list(TransactionStatus)
)
def test_terminal_states(status):

    expected = status in {
        TransactionStatus.COMPLETED,
        TransactionStatus.REJECTED,
        TransactionStatus.FAILED
    }

    assert (
        TransactionStateMachine.is_terminal(status)
        is expected
    )


# --------------------------------------------------
# Allowed transition retrieval
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    list(TransactionStatus)
)
def test_get_allowed_transitions(status):

    expected = frozenset(
        target
        for current, target in VALID_TRANSITIONS
        if current == status
    )

    result = (
        TransactionStateMachine.get_allowed_transitions(
            status
        )
    )

    assert result == expected

    assert isinstance(result, frozenset)


# --------------------------------------------------
# Execution state eligibility
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    list(TransactionStatus)
)
def test_execution_eligibility(status):

    expected = (
        status == TransactionStatus.APPROVED
    )

    assert (
        TransactionStateMachine.can_execute(status)
        is expected
    )


# --------------------------------------------------
# String status normalization
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    list(TransactionStatus)
)
def test_normalize_string_status(status):

    result = (
        TransactionStateMachine.normalize_status(
            status.value
        )
    )

    assert result is status


@pytest.mark.parametrize(
    "status",
    [
        "UNKNOWN",
        "pending",
        "",
        " APPROVED ",
        None,
        123,
        True
    ]
)
def test_invalid_status(status):

    with pytest.raises(
        ValueError,
        match="Invalid transaction status."
    ):

        TransactionStateMachine.normalize_status(
            status
        )


def test_string_transition():

    result = (
        TransactionStateMachine.validate_transition(
            "PENDING",
            "APPROVED"
        )
    )

    assert result == TransactionStatus.APPROVED


def test_invalid_current_status():

    with pytest.raises(ValueError):

        TransactionStateMachine.can_transition(
            "UNKNOWN",
            TransactionStatus.APPROVED
        )


def test_invalid_target_status():

    with pytest.raises(ValueError):

        TransactionStateMachine.validate_transition(
            TransactionStatus.PENDING,
            "UNKNOWN"
        )


# --------------------------------------------------
# Immutable state configuration
# --------------------------------------------------

def test_transition_mapping_is_immutable():

    with pytest.raises(TypeError):

        ALLOWED_TRANSITIONS[
            TransactionStatus.COMPLETED
        ] = frozenset({
            TransactionStatus.APPROVED
        })


def test_transition_values_are_immutable():

    transitions = ALLOWED_TRANSITIONS[
        TransactionStatus.COMPLETED
    ]

    with pytest.raises(AttributeError):

        transitions.add(
            TransactionStatus.APPROVED
        )


def test_terminal_states_are_immutable():

    with pytest.raises(AttributeError):

        TERMINAL_STATES.add(
            TransactionStatus.PENDING
        )


def test_all_statuses_have_transition_rules():

    assert set(ALLOWED_TRANSITIONS) == set(
        TransactionStatus
    )