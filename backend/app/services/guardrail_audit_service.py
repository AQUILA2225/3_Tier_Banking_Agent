import logging

from uuid import UUID

from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models import AuditLog

from app.schemas.guardrail import (
    GuardrailEvaluationResult,
)

from app.schemas.guardrail_audit import (
    GuardrailAuditRecord,
)


logger = logging.getLogger(__name__)


class GuardrailAuditError(RuntimeError):

    """Raised when mandatory audit persistence fails."""


class GuardrailAuditService:

    @staticmethod
    def _log_failure() -> None:

        logger.error(
            "GUARDRAIL_AUDIT_FAILED"
        )

    @staticmethod
    def _validate_record(
        record: GuardrailAuditRecord,
    ) -> GuardrailAuditRecord:

        if not isinstance(
            record,
            GuardrailAuditRecord,
        ):

            raise TypeError(
                "Invalid guardrail audit record."
            )

        # Reconstruct from plain data to revalidate
        # nested models and reject invalid metadata.

        return GuardrailAuditRecord.model_validate(
            record.model_dump(mode="python")
        )

    @staticmethod
    def build_record(
        evaluation: GuardrailEvaluationResult,
        *,
        user_id: UUID | None = None,
        transaction_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> GuardrailAuditRecord:

        return GuardrailAuditRecord.from_evaluation(
            evaluation,
            user_id=user_id,
            transaction_id=transaction_id,
            request_id=request_id,
        )

    @staticmethod
    def _persist(
        db: Session,
        record: GuardrailAuditRecord,
    ) -> UUID:

        if not db.in_transaction():

            raise RuntimeError(
                "Guardrail audit persistence requires "
                "an active database transaction."
            )

        validated = (
            GuardrailAuditService._validate_record(
                record
            )
        )

        audit = AuditLog(
            id=validated.event_id,

            user_id=validated.user_id,

            transaction_id=validated.transaction_id,

            request_id=validated.request_id,

            action=validated.event.value,

            entity_type="GUARDRAIL",

            entity_id=None,

            event_details=(
                validated.build_event_details()
            ),
        )

        db.add(audit)

        db.flush()

        return validated.event_id

    @classmethod
    def record_in_transaction(
        cls,
        db: Session,
        record: GuardrailAuditRecord,
    ) -> UUID:

        try:

            return cls._persist(
                db,
                record,
            )

        except Exception:

            cls._log_failure()

            raise GuardrailAuditError(
                "Guardrail audit persistence failed."
            ) from None

    @classmethod
    def record_independent(
        cls,
        record: GuardrailAuditRecord,
    ) -> UUID:

        try:

            with SessionLocal.begin() as db:

                event_id = cls._persist(
                    db,
                    record,
                )

            return event_id

        except Exception:

            cls._log_failure()

            raise GuardrailAuditError(
                "Guardrail audit persistence failed."
            ) from None