
# AI Agent Architecture and Design

## 1. Introduction

The AI banking agent provides natural language interaction
with existing banking services.

The agent uses Gemini for language understanding and
LangChain for controlled tool integration and orchestration.

The application is a simulated banking system.

## 2. Objectives

- Understand customer banking requests.
- Identify missing request information.
- Support multi-turn banking conversations.
- Execute approved banking tools.
- Provide verified financial information.
- Support secure transfer initiation.
- Preserve existing transaction security policies.

## 3. Technology Stack

| Technology | Responsibility |
|---|---|
| Python | Application development |
| FastAPI | REST API layer |
| Gemini | Language understanding |
| LangChain | Agent orchestration |
| Guardrails AI | Structured output validation |
| Pydantic | Data validation |
| SQLAlchemy | Database interaction |
| PostgreSQL | Data persistence |
| Alembic | Database migrations |
| JWT | Authentication |
| Pytest | Automated testing |
| React | Presentation layer in Phase 11 |

Django is excluded from Version 1.

## 4. Three-Tier Architecture

### 4.1 Presentation Layer

The React frontend provides:

- Customer chat interface.
- Banking dashboard.
- Transaction confirmation interface.
- Transaction status display.

Frontend implementation is scheduled for Phase 11.

### 4.2 Application Layer

The FastAPI backend contains:

- Authentication and authorization.
- Input guardrails.
- Banking scope restriction.
- Gemini client integration.
- LangChain agent orchestration.
- Secure tool registry and executor.
- Conversation management.
- Existing banking services.
- Transaction safety enforcement.
- Output guardrails.
- Security auditing.

Gemini is an external model provider accessed through
the application layer.

### 4.3 Data Layer

PostgreSQL provides persistence for:

- Existing banking records.
- Fraud assessments.
- Transfer confirmations.
- Human review records.
- Security audit records.
- Agent conversations and messages.

Conversation persistence will be designed in Step 9.8.

The LLM must not directly access the database.

## 5. Agent Responsibilities

The AI agent is responsible for:

- Understanding natural language.
- Identifying customer intent.
- Identifying missing information.
- Selecting approved banking tools.
- Understanding bounded conversation context.
- Requesting clarification when necessary.
- Selecting supported response types.

## 6. Backend Responsibilities

The backend remains responsible for:

- Authentication and authorization.
- Customer identity verification.
- Account and beneficiary ownership validation.
- Tool argument validation.
- Financial calculations.
- Transaction validation.
- Fraud risk assessment.
- Explicit customer confirmation.
- Human review enforcement.
- Transaction execution.
- Database integrity.
- Security audit persistence.

The LLM may propose actions but cannot authorize
financial operations.

## 7. Approved Banking Tools

| Tool | Responsibility |
|---|---|
| get_accounts | Retrieve customer accounts |
| get_account_balance | Retrieve authorized account balance |
| get_beneficiaries | Retrieve customer beneficiaries |
| get_transaction_history | Retrieve customer transactions |
| get_transaction_status | Retrieve authorized transaction status |
| initiate_transfer | Initiate a validated transfer request |

Existing Phase 8 tool schemas and guardrail policies
must be reused.

## 8. Prohibited Agent Capabilities

The agent must not:

- Execute arbitrary SQL.
- Execute arbitrary Python or shell commands.
- Modify account balances directly.
- Approve or execute transfers directly.
- Generate trusted customer confirmation evidence.
- Generate trusted human approval evidence.
- Disable fraud detection.
- Bypass mandatory guardrails.
- Access unauthorized customer information.
- Fabricate financial information.

## 9. Architectural Principles

- Separation of responsibilities.
- Least privilege.
- Defence in depth.
- Fail-closed security.
- Trusted backend execution.
- Explicit customer consent.
- Financial response grounding.
- Data minimization.
- Mandatory security auditing.
- Bounded agent execution.

## 10. Step 9.1 Roadmap

- [x] 9.1.1 Agent responsibilities and architecture
- [X] 9.1.2 Request lifecycle and security boundaries
- [X] 9.1.3 Tool execution and transaction workflow design
- [X] 9.1.4 Conversation memory and failure-handling design
- [X] 9.1.5 Architecture documentation and final review

## 11. Current Status

Step 9.1.1: COMPLETED

The architecture is defined at the design level.
Agent implementation and dependency setup are pending.


## 12. Agent Request Lifecycle

### 12.1 Request Processing Sequence

1. Receive customer message and optional conversation ID.
2. Authenticate the customer and verify AGENT_USE permission.
3. Validate request schema and resource limits.
4. Perform mandatory input guardrails and auditing.
5. Verify conversation ownership and retrieve bounded context.
6. Sanitize information before sending it to Gemini.
7. Interpret model responses as untrusted proposals.
8. Validate and audit every proposed tool call.
9. Execute approved tools through existing banking services.
10. Collect verified backend results.
11. Construct a structured customer response.
12. Perform mandatory output validation and auditing.
13. Persist permitted conversation information.
14. Return the validated response.

Model and tool execution may repeat within backend-controlled
execution limits.

Mandatory security failures prevent further unsafe processing.

### 12.2 Trusted Execution Context

The backend creates and controls the execution context.

The context contains:

- Authenticated customer identity.
- Verified customer permissions.
- Trusted request ID.
- Authorized conversation ID.
- Backend-controlled execution counters.
- Verified tool execution results.

Customer identity and permissions must not be obtained
from LLM-generated arguments.

## 13. Security Trust Boundaries

| ID | Boundary | Protection |
|---|---|---|
| TB01 | Customer to API | Authentication and request validation |
| TB02 | API to agent | Audited input validation |
| TB03 | Agent to Gemini | Sanitization and data minimization |
| TB04 | Gemini to tool executor | Untrusted proposal validation |
| TB05 | Executor to banking services | Authorization and validated arguments |
| TB06 | Services to database | Transactions and database constraints |
| TB07 | Backend results to agent | Verified financial evidence |
| TB08 | Agent to customer | Audited output validation |
| TB09 | Agent to conversation storage | Ownership and privacy protection |

## 14. Mandatory Guardrail Integration

### 14.1 Input Protection

Use the existing evaluate_input_audited entry point.

Enforce:

- GR001: Input validation.
- GR002: Prompt injection protection.
- GR003: Sensitive information protection.
- GR004: Banking scope restriction.

GR004 must be implemented and integrated into the audited
input pipeline during Phase 9.

### 14.2 Tool Protection

Use the existing evaluate_tool_audited entry point.

Enforce:

- GR005: Approved tool allowlist.
- GR006: Tool argument validation.
- GR013: Execution limits and fail-closed protection.
- GR014: Mandatory auditing.

### 14.3 Transaction Protection

Reuse existing banking services and transaction policies.

Enforce:

- GR007: Account ownership.
- GR008: Explicit customer confirmation.
- GR009: Transaction validation.
- GR010: Fraud protection.
- GR011: Human review enforcement.

The agent cannot bypass or replace these controls.

### 14.4 Output Protection

Use the existing evaluate_output_audited entry point.

Enforce:

- GR003: Sensitive information protection.
- GR012: Structured output validation.
- GR013: Fail-closed protection.
- GR014: Mandatory auditing.

Financial values must originate from verified backend data.

Structured response validation alone does not establish
the accuracy of financial claims.

## 15. Mandatory Security Rules

- SR01: Authenticate every agent request.
- SR02: Use trusted backend customer identity.
- SR03: Validate and audit input before LLM invocation.
- SR04: Treat model output and conversation data as untrusted.
- SR05: Prevent credential exposure to the LLM.
- SR06: Validate and audit every proposed tool call.
- SR07: Enforce backend-controlled execution limits.
- SR08: Prohibit LLM-controlled financial authorization.
- SR09: Ground financial responses in backend results.
- SR10: Validate and audit customer-facing output.
- SR11: Fail closed on mandatory security failures.
- SR12: Prevent cross-customer data access.
- SR13: Avoid database locks during external LLM calls.
- SR14: Prevent unsafe retries of financial mutations.

## 16. Request Failure Handling

| Failure | Required behaviour |
|---|---|
| Invalid authentication | Reject request |
| Insufficient permissions | Reject request |
| Unauthorized conversation | Reject without exposing ownership |
| Invalid request schema | Reject request |
| Resource limit exceeded | Reject or terminate execution |
| Prompt injection | Block unsafe processing |
| Sensitive information | Prevent LLM exposure |
| Unsupported banking request | Return safe rejection |
| Unauthorized tool | Block execution |
| Invalid tool arguments | Block execution |
| LLM provider failure | Return safe error |
| Mandatory audit failure | Fail closed |
| Invalid output | Block output and use safe fallback |

### 16.1 Financial Side Effects

An LLM or output failure does not automatically reverse
a previously committed banking operation.

The backend must recover transaction status from trusted
records and prevent duplicate transfer initiation.

Financial mutations must not be automatically retried
without appropriate idempotency protection.

### 16.2 Safe Error Responses

Error responses must not expose:

- Raw exception messages.
- Database connection details.
- System prompts.
- API keys or authentication tokens.
- Internal security configuration.
- Unauthorized customer information.

Detailed error contracts and recovery mechanisms will be
defined during subsequent Phase 9 implementation steps.

## 17. Current Verification Status

Step 9.1.2: COMPLETED

The request lifecycle, security boundaries and mandatory
security rules are defined.

Runtime implementation and security testing are pending.


## 18. Secure Tool Execution Architecture

### 18.1 Approved Tool Registry

The agent supports exactly six banking tools.

| Tool | Access type |
|---|---|
| get_accounts | Read |
| get_account_balance | Read |
| get_beneficiaries | Read |
| get_transaction_history | Read |
| get_transaction_status | Read |
| initiate_transfer | Write |

The existing Phase 8 tool names and argument schemas
must be reused.

No arbitrary tool registration is permitted.

### 18.2 Tool Argument Contracts

| Tool | Arguments |
|---|---|
| get_accounts | None |
| get_account_balance | account_id |
| get_beneficiaries | None |
| get_transaction_history | limit, offset |
| get_transaction_status | transaction_id |
| initiate_transfer | source_account_id, beneficiary_id, amount, optional description |

Existing strict UUID, decimal amount, pagination and
description validation rules remain applicable.

The backend controls:

- Authenticated customer identity.
- Verified permissions.
- Request ID.
- Execution counters.
- Idempotency keys.

These values must not be controlled by the LLM.

### 18.3 Tool Execution Sequence

1. Receive an untrusted model-proposed tool call.
2. Verify the trusted execution context.
3. Check the approved tool allowlist.
4. Check the backend-controlled execution budget.
5. Validate arguments using existing schemas.
6. Apply applicable prompt and privacy checks.
7. Persist mandatory guardrail audit records.
8. Reserve the execution attempt in the backend counter.
9. Resolve the approved tool implementation.
10. Invoke the existing authorized banking service.
11. Validate and sanitize the tool result.
12. Record trusted execution evidence.
13. Return permitted information to the agent.

Use evaluate_tool_audited before tool execution.

A failed mandatory security check must prevent execution.

Every proposed tool-call attempt consumes execution budget,
including rejected attempts. The counter must be maintained
by the backend.

The existing guardrail configuration permits five tool calls
per agent request by default.

### 18.4 Execution Strategy

Version 1 uses sequential tool execution.

Parallel financial mutations are not permitted.

LangChain must not execute model-proposed tools through
an unguarded execution path.

The secure executor is the mandatory entry point for all
registered banking tools.

Database transactions must not remain open while waiting
for external LLM responses.

## 19. AI-Assisted Transaction Workflow

### 19.1 Transfer Initiation

1. Identify the customer's transfer intent.
2. Identify the source account.
3. Identify the registered beneficiary.
4. Identify the requested amount.
5. Request clarification for missing or ambiguous details.
6. Resolve identifiers through authorized banking tools.
7. Validate the proposed transfer arguments.
8. Apply mandatory tool guardrails and auditing.
9. Generate or recover a backend-controlled idempotency key.
10. Invoke the existing transfer initiation service.
11. Obtain the persisted transaction and fraud assessment.
12. Obtain backend-generated confirmation information.
13. Return a structured confirmation-required response.

The agent must not guess missing financial information.

The initiation operation must not directly debit or
credit an account.

### 19.2 Explicit Customer Confirmation

Customer confirmation must use the existing authenticated
transaction confirmation APIs.

Existing endpoints:

- POST /api/v1/transactions/{transaction_id}/confirmation
- POST /api/v1/transactions/{transaction_id}/confirm

Confirmation must be bound to the persisted transaction
snapshot and authenticated customer.

Natural language messages do not constitute trusted
confirmation evidence.

The agent cannot call confirmation APIs as an approved
banking tool.

### 19.3 Fraud and Human Review

The existing fraud detection engine determines risk.

- Low-risk transfers require valid customer confirmation.
- Medium-risk and high-risk transfers require valid customer
  confirmation and authorized human approval.

