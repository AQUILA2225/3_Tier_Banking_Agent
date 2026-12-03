from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FraudAssessment

from app.schemas.fraud import RiskAssessmentResult


class FraudAssessmentRepository:

    def __init__(self, db: Session):

        self.db = db

    # --------------------------------------------------
    # Create fraud assessment
    # --------------------------------------------------

    def create(
        self,
        *,
        transaction_id: UUID,
        result: RiskAssessmentResult
    ) -> FraudAssessment:

        assessment = FraudAssessment(
            transaction_id=transaction_id,
            risk_score=result.risk_score,
            risk_level=result.risk_level.value,
            risk_factors=[
                factor.model_dump(mode="json")
                for factor in result.risk_factors
            ],
            rule_version=result.rule_version
        )

        self.db.add(assessment)
        self.db.flush()

        return assessment

    # --------------------------------------------------
    # Retrieve assessment by ID
    # --------------------------------------------------

    def get_by_id(
        self,
        assessment_id: UUID,
        *,
        for_update: bool = False
    ) -> FraudAssessment | None:

        statement = select(
            FraudAssessment
        ).where(
            FraudAssessment.id == assessment_id
        )

        if for_update:

            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalars(
            statement
        ).one_or_none()

    # --------------------------------------------------
    # Retrieve latest transaction assessment
    # --------------------------------------------------

    def get_by_transaction_id(
        self,
        transaction_id: UUID,
        *,
        for_update: bool = False
    ) -> FraudAssessment | None:

        statement = (
            select(FraudAssessment)
            .where(
                FraudAssessment.transaction_id
                == transaction_id
            )
            .order_by(
                FraudAssessment.created_at.desc(),
                FraudAssessment.id.desc()
            )
            .limit(1)
        )

        if for_update:

            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalars(
            statement
        ).one_or_none()

    # --------------------------------------------------
    # Retrieve historical assessments
    # --------------------------------------------------

    def list_by_transaction_id(
        self,
        transaction_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0
    ) -> list[FraudAssessment]:

        if (
            type(limit) is not int
            or not 1 <= limit <= 100
        ):

            raise ValueError(
                "Assessment limit must be between 1 and 100."
            )

        if (
            type(offset) is not int
            or not 0 <= offset <= 2147483647
        ):

            raise ValueError(
                "Invalid assessment offset."
            )

        statement = (
            select(FraudAssessment)
            .where(
                FraudAssessment.transaction_id
                == transaction_id
            )
            .order_by(
                FraudAssessment.created_at.desc(),
                FraudAssessment.id.desc()
            )
            .limit(limit)
            .offset(offset)
            .execution_options(
                populate_existing=True
            )
        )

        return list(
            self.db.scalars(statement).all()
        )

    # --------------------------------------------------
    # Count transaction assessments
    # --------------------------------------------------

    def count_by_transaction_id(
        self,
        transaction_id: UUID
    ) -> int:

        statement = select(
            func.count(FraudAssessment.id)
        ).where(
            FraudAssessment.transaction_id
            == transaction_id
        )

        return int(
            self.db.execute(statement).scalar_one()
        )