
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
- [ ] 9.1.2 Request lifecycle and security boundaries
- [ ] 9.1.3 Tool execution and transaction workflow design
- [ ] 9.1.4 Conversation memory and failure-handling design
- [ ] 9.1.5 Architecture documentation and final review

## 11. Current Status

Step 9.1.1: COMPLETED

The architecture is defined at the design level.
Agent implementation and dependency setup are pending.
