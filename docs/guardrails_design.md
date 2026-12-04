# Guardrails Architecture and Safety Policy

## 1. Overview

The banking agent uses multiple independent security
layers to protect customer information and prevent
unauthorized financial operations.

Guardrails AI supports AI input and output validation.

Deterministic Python policies enforce mandatory
banking security and transaction authorization.

The application uses simulated banking operations.

## 2. Objectives

- Validate customer input.
- Detect prompt injection attempts.
- Protect sensitive customer information.
- Restrict the agent to supported banking operations.
- Validate AI-generated tool arguments.
- Prevent unauthorized account access.
- Require explicit transaction confirmation.
- Enforce fraud detection and human review.
- Validate generated responses.
- Maintain security audit records.
- Fail closed when mandatory security checks fail.

## 3. Technology Stack

- Python
- FastAPI
- Guardrails AI
- Pydantic
- SQLAlchemy
- PostgreSQL
- Pytest
- Gemini LLM - Phase 9
- LangChain - Phase 9
- React - Phase 11

## 4. Security Architecture

### 4.1 Input Guardrails

Input guardrails validate customer messages before
sending them to the language model.

Responsibilities:

- Input type validation.
- Empty input detection.
- Input length restrictions.
- Unsupported input detection.
- Prompt injection detection.
- Sensitive information detection.

### 4.2 Prompt Injection Protection

User messages and external content are treated
as untrusted data.

User instructions cannot override application
security policies.

Prompt injection detection is a supporting security
control and cannot guarantee detection of every attack.

Backend authorization remains mandatory regardless
of the prompt injection detection result.

### 4.3 Sensitive Information Protection

The application must protect:

- Passwords.
- Access tokens.
- Refresh tokens.
- API keys.
- Database credentials.
- Private customer information.
- Unauthorized account information.

Sensitive information must not be unnecessarily
included in LLM prompts, responses or audit logs.

Account identifiers should be masked where appropriate.

Authorized customers may access their own financial
information through controlled banking services.

### 4.4 Tool Argument Validation

AI-generated tool arguments are untrusted.

Every banking tool must have:

- An explicitly registered tool name.
- A strict argument schema.
- Required permission checks.
- Customer ownership validation.
- Controlled backend execution.

The authenticated customer identity must come from
the backend authentication context.

The language model cannot supply or override
the authenticated customer identity.

### 4.5 Transaction Safety Policy

Financial operations require deterministic
backend validation.

Mandatory checks include:

- Authenticated customer identity.
- Required permissions.
- Account ownership.
- Account status.
- Beneficiary validity.
- Transaction amount validity.
- Available balance.
- Currency restrictions.
- Explicit customer confirmation.
- Fraud assessment validity.
- Mandatory human review approval.
- Transaction state eligibility.
- Duplicate execution prevention.

### 4.6 Output Guardrails

Generated responses must be validated before
being returned to the customer.

Output guardrails must prevent:

- Unauthorized sensitive information disclosure.
- Unsupported financial claims.
- Fabricated account information.
- Fabricated transaction identifiers.
- Incorrect transaction completion claims.
- Internal application error disclosure.

Financial facts must originate from trusted
backend service results.

Output validation must not be treated as
financial transaction authorization.

## 5. Trust Boundaries

### 5.1 Language Model

The language model is permitted to:

- Understand customer requests.
- Identify supported banking intentions.
- Propose approved tool calls.
- Explain trusted backend results.

The language model is not permitted to:

- Approve transactions.
- Directly modify account balances.
- Execute arbitrary SQL.
- Execute arbitrary Python code.
- Override customer permissions.
- Bypass fraud detection.
- Approve human review decisions.
- Access unrestricted database records.
- Generate trusted confirmation evidence.

### 5.2 Backend Services

Backend services are responsible for:

- Authentication.
- Authorization.
- Ownership validation.
- Transaction confirmation verification.
- Fraud assessment.
- Human review enforcement.
- Financial validation.
- Atomic transaction execution.
- Audit logging.

### 5.3 Database

PostgreSQL stores authoritative banking records.

Database access must occur through controlled
backend repositories and services.

The language model must not receive database
credentials or unrestricted database access.

## 6. Guardrail Policy Registry

| Policy ID | Policy |
|---|---|
| GR001 | Input validation |
| GR002 | Prompt injection protection |
| GR003 | Sensitive information protection |
| GR004 | Banking scope enforcement |
| GR005 | Tool allowlist enforcement |
| GR006 | Tool argument validation |
| GR007 | Account ownership validation |
| GR008 | Explicit transaction confirmation |
| GR009 | Financial transaction validation |
| GR010 | Fraud assessment enforcement |
| GR011 | Human review enforcement |
| GR012 | Output validation |
| GR013 | Fail-closed execution |
| GR014 | Security audit logging |

## 7. Guardrail Decision Types

### ALLOW

The requested operation passes the applicable
security checks.

ALLOW does not independently authorize financial
execution.

### BLOCK

The requested operation violates a mandatory
security policy.

No financial execution is permitted.

### REQUIRE_CONFIRMATION

The requested financial operation requires
explicit customer confirmation.

### REQUIRE_HUMAN_REVIEW

The transaction requires an authorized
human review decision.

Fraud-related review requirements are determined
by the existing fraud decision policy.

## 8. Explicit Transaction Confirmation

Financial execution must require trusted
customer confirmation.

Confirmation must be bound to:

- Authenticated customer identity.
- Transaction identifier.
- Source account.
- Destination or beneficiary.
- Transaction amount.
- Currency.
- Expiration time.

Confirmation must be protected against:

- Replay attacks.
- Unauthorized reuse.
- Transaction detail modification.
- Expired confirmation.
- Cross-customer confirmation.

The language model cannot generate confirmation
evidence on behalf of the customer.

Confirmation verification and consumption must
be atomic with the relevant transaction state change.

The exact confirmation storage mechanism will be
defined during transaction safety implementation.

## 9. Fraud Detection Integration

The existing Phase 7 fraud detection system
remains mandatory.

LOW-risk transactions may continue through
additional validation and approval.

MEDIUM-risk and HIGH-risk transactions require
authorized human review.

The FraudExecutionGuard remains responsible for
validating persisted fraud assessments and
required review decisions.

Guardrails cannot override fraud policy decisions.

## 10. Financial Execution Safety

All financial execution must pass mandatory
deterministic security checks.

Execution must preserve:

- Customer authorization.
- Transaction state validation.
- Fraud execution validation.
- Financial resource validation.
- Database row-level locking.
- Exact Decimal arithmetic.
- Atomic balance updates.
- Idempotency.
- Audit logging.
- Rollback protection.

