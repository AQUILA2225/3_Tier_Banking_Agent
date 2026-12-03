# Transaction and Fund Transfer Management

## 1. Objective

Implement secure simulated fund transfers using
FastAPI, SQLAlchemy and PostgreSQL.

The system must preserve financial consistency,
prevent duplicate transfers and enforce resource
authorization.

## 2. Scope

- Internal INR account transfers.
- Beneficiary-based transfers.
- Transaction creation and status tracking.
- Transfer validation.
- Idempotency.
- Atomic debit and credit.
- Transaction history.
- Transactional audit logging.
- Concurrent transfer testing.

Real banking networks and payment gateways
are outside Version 1 scope.

## 3. Architecture

REST API
    -> Authentication and authorization
    -> Transfer orchestration service
    -> Transfer validation
    -> Idempotency handling
    -> Authorization gates
    -> Transfer execution service
    -> SQLAlchemy repositories
    -> PostgreSQL

Fraud assessment, guardrails and human review
will be integrated in subsequent phases.

Until these gates are available, fund execution
is restricted to internal simulated testing.

## 4. Existing Database Models

- User
- Account
- Beneficiary
- Transaction
- AuditLog
- FraudAssessment
- Review

Reuse existing models and database constraints.

## 5. Business Rules

- Customer must be authenticated and active.
- Customer must have transfer:initiate permission.
- Source account must belong to the customer.
- Source account must be active.
- Beneficiary must belong to the customer.
- Beneficiary must be active.
- Destination account must exist and be active.
- Source and destination accounts must differ.
- Beneficiary transfers to own accounts are prohibited.
- Currency must be INR.
- Amount must be positive and finite.
- Amount must support at most two decimal places.
- Amount must fit NUMERIC(18,2).
- Source balance must be sufficient.
- Idempotency key must be a UUID.
- Customer identity must come from authentication.

## 6. Transaction States

- PENDING
- PENDING_REVIEW
- APPROVED
- REJECTED
- COMPLETED
- FAILED

Allowed transitions:

| Current State | Next State |
|---|---|
| PENDING | PENDING_REVIEW |
| PENDING | APPROVED |
| PENDING | REJECTED |
| PENDING | FAILED |
| PENDING_REVIEW | APPROVED |
| PENDING_REVIEW | REJECTED |
| APPROVED | COMPLETED |
| APPROVED | FAILED |

COMPLETED, REJECTED and FAILED are terminal.

State changes must be controlled by backend
services, not client requests or LLM outputs.

Approval requires the applicable authorization
gates to be satisfied.

## 7. Monetary Precision

Use Python Decimal and PostgreSQL NUMERIC(18,2).

Reject floating-point inputs, non-finite values,
negative amounts and excess decimal precision.

Do not silently round invalid transfer amounts.

Serialize monetary response values as strings.

## 8. Atomic Transfer Execution

The execution service must:

1. Lock and retrieve the transaction.
2. Verify its APPROVED status.
3. Verify the customer and beneficiary.
4. Lock source and destination account rows.
5. Revalidate account status and ownership.
6. Verify sufficient source balance.
7. Verify destination balance capacity.
8. Debit the source account.
9. Credit the destination account.
10. Mark the transaction COMPLETED.
11. Insert the financial audit record.
12. Commit the database transaction.

Debit, credit, completion status and audit
insertion must succeed or fail together.

On execution failure, roll back financial changes.

Record a FAILED status in a separate controlled
transaction only when the failure is definitive.

Transient database errors and uncertain commit
outcomes must not trigger an unconditional retry
or an incorrect FAILED status.

## 9. Concurrency Control

- Use PostgreSQL row-level locks.
- Lock account rows in deterministic ID order.
- Recheck balances after acquiring locks.
- Prevent concurrent execution of one transaction.
- Handle deadlocks and transient database errors.
- Test with independent database connections.

## 10. Idempotency

Idempotency keys are scoped to the initiating user.

Same key and same normalized request:
Return the existing transaction.

Same key and different request:
Return HTTP 409 Conflict.

Completed transactions must never execute twice.

Use the existing database uniqueness constraint
as the final duplicate prevention mechanism.

## 11. REST API Design

| Method | Endpoint | Permission |
|---|---|---|
| POST | /api/v1/transactions/transfer | transfer:initiate |
| GET | /api/v1/transactions | transaction:read |
| GET | /api/v1/transactions/{transaction_id} | transaction:read |

Transfer requests contain:

- source_account_id
- beneficiary_id
- amount
- idempotency_key
- description

Destination account and initiating user are
resolved by the backend.

POST records a transfer intent. Public execution
must not bypass incomplete authorization gates.

Transaction history must be customer-scoped,
paginated and deterministically ordered.

