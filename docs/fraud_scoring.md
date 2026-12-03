# Fraud Detection and Risk Scoring Engine

## 1. Objective

Implement a deterministic, explainable fraud
detection engine for simulated banking transactions.

## 2. Detection Approach

- Rule-based fraud detection.
- Weighted risk scoring.
- Transaction history analysis.
- Transaction velocity analysis.
- Explainable risk factors.
- Version-controlled risk policies.

Rule version: 1.0.0

## 3. Fraud Detection Rules

| ID | Condition | Points |
|---|---|---:|
| FR001 | Amount >= INR 50000 | 25 |
| FR002 | Amount >= INR 100000 | 40 |
| FR003 | Amount >= 80% of source balance | 20 |
| FR004 | Beneficiary age below 24 hours | 15 |
| FR005 | At least 3 prior attempts in 10 minutes | 25 |
| FR006 | At least 10 prior attempts in 24 hours | 20 |
| FR007 | Amount >= 3 times historical average | 20 |
| FR008 | At least 3 failed transfers in 24 hours | 20 |
| FR009 | First completed-transfer destination | 10 |

## 4. Rule Evaluation Constraints

- FR001 and FR002 are mutually exclusive.
- FR007 requires at least five completed transfers
  within the previous 30 days.
- FR009 triggers when no previous completed transfer
  exists from the customer to the destination.
- Exclude the current transaction from history.
- Exclude future records from historical calculations.
- Count distinct persisted transfer attempts.
- Use timezone-aware UTC timestamps.
- Use Decimal for monetary calculations.
- Apply each rule only once.
- Handle empty historical data safely.
- Cap the final risk score at 100.

## 5. Risk Classification

| Score | Risk Level | Decision |
|---|---|---|
| 0-29 | LOW | Further security checks |
| 30-69 | MEDIUM | Human review required |
| 70-100 | HIGH | Human review required |

## 6. Assessment Persistence

Reuse the existing fraud_assessments table.

Persist:

- Transaction identifier.
- Risk score.
- Risk level.
- Triggered risk factors.
- Rule version.
- Assessment timestamp.

## 7. Security Requirements

- Risk scores are calculated by the backend.
- Clients cannot modify risk decisions.
- LLMs cannot authorize financial transactions.
- Assessment failures prevent financial execution.
- Prevent accidental duplicate assessments.
- Preserve historical assessment records.
- Exclude sensitive credentials from explanations.
- Persist assessment and workflow changes atomically.

## 8. Transaction Workflow

- Validate the transfer request.
- Create a PENDING transaction.
- Evaluate fraud detection rules.
- Calculate the final risk score.
- Determine the risk classification.
- Persist the fraud assessment.
- Determine whether human review is required.
- Apply mandatory security gates.

Public execution remains disabled until all
mandatory security components are integrated.

## 9. Limitations

- Risk thresholds are demonstration policies.
- Risk scores are not fraud probabilities.
- No trained machine learning model is used.
- False positives and false negatives are possible.
- Concurrency and stale assessment risks require
  additional workflow controls.
- Fraud detection does not replace authorization.

## 10. Implementation Roadmap

- [ ] 7.1 Fraud detection architecture and business rules
- [ ] 7.2 Risk scoring configuration
- [ ] 7.3 Fraud assessment schemas
- [ ] 7.4 Fraud assessment repository
- [ ] 7.5 Individual fraud detection rules
- [ ] 7.6 Transaction history and velocity analysis
- [ ] 7.7 Risk scoring engine
- [ ] 7.8 Risk classification and decision policy
- [ ] 7.9 Fraud assessment service
- [ ] 7.10 Transfer workflow integration
- [ ] 7.11 Fraud detection and security testing
- [ ] 7.12 Final verification and documentation

## Phase 7 — Fraud Detection and Risk Scoring Engine

Status: IN PROGRESS

Starting automated test baseline: 1085

- [x] 7.1 Fraud detection architecture and business rules

### Step 7.1 Outcome

Fraud detection architecture, nine weighted risk
rules, risk classification, assessment persistence,
security requirements and implementation roadmap
defined.

Rule version: 1.0.0

- [X] 7.2 Risk scoring configuration

## 11. Risk Scoring Configuration

### Module

