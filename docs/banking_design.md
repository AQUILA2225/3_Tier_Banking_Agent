# Banking Account and Beneficiary Management

## Objective

Implement secure account retrieval, balance retrieval
and beneficiary management for authenticated customers.

## Technologies

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy
- Pydantic
- JWT
- RBAC
- Decimal
- Pytest

## Architecture

API Endpoint
    -> Authentication
    -> Permission Validation
    -> Service Layer
    -> Resource Ownership Validation
    -> Repository Layer
    -> PostgreSQL

## Database Tables

- users
- accounts
- beneficiaries

Existing Phase 3 database models will be reused.

## Account Management

### Supported Account Types

- SAVINGS
- CURRENT

### Supported Account Statuses

- ACTIVE
- FROZEN
- CLOSED

### Business Rules

- Customers can access only their own accounts.
- Account balances are read-only in Phase 5.
- Monetary values use Decimal.
- Supported currency is INR.
- Customers cannot directly modify balances.
- Account provisioning is controlled.
- Frozen and closed accounts cannot participate
  in future fund transfers.

## Beneficiary Management

### Business Rules

- Customers can add existing active recipient accounts.
- Customers cannot add their own accounts.
- Duplicate active beneficiaries are rejected.
- Inactive beneficiaries may be reactivated.
- Customers can modify only their own beneficiaries.
- Beneficiary removal uses soft deletion.
- Recipient account numbers are masked in responses.
- Beneficiary operations do not modify balances.

## API Endpoints

### Accounts

- GET /api/v1/accounts
- GET /api/v1/accounts/{account_id}
- GET /api/v1/accounts/{account_id}/balance

### Beneficiaries

- POST /api/v1/beneficiaries
- GET /api/v1/beneficiaries
- GET /api/v1/beneficiaries/{beneficiary_id}
- PATCH /api/v1/beneficiaries/{beneficiary_id}
- DELETE /api/v1/beneficiaries/{beneficiary_id}

## Required Permissions

- ACCOUNT_READ
- BENEFICIARY_READ
- BENEFICIARY_MANAGE

## Security Requirements

- JWT authentication.
- Role-based access control.
- Resource ownership validation.
- Server-derived authenticated user identity.
- Protection against IDOR and BOLA.
- Request validation.
- Sensitive data masking.
- Database transaction isolation.
- Database uniqueness constraints.
- Safe error responses.
- Audit logging for beneficiary mutations.

## Transaction Management

Authentication database reads must not interfere
with service-owned database transactions.

Authentication session isolation will be addressed
before implementing banking write operations.

## Testing Strategy

- Schema validation unit tests.
- Repository integration tests.
- Service integration tests.
- Account API tests.
- Beneficiary API tests.
- Cross-customer access rejection tests.
- Duplicate beneficiary tests.
- Beneficiary reactivation tests.
- Transaction rollback tests.
- Concurrent operation tests.
- Authentication regression tests.

## Scope Limitations

Phase 5 does not implement:

- Fund transfers.
- Deposits or withdrawals.
- Real banking integrations.
- Fraud risk scoring.
- AI banking agent integration.
- Human review workflows.

This is a simulated banking application.

## Authentication Database Session Isolation

### Modules

- app/db/session.py
- app/api/deps.py

### Session Dependencies

- get_db(): Business operation database session.
- get_auth_db(): Authentication user lookup session.

### Implemented Features

- Independent authentication and business sessions.
- Separate SQLAlchemy transaction states.
- Authentication session cleanup.
- Rollback on authentication session exceptions.
- Existing JWT and RBAC behavior preserved.
- Compatibility with service-owned transactions.

### Automated Tests

- 6 authentication session lifecycle unit tests.
- 4 PostgreSQL session isolation integration tests.

### Security Requirements

Authentication sessions are used only for user lookup.

Banking services must not modify ORM user objects
loaded through the authentication session.

Sensitive banking write operations must independently
validate relevant user and resource state within
their business transactions.