Foreign transaction IDs return HTTP 404.

## 12. Security Requirements

- JWT authentication.
- Role-based permissions.
- Resource ownership enforcement.
- Trusted-origin checks for mutations.
- Request validation.
- Sensitive response cache protection.
- Sanitized error responses.
- Request correlation IDs.
- Transactional audit logging.
- No direct client balance modifications.
- No direct LLM balance modifications.

## 13. Testing Requirements

- Valid transfer execution.
- Invalid amount rejection.
- Insufficient balance rejection.
- Inactive account rejection.
- Invalid beneficiary rejection.
- Cross-customer access prevention.
- Duplicate transfer prevention.
- Idempotency conflict detection.
- Invalid state transition rejection.
- Repeated execution prevention.
- Concurrent transfer testing.
- Debit and credit rollback.
- Audit failure rollback.
- Combined balance preservation.
- API authorization testing.

## 14. Future Integration

Phase 7: Fraud detection and risk scoring.
Phase 8: Guardrails and transaction policies.
Phase 9: AI agent and tool integration.
Phase 10: Human-in-the-loop approval workflow.

The LLM may propose a transfer but cannot
authorize or directly execute financial changes.

## 15. Version 1 Technology Stack

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy
- Psycopg
- Pydantic
- Alembic
- Pytest

Django is excluded from Version 1.

## 16. Transaction Schemas

### Module

- app/schemas/transaction.py

### Implemented Schemas

- TransferRequest
- TransactionResponse
- TransactionListResponse

### Monetary Validation

- Python Decimal for exact monetary values.
- Minimum amount: INR 0.01.
- Maximum amount: INR 9999999999999999.99.
- Maximum two decimal places.
- Floating-point and non-finite values rejected.
- No silent rounding of invalid amounts.
- Monetary responses serialized as strings.

### Security

- Unexpected request fields rejected.
- Empty UUIDs rejected.
- Internal transaction fields excluded.
- Immutable request and response schemas.
- Description validation.

### Pagination

- Maximum 100 transactions per page.
- Total, limit and offset validation.
- Consistent transaction count validation.

### Testing

- 82 transaction schema unit tests.

## 17. Transaction State Machine

### Module

- app/workflows/transaction_states.py

### Implemented Components

- TERMINAL_STATES
- ALLOWED_TRANSITIONS
- InvalidTransactionTransition
- TransactionStateMachine

### Supported Methods

- normalize_status()
- is_terminal()
- get_allowed_transitions()
- can_transition()
- validate_transition()
- can_execute()

### Security Rules

- Only predefined state transitions are permitted.
- Terminal states cannot be changed.
- Same-state transitions are rejected.
- Invalid transitions return HTTP 409.
- Unknown status values are rejected.
- Transition configuration is immutable.
- Only APPROVED transactions are eligible for execution.

State eligibility does not replace fraud assessment,
guardrails or human authorization.

### Testing

- 74 state machine unit tests.
- All 36 possible state combinations covered.
- 8 valid transitions.
- 28 invalid transitions.

### Responsibilities

The state machine validates transitions without
modifying database records or account balances.

Future services must enforce state transitions
inside controlled database transactions.

## 18. Transaction Repository

### Module

- app/repositories/transaction_repository.py

### Implemented Methods

- create()
- get_by_id()
- get_by_id_and_user_id()
- get_by_idempotency_key()
- list_by_user_id()
- count_by_user_id()
- update_status()

### Database Access Rules

- New transactions start in PENDING state.
- Transaction currency is INR.
- Customer queries enforce resource ownership.
- Idempotency lookup is scoped to the customer.
- Transaction history supports pagination.
- Maximum page size is 100 records.
- Records are ordered by created_at and ID descending.
- Status updates acquire row-level locks.
- State transitions use TransactionStateMachine.
- FAILED transactions require a failure code.

### Transaction Management

The repository uses flush() without committing.

The service layer controls transaction boundaries,
authorization, financial operations and audit logging.

The repository does not modify account balances.

### Testing

- 36 PostgreSQL integration tests.
- Ownership-aware retrieval.
- Idempotency uniqueness.
- Pagination and deterministic ordering.
- Controlled state transitions.
- Balance preservation.
- Database rollback verification.

## 19. Transfer Validation Service

### Module

- app/services/transfer_validation_service.py

### Implemented Components

- ValidatedTransfer
- TransferValidationService

### Business Rules

- Active customer validation.
- Customer role enforcement.
- Source account ownership validation.
- Beneficiary ownership and status validation.
- Source and destination account status validation.
- Self-transfer prevention.
- INR currency enforcement.
- Insufficient balance prevention.
- Destination balance overflow prevention.

