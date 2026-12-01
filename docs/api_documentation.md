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