### Limitations

Independent sessions may require multiple database
connections during a single request.

Database connection pool capacity must be reviewed
before production deployment.

## Banking Account Schemas

### Module

- app/schemas/account.py

### Implemented Schemas

- AccountBaseResponse
- AccountResponse
- AccountBalanceResponse
- AccountListResponse

### Reusable Field Types

- MoneyAmount
- AccountNumber
- CurrencyCode

### Validation Rules

- Non-negative monetary values.
- Maximum monetary precision of 18 digits.
- Maximum of two decimal places.
- Decimal normalization to two decimal places.
- Floating-point and boolean balance rejection.
- Non-finite monetary value rejection.
- Numeric account numbers up to 20 characters.
- INR currency validation.
- Account type and status enum validation.
- UUID account identifiers.

### Security Features

- Explicit response field allowlisting.
- Internal user relationship exclusion.
- Immutable response fields.
- Immutable account collections.
- Decimal-preserving JSON serialization.

### Testing

- 40 account schema unit tests.

## Account Repository

### Module

- app/repositories/account_repository.py

### Repository Methods

- get_by_id()
- get_by_account_number()
- list_by_user_id()
- get_by_id_and_user_id()
- exists_by_account_number()

### Implemented Features

- UUID-based account retrieval.
- Account number-based retrieval.
- Customer-specific account listing.
- Ownership-aware account queries.
- Account number existence checking.
- Deterministic account ordering.
- Optional PostgreSQL row-level locking.
- ORM attribute refresh.

### Transaction Management

The repository does not commit, roll back or close
database sessions.

Transaction boundaries are managed by the service
layer.

### Security Requirements

Customer-facing account retrieval must use
ownership-aware repository methods.

Unrestricted account lookups are reserved for
trusted internal service operations.

Account ownership must be derived from the
authenticated customer identity.

### Testing

- 17 PostgreSQL repository integration tests.
- Account retrieval and missing record tests.
- Customer ownership isolation tests.
- Account listing and ordering tests.
- Row-locking query execution tests.
- Account number existence tests.

Concurrent row-locking behavior will be tested
during future transaction implementation.

## Account Service

### Module

- app/services/account_service.py

### Service Methods

- list_accounts()
- get_account()
- get_balance()
- _get_owned_account()

### Implemented Features

- Customer-specific account listing.
- Individual account retrieval.
- Account balance retrieval.
- Centralized resource ownership validation.
- Pydantic response serialization.
- Explicit transaction boundaries.
- Automatic rollback on exceptions.

### Security Rules

- Customers can retrieve only their own accounts.
- Missing and foreign accounts return identical
  404 error responses.
- Account balances remain read-only.
- Internal ORM fields are excluded from responses.
- Active, frozen and closed accounts are visible
  to their respective owners.
- API endpoints must derive the user ID from
  the authenticated customer identity.

### Transaction Management

Public service methods manage their own transactions.

Services require a database session without an
existing active transaction.

Authentication and business sessions remain separate.

### Testing

- 13 PostgreSQL service integration tests.
- Account listing and retrieval tests.
- Balance retrieval tests.
- Cross-customer access rejection tests.
- Secure serialization tests.
- Transaction cleanup tests.
- Balance preservation tests.

## Account REST API Endpoints

### Module

- app/api/v1/endpoints/accounts.py

### Endpoints

- GET /api/v1/accounts
- GET /api/v1/accounts/{account_id}
- GET /api/v1/accounts/{account_id}/balance

### Implemented Features

- JWT authentication.
- ACCOUNT_READ permission enforcement.
- Authenticated customer identity extraction.
- Customer-specific account retrieval.
- Resource ownership validation through services.
- UUID path parameter validation.
- Pydantic response serialization.
- Decimal-preserving balance responses.
- Cache protection for successful and error responses.
- Swagger UI documentation.

### Security Rules