- app/fraud/risk_config.py

### Components

- RiskConfig
- DEFAULT_RISK_CONFIG

### Configuration Features

- Immutable dataclass configuration.
- Centralized monetary thresholds.
- Centralized risk rule weights.
- Configurable transaction time windows.
- Configurable transaction count thresholds.
- Risk classification boundaries.
- Rule version validation.
- Automatic configuration validation.

### Validation Rules

- Maximum risk score must be 100.
- Risk classification thresholds must be ordered.
- Monetary thresholds must be positive finite Decimals.
- Very high amount threshold must exceed high amount.
- Balance utilization must be greater than 0 and at most 1.
- Historical amount multiplier must exceed 1.
- Time windows and transaction counts must be positive integers.
- Rule weights must be integers between 1 and 100.
- Very high amount weight must exceed high amount weight.

### Testing

- 186 configuration unit tests.
- Default configuration verification.
- Immutability verification.
- Invalid configuration rejection.
- Boundary value validation.

- [X] 7.3 Fraud assessment schemas

## 12. Fraud Assessment Schemas

### Module

- app/schemas/fraud.py

### Implemented Components

- RiskRuleId
- RiskFactor
- RiskContext
- RiskAssessmentResult
- FraudAssessmentResponse

### Validation Features

- Supported fraud rule identifiers.
- Strict risk score and weight validation.
- Immutable risk factors and assessment results.
- Nonzero UUID validation.
- Exact decimal monetary validation.
- Historical average validation.
- UTC timestamp validation.
- Duplicate risk factor prevention.
- Mutually exclusive amount rules.
- Risk score and factor consistency.
- Maximum risk score enforcement.
- Database response serialization.

### Testing

- 132 fraud schema unit tests.
- Valid and invalid input verification.
- Boundary value verification.
- Cross-field consistency verification.
- JSON serialization verification.

- [X] 7.4 Fraud assessment repository

## 13. Fraud Assessment Repository

### Module

- app/repositories/fraud_assessment_repository.py

### Repository Methods

- create()
- get_by_id()
- get_by_transaction_id()
- list_by_transaction_id()
- count_by_transaction_id()

### Features

- PostgreSQL fraud assessment persistence.
- JSONB risk factor storage.
- Assessment retrieval by UUID.
- Latest assessment retrieval.
- Historical assessment preservation.
- Deterministic assessment ordering.
- Pagination and count operations.
- Optional row-level locking.
- Transaction-scoped queries.
- Service-controlled transaction boundaries.

### Security and Integrity

- No direct transaction approval or execution.
- No account balance modification.
- No repository-level commits.
- Foreign key integrity enforcement.
- Savepoint rollback support.
- Duplicate assessment prevention deferred
  to the fraud assessment service.

### Testing

- 39 repository integration tests.
- Real PostgreSQL database verification.
- JSONB serialization verification.
- Historical assessment retrieval verification.
- Pagination and rollback verification.

- [X] 7.5 Individual fraud detection rules

## 14. Individual Fraud Detection Rules

### Module

- app/fraud/risk_rules.py

### Implemented Rules

- FR001: High transaction amount.
- FR002: Very high transaction amount.
- FR003: High balance utilization.
- FR004: New beneficiary.
- FR005: High transaction velocity.
- FR006: High daily transaction frequency.
- FR007: Unusual transaction amount.
- FR008: Repeated failed transfers.
- FR009: First-time recipient.

### Implementation Features

- Deterministic rule evaluation.
- Independent rule functions.
- Configurable thresholds and weights.
- Mutually exclusive amount rules.
- Decimal-based monetary calculations.
- Zero balance handling.
- Minimum historical activity requirements.
- Explainable risk factors.
- Privacy-safe risk explanations.

### Testing

- 41 fraud rule unit tests.
- Boundary value verification.
- Custom rule weight verification.
- Custom amount threshold verification.
- Deterministic evaluation verification.

- [X] 7.6 Transaction history and velocity analysis

## 15. Transaction History and Velocity Analysis

### Module

- app/fraud/risk_context.py

### Component

- RiskContextBuilder

### Implemented Features