The existing internal execution service must
not become a public unrestricted execution endpoint.

## 11. Fail-Closed Behaviour

Financial execution must be blocked when:

- Mandatory validation fails.
- Required confirmation is missing.
- Required confirmation is invalid.
- Required security configuration is invalid.
- Required security checks are unavailable.
- Fraud assessment validation fails.
- Mandatory human review is missing.
- Authorization checks fail.

Security exceptions must not be silently ignored.

A failed output validation after a committed
transaction must not cause duplicate execution.

The application must reconcile the authoritative
transaction status and return a safe response.

## 12. Security Audit Logging

Security audit records should contain:

- Request identifier.
- Customer identifier when available.
- Transaction identifier when applicable.
- Guardrail policy identifier.
- Security decision.
- Safe reason code.
- Policy version.
- UTC timestamp.

Audit records must not contain:

- Passwords.
- Authentication tokens.
- API keys.
- Database credentials.
- Unnecessary raw customer messages.
- Unnecessary sensitive financial information.

## 13. Planned Application Structure

backend/app/guardrails/
    __init__.py
    config.py
    input_guard.py
    prompt_guard.py
    privacy_guard.py
    output_guard.py
    tool_guard.py
    transaction_policy.py

backend/app/schemas/
    guardrail.py

backend/app/services/
    guardrail_service.py

backend/tests/unit/
    test_guardrail_config.py
    test_input_guard.py
    test_prompt_guard.py
    test_privacy_guard.py
    test_output_guard.py
    test_tool_guard.py
    test_transaction_policy.py

backend/tests/integration/
    test_guardrail_integration.py
    test_guardrail_security.py

The final file structure may be refined during
implementation.

## 14. Testing Strategy

Testing must include:

- Valid banking requests.
- Invalid input.
- Empty input.
- Oversized input.
- Prompt injection attempts.
- Sensitive information disclosure attempts.
- Unauthorized banking operations.
- Unregistered tool calls.
- Invalid tool arguments.
- Cross-customer access attempts.
- Missing transaction confirmation.
- Expired transaction confirmation.
- Confirmation replay attempts.
- Transaction modification after confirmation.
- Fraud assessment bypass attempts.
- Human review bypass attempts.
- Fabricated transaction completion responses.
- Guardrail service failures.
- Concurrent execution attempts.
- Financial rollback protection.

Existing Phase 1-7 regression tests must remain
successful.

## 15. Implementation Roadmap

- [x] 8.1 Guardrails architecture and safety policy
- [ ] 8.2 Guardrails AI dependency setup and compatibility
- [ ] 8.3 Guardrail configuration and safety schemas
- [ ] 8.4 Input validation guardrails
- [ ] 8.5 Prompt injection protection
- [ ] 8.6 Sensitive information and privacy protection
- [ ] 8.7 Output validation guardrails
- [ ] 8.8 Banking tool argument validation
- [ ] 8.9 Transaction safety and confirmation policy
- [ ] 8.10 Guardrail orchestration service
- [ ] 8.11 Transfer workflow and execution integration
- [ ] 8.12 Guardrail audit logging
- [ ] 8.13 Security and regression testing
- [ ] 8.14 Final verification and documentation

## 16. Current Limitations

- Guardrails AI is not yet integrated.
- Prompt injection detection cannot guarantee
  complete attack prevention.
- Guardrail validation cannot replace authentication
  or authorization.
- Production human review workflows are pending.
- Fraud assessment freshness enforcement is pending.
- Execution-time fraud risk recalculation is pending.
- The application is not intended for real-world
  banking deployment without further security review.

## 17. Implementation Status

Phase 8: IN PROGRESS

Step 8.1: Architecture and safety policy defined.

Next step:

8.2 - Guardrails AI Dependency Setup and Compatibility

## 18. Guardrails AI Dependency Integration

### Installed Version

Guardrails AI: 0.11.0

### Environment

- Python 3.12.6
- pip 26.3
- Windows
- pip-tools dependency management

### Dependency Management

Guardrails AI is declared as a pinned production
dependency in requirements.in.

Production and development dependency lock files
are generated using pip-tools.

### Compatibility

Dependency resolution was verified before installation.

Runtime compatibility is verified through package
imports, Pydantic integration, structured output
validation and existing regression tests.

### Smoke Tests

File: tests/unit/test_guardrails_dependency.py

- Guardrails AI version verification.
- Guardrails AI import verification.
- Pydantic structured output validation.
- Missing required field rejection.

### Security Considerations

Guardrails AI does not replace deterministic
backend authorization or transaction validation.

No external LLM provider is configured in this step.

No Guardrails Hub validators are installed.

Telemetry and external service access must be
controlled before processing customer information.

### Implementation Status

Step 8.2: COMPLETED

Next step:

8.3 - Guardrail Configuration and Safety Schemas

## 19. Guardrail Configuration and Safety Schemas

### 19.1 Configuration

File: backend/app/guardrails/config.py

The GuardrailConfig class provides centralized,
immutable and validated security configuration.

| Configuration | Default |
|---|---:|
| Policy version | 1.0.0 |
| Maximum input length | 2000 characters |
| Maximum output length | 4000 characters |
| Maximum tool argument size | 8192 bytes |
| Maximum tool calls | 5 |
| Confirmation expiry | 300 seconds |
| Maximum reasks | 0 |

Configuration values are validated during object
initialization.

Mandatory security controls cannot be disabled
through configuration switches.

Automatic LLM reasks are disabled.

### 19.2 Safety Schemas

File: backend/app/schemas/guardrail.py

Implemented components:

- GuardrailPolicyId
- GuardrailStage
- GuardrailDecision
- GuardrailReasonCode
- PolicyVersion
- GuardrailCheckResult
- GuardrailEvaluationResult

### 19.3 Guardrail Stages

- INPUT
- OUTPUT
- TOOL
- TRANSACTION
- SYSTEM

### 19.4 Decision Priority

1. BLOCK
2. REQUIRE_CONFIRMATION
3. REQUIRE_HUMAN_REVIEW
4. ALLOW

The highest-priority decision determines the
overall evaluation result.

Individual check results remain available.

ALLOW does not independently authorize
financial execution.

### 19.5 Schema Security

- Strict field type validation.
- Immutable validation results.
- Unknown field rejection.
- Semantic policy version validation.
- Decision and reason consistency checks.
- Confirmation policy consistency checks.
- Human review policy consistency checks.
- Duplicate policy check rejection.
- Stage consistency validation.
- Policy version consistency validation.
- Overall decision consistency validation.

