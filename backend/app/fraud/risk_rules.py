from datetime import timedelta

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)

from app.schemas.fraud import (
    RiskContext,
    RiskFactor,
    RiskRuleId
)


# --------------------------------------------------
# FR001: High transaction amount
# --------------------------------------------------

def check_high_amount(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if (
        config.high_amount_threshold
        <= context.amount
        < config.very_high_amount_threshold
    ):

        return RiskFactor(
            rule_id=RiskRuleId.HIGH_TRANSACTION_AMOUNT,
            name="HIGH_TRANSACTION_AMOUNT",
            points=config.high_amount_points,
            reason="Transaction amount exceeds the high amount threshold."
        )

    return None


# --------------------------------------------------
# FR002: Very high transaction amount
# --------------------------------------------------

def check_very_high_amount(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if context.amount >= config.very_high_amount_threshold:

        return RiskFactor(
            rule_id=RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,
            name="VERY_HIGH_TRANSACTION_AMOUNT",
            points=config.very_high_amount_points,
            reason="Transaction amount reaches the very high amount threshold."
        )

    return None


# --------------------------------------------------
# FR003: High balance utilization
# --------------------------------------------------

def check_balance_utilization(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    threshold_amount = (
        context.source_balance
        * config.balance_utilization_threshold
    )

    if context.amount >= threshold_amount:

        return RiskFactor(
            rule_id=RiskRuleId.HIGH_BALANCE_UTILIZATION,
            name="HIGH_BALANCE_UTILIZATION",
            points=config.balance_utilization_points,
            reason="Transaction consumes a high proportion of the source balance."
        )

    return None


# --------------------------------------------------
# FR004: New beneficiary
# --------------------------------------------------

def check_new_beneficiary(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    beneficiary_age = (
        context.evaluated_at
        - context.beneficiary_created_at
    )

    if beneficiary_age < timedelta(
        hours=config.new_beneficiary_hours
    ):

        return RiskFactor(
            rule_id=RiskRuleId.NEW_BENEFICIARY,
            name="NEW_BENEFICIARY",
            points=config.new_beneficiary_points,
            reason="Beneficiary was created within the configured recent period."
        )

    return None


# --------------------------------------------------
# FR005: High transaction velocity
# --------------------------------------------------

def check_transaction_velocity(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if (
        context.recent_attempt_count
        >= config.velocity_transaction_threshold
    ):

        return RiskFactor(
            rule_id=RiskRuleId.HIGH_TRANSACTION_VELOCITY,
            name="HIGH_TRANSACTION_VELOCITY",
            points=config.velocity_points,
            reason="Multiple transfer attempts occurred within a short period."
        )

    return None


# --------------------------------------------------
# FR006: High daily transaction frequency
# --------------------------------------------------

def check_daily_frequency(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if (
        context.daily_attempt_count
        >= config.daily_transaction_threshold
    ):

        return RiskFactor(
            rule_id=RiskRuleId.HIGH_DAILY_FREQUENCY,
            name="HIGH_DAILY_FREQUENCY",
            points=config.daily_frequency_points,
            reason="Transfer frequency reaches the configured daily threshold."
        )

    return None


# --------------------------------------------------
# FR007: Unusual transaction amount
# --------------------------------------------------

def check_unusual_amount(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if (
        context.historical_completed_count
        < config.minimum_history_transactions
    ):

        return None

    average = context.historical_average_amount

    if average is None:

        raise ValueError(
            "Historical average is required for risk evaluation."
        )

    threshold_amount = (
        average
        * config.unusual_amount_multiplier
    )

    if context.amount >= threshold_amount:

        return RiskFactor(
            rule_id=RiskRuleId.UNUSUAL_TRANSACTION_AMOUNT,
            name="UNUSUAL_TRANSACTION_AMOUNT",
            points=config.unusual_amount_points,
            reason="Transaction amount is unusually high compared with historical activity."
        )

    return None


# --------------------------------------------------
# FR008: Repeated failed transfers
# --------------------------------------------------

def check_failed_transfers(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if (
        context.failed_attempt_count
        >= config.failed_transfer_threshold
    ):

        return RiskFactor(
            rule_id=RiskRuleId.REPEATED_FAILED_TRANSFERS,
            name="REPEATED_FAILED_TRANSFERS",
            points=config.failed_transfer_points,
            reason="Multiple failed transfers occurred within the configured period."
        )

    return None


# --------------------------------------------------
# FR009: First-time recipient
# --------------------------------------------------

def check_first_time_recipient(
    context: RiskContext,
    config: RiskConfig = DEFAULT_RISK_CONFIG
) -> RiskFactor | None:

    if not context.has_previous_completed_transfer:

        return RiskFactor(
            rule_id=RiskRuleId.FIRST_TIME_RECIPIENT,
            name="FIRST_TIME_RECIPIENT",
            points=config.first_time_recipient_points,
            reason="No previous completed transfer exists to this recipient."
        )

    return None