from types import MappingProxyType

from app.core.exceptions import ConflictException
from app.models import TransactionStatus


# --------------------------------------------------
# Terminal transaction states
# --------------------------------------------------

TERMINAL_STATES = frozenset({
    TransactionStatus.COMPLETED,
    TransactionStatus.REJECTED,
    TransactionStatus.FAILED
})


# --------------------------------------------------
# Allowed state transitions
# --------------------------------------------------

ALLOWED_TRANSITIONS = MappingProxyType({

    TransactionStatus.PENDING: frozenset({
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.APPROVED,
        TransactionStatus.REJECTED,
        TransactionStatus.FAILED
    }),

    TransactionStatus.PENDING_REVIEW: frozenset({
        TransactionStatus.APPROVED,
        TransactionStatus.REJECTED
    }),

    TransactionStatus.APPROVED: frozenset({
        TransactionStatus.COMPLETED,
        TransactionStatus.FAILED
    }),

    TransactionStatus.COMPLETED: frozenset(),

    TransactionStatus.REJECTED: frozenset(),

    TransactionStatus.FAILED: frozenset()
})


# --------------------------------------------------
# Invalid transition exception
# --------------------------------------------------

class InvalidTransactionTransition(ConflictException):

    def __init__(self):

        super().__init__(
            "Invalid transaction state transition."
        )


# --------------------------------------------------
# Transaction state machine
# --------------------------------------------------

class TransactionStateMachine:

    @staticmethod
    def normalize_status(
        status: TransactionStatus | str
    ) -> TransactionStatus:

        if isinstance(status, TransactionStatus):
            return status

        if not isinstance(status, str):
            raise ValueError(
                "Invalid transaction status."
            )

        try:
            return TransactionStatus(status)

        except ValueError:
            raise ValueError(
                "Invalid transaction status."
            ) from None

    @classmethod
    def is_terminal(
        cls,
        status: TransactionStatus | str
    ) -> bool:

        normalized = cls.normalize_status(status)

        return normalized in TERMINAL_STATES

    @classmethod
    def get_allowed_transitions(
        cls,
        current_status: TransactionStatus | str
    ) -> frozenset[TransactionStatus]:

        current = cls.normalize_status(
            current_status
        )

        return ALLOWED_TRANSITIONS[current]

    @classmethod
    def can_transition(
        cls,
        current_status: TransactionStatus | str,
        target_status: TransactionStatus | str
    ) -> bool:

        current = cls.normalize_status(
            current_status
        )

        target = cls.normalize_status(
            target_status
        )

        return target in ALLOWED_TRANSITIONS[current]

    @classmethod
    def validate_transition(
        cls,
        current_status: TransactionStatus | str,
        target_status: TransactionStatus | str
    ) -> TransactionStatus:

        current = cls.normalize_status(
            current_status
        )

        target = cls.normalize_status(
            target_status
        )

        if target not in ALLOWED_TRANSITIONS[current]:

            raise InvalidTransactionTransition()

        return target

    @classmethod
    def can_execute(
        cls,
        status: TransactionStatus | str
    ) -> bool:

        normalized = cls.normalize_status(status)

        return normalized == TransactionStatus.APPROVED