### Validation Modes

- Preliminary validation without row locks.
- Execution-time validation with row locks.

### Concurrency Requirements

- Active database transaction required.
- Customer and beneficiary row locking.
- Deterministic account lock ordering.
- Locks retained until transaction completion.
- Cross-service lock ordering must be reviewed
  before implementing atomic execution.

### Financial Safety

Validation does not modify account balances,
create transactions or commit database changes.

### Testing

- 31 integration tests.
- Business rule validation.
- Monetary boundary validation.
- Balance preservation.
- Transaction boundary verification.
- Deterministic lock ordering verification.

## 20. Transfer Idempotency Service

### Module

- app/services/transfer_idempotency_service.py

### Implemented Components

- IdempotencyResult
- IdempotencyConflictException
- TransferIdempotencyService

### Idempotency Rules

- Idempotency keys are scoped to customers.
- Same key and normalized payload return the
  existing transaction.
- Same key and different payload return HTTP 409.
- Different keys represent independent intents.
- Existing requests are resolved before mutable
  account and beneficiary validation.
- Customer authorization is required for retries.

### Database Safety

- Customer row locking serializes initiation.
- Database uniqueness prevents duplicate records.
- Savepoints support duplicate insertion recovery.
- Unrelated integrity errors are propagated.
- The caller controls transaction commits.

### Financial Safety

The service creates PENDING transactions only.
It does not approve transactions or modify balances.

### Testing

- 30 PostgreSQL integration tests.
- Request replay and payload normalization.
- Conflicting payload detection.
- Customer isolation.
- Database uniqueness conflict recovery.
- Transaction rollback and balance preservation.

## 21. Atomic Fund Transfer Execution

### Module

- app/services/transfer_execution_service.py

### Implemented Component

- TransferExecutionService
- execute_approved()

### Execution Workflow

1. Lock and validate the initiating customer.
2. Lock the customer-owned transaction.
3. Verify transaction state eligibility.
4. Reconstruct the persisted transfer request.
5. Lock and revalidate financial resources.
6. Debit the source account.
7. Credit the destination account.
8. Update transaction status to COMPLETED.
9. Record the transactional audit event.
10. Commit all changes atomically.

### Lock Ordering

- Customer.
- Transaction.
- Accounts in ascending UUID order.
- Beneficiary.

### Financial Safety

- Exact Decimal arithmetic.
- Execution-time balance validation.
- Destination balance capacity validation.
- Duplicate execution prevention.
- Combined balance preservation.
- Transactional audit logging.
- Automatic rollback on execution failure.

### Security Boundary

The execution service is an internal component.

Public execution must remain disabled until
fraud assessment, guardrails and human review
authorization are integrated.

### Testing

- 26 PostgreSQL integration tests.
- Successful transfer execution.
- Exact monetary calculations.
- Duplicate execution prevention.
- Authorization and state validation.
- Execution-time business validation.
- Audit logging and atomic rollback.
- Deterministic lock ordering.

## 22. Transfer Orchestration Service

### Module

- app/services/transfer_service.py

### Implemented Component

- TransferService

### Implemented Methods

- initiate_transfer()
- _execute_approved_transfer()
- _mark_execution_failed()
- _record_audit()
- _require_clean_session()

### Transfer Initiation

- Customer authorization.
- Idempotent transaction creation.
- Financial business rule validation.
- PENDING transaction persistence.
- Transactional initiation audit logging.
- Duplicate request replay.

### Execution Orchestration

- Delegates financial execution to
  TransferExecutionService.
- Revalidates known financial failures.
- Records controlled FAILED transitions.
- Preserves atomic transaction boundaries.
- Does not automatically retry database errors.

### Audit Events

- TRANSFER_INITIATED
- TRANSFER_COMPLETED
- TRANSFER_FAILED

### Security Boundary

Public transfer initiation creates PENDING
transactions only.

Financial execution remains internal until
fraud detection, guardrails and human review
authorization are integrated.

### Testing

- 23 PostgreSQL integration tests.
- Transfer initiation and idempotency.
- Transactional audit logging.
- Internal execution orchestration.
- Controlled failure handling.
- Rollback and transaction boundary verification.

## 23. Transaction History and Status Service

### Module

- app/services/transaction_history_service.py

### Implemented Component

- TransactionHistoryService

### Implemented Methods

- list_transactions()
- get_transaction()

### Business Rules

- Customer-specific transaction history.
- Transaction ownership enforcement.
- Latest transaction status retrieval.
- Foreign and missing transactions return HTTP 404.
- Default page size of 20.
- Maximum page size of 100.
- Deterministic timestamp and UUID ordering.

### Database Consistency

