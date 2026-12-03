## Account and Beneficiary APIs

Base URL: /api/v1

### Authentication

All banking endpoints require a valid JWT access
token in the Authorization header.

Authorization: Bearer <access_token>

### Account Endpoints

| Method | Endpoint | Permission |
|---|---|---|
| GET | /accounts | account:read |
| GET | /accounts/{account_id} | account:read |
| GET | /accounts/{account_id}/balance | account:read |

### Beneficiary Endpoints

| Method | Endpoint | Permission |
|---|---|---|
| POST | /beneficiaries | beneficiary:manage |
| GET | /beneficiaries | beneficiary:read |
| GET | /beneficiaries/{beneficiary_id} | beneficiary:read |
| PATCH | /beneficiaries/{beneficiary_id} | beneficiary:manage |
| DELETE | /beneficiaries/{beneficiary_id} | beneficiary:manage |

### Mutation Headers

Beneficiary POST, PATCH and DELETE require:

- Authorization: Bearer <access_token>
- Origin: <configured-trusted-origin>
- X-CSRF-Protection: 1

### Create Beneficiary Request

{
    "account_number": "100000000002",
    "nickname": "Family Account"
}

### Update Beneficiary Request

{
    "nickname": "Updated Recipient"
}

### Response Status Codes

- 200: Successful retrieval or update.
- 201: Beneficiary creation or reactivation.
- 204: Successful soft deletion.
- 400: Invalid recipient or business rule violation.
- 401: Missing or invalid authentication.
- 403: Insufficient permissions or CSRF rejection.
- 404: Resource not found or not owned.
- 409: Duplicate active beneficiary.
- 422: Request validation failure.
- 500: Unexpected internal server error.

### Security

Customer identity is derived from the access token.
Recipient account numbers are masked.
Sensitive responses use no-store cache protection.
Mutation audit records contain request correlation IDs.

## Transaction APIs

Base path: /api/v1/transactions

### POST /transfer

Initiates an idempotent fund transfer request.

Permission: transfer:initiate

Required headers:

- Authorization: Bearer <access_token>
- Origin: http://localhost:5173
- X-CSRF-Protection: 1
- Content-Type: application/json

Request body:

```json
{
  "source_account_id": "<account_uuid>",
  "beneficiary_id": "<beneficiary_uuid>",
  "amount": "5000.00",
  "idempotency_key": "<unique_uuid>",
  "description": "Fund transfer"
}
```

Response codes:

- 201: New transfer created.
- 200: Existing idempotent transfer returned.
- 400: Financial business rule violation.
- 401: Authentication required.
- 403: Permission or trusted-origin violation.
- 404: Required resource not found.
- 409: Idempotency conflict.
- 422: Invalid transfer request.

New transfers remain in PENDING status.
No account balances are modified during initiation.

### GET /transactions

Retrieves customer-owned transaction history.

Permission: transaction:read

Query parameters:

- limit: Default 20, minimum 1, maximum 100.
- offset: Default 0, minimum 0, maximum 2147483647.

Response: TransactionListResponse.

### GET /transactions/{transaction_id}

Retrieves customer-owned transaction details
and the latest transaction status.

Permission: transaction:read

Missing and foreign transactions return HTTP 404.

### Security

- JWT authentication.
- Role-based permission enforcement.
- Customer ownership validation.
- CSRF and trusted-origin protection.
- Request ID correlation.
- Sensitive response cache prevention.
- Generic transaction validation errors.
- No public approval or execution endpoints.