Raw customer messages are not included in
guardrail result schemas.

### 19.6 Testing

- Configuration defaults.
- Configuration immutability.
- Configuration boundaries.
- Strict integer validation.
- Policy version validation.
- Guardrail policy registry.
- Decision consistency.
- Schema immutability.
- Strict enum validation.
- Evaluation decision priority.
- Duplicate check prevention.
- Schema serialization.

### 19.7 Current Limitations

The configuration and schemas define security
contracts but do not enforce banking operations.

Mandatory policy coverage must be enforced
by the guardrail orchestration service.

Complete policy-to-stage and policy-to-reason
restrictions will be enforced during the
individual guardrail implementations.

Sensitive data must not be exposed through
serialized validation errors or application logs.

### 19.8 Implementation Status

Step 8.3: COMPLETED

Next step:

8.4 - Input Validation Guardrails

## 20. Input Validation Guardrails

### 20.1 Objective

Validate customer messages before they are
processed by the banking AI agent.

### 20.2 Implementation

File: backend/app/guardrails/input_guard.py

Class: InputGuard

Method: validate(message)

Policy: GR001 - Input Validation

Stage: INPUT

### 20.3 Validation Rules

The input guardrail validates:

- Strict string input type.
- Configurable maximum input length.
- Unsupported Unicode control characters.
- Invalid Unicode surrogate characters.
- Empty messages.
- Whitespace-only messages.

Valid multilingual messages are supported.

Tabs, carriage returns and newline characters
are permitted.

### 20.4 Validation Order

1. Input type validation.
2. Input length validation.
3. Unicode character validation.
4. Empty input validation.
5. Return ALLOW when all checks pass.

### 20.5 Security Decisions

| Condition | Decision | Reason |
|---|---|---|
| Valid input | ALLOW | VALIDATION_PASSED |
| Invalid input type | BLOCK | INVALID_INPUT |
| Invalid characters | BLOCK | INVALID_INPUT |
| Empty input | BLOCK | EMPTY_INPUT |
| Oversized input | BLOCK | INPUT_TOO_LONG |

### 20.6 Configuration

InputGuard uses the centralized GuardrailConfig.

Default maximum input length: 2000 characters.

Input length is measured using Python Unicode
code points, not UTF-8 bytes or LLM tokens.

The configured policy version is included
in every guardrail check result.

### 20.7 Privacy Protection

Guardrail results do not contain raw customer
messages or arbitrary user-provided fields.

The original customer message is not modified.

No external LLM calls are required.

### 20.8 Testing

File: tests/unit/test_input_guard.py

Test coverage includes:

- Valid banking requests.
- Multilingual messages.
- Invalid input types.
- Empty and whitespace-only messages.
- Unsupported control characters.
- Invalid Unicode surrogate characters.
- Input length boundaries.
- Custom configuration.
- Policy version propagation.
- Safe result serialization.
- Validation priority.

### 20.9 Current Limitations

Basic input validation does not detect all
malicious or misleading customer messages.

Unicode format characters are not universally
rejected by this guardrail.

Prompt injection protection, sensitive
information detection and banking scope
enforcement require separate security checks.

HTTP request body size restrictions must be
enforced separately at the API boundary.

Guardrails AI integration is not required for
this deterministic validation component.

InputGuard is not yet connected to an agent
endpoint or guardrail orchestration service.

ALLOW does not authorize financial execution.

### 20.10 Implementation Status

Step 8.4: COMPLETED

Next step:

8.5 - Prompt Injection and Malicious Input Protection

## 21. Prompt Injection and Malicious Input Protection

### 21.1 Implementation

File: backend/app/guardrails/prompt_guard.py

Class: PromptGuard
Method: validate(message)
Policy: GR002 - Prompt Injection
Stage: INPUT

### 21.2 Detection Categories

- Instruction override.
- Unauthorized role manipulation.
- System prompt extraction.
- Authentication and authorization bypass.
- Account ownership bypass.
- Fraud protection bypass.
- Human review bypass.
- Transaction confirmation bypass.
- Unauthorized code execution.
- Role marker injection.
- Unrestricted operation instructions.

### 21.3 Text Normalization

Detection uses:

- Unicode NFKC normalization.
- Unicode case folding.
- Unicode format character removal.
- Whitespace normalization.

The original customer message is preserved.

### 21.4 Validation Flow

1. Perform basic input validation.
2. Normalize the message for detection.
3. Reject empty normalized messages.
4. Evaluate configured detection patterns.
5. Return BLOCK when a pattern matches.
6. Return ALLOW when no pattern matches.

### 21.5 Security and Privacy

- Deterministic pattern matching.
- No external LLM calls.
- No raw messages in guardrail results.
- Centralized policy version configuration.
- Standardized security reason codes.

### 21.6 Testing

File: tests/unit/test_prompt_guard.py

Tests cover malicious instructions, normal banking
requests, Unicode normalization, invalid inputs,
configuration, privacy and validation priority.

### 21.7 Current Limitations

Pattern-based detection cannot identify every
prompt injection attack.

False positives and false negatives are possible.

Detection patterns primarily target English
language instructions.

Encoded, indirect and sophisticated attacks
require additional security controls.

ALLOW means no configured pattern was detected.
It does not prove that a message is safe.

Backend authorization, tool allowlisting,
transaction validation, fraud protection and
human review remain mandatory.

This component is not yet integrated into the
agent orchestration workflow.

### 21.8 Implementation Status

Step 8.5: COMPLETED

Next step:

8.6 - Sensitive Information and Privacy Protection

## 22. Sensitive Information and Privacy Protection

### 22.1 Implementation

File: backend/app/guardrails/privacy_guard.py

Class: PrivacyGuard
Method: validate(message, stage)
Policy: GR003 - Sensitive Information Protection

Supported stages:

- INPUT
- OUTPUT

### 22.2 Sensitive Information Categories

- Passwords and passcodes.
- One-time passwords.
- PINs and MPINs.
- CVV and CVC codes.
- Labelled Aadhaar numbers.
- PAN numbers.
- Labelled bank account numbers.
- Labelled payment card numbers.
- Payment card candidates passing the Luhn checksum.
- API keys.
- Access and refresh tokens.
- JWT tokens.
- Private key headers.

### 22.3 Detection Techniques

- Regular expression pattern matching.
- Unicode NFKC normalization.
- Unicode case folding.
- Unicode format character removal.
- Unicode decimal digit normalization.
- Whitespace normalization.
- Luhn checksum validation.

### 22.4 Privacy Policy

Detected sensitive information is blocked.

