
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