- Customer-scoped transaction history.
- Source account balance retrieval.
- Beneficiary creation timestamp retrieval.
- Recent transaction velocity analysis.
- Daily transaction frequency analysis.
- Failed transaction count analysis.
- Historical completed transaction count.
- Historical average amount calculation.
- Previous recipient detection.
- Configurable lookback windows.
- UTC timestamp normalization.
- Conditional SQL aggregation.

### Integrity Requirements

- Exclude the current transaction.
- Exclude future transaction records.
- Exclude other customers' transactions.
- Count distinct persisted transfer attempts.
- Use inclusive historical time boundaries.
- Preserve Decimal monetary precision.
- Require an active database transaction.
- Do not modify transaction status or balances.

### Limitations

- Failure time uses updated_at as a proxy.
- Historical metrics use current persisted states.
- Full point-in-time reconstruction is not supported.
- Workflow-level concurrency controls are pending.

### Testing

- 45 PostgreSQL integration tests.
- Time-window boundary verification.
- Customer isolation verification.
- Historical average verification.
- Custom configuration verification.
- Transaction state preservation verification.

- [X] 7.7 Risk scoring engine

## 16. Risk Scoring Engine

### Module

- app/fraud/risk_engine.py

### Components

- RiskRule
- RISK_RULES
- RiskScoringEngine

### Implemented Features

- Centralized fraud rule registration.
- Deterministic rule evaluation.
- Weighted risk factor aggregation.
- Maximum risk score enforcement.
- Configurable risk classification.
- Policy version preservation.
- Immutable assessment results.
- Fail-closed exception propagation.
- JSON-compatible assessment serialization.

### Risk Classification

- LOW: 0-29
- MEDIUM: 30-69
- HIGH: 70-100

Classification thresholds are configurable.

### Testing

- 45 risk engine unit tests.
- Individual rule evaluation verification.
- Classification boundary verification.
- Multiple risk factor aggregation.
- Maximum score enforcement.
- Custom configuration verification.
- Deterministic evaluation verification.
- Fail-closed behavior verification.

- [X] 7.8 Risk classification and decision policy

## 17. Risk Classification and Decision Policy

### Module

- app/fraud/risk_policy.py

### Components

- RiskDecision
- RiskPolicyDecision
- InvalidRiskAssessmentError
- RiskPolicy

### Implemented Features

- Centralized risk classification.
- Configurable classification thresholds.
- Strict risk score validation.
- Policy version consistency.
- Configured rule weight validation.
- Rule identifier and name consistency.
- Duplicate risk factor prevention.
- Conflicting amount rule prevention.
- Risk score consistency validation.
- Mandatory human review decisions.
- Immutable policy decision results.

### Decision Rules

- LOW: Continue validation; remain PENDING.
- MEDIUM: Require human review.
- HIGH: Require human review.
- Invalid assessment: Stop processing.

Medium and high risk transactions are recommended
for PENDING_REVIEW status.

The fraud policy cannot approve or execute
fund transfers.

### Engine Integration

RiskScoringEngine delegates classification and
assessment consistency validation to RiskPolicy.

### Testing

- 65 risk policy unit tests.
- 45 existing risk engine regression tests.
- Classification boundary verification.
- Invalid assessment rejection.
- Custom configuration verification.
- Mandatory human review verification.

- [X] 7.9 Fraud assessment service

## 18. Fraud Assessment Service

### Module

- app/services/fraud_assessment_service.py

### Components

- FraudAssessmentService
- FraudAssessmentOutcome

### Implemented Features

- Centralized fraud assessment orchestration.
- Customer authorization and ownership validation.
- Transaction eligibility validation.
- Customer and transaction row-level locking.
- Source account balance locking.
- Duplicate assessment prevention.
- Existing assessment reuse.
- Risk context construction.
- Deterministic risk scoring.
- Risk policy validation.
- PostgreSQL assessment persistence.
- Atomic fraud assessment audit logging.
- Caller-controlled transaction support.
- Automatic rollback on standalone failure.

### Audit Event

- FRAUD_ASSESSMENT_CREATED

### Lock Order

Customer -> Transaction -> Source account

### Security Requirements

- Only PENDING transactions can be assessed.
- Multiple assessments require reconciliation.
- Policy version mismatches stop processing.
- Failed evaluations must not authorize transfers.
- Assessment and audit persistence are atomic.
- No direct account balance modification.
- No automatic transaction approval.