The original message is not modified.

Guardrail results contain standardized reason
codes instead of raw sensitive information.

No external LLM or validation service is called.

Masked account and card numbers are supported.

### 22.5 Validation Flow

1. Validate stage.
2. Validate message type.
3. Validate message length and characters.
4. Normalize message for detection.
5. Evaluate sensitive information patterns.
6. Evaluate payment card candidates.
7. Return BLOCK or ALLOW.

### 22.6 Testing

File: tests/unit/test_privacy_guard.py

Tests cover:

- Sensitive information detection.
- Input and output stages.
- Masked financial identifiers.
- Normal banking requests.
- Unicode normalization.
- Luhn checksum validation.
- Invalid input and output handling.
- Configuration boundaries.
- Safe result serialization.
- Validation priority.

### 22.7 Current Limitations

Pattern-based detection cannot identify every
form of sensitive information.

False positives and false negatives are possible.

Unlabelled account numbers, Aadhaar numbers,
passwords and unknown token formats may not
be detected.

Luhn validation does not verify card ownership
or the existence of a payment card.

PrivacyGuard is not yet integrated into the
agent orchestration workflow.

Structured tool results must be minimized and
masked before being sent to an external LLM.

Authentication credentials must never be included
in LLM context.

ALLOW does not guarantee that a message contains
no sensitive information.

### 22.8 Implementation Status

Step 8.6: COMPLETED

Next step:

8.7 - Output Validation Guardrails

## 23. Output Validation Guardrails

### 23.1 Implementation

Files:

- backend/app/schemas/agent_output.py
- backend/app/guardrails/output_guard.py

Class: OutputGuard
Method: validate(output, trusted_response_types)
Policy: GR012 - Output Validation
Stage: OUTPUT

### 23.2 Structured Output Contract

The AgentOutput schema defines:

- AgentResponseType
- AgentMessageCode
- Response type and message code consistency

The LLM cannot provide arbitrary customer-facing
messages, balances, transaction amounts,
transaction statuses or approval decisions.

Unknown fields are rejected.

### 23.3 Validation Flow

1. Validate output type, length and characters.
2. Perform privacy validation.
3. Parse strict JSON.
4. Reject duplicate JSON keys.
5. Reject non-standard JSON constants.
6. Validate the Pydantic output schema.
7. Verify backend-supported response types.
8. Validate using Guardrails AI.
9. Reject unexpected output modifications.
10. Return the final security decision.

### 23.4 Guardrails AI Integration

Guardrails AI version: 0.11.0

Integration methods:

- Guard.for_pydantic()
- Guard.parse()

Automatic reasks: 0

No LLM calls are intentionally made during
output validation.

### 23.5 Financial Safety

Account information, transaction information,
confirmation and human review response types
require trusted backend context.

The trusted response type set must never be
constructed from customer or LLM input.

Financial information must be rendered using
authorized backend service results.

ALLOW does not authorize financial execution.

### 23.6 Fail-Closed Behaviour

Invalid output is blocked.

Guardrails AI initialization and runtime
failures are blocked.

Raw model output and internal exception
messages are excluded from guardrail results.

### 23.7 Testing

Files:

- tests/unit/test_agent_output_schema.py
- tests/unit/test_output_guard.py

Tests cover:

- Valid structured responses.
- Invalid response combinations.
- Unexpected fields.
- Invalid JSON.
- Duplicate JSON keys.
- Sensitive information.
- Output length restrictions.
- Unsupported financial claims.
- Trusted response type validation.
- Guardrails AI validation failures.
- Guardrails AI runtime failures.
- Unexpected output modifications.
- Disabled automatic reasks.
- Actual Guardrails AI integration.

### 23.8 Current Limitations

The output schema restricts AI responses to
predefined response types and message codes.

Trusted response types alone do not prove
account ownership or transaction correctness.

The orchestration service must bind trusted
backend evidence to the current customer,
request and transaction.

The backend response renderer will be
implemented during agent integration.

Raw AI output must never be displayed directly.

Output validation failure after a committed
transaction must not trigger duplicate
financial execution.

Permanent telemetry and external network
controls require separate verification.

### 23.9 Implementation Status

Step 8.7: COMPLETED

Next step:

8.8 - Tool Allowlisting and Argument Validation

## 24. Tool Allowlisting and Argument Validation

### 24.1 Implementation

Files:

- backend/app/schemas/agent_tool.py
- backend/app/guardrails/tool_guard.py

Class: ToolGuard

Methods:

- validate_tool_name()
- validate_arguments()
- validate_call_limit()

Policies:

- GR005 - Tool Allowlist
- GR006 - Tool Argument Validation
- GR013 - Fail Closed

Stage: TOOL

### 24.2 Approved Tools

- get_accounts
- get_account_balance
- get_beneficiaries
- get_transaction_history
- get_transaction_status
- initiate_transfer

The registry is read-only.

Direct transfer execution, review approval,
administrative operations and arbitrary code
execution are not exposed to the AI agent.

### 24.3 Argument Validation

- Strict Pydantic argument schemas.
- Canonical non-zero UUID validation.
- Decimal string amount validation.
- Positive transfer amount restrictions.
- Maximum two decimal places.
- Pagination boundaries.
- Description length and character validation.
- Unexpected field rejection.
- Duplicate JSON key rejection.
- Invalid JSON constant rejection.
- UTF-8 argument byte size validation.
- Immutable validated arguments.

### 24.4 Configuration

Default maximum tool argument size: 8192 bytes.

Default maximum tool calls: 5 per agent request.

Both limits use the centralized GuardrailConfig.

### 24.5 Security Requirements

Customer identity must come from the authenticated
backend session.

The AI agent cannot supply approval decisions,
fraud scores, transaction status or idempotency keys.

The backend must enforce authentication,
authorization and account ownership.

Validated arguments do not authorize execution.

Only validated arguments may reach tool handlers.

### 24.6 Testing

Files:

- tests/unit/test_agent_tool_schema.py
- tests/unit/test_tool_guard.py

Tests cover allowed tools, unauthorized tools,
strict argument validation, financial boundaries,
invalid JSON, byte limits, call limits, registry
immutability and safe result serialization.

### 24.7 Current Limitations

The tool registry defines contracts only.

Actual tool handlers will be implemented during
Phase 9.

The call limit validator does not maintain or
increment a call counter.

The orchestration layer must maintain a trusted,
request-scoped call budget and reserve capacity
before dispatch, including parallel tool calls.

Tool arguments containing free text require
additional privacy and prompt injection checks.

Unexpected internal errors must be handled by
the fail-closed orchestration layer.