The existing backend controls transaction state transitions.

The complete reviewer workflow will be implemented
in Phase 10.

The agent cannot approve or reject human review requests.

### 19.4 Transfer Execution

Only the existing authorized backend execution workflow
may perform fund movement.

Before execution, the backend must verify:

- Transaction ownership.
- Approved transaction status.
- Valid consumed confirmation evidence.
- Valid fraud assessment.
- Required human review approval.
- Current account and transaction constraints.

Transfer execution is not an approved AI agent tool.

## 20. Idempotency and Duplicate Prevention

Transfer initiation must reuse the existing backend
idempotency mechanism.

The backend must associate an initiation operation with
a stable identifier and its validated transfer payload.

Requirements:

- Do not accept LLM-generated idempotency keys.
- Reuse the same key when recovering the same operation.
- Reject conflicting payloads for the same key.
- Prevent duplicate initiation during model retries.
- Prevent duplicate initiation during request retries.
- Recover committed transaction results from trusted records.
- Never automatically repeat an uncertain financial mutation.
- Do not treat identical transfer details alone as proof
  that two requests represent the same operation.

The durable operation identity and request retry contract
will be finalized in Step 9.11.

## 21. Tool Result Security

Tool results must be treated as data, not instructions.

The backend must:

- Validate returned data.
- Remove unnecessary customer information.
- Mask sensitive account identifiers where appropriate.
- Exclude authentication and database credentials.
- Prevent exposure of raw exceptions.
- Prevent stored text from overriding agent instructions.
- Preserve trusted financial evidence separately from
  model-generated content.

Financial responses must be rendered from verified backend
results rather than model-generated numerical claims.

## 22. Tool Execution Policies

- TE01: Register only approved banking tools.
- TE02: Require the secure tool executor.
- TE03: Use authenticated customer context.
- TE04: Enforce strict argument validation.
- TE05: Enforce backend-controlled execution limits.
- TE06: Execute tools sequentially in Version 1.
- TE07: Require successful mandatory guardrail auditing.
- TE08: Preserve banking service authorization.
- TE09: Require idempotency for financial mutations.
- TE10: Sanitize tool results.
- TE11: Terminate unsafe processing on security failure.
- TE12: Prohibit agent-controlled confirmation, approval
  and transfer execution.

## 23. Current Verification Status

Step 9.1.3: COMPLETED

The secure tool execution architecture and AI-assisted
transaction workflow are defined.

Runtime implementation, idempotency integration and
security testing remain pending.


## 24. Conversation Memory Architecture

### 24.1 Objectives

- Support multi-turn banking conversations.
- Maintain bounded conversation context.
- Prevent cross-customer information access.
- Protect sensitive conversation information.
- Preserve reliable message ordering.
- Support secure conversation recovery.

### 24.2 Memory Strategy

PostgreSQL is the persistent source of conversation history.

LangChain receives bounded and sanitized conversation
context during agent execution.

Conversation history is untrusted contextual information.

It must not establish authentication, authorization,
customer confirmation or human review approval.

Current financial information must be retrieved from
existing authorized banking services.

### 24.3 Proposed Database Entities

Conversations:

- id: UUID primary key.
- user_id: Foreign key referencing users.
- status: Conversation lifecycle status.
- created_at: Timezone-aware timestamp.
- updated_at: Timezone-aware timestamp.

Conversation messages:

- id: UUID primary key.
- conversation_id: Foreign key referencing conversations.
- role: Validated message role.
- content: Permitted sanitized message content.
- sequence_number: Deterministic message ordering.
- request_id: Trusted backend request correlation ID.
- created_at: Timezone-aware timestamp.

The relationship between users and conversations is
one-to-many.

The relationship between conversations and messages is
one-to-many.

Database constraints, indexes and migration details will
be finalized in Step 9.8.

### 24.4 Context Construction

1. Verify authenticated customer identity.
2. Verify conversation ownership.
3. Retrieve bounded conversation history.
4. Validate stored message roles.
5. Sanitize historical content.
6. Enforce message and token budgets.
7. Construct the model context.
8. Include the validated current customer message.

System instructions must originate from trusted backend
configuration rather than stored conversation messages.

Raw tool traces, internal prompts and model reasoning
must not be persisted as customer conversation history.

### 24.5 Conversation Persistence

Only permitted, validated and sanitized conversation
content may be persisted.

Rejected prompts and invalid model output must not be
stored as raw conversation messages.

Sensitive financial results should be excluded from
persistent memory unless explicitly required and protected.

Conversation persistence must not hold database locks
during external LLM calls.

Concurrent requests must use a backend-controlled
coordination mechanism to prevent inconsistent history.

Message ordering and concurrency control will be
finalized in Step 9.8.

## 25. Conversation and Execution Configuration

| Configuration | Proposed default |
|---|---|
| Maximum history messages | 10 |
| Maximum input length | 2000 characters |
| Maximum output length | 4000 characters |
| Maximum tool-call attempts | 5 |
| Maximum LLM calls per request | 6 |
| LLM timeout per call | 30 seconds |
| Overall execution deadline | 90 seconds |
| Maximum additional LLM retries | 1 |
| Conversation retention | 30 days |

Existing guardrail limits remain the authoritative
input, output and tool execution limits.

New configuration defaults must be validated during
Phase 9 implementation.

The context builder must enforce a total token budget
in addition to the history message limit.

Retries count toward the total LLM call budget.

Each external call must respect the remaining overall
execution deadline.

## 26. Conversation Security Policies

- CM01: Enforce conversation ownership.
- CM02: Authorize conversation retrieval and modification.
- CM03: Retrieve bounded and authorized history.
- CM04: Prevent credential persistence.
- CM05: Exclude raw rejected and invalid content.
- CM06: Treat historical messages as untrusted data.
- CM07: Prohibit memory-based financial authorization.
- CM08: Retrieve current financial data from banking services.
- CM09: Preserve deterministic message ordering.
- CM10: Prevent concurrent conversation state corruption.
- CM11: Enforce retention and deletion policies.
- CM12: Prevent sensitive conversation logging.

Conversation retention and deletion must not remove
required financial records, transaction evidence or
security audit records.

## 27. Agent Failure-Handling Architecture

### 27.1 LLM Provider Failures

Handle:

- Connection failures.
- Request timeouts.
- Provider rate limits.
- Invalid API credentials.
- Provider service failures.
- Invalid or unsupported model responses.

Retry only eligible transient failures.

Retries must respect the remaining execution deadline,
provider retry guidance and backend-controlled limits.

