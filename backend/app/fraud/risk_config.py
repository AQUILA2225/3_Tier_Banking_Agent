from dataclasses import dataclass
from decimal import Decimal
import re


@dataclass(frozen=True, slots=True)
class RiskConfig:

    # Policy version
    rule_version: str = "1.0.0"

    # Risk classification
    max_risk_score: int = 100
    medium_risk_threshold: int = 30
    high_risk_threshold: int = 70

    # FR001: High transaction amount
    high_amount_threshold: Decimal = Decimal("50000.00")
    high_amount_points: int = 25

    # FR002: Very high transaction amount
    very_high_amount_threshold: Decimal = Decimal("100000.00")
    very_high_amount_points: int = 40

    # FR003: High balance utilization
    balance_utilization_threshold: Decimal = Decimal("0.80")
    balance_utilization_points: int = 20

    # FR004: New beneficiary
    new_beneficiary_hours: int = 24
    new_beneficiary_points: int = 15

    # FR005: High transaction velocity
    velocity_window_minutes: int = 10
    velocity_transaction_threshold: int = 3
    velocity_points: int = 25

    # FR006: High daily transaction frequency
    daily_window_hours: int = 24
    daily_transaction_threshold: int = 10
    daily_frequency_points: int = 20

    # FR007: Unusual transaction amount
    history_window_days: int = 30
    minimum_history_transactions: int = 5
    unusual_amount_multiplier: Decimal = Decimal("3.00")
    unusual_amount_points: int = 20

    # FR008: Repeated failed transfers
    failed_transfer_window_hours: int = 24
    failed_transfer_threshold: int = 3
    failed_transfer_points: int = 20

    # FR009: First-time recipient
    first_time_recipient_points: int = 10

    # --------------------------------------------------
    # Configuration validation
    # --------------------------------------------------

    def __post_init__(self) -> None:

        self._validate_version()
        self._validate_risk_thresholds()
        self._validate_amount_thresholds()
        self._validate_balance_utilization()
        self._validate_history_multiplier()
        self._validate_positive_integers()
        self._validate_rule_weights()

    def _validate_version(self) -> None:

        if (
            not isinstance(self.rule_version, str)
            or re.fullmatch(
                r"(0|[1-9][0-9]*)\."
                r"(0|[1-9][0-9]*)\."
                r"(0|[1-9][0-9]*)",
                self.rule_version
            ) is None
            or len(self.rule_version) > 20
        ):

            raise ValueError(
                "Invalid fraud rule version."
            )

    def _validate_risk_thresholds(self) -> None:

        if (
            type(self.max_risk_score) is not int
            or self.max_risk_score != 100
        ):

            raise ValueError(
                "Maximum risk score must be 100."
            )

        if (
            type(self.medium_risk_threshold) is not int
            or type(self.high_risk_threshold) is not int
            or not (
                0
                < self.medium_risk_threshold
                < self.high_risk_threshold
                <= self.max_risk_score
            )
        ):

            raise ValueError(
                "Invalid risk classification thresholds."
            )

    @staticmethod
    def _validate_decimal(
        name: str,
        value: Decimal
    ) -> None:

        if (
            not isinstance(value, Decimal)
            or not value.is_finite()
            or value <= Decimal("0")
        ):

            raise ValueError(
                f"{name} must be a positive finite Decimal."
            )

    def _validate_amount_thresholds(self) -> None:

        self._validate_decimal(
            "high_amount_threshold",
            self.high_amount_threshold
        )

        self._validate_decimal(
            "very_high_amount_threshold",
            self.very_high_amount_threshold
        )

        if (
            self.high_amount_threshold
            >= self.very_high_amount_threshold
        ):

            raise ValueError(
                "Very high amount threshold must exceed "
                "the high amount threshold."
            )

    def _validate_balance_utilization(self) -> None:

        self._validate_decimal(
            "balance_utilization_threshold",
            self.balance_utilization_threshold
        )

        if (
            self.balance_utilization_threshold
            > Decimal("1.00")
        ):

            raise ValueError(
                "Balance utilization threshold "
                "cannot exceed 100 percent."
            )

    def _validate_history_multiplier(self) -> None:

        self._validate_decimal(
            "unusual_amount_multiplier",
            self.unusual_amount_multiplier
        )

        if (
            self.unusual_amount_multiplier
            <= Decimal("1.00")
        ):

            raise ValueError(
                "Unusual amount multiplier "
                "must exceed one."
            )

    def _validate_positive_integers(self) -> None:

        fields = (
            "new_beneficiary_hours",
            "velocity_window_minutes",
            "velocity_transaction_threshold",
            "daily_window_hours",
            "daily_transaction_threshold",
            "history_window_days",
            "minimum_history_transactions",
            "failed_transfer_window_hours",
            "failed_transfer_threshold"
        )

        for name in fields:

            value = getattr(self, name)

            if (
                type(value) is not int
                or value <= 0
            ):

                raise ValueError(
                    f"{name} must be a positive integer."
                )

    def _validate_rule_weights(self) -> None:

        fields = (
            "high_amount_points",
            "very_high_amount_points",
            "balance_utilization_points",
            "new_beneficiary_points",
            "velocity_points",
            "daily_frequency_points",
            "unusual_amount_points",
            "failed_transfer_points",
            "first_time_recipient_points"
        )

        for name in fields:

            value = getattr(self, name)

            if (
                type(value) is not int
                or not 1 <= value <= self.max_risk_score
            ):

                raise ValueError(
                    f"{name} must be an integer "
                    "between 1 and 100."
                )

        if (
            self.very_high_amount_points
            <= self.high_amount_points
        ):

            raise ValueError(
                "Very high amount points must exceed "
                "high amount points."
            )


# Shared immutable configuration
DEFAULT_RISK_CONFIG = RiskConfig()