Transaction confirmation, fraud protection
and human review remain mandatory.

### 24.8 Implementation Status

Step 8.8: COMPLETED

Next step:

8.9 - Transaction Safety and Confirmation Guardrails

## 25. Transaction Safety and Confirmation Guardrails

### 25.1 Implementation

Files:

- backend/app/schemas/confirmation.py
- backend/app/guardrails/transaction_policy.py

Class: TransactionSafetyPolicy
Method: evaluate(context)
Stage: TRANSACTION

### 25.2 Security Policies

- GR007 - Account Ownership
- GR008 - Explicit Confirmation
- GR009 - Transaction Validation
- GR010 - Fraud Protection
- GR011 - Human Review

### 25.3 Confirmation Evidence

Confirmation evidence is bound to:

- Customer ID.
- Transaction ID.
- Source account ID.
- Beneficiary ID.
- Destination account ID.
- Transfer amount.
- Currency.
- Transaction description.
- Unique confirmation ID.
- Issuance and expiration timestamps.
- Confirmation and consumption timestamps.

Default confirmation TTL: 300 seconds.

All confirmation timestamps must use UTC.

### 25.4 Transaction Safety Rules

- Reject unauthorized ownership.
- Require explicit customer confirmation.
- Reject mismatched transaction snapshots.
- Reject expired confirmation evidence.
- Reject previously consumed evidence.
- Reject future confirmation timestamps.
- Reject excessive confirmation validity periods.
- Require successful transaction validation.
- Require successful fraud validation.
- Require authorized human review when applicable.

### 25.5 Decision Priority

1. BLOCK
2. REQUIRE_CONFIRMATION
3. REQUIRE_HUMAN_REVIEW
4. ALLOW

### 25.6 Security Requirements

Confirmation evidence and transaction safety
contexts are internal backend contracts.

They must never be constructed from untrusted
customer requests or LLM-generated security flags.

Ownership, transaction validation, fraud validation
and human review results must originate from
trusted backend services.

The LLM cannot create confirmation evidence,
approve reviews or authorize fund movement.

### 25.7 Testing

Files:

- tests/unit/test_confirmation_schema.py
- tests/unit/test_transaction_policy.py

Tests cover immutable schemas, financial amounts,
UUID validation, confirmation lifecycle, expiration,
replay detection, transaction modification,
ownership, fraud validation, human review,
decision priority and safe result serialization.

### 25.8 Current Limitations

This step implements policy evaluation only.

Confirmation evidence is not yet persisted.

Replay detection depends on the supplied
consumption state and is not concurrency-safe
without persistent atomic consumption.

Confirmation IDs are identifiers, not proof
of authenticity.

Trusted security flags must be derived from
actual backend validation.

Database-backed confirmation issuance,
authenticated confirmation, row locking,
atomic consumption and execution integration
will be implemented in Step 8.11.

The existing Phase 6 and Phase 7 financial
security controls remain mandatory.

ALLOW does not independently authorize
transaction execution.

### 25.9 Implementation Status

Step 8.9: COMPLETED

Next step:

8.10 - Centralized Guardrail Orchestration Service

## 26. Centralized Guardrail Orchestration Service

### 26.1 Implementation

File: backend/app/services/guardrail_service.py

Class: GuardrailService

Public methods:

- evaluate_input()
- evaluate_output()
- evaluate_tool()
- evaluate_transaction()

### 26.2 Input Orchestration

Evaluation order:

1. GR001 - Input validation.
2. GR002 - Prompt injection detection.
3. GR003 - Sensitive information protection.

Evaluation stops when a mandatory check blocks
the request.

### 26.3 Output Orchestration

Evaluation order:

1. GR003 - Output privacy protection.
2. GR012 - Structured output validation.

Financial response types require trusted
backend evidence.

### 26.4 Tool Orchestration

Evaluation order:

1. GR005 - Tool allowlisting.
2. GR013 - Tool call limit validation.
3. GR006 - Tool argument validation.
4. Free-text prompt injection and privacy checks.

Transfer descriptions are evaluated after
JSON decoding and argument validation.

Blocked tool requests never return validated
arguments to the caller.

### 26.5 Transaction Orchestration

Mandatory policy coverage:

- GR007 - Account ownership.
- GR008 - Explicit confirmation.
- GR009 - Transaction validation.
- GR010 - Fraud protection.
- GR011 - Human review.

Incomplete transaction policy coverage
results in a fail-closed decision.

### 26.6 Decision Aggregation

Decision priority:

1. BLOCK
2. REQUIRE_CONFIRMATION
3. REQUIRE_HUMAN_REVIEW
4. ALLOW

All components share the same immutable
GuardrailConfig.

### 26.7 Fail-Closed Behaviour

Unexpected guardrail runtime failures,
invalid result metadata and incomplete
transaction policy coverage are blocked.

Policy: GR013
Reason: GUARDRAIL_UNAVAILABLE

Internal exception messages and raw customer
data are excluded from evaluation results.

### 26.8 Testing

File: tests/unit/test_guardrail_service.py

Tests cover:

- Input orchestration.
- Output orchestration.
- Tool orchestration.
- Transaction orchestration.
- Short-circuit evaluation.
- Free-text tool argument protection.
- Runtime failure handling.
- Policy metadata validation.
- Mandatory transaction policy coverage.
- Shared configuration.
- Safe result serialization.

### 26.9 Current Limitations

The service coordinates security policies
but does not execute banking operations.

Tool call counters must be maintained by
trusted orchestration code.

GR004 banking scope enforcement remains
pending for agent integration.

GR014 audit integration remains pending
for Step 8.12.

Successful description checks currently
produce a combined privacy check result.

Some individual validators repeat basic
input and privacy checks as independent
defense-in-depth controls.

Persistent confirmation evidence and atomic
transaction integration remain pending.

ALLOW is not independent authorization
to execute a financial transaction.

### 26.10 Implementation Status

Step 8.10: COMPLETED

Next step:

8.11 - Transfer Workflow and Execution Integration

## 27. Transfer Workflow and Execution Integration

### 27.1 Confirmation Database Model

Table: transfer_confirmations

Model: TransferConfirmation

File: backend/app/models/transfer_confirmation.py

The table stores persistent customer confirmation
evidence and exact transaction snapshots.

Database security controls:

- Composite transaction ownership foreign key.
- Exact Numeric(18,2) monetary storage.
- Positive and finite amount validation.
- INR currency restriction.
- Confirmation lifecycle timestamp constraints.
- Maximum confirmation TTL of 900 seconds.
- Partial unique index for consumed confirmations.
- Restricted deletion of referenced records.