Disable or account for implicit SDK retries.

### 27.2 Tool Execution Failures

Handle:

- Unauthorized tools.
- Invalid tool arguments.
- Exhausted execution limits.
- Banking service failures.
- Ownership validation failures.
- Transaction conflicts.

Mandatory security failures terminate unsafe processing.

Financial mutations must not be automatically retried
without appropriate idempotency protection.

### 27.3 Guardrail and Audit Failures

Mandatory input, tool and output security checks must
fail closed when validation or auditing fails.

Invalid model output must never be returned directly.

Safe fallback responses must originate from trusted
backend templates and must not bypass mandatory
security requirements.

When mandatory auditing is unavailable, return a
generic backend error rather than an agent response.

### 27.4 Conversation Persistence Failures

Conversation persistence failures must not reverse
previously committed banking operations.

The backend must preserve committed transaction state
and recover results from trusted records.

A failed conversation write must not trigger another
financial mutation.

### 27.5 Financial Operation Recovery

If transfer initiation has already committed:

- Do not initiate the same transfer again.
- Recover the transaction using stable operation identity.
- Retrieve current transaction status.
- Return only verified financial information.
- Preserve existing confirmation requirements.

If the transaction outcome is uncertain, the backend
must reconcile the operation before attempting any
further financial mutation.

Durable operation identity and recovery contracts
will be finalized in Step 9.11.

## 28. Safe Logging and Observability

Permitted operational metadata includes:

- Trusted request ID.
- Authorized conversation ID.
- Approved tool name.
- Execution duration.
- LLM call count.
- Tool-call attempt count.
- Token usage metadata.
- Safe error classification.
- Guardrail decision metadata.

Do not log:

- Raw customer messages.
- Raw LLM prompts or responses.
- Raw tool arguments or results.
- Passwords, PINs or OTPs.
- Authentication tokens.
- Gemini API keys.
- Database credentials.
- Raw provider exception messages.

Third-party tracing and telemetry must be disabled
or explicitly configured to prevent sensitive data
exposure.

## 29. Current Verification Status

Step 9.1.4: COMPLETED

Conversation memory, context management, retention,
execution limits and failure-handling policies are
defined at the architecture level.

Database implementation, provider configuration,
concurrency control and runtime verification remain
pending.


## 30. Final Architecture Decisions

| Decision | Selected approach |
|---|---|
| Application architecture | Three-tier architecture |
| LLM provider | Gemini |
| Agent framework | LangChain |
| Tool execution | Sequential and backend-controlled |
| Conversation persistence | PostgreSQL |
| Authentication | Existing JWT authentication |
| Authorization | Existing RBAC permissions |
| Security validation | Existing audited guardrails |
| Banking scope | GR004 implementation in Phase 9 |
| Financial operations | Existing banking services |
| Financial grounding | Verified backend results |
| Transaction confirmation | Existing authenticated APIs |
| Human review | Existing enforcement and Phase 10 workflow |
| Failure strategy | Fail closed |
| Dependency management | pip-tools |
| Deployment | Free-tier compatible |

Django remains excluded from Version 1.

## 31. Existing Component Reuse

Phase 9 must reuse the existing backend components:

- Authentication and authorization dependencies.
- Banking service and repository layers.
- Guardrail configuration and schemas.
- GuardrailService.
- GuardrailAuditService.
- Existing agent output and tool argument schemas.
- Transfer initiation and confirmation services.
- Fraud detection and execution protection.
- Human review enforcement.
- Database session management.
- Centralized exception handling.
- Request correlation and logging.

Existing security controls must not be weakened
to accommodate LLM integration.

## 32. Outstanding Implementation Decisions

The following decisions remain pending:

| Decision | Implementation step |
|---|---|
| Gemini model and dependency compatibility | 9.2 |
| Agent configuration and token budgets | 9.3 |
| Provider timeout and retry implementation | 9.4 |
| Banking scope restriction | 9.5 |
| Conversation database design | 9.8 |
| Conversation concurrency and retention | 9.8 |
| Durable operation identity and recovery | 9.11 |
| Financial response grounding | 9.12 |
| Agent API contracts | 9.13 |
| Operational reliability | 9.14 |
| Security regression testing | 9.15 |

Proposed architecture defaults must be validated
during their corresponding implementation steps.

## 33. Phase 9 Implementation Roadmap

- [x] 9.1 AI Agent Architecture and Design
- [x] 9.2 LLM and LangChain Dependency Setup
- [x] 9.3 Agent Configuration and Data Schemas
- [x] 9.4 Gemini LLM Client Integration
- [ ] 9.5 Prompt Engineering and Banking Scope Restriction
- [ ] 9.6 Banking Tool Development
- [ ] 9.7 Secure Tool Registry and Execution
- [ ] 9.8 Conversation Management and Memory
- [ ] 9.9 LangChain Agent Orchestration
- [ ] 9.10 Agent Guardrail Integration
- [ ] 9.11 AI-Assisted Transaction Workflow
- [ ] 9.12 Agent Response Generation and Financial Grounding
- [ ] 9.13 Agent REST API Development
- [ ] 9.14 Agent Observability and Operational Reliability
- [ ] 9.15 Agent Testing and Security Regression
- [ ] 9.16 Final Verification and Documentation

## 34. Phase 9 Acceptance Criteria

- Gemini integration is operational.
- LangChain orchestration is implemented.
- All six approved banking tools are operational.
- GR004 banking scope restriction is implemented.
- Conversation ownership and privacy are enforced.
- Mandatory guardrail auditing is enforced.
- Financial responses use verified backend results.
- Transfer initiation uses idempotency protection.
- Customer confirmation cannot be bypassed.
- Human review requirements cannot be bypassed.
- Agent REST APIs are authenticated and authorized.
- Provider failures and resource limits are handled.
- Adversarial security tests pass.
- Full regression tests pass.
- Combined statement and branch coverage reaches 97%.
- Architecture and implementation documentation is complete.

Coverage is an engineering target and does not
guarantee complete application security.

## 35. Architecture Limitations

- LLM behaviour is probabilistic.
- Pattern-based guardrails cannot detect every attack.
- Structured output validation alone cannot guarantee
  financial accuracy.
- Provider availability and free-tier limits may change.
- Conversation sanitization requires runtime verification.
- Complete human review functionality requires Phase 10.
- Frontend integration requires Phase 11.
- The application is a simulated banking system.

## 36. Architecture Completion Report