- Customer identity is derived from authentication.
- Reviewers and administrators cannot access
  customer account endpoints.
- Missing and foreign accounts return HTTP 404.
- Account responses must not be cached.
- Internal exception details must not be exposed.
- Account balances remain read-only.

### Testing

- 21 account API tests.
- Authentication and permission enforcement.
- UUID validation.
- Service error response handling.
- Customer identity manipulation protection.
- Response cache protection.

Full API-to-database integration testing is
scheduled for Step 5.11.

## Beneficiary Pydantic Schemas

### Module

- app/schemas/beneficiary.py

### Implemented Schemas

- BeneficiaryRequest
- BeneficiaryCreateRequest
- BeneficiaryUpdateRequest
- BeneficiaryResponse
- BeneficiaryListResponse

### Implemented Features

- Recipient account number validation.
- Nickname normalization and validation.
- Nickname-only update requests.
- Unexpected request field rejection.
- Account number masking.
- Immutable request and response schemas.
- Explicit response field allowlisting.

### Security Rules

- Ownership and activation status are controlled
  by the backend.
- Full recipient account numbers are not returned.
- Recipient balances and personal information
  are excluded.
- Account numbers of four or fewer digits are
  completely masked.
- Longer account numbers expose only the last
  four digits.

### Testing

- 53 beneficiary schema unit tests.

### Pending Business Rules

- Recipient account existence validation.
- Recipient account status validation.
- Self-beneficiary prevention.
- Duplicate beneficiary prevention.
- Beneficiary ownership enforcement.
- Beneficiary reactivation and soft deletion.

## Beneficiary Repository

### Module

- app/repositories/beneficiary_repository.py

### Repository Methods

- create()
- get_by_id_and_user_id()
- get_by_user_and_account()
- list_active_by_user_id()
- update_nickname()
- deactivate()
- reactivate()

### Implemented Features

- Beneficiary creation.
- Ownership-aware retrieval.
- Active beneficiary listing.
- Active and inactive duplicate lookup.
- Nickname updates.
- Soft deletion and reactivation.
- Optional row-level locking.
- Deterministic result ordering.

### Transaction Management

The repository flushes database changes but does
not commit, roll back or close sessions.

Transaction boundaries are managed by services.

### Security Rules

- Customer-facing retrieval must enforce ownership.
- Inactive beneficiaries are hidden by default.
- Mutation methods require authorized ORM objects.
- Beneficiary operations must not modify balances.
- Reactivation preserves the original record ID.
- Database uniqueness prevents duplicate user
  and recipient account combinations.

### Testing

- 19 PostgreSQL repository integration tests.
- Ownership isolation.
- Active and inactive record retrieval.
- Duplicate constraint enforcement.
- Nickname updates and soft deletion.
- Reactivation and balance preservation.

Business validation and audit logging will be
implemented in the beneficiary service.

## Beneficiary Service

### Module

- app/services/beneficiary_service.py

### Service Methods

- create_beneficiary()
- list_beneficiaries()
- get_beneficiary()
- update_beneficiary()
- delete_beneficiary()

### Business Rules

- Recipient account must exist and be active.
- Customers cannot add their own accounts.
- Active duplicates return a conflict error.
- Inactive beneficiaries are reactivated.
- Foreign and missing beneficiaries return 404.
- Only active beneficiaries are listed.
- Nickname updates preserve recipient identity.
- Deletion uses soft deletion.
- Beneficiary operations preserve account balances.

### Security Features

- Ownership-aware retrieval.
- Recipient account number masking.
- Explicit response construction.
- Row-level locking during mutations.
- Database uniqueness enforcement.
- Transactional audit logging.

### Audit Events

- BENEFICIARY_CREATED
- BENEFICIARY_UPDATED
- BENEFICIARY_DEACTIVATED
- BENEFICIARY_REACTIVATED

Audit records and beneficiary mutations are
committed atomically.

### Testing

- 26 PostgreSQL service integration tests.