### Testing

- 37 fraud assessment integration tests.
- Risk classification verification.
- Authorization verification.
- Sequential duplicate prevention verification.
- Atomic rollback verification.
- Audit logging verification.
- Transaction boundary verification.

- [X] 7.10 Transfer workflow integration

## 19. Transfer Workflow Integration

### Modules

- app/workflows/transfer_workflow.py
- app/services/transfer_service.py

### Implemented Features

- Automatic fraud assessment during transfer initiation.
- Risk-based transaction routing.
- Mandatory human review record creation.
- Atomic transaction status updates.
- Idempotent transfer replay handling.
- Fraud assessment and review audit logging.
- Complete rollback on workflow failure.
- Account balance preservation during initiation.

### Transaction Routing

- LOW: PENDING
- MEDIUM: PENDING_REVIEW
- HIGH: PENDING_REVIEW

### Audit Events

- TRANSFER_INITIATED
- FRAUD_ASSESSMENT_CREATED
- TRANSFER_REVIEW_REQUIRED

### Pending Security Requirements

- Final execution authorization checks.
- Fraud assessment freshness validation.
- Human review authorization and decision enforcement.
- Concurrent workflow security testing.

### Testing

- 17 new workflow integration tests.
- Existing transaction regression verification.

- [X] 7.11 Fraud detection and security testing


## 20. Fraud Execution Security

The FraudExecutionGuard enforces mandatory fraud verification
before financial execution.

An APPROVED transaction cannot execute unless:

- Exactly one fraud assessment exists.
- The assessment matches the active fraud policy.
- Risk scores and classifications are valid.
- Risk factor weights match the configured rules.
- The fraud rule version matches the active version.
- Medium-risk and high-risk transactions have an approved review.
- The review references the correct fraud assessment.
- The reviewer is active and authorized.
- The reviewer is not the initiating customer.
- Review decision metadata and timestamps are valid.

Low-risk transactions must not contain conflicting review records.

Security validation runs inside the same database transaction
as financial execution.

Invalid fraud assessments or review decisions raise a conflict
exception before account balances are modified.

### 20.1 Timestamp Normalization

PostgreSQL timestamps are converted to UTC before strict
FraudAssessmentResponse schema validation.

Timezone-naive assessment timestamps are rejected.

### 20.2 Concurrent Assessment Protection

Customer and transaction row locking serializes cooperating
fraud assessment requests.

Repeated assessment requests reuse the existing assessment.

Duplicate persisted assessments block financial execution.

### 20.3 Security Testing

Security tests cover:

- Missing fraud assessments.
- Duplicate fraud assessments.
- Manipulated risk scores.
- Invalid risk classifications.
- Modified risk factor weights and names.
- Duplicate risk factors.
- Outdated fraud rule versions.
- Missing mandatory human reviews.
- Pending and rejected reviews.
- Unauthorized reviewers.
- Unauthorized transaction assessment.
- Valid low, medium and high-risk execution.
- Concurrent fraud assessment creation.

## 21. Current Limitations

- Fraud scoring uses deterministic rules, not a trained
  machine learning model.
- Risk thresholds are illustrative and are not calibrated
  using real banking fraud datasets.
- Fraud assessment freshness and execution-time risk
  recalculation are not yet implemented.
- Internally consistent assessment manipulation is not
  fully detectable through policy validation alone.
- Assessment uniqueness depends on cooperating application
  writers following the transaction locking protocol.
- Human review approval is currently exercised through
  internal integration test helpers.
- Production human review workflows will be implemented
  in Phase 10.
- Additional mandatory transaction guardrails will be
  implemented in Phase 8.
- No public transaction approval or execution endpoint
  is exposed.

## 22. Phase 7 Final Verification

Status: Completed after successful regression verification.

Verification requirements:

- Dependency consistency.
- Python syntax validation.
- Database migration consistency.
- Unit and API testing.
- PostgreSQL integration testing.
- Repeated concurrency testing.
- Complete regression testing.
- Code coverage review.

Final test results:

- Unit and API tests: 1096
- Integration tests: 618
- Total tests: 1714
- Failed tests: 0

The above counts must match the actual final test results.