| Substep | Status |
|---|---|
| 9.1.1 Agent responsibilities and architecture | Completed |
| 9.1.2 Request lifecycle and security boundaries | Completed |
| 9.1.3 Tool execution and transaction workflow design | Completed |
| 9.1.4 Conversation memory and failure-handling design | Completed |
| 9.1.5 Architecture documentation and final review | Completed |

Step 9.1: COMPLETED

The architecture is ready for implementation.

No new production code, dependencies or database
migrations were introduced during Step 9.1.

The architecture has not yet been runtime-tested.

Next step:
9.2 LLM and LangChain Dependency Setup


## 37. LLM and LangChain Dependency Setup

### 37.1 Verified Dependency Versions

| Package | Version |
|---|---|
| Python | 3.12.6 |
| FastAPI | 0.165.0 |
| langchain | 1.5.2 |
| langchain-core | 1.9.0 |
| langchain-google-genai | 4.5.4 |
| langchain-protocol | 0.0.22 |
| langgraph | 1.2.25 |
| langgraph-checkpoint | 4.3.2 |
| langgraph-prebuilt | 1.1.3 |
| langgraph-sdk | 0.4.14 |
| langsmith | 0.16.6 |
| google-genai | 3.8.0 |
| guardrails-ai | 0.11.0 |
| guardrails-ai-types | 0.5.0 |
| pydantic | 2.14.4 |
| pydantic-core | 2.50.5 |
| pydantic-settings | 2.16.3 |
| SQLAlchemy | 2.1.9 |
| httpx | 0.29.0 |
| httpx2 | 2.17.1 |
| tenacity | 9.1.4 |

Production and development dependency lock files
are maintained using pip-tools.

### 37.2 Final Gemini Configuration

| Configuration | Value |
|---|---|
| Provider | Google Gemini |
| Model | gemini-3.6-flash |
| Per-call timeout | 60 seconds |
| Proposed overall deadline | 90 seconds |
| Proposed maximum additional retries | 1 |
| Sampling | Model-controlled defaults |
| API key variable | GOOGLE_API_KEY |

Gemini 3.6 Flash replaces the previously proposed
Gemini 3.8 Flash based on successful smoke testing.

The previously proposed 30-second per-call timeout
is replaced by the tested 60-second timeout.

The overall execution deadline remains applicable.

Gemini 3.6 Flash uses fixed sampling defaults.
The configured temperature parameter is ignored.

Model-specific sampling configuration and production
retry enforcement will be handled in Step 9.4.

API credentials must remain outside version control.

Only synthetic banking data may be sent to the
external LLM provider.

### 37.3 Live Smoke Testing

Script:
backend/scripts/gemini_smoke_test.py

| Test | Result |
|---|---|
| Environment configuration | PASSED |
| Gemini SDK connectivity | PASSED |
| LangChain integration | PASSED |
| Structured output | PASSED |
| Function calling | PASSED |

Total: 5 passed out of 5.

The smoke tests are separate from the automated
pytest regression suite.

The synthetic tool call was inspected without
executing any banking operation.

## 38. Dependency Regression Verification

### 38.1 Regression Results

| Metric | Result |
|---|---|
| Passed tests | 3095 |
| Failed tests | 0 |
| Combined coverage | 97.38% |
| Total statements | 3924 |
| Missed statements | 69 |
| Total branches | 924 |
| Partial branches | 56 |
| Warnings | 43 |
| Execution time | 276.18 seconds |
| Pytest collection warnings | 0 |

The previous Phase 8 regression baseline contained
3095 passing tests and 97.38% combined coverage.

The dependency installation introduced no observed
regressions in the existing test suite.

### 38.2 Critical Security Coverage

| Component | Coverage |
|---|---|
| Fraud execution guard | 100.00% |
| Guardrail service | 100.00% |
| Guardrail audit service | 100.00% |
| Input guard | 100.00% |
| Output guard | 100.00% |
| Prompt guard | 100.00% |
| Transaction safety policy | 100.00% |
| Privacy guard | 99.13% |
| Tool guard | 97.44% |
| Transfer confirmation service | 94.37% |
| Transfer execution service | 93.75% |
| Transfer workflow | 85.71% |

### 38.3 Known Warnings

- Six Typer and Click deprecation warnings.
- Thirty-seven Guardrails AI deprecation warnings.
- No pytest collection warnings.

Existing third-party warnings remain documented.

No dependency changes are required at this stage.

### 38.4 Verification Limitations

- Smoke testing verifies basic provider capabilities.
- Provider availability and quotas may change.
- Production agent orchestration is not implemented.
- GR004 banking scope implementation remains pending.
- Production retry and deadline enforcement remain pending.
- Existing regression coverage does not establish
  security of future agent functionality.
- Absence of unintended external network calls was
  not independently verified by the regression report.

## 39. Step 9.2 Completion Report

| Substep | Status |
|---|---|
| 9.2.1 Existing dependency and environment verification | Completed |
| 9.2.2 LangChain and Gemini package compatibility | Completed |
| 9.2.3 Dependency installation and lock files | Completed |
| 9.2.4 Gemini API key and model configuration | Completed |
| 9.2.5 LLM connectivity and smoke testing | Completed |
| 9.2.6 Regression testing and documentation | Completed |

Step 9.2: COMPLETED

The Gemini and LangChain dependency environment
is ready for agent implementation.

Next step:
9.3 Agent Configuration and Data Schemas

## 40. Agent Configuration and Environment Settings

Centralized agent configuration is implemented in `backend/app/core/config.py` using Pydantic Settings.

| Configuration | Default |
|---|---|
| Gemini model | gemini-3.6-flash |
| Temperature | 0.0 |
| Gemini timeout | 60 seconds |
| Maximum retries | 1 |
| Agent execution deadline | 90 seconds |
| Maximum LLM calls | 6 |
| Maximum tool calls | 5 |
| Maximum input length | 2,000 characters |
| Maximum output length | 4,000 characters |
| Conversation history limit | 10 messages |
| Conversation retention | 30 days |

The Google API key is represented using SecretStr and is required before initializing the Gemini client.

Input, output and tool-call limits reuse the centralized guardrail configuration.

The selected Gemini model uses fixed sampling defaults. The configured temperature may be ignored by the provider.

Runtime enforcement of execution limits, retry budgets and retention will be implemented in subsequent steps.

## 41. Agent Data Schemas

The following modules establish validated communication contracts for the banking agent.