### Remaining Limitations

- Concurrent transaction behavior requires testing.
- Beneficiary listing uses individual account lookups.
- API authentication and permissions are integrated
  in Step 5.10.

  ## Beneficiary REST API

### Module

- app/api/v1/endpoints/beneficiaries.py

### Endpoints

- POST /api/v1/beneficiaries
- GET /api/v1/beneficiaries
- GET /api/v1/beneficiaries/{beneficiary_id}
- PATCH /api/v1/beneficiaries/{beneficiary_id}
- DELETE /api/v1/beneficiaries/{beneficiary_id}

### Security Features

- JWT authentication.
- BENEFICIARY_READ permission.
- BENEFICIARY_MANAGE permission.
- Authenticated customer identity extraction.
- Trusted-origin and CSRF checks for mutations.
- UUID path validation.
- Sensitive validation error protection.
- Masked beneficiary responses.
- Cache protection.
- Request correlation for transactional audit logs.

### Lifecycle

POST creates or reactivates a beneficiary.
PATCH updates only the nickname.
DELETE performs soft deletion and returns 204.

### Testing

- 36 beneficiary API tests.
- 98 beneficiary schema, repository and service tests.
- Full API-to-database testing remains scheduled
  for Step 5.11.

  ## Banking API Integration and Authorization Testing

### Test Module

- tests/integration/test_banking_api.py

### Integration Scope

- FastAPI REST endpoints.
- JWT authentication.
- Role-based access control.
- Account and beneficiary services.
- SQLAlchemy repositories.
- PostgreSQL persistence.
- Transactional audit logging.

### Verified Scenarios

- Customer-specific account retrieval.
- Cross-customer account access prevention.
- Beneficiary creation and retrieval.
- Duplicate beneficiary prevention.
- Invalid recipient rejection.
- Beneficiary nickname updates.
- Soft deletion and reactivation.
- Cross-customer beneficiary access prevention.
- Missing and invalid access token rejection.
- Disabled customer rejection.
- Reviewer and administrator permission enforcement.
- CSRF protection.
- Audit request correlation.
- Account balance preservation.

### Test Isolation

Tests use the isolated PostgreSQL test database.

Database dependencies are redirected to the test
connection. Business services and repositories
are not mocked.

Business sessions use savepoints.
Authentication sessions use rollback_only mode
for read-only authentication on the shared
test connection.

The outer test transaction rolls back test data.

### Testing

- 33 banking API integration tests.

### Remaining Limitations

- Independent concurrent database connections
  are not tested by this suite.
- Browser-based frontend testing remains pending.
- Production load testing remains pending.

## Phase 5 Completion Summary

### Phase

Account and Beneficiary Management

### Completed Components

- Authentication database session isolation.
- Account request and response schemas.
- Account repository and service.
- Account REST API endpoints.
- Beneficiary request and response schemas.
- Beneficiary repository and service.
- Beneficiary REST API endpoints.
- Integration and authorization testing.

### Security Controls

- JWT authentication and RBAC.
- Resource ownership enforcement.
- Cross-customer access prevention.
- Recipient account validation.
- Self-beneficiary and duplicate prevention.
- Account number masking.
- Trusted-origin and CSRF protection.
- Sensitive error response protection.
- Transactional audit logging.

### Beneficiary Lifecycle

- Create.
- Retrieve.
- Update nickname.
- Soft delete.
- Reactivate.

Reactivation preserves the original beneficiary ID.

### Final Verification

- Unit and API tests: 425
- PostgreSQL integration tests: 216
- Total automated tests: 641
- Tests added during Phase 5: 268

### Remaining Limitations

- Concurrent database transaction testing.
- Beneficiary listing query optimization.
- Beneficiary pagination and rate limiting.
- Browser-based frontend testing.
- Production load and security testing.

### Scope

Account operations remain read-only.
Beneficiary operations do not modify balances.
Fund transfers will be implemented in Phase 6.