- Single-statement pagination.
- Consistent transaction count and page snapshot.
- LEFT JOIN preserves totals for empty pages.
- No financial resource locking required.

### Security

- Active customer validation.
- Customer role enforcement.
- Internal transaction fields excluded.
- No account balance modifications.

### Testing

- 37 PostgreSQL integration tests.
- Transaction history and ownership.
- Pagination and boundary validation.
- Transaction status tracking.
- Customer authorization.
- Query consistency and financial safety.

## 24. Transaction and Transfer REST APIs

### Module

- app/api/v1/endpoints/transactions.py

### Implemented Endpoints

- POST /api/v1/transactions/transfer
- GET /api/v1/transactions
- GET /api/v1/transactions/{transaction_id}

### Security Controls

- JWT authentication.
- Permission-based authorization.
- Trusted-origin and CSRF protection.
- Customer-specific resource access.
- Sensitive response cache prevention.
- Safe request validation errors.
- Request ID correlation.

### Execution Boundary

Public initiation creates PENDING transactions.
Financial execution and approval remain internal.

### Testing

- 46 API tests.
- Request validation.
- Authentication and authorization.
- Idempotency response handling.
- Pagination.
- CSRF protection.
- Response security.

## 25. Concurrent Transfer and Rollback Testing

### Test Module

- tests/integration/test_concurrent_transfers.py

### Testing Architecture

- Independent SQLAlchemy sessions.
- Independent PostgreSQL connections.
- ThreadPoolExecutor worker threads.
- Barrier-based worker synchronization.
- Real database commits and rollbacks.
- PostgreSQL backend PID verification.
- Bounded lock and statement waits.
- Scoped test data cleanup.

### Verified Scenarios

- Concurrent identical transfer requests.
- Conflicting idempotency requests.
- Concurrent duplicate transaction execution.
- Concurrent insufficient balance protection.
- Concurrent valid transfers.
- Opposite-direction transfers.
- Atomic rollback after audit failure.
- Concurrent retry after confirmed rollback.

### Financial Integrity

- Duplicate debit prevention.
- Negative balance prevention.
- Combined balance conservation.
- Transaction status consistency.
- Duplicate audit prevention.

### Database Safety

- Isolated PostgreSQL test database.
- Explicit database and user verification.
- No development database modifications.
- No shared table truncation.

### Testing

- 8 concurrent transfer and rollback tests.
- Five repeated test runs.

## 26. Full Integration and Authorization Testing

### Test Module

- tests/integration/test_transaction_api_integration.py

### Testing Architecture

- FastAPI TestClient.
- Real JWT authentication.
- Real permission dependencies.
- Real transaction services and repositories.
- Isolated PostgreSQL test database.
- Independent authentication and business sessions.
- Savepoint-based test isolation.

### Verified Scenarios

- Transfer initiation and audit persistence.
- Idempotency and conflicting requests.
- Financial business rule validation.
- Customer-specific transaction history.
- Transaction pagination and status tracking.
- Cross-customer access prevention.
- Invalid and expired JWT rejection.
- Inactive and disabled customer protection.
- Reviewer and administrator restrictions.
- CSRF and trusted-origin enforcement.
- Sensitive request and response protection.
- Public approval and execution prevention.

### Testing

- 51 PostgreSQL API integration tests.
- No mocked banking business services.
- No production database modifications.

## 27. Phase 6 Final Verification

### Phase

Transaction and Fund Transfer Management

### Implemented Components

- Transaction request and response schemas.
- Exact decimal monetary validation.
- Transaction state machine.
- Transaction repository.
- Transfer validation service.
- Transfer idempotency service.
- Atomic transfer execution service.
- Transfer orchestration service.
- Transaction history and status service.
- Secure transaction REST APIs.

### Financial Integrity

- Atomic debit and credit operations.
- Deterministic account lock ordering.
- Duplicate transaction prevention.
- Duplicate execution prevention.
- Insufficient balance protection.
- Destination balance capacity validation.
- Transaction rollback protection.
- Transactional audit logging.

### Security Controls

- JWT authentication.
- Role-based permission enforcement.
- Customer ownership validation.
- CSRF and trusted-origin protection.
- Sensitive request validation.
- Sensitive response cache prevention.
- Request ID correlation.

### Automated Testing

- Previous baseline: 641 tests.
- New Phase 6 tests: 444.
- Unit and API tests: 627.
- PostgreSQL integration tests: 458.
- Total automated tests: 1085.

### Execution Boundary

Public transfer initiation creates PENDING
transactions without modifying account balances.

Internal execution has been implemented and tested.

Public financial execution remains disabled until
fraud detection, guardrails and required human
authorization are integrated.

### Phase Status

COMPLETED