| Module | Responsibility |
|---|---|
| agent_chat.py | Chat request and response validation |
| agent_conversation.py | Conversation metadata, message history and pagination |
| agent_tool_result.py | Validated banking tool results |
| agent_context.py | Trusted execution context and tool permission mapping |
| agent_error.py | Standardized agent error codes and responses |
| agent_output.py | Structured LLM output validation |
| agent_tool.py | Banking tool argument validation |

Existing agent output and tool argument schemas are reused without duplicating their contracts.

### 41.1 Security Decisions

- Reject unknown and unauthorized request fields.
- Validate non-nil UUID identifiers.
- Enforce configured message length limits.
- Normalize response timestamps to UTC.
- Preserve financial precision using Decimal.
- Restrict account information to masked account numbers.
- Exclude unnecessary free-text fields from tool result schemas.
- Preserve actual banking transaction statuses.
- Separate trusted execution context from LLM-controlled arguments.
- Use standardized error codes and fixed public error messages.
- Validate conversation history ordering and consistency.
- Apply immutable schema configurations.

### 41.2 Trusted Execution Context

The execution context contains backend-controlled customer, request and conversation identifiers.

All banking tools require AGENT_USE permission together with their respective banking permissions.

Context construction must follow successful authentication, authorization and conversation ownership verification.

The execution context must not be exposed to the LLM.

### 41.3 Tool Result Contract

Tool results distinguish successful tool execution from actual banking transaction completion.

Successful results contain validated tool-specific data. Failed results contain standardized error codes without raw exception details.

Transfer initiation does not authorize or execute a new fund transfer.

Existing confirmation, fraud detection and human review requirements remain authoritative.

## 42. Configuration and Schema Testing

Step 9.3 introduced 249 additional tests.

| Step | Test count |
|---|---:|
| 9.3.1 Agent configuration | 28 |
| 9.3.2 Chat schemas | 41 |
| 9.3.3 Conversation schemas | 39 |
| 9.3.4 Tool result schemas | 47 |
| 9.3.5 Execution context | 33 |
| 9.3.6 Agent error schemas | 33 |
| 9.3.7 Cross-component contract tests | 28 |
| Total | 249 |

Testing covers schema validation, configuration consistency, financial precision, UUID validation, authorization contracts, response classification, pagination, serialization and error response safety.

## 43. Final Regression Verification

Verification date: December 9, 2026.

Environment: Windows, Python 3.12.6.

| Metric | Result |
|---|---|
| Dependency verification | Passed |
| Tests collected | 3,344 |
| Collection time | 7.37 seconds |
| Tests passed | 3,344 |
| Failed tests | 0 |
| Warnings | 43 |
| Execution time | 355.28 seconds |
| Statements | 4,250 |
| Missed statements | 69 |
| Branches | 986 |
| Partial branches | 56 |
| Combined coverage | 97.57% |
| Required coverage | 97% |
| Acceptance status | Passed |

### 43.1 Agent Module Coverage

| Module | Combined coverage |
|---|---:|
| core/config.py | 98.59% |
| agent_chat.py | 100% |
| agent_conversation.py | 100% |
| agent_context.py | 100% |
| agent_error.py | 100% |
| agent_output.py | 100% |
| agent_tool.py | 100% |
| agent_tool_result.py | 100% |

Coverage increased from 97.38% to 97.57%.

The existing 43 dependency deprecation warnings remain unchanged.

### 43.2 Remaining Implementation Requirements

Schema validation does not independently establish authentication, resource ownership, financial grounding or runtime safety.

The following capabilities remain pending:

- Gemini client initialization and runtime timeout enforcement.
- Banking scope restriction.
- Secure banking tool execution and result mapping.
- Persistent conversation management and retention enforcement.
- LangChain agent orchestration.
- Audited guardrail integration.
- AI-assisted transaction workflows.
- Agent REST API endpoints and error handling integration.
- Operational monitoring and end-to-end security testing.

Step 9.3 – Agent Configuration and Data Schemas is complete.

Next step: 9.4 – Gemini LLM Client Integration.

## 44. Gemini LLM Client Integration

- [x] 9.4.1 Gemini Client Architecture and Design
- [x] 9.4.2 Gemini Client Factory and Initialization
- [x] 9.4.3 LLM Invocation and Structured Response Handling
- [x] 9.4.4 Timeout and Execution Deadline Management
- [x] 9.4.5 Retry and Rate Limit Handling
- [x] 9.4.6 Provider Error Classification and Safe Exception Mapping
- [x] 9.4.7 Gemini Client Testing and Live Verification
- [x] 9.4.8 Regression Testing and Documentation

### 44.1 Implementation

The asynchronous Gemini client uses LangChain ChatGoogleGenerativeAI with lazy initialization, validated settings and structured AgentOutput responses. The configured model is gemini-3.6-flash. Provider credentials are required only when creating the client. Provider errors are mapped to safe agent exceptions without returning raw provider messages.

| Module | Responsibility |
|---|---|
| factory.py | Provider initialization and explicit SDK retry configuration |
| gemini_client.py | Asynchronous invocation and structured response validation |
| deadline.py | Monotonic execution deadline and remaining timeout |
| retry_policy.py | Bounded retry and shared LLM call budget |
| error_mapper.py | Provider error classification and safe exception mapping |

### 44.2 Execution and retry controls

- Default provider timeout: 60 seconds; overall deadline: 90 seconds. The earlier proposed 30-second timeout is superseded.
- Maximum six LLM attempts per request, including retries, when the same budget is shared across invocations.
- Maximum one additional retry per invocation, with a fixed one-second delay.
- Explicit provider retry configuration uses max_retries=0; installed SDK source was inspected to verify single-attempt behavior.
- Eligible transient failures include HTTP 429, 500, 502, 503 and 504 and recognized network failures. Permanent failures and invalid structured responses are not retried.
- Retry-After accepts supported numeric and HTTP-date hints within the fixed delay; longer or malformed hints suppress retries. Missing hints use the default delay. Provider JSON RetryInfo is not implemented.
- Each invocation is bounded by the remaining deadline. Local cancellation does not guarantee that remote processing stops.
- No banking tools are executed by this client. Structured output validation does not establish financial accuracy or authorization.

### 44.3 Telemetry protection

Application package initialization and test bootstrap set OTEL_SDK_DISABLED=true, LANGSMITH_TRACING=false and LANGCHAIN_TRACING_V2=false before relevant dependency imports. Conflicting inherited settings are overridden for Version 1. Existing application logging and database auditing are preserved.