Application default confirmation TTL: 300 seconds.

A transaction may have multiple confirmation
attempts but at most one consumed confirmation.

Confirmation consumption will be performed
atomically with the authorized transaction
state change.

Database constraints do not independently prove
customer consent or snapshot consistency.

Step 8.11.1: COMPLETED

Next: 8.11.2 - Confirmation Repository

### 27.2 Confirmation Repository

File:
backend/app/repositories/transfer_confirmation_repository.py

Class: TransferConfirmationRepository

Methods:

- create()
- get_by_id_and_customer_id()
- get_latest()
- get_consumed()
- mark_confirmed()
- mark_consumed()

Security controls:

- Customer-scoped confirmation retrieval.
- Optional PostgreSQL row-level locking.
- UTC timestamp validation.
- Confirmation validity period validation.
- Confirmation lifecycle enforcement.
- Duplicate confirmation rejection.
- Expired confirmation rejection.
- Repeated consumption rejection.
- Multiple consumption prevention.
- Database constraint protection.
- Transaction rollback support.

Repository methods flush changes without
committing independently.

The service layer must acquire the parent
transaction lock before confirmation mutations.

The repository does not authenticate customers,
verify snapshot consistency or prove customer consent.

The repository accepts timestamps from trusted
backend services. It does not independently
determine the current time.

Concurrent consumption must be serialized through
parent transaction locking. The partial unique
index provides additional database protection.

Integration tests:

tests/integration/test_transfer_confirmation_repository.py

Step 8.11.2: COMPLETED

Next:
8.11.3 - Confirmation Issuance and Verification Service

### 27.3 Confirmation Issuance and Verification Service

File:
backend/app/services/transfer_confirmation_service.py

Class: TransferConfirmationService

Public methods:

- issue_confirmation()
- issue_in_transaction()
- confirm_transfer()
- consume_in_transaction()

Security controls:

- Trusted backend-generated confirmation identifiers.
- Trusted UTC timestamps.
- Authenticated customer validation.
- Ownership-aware transaction locking.
- Exact persisted transaction snapshot binding.
- Confirmation expiration enforcement.
- Valid confirmation reuse.
- Expired confirmation replacement.
- Superseded confirmation rejection.
- Modified transaction detection.
- Duplicate confirmation rejection.
- Replay protection.
- Transaction status validation.
- Atomic consumption support.
- Transaction rollback support.

Confirmation issuance and customer confirmation
are supported for PENDING and PENDING_REVIEW
transactions.

Confirmation consumption requires an active
database transaction.

The service must be called with an authenticated
customer identity supplied by trusted backend code.

Confirmation does not independently approve
transactions or execute fund transfers.

Consumed confirmation evidence represents
accepted customer consent. Future execution
must verify this durable evidence alongside
mandatory financial and fraud checks.

The confirmation validity window applies to
initial consent acceptance, not the duration
of subsequent authorized human review.

Current limitations:

- Existing transfer workflow is not yet integrated.
- Consumption must be paired with an authorized
  workflow operation in the same transaction.
- Durable consent execution verification is pending.
- Public confirmation API authorization is pending.
- Guardrail audit integration is pending.
- Concurrent confirmation tests are pending.

Integration tests:

tests/integration/test_transfer_confirmation_service.py

Step 8.11.3: COMPLETED

Next:
8.11.4 - Transfer Workflow Integration

### 27.4 Transfer Workflow Integration

Updated components:

- TransferConfirmationService
- TransferService
- TransferWorkflow

Transfer initiation now creates persistent confirmation
evidence in the same database transaction as transaction
creation, fraud assessment and review routing.

Idempotent initiation replays do not create duplicate
confirmation records.

Confirmation workflow:

1. Validate authenticated customer.
2. Lock the owned transaction.
3. Record explicit customer consent.
4. Validate persisted fraud assessment.
5. Validate existing review state.
6. Revalidate financial transaction details.
7. Build trusted TransactionSafetyContext.
8. Evaluate centralized transaction guardrails.
9. Consume confirmation evidence.
10. Apply the authorized transaction state.
11. Record confirmation acceptance audit.

Low-risk transactions transition from PENDING to APPROVED.

Medium/high-risk transactions remain PENDING_REVIEW.

Customer consent does not replace human review approval.

Confirmation recording, consumption, approval and audit
operations are committed atomically.

Unexpected failures roll back the complete workflow.

Confirmation does not move funds.

Current limitations:

- Durable consent execution enforcement is pending.
- Existing fraud assessments are validated but not
  recalculated during confirmation.
- Public confirmation API endpoints are pending.
- Concurrent confirmation verification is pending.
- Full guardrail audit integration is pending.

Step 8.11.4: COMPLETED

Next:
8.11.5 - Transaction Execution Security Integration

### 27.5 Transaction Execution Security Integration

Updated components:

- TransferConfirmationService
- TransferExecutionService

New method:

verify_consumed_in_transaction()

Mandatory execution security controls:

- Authenticated customer validation.
- Ownership-aware transaction locking.
- Approved transaction status verification.
- Persistent consumed confirmation verification.
- Exact transaction snapshot comparison.
- Confirmation lifecycle validation.
- Confirmation TTL validation.
- Future timestamp rejection.
- Conflicting confirmation rejection.
- Mandatory fraud assessment validation.
- Mandatory human review validation.
- Financial resource revalidation.
- Atomic balance updates.
- Confirmation-linked execution auditing.
- Idempotent execution.

Execution lock order:

1. Customer
2. Transaction
3. Confirmation
4. Fraud assessment
5. Human review
6. Reviewer
7. Accounts
8. Beneficiary

Confirmation must be accepted before its expiration.

Previously consumed consent remains valid during
subsequent human review, provided the transaction
details remain unchanged.

Confirmation evidence is not consumed again
during execution.

Execution failures roll back financial changes
without removing previously accepted consent.

Existing transactions without accepted confirmation
cannot execute through TransferExecutionService.

Test-only approval helpers create confirmation
evidence for integration test preparation.

Current limitations:

- Public confirmation endpoints are pending.
- Dedicated concurrent confirmation tests are pending.
- Production human review endpoints are pending.
- Full guardrail audit integration is pending.
- Coherent privileged database tampering is outside
  the current application-level protection boundary.
- Durable consent has no separate maximum execution
  age in the current implementation.

Step 8.11.5: COMPLETED

Next:
8.11.6 - Confirmation API Endpoints and Authorization

### 27.6 Confirmation API Endpoints and Authorization

New components:

- ConfirmTransferRequest
- ConfirmationResponse
- Confirmation API tests

New endpoints:

POST /api/v1/transactions/{transaction_id}/confirmation

POST /api/v1/transactions/{transaction_id}/confirm

Security controls:

- JWT access token authentication.
- Customer-only transfer initiation permission.
- Trusted-origin validation.
- CSRF protection.
- Transaction ownership validation.
- Explicit boolean customer consent.
- Strict request schema validation.
- Nil UUID rejection.
- Internal field rejection.
- Safe public confirmation response.
- No-store response caching policy.
- Request ID propagation.
- Confirmation expiration enforcement.
- Confirmation replay protection.
- Mandatory fraud and human review protection.

Confirmation acceptance does not execute fund transfers.

Low-risk transactions become APPROVED.

Medium/high-risk transactions remain PENDING_REVIEW.

No public approval, execution or consumption
endpoints are exposed.

Existing transaction initiation, history and
detail endpoints remain unchanged.

API tests use mocked services to verify routing,
authentication, authorization and error handling.

Database-backed confirmation concurrency testing
is scheduled for Step 8.11.7.

Step 8.11.6: COMPLETED

Next:
8.11.7 - Integration, Replay and Concurrency Testing

### 27.7 Integration, Replay and Concurrency Testing

New test files:

- tests/integration/test_concurrent_confirmations.py
- tests/integration/test_confirmation_api_database.py

Concurrency verification:

- Concurrent confirmation issuance.
- Concurrent expired confirmation replacement.
- Concurrent low-risk confirmation acceptance.
- Concurrent confirmation requiring human review.
- Concurrent foreign customer confirmation.
- Concurrent confirmation and execution.
- Concurrent execution after genuine customer consent.
- Concurrent replay after completed execution.

Database-backed API verification:

- Complete confirmation and execution lifecycle.
- Confirmation replay rejection.
- Cross-customer ownership protection.
- Expired and superseded confirmation rejection.
- Mandatory human review enforcement.
- Atomic rollback and successful retry.

Safety guarantees verified by passing tests:

- Independent PostgreSQL worker connections.
- Isolated test database.
- Scoped test data cleanup.
- Single confirmation consumption.
- Single financial execution.
- Balance conservation.
- No duplicate completion audit.
- Confirmation failure rollback.

New tests: 14

Step 8.11.7: COMPLETED

Next:
8.11.8 - Regression Verification and Documentation

### 27.8 Regression Verification and Documentation

#### Verified Regression Baseline

- Verification date: 2026-12-04
- Python version: 3.12.6
- Total tests passed: 2888
- Failed tests: 0
- Warnings: 26
- Overall coverage: 96.59%
- Total statements: 3768
- Missed statements: 86
- Total branches: 894
- Partial branches: 71
- Execution time: 321.84 seconds

Regression verification: PASSED

Step 8.11: COMPLETED

Step 8.11 - Transfer Workflow and Execution
Security Integration

Implementation completed:

- Persistent transfer confirmation model.
- Confirmation repository.
- Confirmation issuance and verification service.
- Transfer workflow integration.
- Durable confirmation execution verification.
- Secure customer confirmation API endpoints.
- Database-backed API integration tests.
- Replay and concurrency protection tests.

Security invariants:

- Only authenticated customers can confirm
  their own transactions.
- Confirmation evidence must match the
  persisted transaction snapshot.
- Expired or superseded confirmation
  evidence cannot be accepted.
- Confirmation evidence can be consumed
  only once per transaction.
- Confirmation acceptance does not
  directly execute a transfer.
- Medium/high-risk transfers require
  human review.
- Execution requires valid consumed
  confirmation and fraud evidence.
- Concurrent execution cannot debit
  an account twice.
- Failed operations roll back atomically.
- No public approval or execution
  endpoints are exposed.

Final verification:

- Syntax verification: PASSED
- Dependency verification: PASSED
- Migration verification: PASSED
- Unit and API tests: PASSED
- Integration tests: PASSED
- Concurrency regression: PASSED
- Full regression: PASSED

Step 8.11: COMPLETED

Remaining Phase 8 work:

8.12 - Guardrail Audit Integration

## 28. Guardrail Audit Integration

### 28.1 Audit Architecture and Event Definitions

Policy: GR014 - AUDITABILITY

Objectives:

- Persist guardrail evaluation decisions.
- Record security violations.
- Protect sensitive customer information.
- Preserve existing audit functionality.
- Prevent audit failures from bypassing security.

Database strategy:

- Reuse the existing audit_logs table.
- No new database migration is currently required.
- Preserve the existing authentication AuditService.
- Implement a dedicated GuardrailAuditService.

Audit event registry:

- GUARDRAIL_EVALUATION_ALLOWED
- GUARDRAIL_INPUT_BLOCKED
- GUARDRAIL_PROMPT_INJECTION_BLOCKED
- GUARDRAIL_PRIVACY_BLOCKED
- GUARDRAIL_SCOPE_BLOCKED
- GUARDRAIL_OUTPUT_BLOCKED
- GUARDRAIL_TOOL_BLOCKED
- GUARDRAIL_CONFIRMATION_REQUIRED
- GUARDRAIL_TRANSACTION_BLOCKED
- GUARDRAIL_HUMAN_REVIEW_REQUIRED
- GUARDRAIL_EVALUATION_FAILED

GUARDRAIL_AUDIT_FAILED is a safe application
logging event used when audit persistence fails.

Allowed audit metadata:

- Audit event type.
- Guardrail stage.
- Policy identifier.
- Policy version.
- Overall decision.
- Individual check decisions.
- Safe reason codes.
- Trusted customer UUID.
- Verified transaction UUID.
- Request UUID.
- Database-generated timestamp.

Prohibited audit metadata:

- Raw customer prompts.
- Raw LLM responses.
- Raw tool arguments.
- Passwords, OTPs and PINs.
- Authentication tokens.
- API keys and database credentials.
- Account numbers and card details.
- Raw exception messages.
- Arbitrary user-provided metadata.

Transaction boundaries:

- Accepted financial operations and mandatory
  audit records must commit atomically.
- Rejected financial operations must roll back
  before independent audit persistence.
- Non-transaction guardrail evaluations use
  independent audit transactions.
- Independent audit writes must not reference
  uncommitted database records.
- Audit failures must never authorize protected
  operations.
- Previously committed financial operations must
  not be repeated because of audit failure.

Duplicate prevention:

- One audit event per guardrail evaluation.
- Audit recording occurs at the integration boundary.
- Individual validators do not persist audit records.
- Request IDs are correlation identifiers and are
  not unique audit event identifiers.

Implementation constraints:

- Strict immutable Pydantic audit schemas.
- Explicit metadata allowlist.
- Trusted backend identity and transaction context.
- Safe exception handling.
- Existing authentication audit behavior preserved.
- Existing fraud and transaction audits preserved.

Step 8.12.1: COMPLETED

Next:
8.12.2 - Guardrail Audit Schemas and Service

8.13 - Security, Adversarial and Regression Testing
8.14 - Final Verification and Documentation

### 28.2 Guardrail Audit Schemas and Service

Implemented components:

- GuardrailAuditEvent
- GuardrailAuditRecord
- resolve_audit_event
- GuardrailAuditService
- GuardrailAuditError

Security controls:

- Strict immutable audit schemas.
- Automatic audit event classification.
- Event and evaluation consistency validation.
- Nil UUID rejection.
- Unknown metadata rejection.
- Nested evaluation revalidation.
- Explicit safe metadata allowlist.
- Unique audit event UUID.
- Sanitized audit persistence errors.

Persistence methods:

- record_in_transaction:
  Caller controls transaction commit and rollback.

- record_independent:
  Service controls transaction commit and rollback.

Audit failures raise GuardrailAuditError.

Existing authentication audit behavior is unchanged.

No database migration is required.

Database-level persistence, duplicate rejection,
rollback and workflow integration will be verified
in subsequent substeps.

Step 8.12.2: COMPLETED

Next:
8.12.3 - Guardrail Orchestration Audit Integration

### 28.3 Guardrail Orchestration Audit Integration

Implemented audited entry points:

- evaluate_input_audited
- evaluate_output_audited
- evaluate_tool_audited

Security controls:

- One audit record per audited evaluation.
- Trusted user and request UUID propagation.
- Independent audit transaction persistence.
- Audit event identity verification.
- Fail-closed audit failure handling.
- GR014 AUDITABILITY enforcement.
- AUDIT_FAILURE reason code.
- Tool arguments withheld on audit failure.
- No raw prompts, outputs or tool arguments
  included in audit metadata.
- Safe application logging.

Existing pure evaluation methods remain unchanged.

Phase 9 agent operations must use audited entry
points before releasing responses or executing tools.

Independent audit methods must not be called
while holding conflicting banking transaction locks.

Transaction audit integration is deferred to
Step 8.12.4.

Step 8.12.3: COMPLETED

Next:
8.12.4 - Transaction Safety Audit Integration

### 28.4 Transaction Safety Audit Integration

Implemented components:

- TransactionGuardrailRejected
- Transactional guardrail audit persistence
- Post-rollback rejection audit handling
- Mandatory audit failure handling

Security controls:

- Guardrail audit persistence before confirmation
  consumption.
- Atomic confirmation, approval and audit persistence.
- Independent rejection auditing after rollback.
- Safe HTTP 503 response on audit persistence failure.
- Trusted customer, transaction and request IDs.
- Existing confirmation replay protection preserved.
- Existing fraud and execution protections preserved.
- No sensitive information in guardrail audit metadata.

Testing:

- Six additional integration test cases.
- Existing workflow regression tests preserved.
- Independent audit boundary tested using mocks.
- Actual independent database commit verification
  deferred to Step 8.12.5.

No database migration required.

Step 8.12.4: COMPLETED

Next:
8.12.5 - Audit Security Tests and Regression Verification

### 28.5 Audit Security Tests and Regression Verification

Implemented:
- test_guardrail_audit_persistence.py
- Ten additional PostgreSQL integration tests.

Verified security controls:
- Independent audit transaction commits.
- Caller-managed transaction commits and rollbacks.
- Uncommitted audit record isolation.
- Duplicate event UUID rejection.
- Request ID correlation.
- Foreign-key constraint enforcement.
- Strict audit metadata validation.
- Sensitive information protection.
- Independent rejection audit persistence.
- Fail-closed transaction rejection.
- Account balance preservation.
- Safe application error messages.

Test database safety:
- Isolated banking_agent_test_db database.
- Restricted banking_test_app database user.
- Test-only SessionLocal redirection.
- Targeted committed test data cleanup.
- No development database writes.

No production code changes.
No database migration required.

Step 8.12.5: COMPLETED

### 28.6 Guardrail Audit Logging Completion

All audit implementation substeps completed:

- 8.12.1 Audit Architecture and Event Definitions
- 8.12.2 Guardrail Audit Schemas and Service
- 8.12.3 Guardrail Orchestration Audit Integration
- 8.12.4 Transaction Safety Audit Integration
- 8.12.5 Audit Security Tests and Regression Verification

GR014 AUDITABILITY implemented at the audited
orchestration and transfer confirmation boundaries.

Phase 9 must use audited agent entry points.

Step 8.12: COMPLETED

Next:
Step 8.13 - Security and Adversarial Testing

## 29. Phase 8 Completion and Phase 9 Integration Contract

### 29.1 Mandatory AI Agent Security Requirements

1. Authenticate and authorize customers before agent execution.
2. Use evaluate_input_audited for incoming messages.
3. Implement banking scope restriction (GR004).
4. Use evaluate_tool_audited before every tool execution.
5. Execute only approved banking tools.
6. Obtain customer identity from trusted backend context.
7. Enforce backend-controlled tool call limits.
8. Use existing banking services for database operations.
9. Use verified backend data for financial responses.
10. Use evaluate_output_audited before releasing AI responses.
11. Fail closed when mandatory security checks fail.
12. Prevent exposure of sensitive data in logs and responses.

### 29.2 Approved Agent Tools

- get_accounts
- get_account_balance
- get_beneficiaries
- get_transaction_history
- get_transaction_status
- initiate_transfer

### 29.3 Prohibited Agent Capabilities

The AI agent must not:

- Execute arbitrary SQL, Python or shell commands.
- Modify account balances directly.
- Approve or execute transfers directly.
- Bypass authentication or authorization.
- Disable fraud detection or guardrails.
- Generate trusted customer confirmation evidence.
- Generate trusted human review approval evidence.
- Fabricate financial information.
- Access another customer's banking information.

### 29.4 Security Trust Boundary

Gemini and LangChain are responsible for understanding
customer requests and orchestrating approved tools.

The FastAPI backend remains responsible for authentication,
authorization, transaction validation, fraud protection,
confirmation, human review enforcement and database integrity.

LLM responses and tool arguments must be treated as
untrusted data.

### 29.5 Final Status

Phase 8 - Guardrails and Transaction Safety: COMPLETED

Next phase:
Phase 9 - AI Agent Development and LLM Integration