An initial full regression passed 3,652 tests but reported a failed external span export and closed-stream logging error. With diagnostic environment settings, 271 targeted tests passed without those errors. Three configuration tests were added and the user confirmed the subsequent targeted regression passed. The final full regression showed no telemetry export or closed-stream logging errors. This does not prove all third-party telemetry is disabled, particularly instrumentation initialized before application import. Deployment initialization and outbound data controls remain subject to later verification.

## 45. Gemini Client Verification

The standalone live verification passed nine checks using synthetic input. The final full regression was executed on Windows with Python 3.12.6.

| Metric | Result |
|---|---:|
| Previous baseline | 3,344 |
| Tests passed | 3,655 |
| Additional tests | 311 |
| Failed tests | 0 |
| Warnings | 43 |
| Execution time (seconds) | 286.58 |
| Statements | 4,498 |
| Missed statements | 72 |
| Branches | 1,076 |
| Partial branches | 59 |
| Combined coverage | 97.61% |
| Required coverage | 97% |

Dependency check: no broken requirements found.

| LLM module | Combined coverage |
|---|---:|
| deadline.py | 100% |
| error_mapper.py | 95.20% |
| factory.py | 100% |
| gemini_client.py | 100% |
| retry_policy.py | 100% |

The error mapper retains three uncovered statements (63, 74, 82) and three partial branches. Dependency deprecation warnings remain. Coverage is not a guarantee of security.

## 46. Step 9.4 Completion

Implementation and technical verification: COMPLETED. Documentation prepared; final Git commit pending local confirmation.

Phase 9 completed implementation steps: 4/16 (25% by step count). Overall completed phases: 8/13 (61.54% by phase count, not effort).

## 47. Prompt Security Implementation (Step 9.5)

The centralized system prompt, deterministic banking scope classifier and GR004 scope guard restrict the agent to approved banking capabilities. GR004 follows GR001–GR003. Unsupported or mixed requests are blocked; ambiguous requests require clarification. Mandatory audit failure blocks processing. The prompt builder validates history roles, ordering and typed tool results, separating trusted instructions from untrusted data. History is bounded to ten messages, with an injected 8,192-token budget and 32,768 UTF-8 content-byte limit. Provider-specific token counting and trusted conversation retrieval remain integration requirements.

Recorded verification: 3,900 regression tests passed at 9.5.5; 3,950 passed at 9.5.6. Adversarial hardening was subsequently implemented. Final 9.5.8 regression statistics and documentation commit are not explicitly confirmed in the available record; this historical closure item remains open.

## 48. Banking Tool Implementation (Step 9.6)

All six internal handlers are implemented under `backend/app/agents/tools/`. They use the trusted AgentExecutionContext, approved argument and result schemas, and existing banking services. These handlers are not public APIs or direct Gemini tools. The authenticated caller must establish context and perform mandatory audited validation before dispatch.

| Tool | Existing service | Required permission (in addition to AGENT_USE) |
|---|---|---|
| get_accounts | AccountService.list_accounts | ACCOUNT_READ |
| get_account_balance | AccountService.get_balance | ACCOUNT_READ |
| get_beneficiaries | BeneficiaryService.list_beneficiaries | BENEFICIARY_READ |
| get_transaction_history | TransactionHistoryService.list_transactions | TRANSACTION_READ |
| get_transaction_status | TransactionHistoryService.get_transaction | TRANSACTION_READ |
| initiate_transfer | TransferService.initiate_transfer | TRANSFER_INITIATE |

Account numbers are masked; unnecessary descriptions, nicknames and timestamps are excluded from model-facing results. Transaction amounts retain Decimal precision. History is scoped to customer-initiated transactions, with limit 1–100 and offset 0–10,000. Result contracts validate uniqueness and pagination consistency. Service errors are mapped to standardized safe failure codes; raw exception text is excluded.

### 48.1 Transfer initiation boundary

The transfer handler requires a separate backend-supplied UUID idempotency key. It validates the transfer payload and invokes the existing transfer service once. The service owns transaction creation, fraud assessment, review routing, confirmation issuance and transactional auditing. The handler validates the returned transaction against the request and exposes only the approved summary. It cannot confirm, approve or execute fund movement. A failure after invocation is not proof of rollback; uncertain mutations must not be retried automatically. Durable operation identity, intent binding and recovery across requests remain Step 9.11 requirements.

### 48.2 Security hardening and verification

Step 9.6.8 hardened forged-extra metadata rejection in get_accounts, get_beneficiaries and get_transaction_history, and added account collection and item type checks. The adversarial test suite contains 12 parameterized cases. Six database integration tests cover account isolation and masking, balance ownership, active beneficiary filtering, history pagination, transaction status ownership, and transfer replay/conflict handling with persisted fraud assessment and confirmation and unchanged balances.

The user confirmed all 29 verification checklist items, including adversarial tests, database integration tests, all six tool unit suites, contract tests, full regression, coverage target of at least 97%, dependency verification and staged changes. Exact final measured counts, coverage and runtime were not supplied. These results are user-confirmed, not independently executed in the documentation environment.

## 49. Step 9.6 Closure and Next Implementation Boundary

Implementation and technical verification: complete (8/8 substeps). Final documentation and Git commit subsequently confirmed by the user. No new dependencies or migrations were introduced by the banking handlers.

The secure registry and mandatory audited executor (9.7) must be implemented before model-driven dispatch. It must enforce the six-tool allowlist, trusted context, strict argument validation, successful audit persistence, sequential execution, backend attempt budget including rejected calls, safe result mapping and trusted execution evidence. No database transaction may remain open during external LLM calls. Financial mutation retries must remain prohibited without trusted recovery.

Conversation persistence (9.8), orchestration (9.9), full guardrail integration (9.10), durable transfer workflow (9.11), financial grounding (9.12), REST APIs (9.13), operational reliability (9.14), end-to-end security testing (9.15) and final verification (9.16) remain pending. Phase 10 implements the complete reviewer workflow. No later requirement is waived by Step 9.6 closure.

Next at the time of Step 9.6 closure: Step 9.7 – Secure Tool Registry and Execution.


## 50. Secure Tool Registry and Execution (Step 9.7)

Implementation through 9.7.14 was confirmed by the user, including local testing and Git commits. This section describes the implemented backend execution boundary. Apply and commit this closure documentation only after the final 9.7.15 verification commands succeed.

### 50.1 Components and responsibilities

All modules below are under `backend/app/agents/tools/`.

| Module | Responsibility |
|---|---|
| tool_registry.py | Immutable allowlist of six approved banking tools, typed argument/result contracts, service binding and access metadata |
| tool_authorization.py | Trusted authenticated customer and conversation-owner context; tool-specific permissions |
| tool_execution_budget.py | Request-scoped attempt accounting, deadline checks and sequential execution ownership |
| tool_call_validation.py | Strict validation of untrusted tool names, JSON arguments and guardrail evaluation contracts |
| audited_tool_validation.py | Mandatory audited admission and safe denial; no dispatch after audit persistence failure |
| banking_service_dispatch.py | Approved service invocation using a short-lived clean session |
| financial_mutation_guard.py | Trusted operation/intent binding, stable per-customer operation key and one-shot dispatch |
| tool_result_validation.py | Strict typed validation and reconstruction of tool results before release |
| tool_execution_evidence.py | Bounded request-scoped backend-only evidence and reconciliation status |
| secure_tool_executor.py | Unified synchronous/asynchronous execution boundary with shared ownership, deadlines and safe failure handling |

Only get_accounts, get_account_balance, get_beneficiaries, get_transaction_history, get_transaction_status and initiate_transfer are available. No tool for customer confirmation, review approval, fraud-policy changes, SQL execution or direct fund movement is registered. The model supplies only a proposed tool name and serialized arguments, never trusted identity, permissions, service instances, counters or operation bindings.

### 50.2 Execution lifecycle

1. The trusted caller authenticates the customer and establishes conversation ownership before constructing one request-scoped executor. A context object alone does not authenticate a caller.
2. Acquire execution ownership and check the shared request deadline; reserve an attempt using the backend-controlled default maximum of five calls. Invalid attempts count when admitted to the budget; exhausted or overlapping calls cannot dispatch.
3. Evaluate tool guardrails using the existing audited service. Strictly verify the evaluated stage, decision, policy and argument type. Mandatory independent audit persistence must succeed before banking dispatch.
4. Resolve the immutable registry entry and enforce AGENT_USE and the tool-specific permission. Rejections outside evaluation require safe denial handling. An ALLOW audit records a guardrail decision, not authorization to move money.
5. Open a separate clean banking session, construct the approved service and invoke its approved handler once. The service owns its transaction; no model or external provider call occurs within this banking session.
6. For initiation, enforce independently established intent and operation identity. Derive the stable backend idempotency key from the customer and operation ID, not from financial details alone. Never retry automatically.
7. Close the session and recheck the deadline. Validate the exact typed result, request/tool identifiers and relevant argument bindings. Keep execution evidence on the backend; return only a validated result or safe error.
8. Release execution ownership even when errors occur. Async calls offload the whole operation to a worker; cancellation is cooperative and the worker must drain before ownership is released. Cancellation or deadline expiry does not undo a committed mutation.

### 50.3 Financial safety and reconciliation

Transfer initiation creates or retrieves a pending transaction through the existing banking workflow. Fraud assessment, review routing, confirmation issuance and transaction auditing remain service responsibilities. Initiation does not move funds and cannot bypass customer confirmation or required human review.

The corrected 9.7.14 database tests explicitly verify that **successful transfer initiation retains a reconciliation requirement**, including successful idempotent replay. SUCCEEDED records a validated handler result, not settled funds or delivery to a customer. Read-only successes do not require reconciliation. Financial failures after dispatch or a lost result remain conservative; UNCERTAIN requires recovery rather than an automatic retry. Reconciliation remains tied to the trusted operation identifier. A new executor can reuse the same trusted operation identity for idempotent replay; this is not a durable operation store or cross-request authorization protocol.

Durable operation identity, recovery, confirmation coordination and restart-safe reconciliation are Step 9.11 requirements. Review actions remain Phase 10 responsibilities.

### 50.4 Original architecture requirement traceability

| Requirement | Implementation / verification |
|---|---|
| TE01 approved tools only | Immutable registry; forbidden-name tests |
| TE02 secure executor | Unified entry point; assembly and integration tests |
| TE03 authenticated customer | Trusted authorization; cross-customer isolation tests |
| TE04 strict argument validation | Tool guardrails and exact schemas; malformed and extra-field tests |
| TE05 backend limits | Budget and deadline checks; exhaustion tests |
| TE06 sequential execution | Request-scoped ownership and async reliability tests |
| TE07 mandatory audit | Real committed ALLOW/BLOCK rows; audit foreign-key failure prevents dispatch |
| TE08 service authorization | Existing service/repository ownership checks; database isolation tests |
| TE09 idempotent financial initiation | Trusted operation binding; replay, conflict and concurrent duplicate tests |
| TE10 sanitized results | Exact typed reconstruction, masking and safe errors |
| TE11 fail closed | Validation, audit, budget and deadline failure tests |
| TE12 no confirmation/approval/execution | Registry restriction; unchanged balances and unconsumed confirmations |

These are verified at the executor boundary, not an end-to-end proof of the eventual public agent API. Later orchestration must use the executor exclusively, never expose raw banking handlers or trust model-generated evidence.

### 50.5 Verification evidence

- Steps 9.7.1–9.7.13: user confirmed implementation, testing and commits.
- Step 9.7.14: user confirmed the final corrected database integration tests and Git commit. The latest corrected test file is the authoritative baseline; it contains nine test functions and twelve parameterized test cases.
- Real database integration verifies all six tools, masked account numbers, customer isolation, audit commit before dispatch, foreign-key audit failure, blocked proposal auditing, replay/conflict handling, concurrent idempotency, one fraud assessment and confirmation, unchanged balances, async dispatch and exhausted-budget denial.
- Test fixtures use independently committed synthetic records in banking_agent_test_db under banking_test_app. Service and audit session factories are bound to the isolated test database. No live Gemini call or running FastAPI server is required.
- Exact final regression counts, coverage percentages and timings for 9.7 were not supplied. Do not substitute earlier coverage figures or claim independently executed local tests.
- Final closure gate: dependency check, complete regression with combined statement/branch coverage of at least 97%, security review, documentation verification and Git commit. The final run and commit are pending until the user completes them.

## 51. Step 9.7 Closure and Next Implementation Boundary

All fourteen implementation/testing substeps are user-confirmed. Step 9.7.15 supplies the final verification procedure and documentation; the section is considered closed only after the local gate and documentation commit succeed. No dependency change or database migration is necessary for 9.7.15.

Next: Step 9.8 – Conversation Management and Memory. Establish persisted conversation ownership, message integrity, bounded retrieval, retention, concurrency and failure handling before LangChain orchestration in 9.9. Steps 9.10–9.16 and Phases 10–13 remain mandatory. Conversation ownership supplied to the executor is a trusted caller contract, not a replacement for the future conversation repository.