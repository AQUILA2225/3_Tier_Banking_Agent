# LangChain Agent Orchestration Design

## 1. Objective

Integrate the existing Gemini client, LangChain prompt builder, conversation memory and secure banking tool executor into a backend-controlled agent workflow.

## 2. Existing Components

- Gemini LLM client.
- Agent configuration and validated schemas.
- Banking system prompt and prompt builder.
- Immutable banking tool registry.
- Secure audited tool executor.
- Conversation authorization service.
- Conversation claim service.
- Conversation history service.
- LangChain memory adapter.
- Conversation persistence service.

Existing contracts must be reused rather than duplicated.

## 3. Orchestration Strategy

Use an explicit backend-controlled execution loop with LangChain message construction and structured Gemini invocation.

The LLM proposes actions. The trusted backend validates, authorizes and executes permitted actions.

Automatic or unguarded LangChain tool dispatch is prohibited.

## 4. Execution State

Request-scoped execution state must track:

- Trusted customer identity.
- Conversation identifier.
- Request identifier.
- Conversation claim generation.
- Validated customer message.
- Shared execution deadline.
- LLM invocation budget.
- Tool execution budget.
- Validated tool results.
- Trusted execution evidence.
- Candidate final response.
- Execution and reconciliation status.

The LLM must not modify trusted execution state.

## 5. Request Lifecycle

1. Establish authenticated customer identity.
2. Verify conversation ownership.
3. Acquire the conversation request claim.
4. Establish the shared execution deadline and budgets.
5. Perform mandatory input validation and auditing.
6. Retrieve authorized conversation history.
7. Construct validated LangChain messages.
8. Invoke Gemini using the existing structured client.
9. Validate the model-proposed action.
10. Route permitted tool proposals through the secure executor.
11. Incorporate validated tool results into subsequent model context.
12. Continue within the remaining execution budget.
13. Validate and ground the candidate final response.
14. Persist the permitted conversation message pair atomically.
15. Release or conservatively reconcile the request claim.

Steps requiring later guardrail, financial recovery and grounding integration must remain fail-closed until their trusted contracts are available.

## 6. Approved Banking Tools

- get_accounts
- get_account_balance
- get_beneficiaries
- get_transaction_history
- get_transaction_status
- initiate_transfer

The existing secure tool executor remains the exclusive banking tool execution boundary.

Transfer initiation must remain unavailable to orchestration unless all trusted operation binding and authorization prerequisites are satisfied.

## 7. Execution Limits

- Maximum LLM calls: 6, including retries.
- Maximum tool-call attempts: 5.
- Overall execution deadline: 90 seconds.
- Maximum conversation history: 10 messages.
- Maximum prompt tokens: 8192.
- Maximum prompt bytes: 32768.
- Sequential tool execution only.

Existing configuration and guardrail limits remain authoritative.

A single shared deadline and request-scoped budgets must be reused throughout execution.

## 8. Security Requirements

- Never trust model-generated identity or permissions.
- Never bypass the secure tool executor.
- Never use conversation history as financial authorization.
- Never expose raw database records or provider exceptions.
- Never hold database transactions open during external LLM calls.
- Never automatically retry financial mutations.
- Never treat expired conversation claims as proof of safe recovery.
- Never permit the model to confirm or approve transactions.
- Never return unvalidated model output as a customer response.
- Never bypass mandatory guardrail auditing.

## 9. Failure Handling

Handle provider failures, invalid model responses, unauthorized actions, exhausted budgets, deadline expiration, stale claims and persistence failures.

Use standardized safe errors.

Uncertain financial operations require trusted reconciliation.

Conversation persistence failure must not cause another financial mutation.

## 10. Implementation Roadmap

- [X] 9.9.1 Orchestration Architecture and Contract Verification
- [X] 9.9.2 Agent Execution State and Context
- [X] 9.9.3 Request Initialization and Conversation Claim

### Components Implemented

- AgentRequestInitializer
- Strict request revalidation
- Authenticated customer eligibility checks
- Conversation creation and ownership verification
- Exclusive conversation claim acquisition
- Server-generated request identity
- Shared execution deadline
- Request-scoped LLM and tool budgets
- Request-scoped execution evidence
- AgentExecutionState initialization
- Current claim verification
- Safe initialization failure cleanup

### Security Guarantees

- Customer and model payloads cannot assign execution identities.
- Conversation claims must be acquired before execution.
- Expired unresolved claims are not automatically replaced.
- Initialization does not invoke banking tools or the LLM.
- Failed initialization attempts release acquired claims only
  when no execution or financial dispatch has occurred.
- Failed claim cleanup is treated as an internal error.
- Raw exception details are not exposed in cleanup logs.

### Verification

- Request initialization unit tests
- Related component regression tests
- Full unit regression tests
- Python compilation verification
- Dependency consistency verification

### Dependencies and Database

- No new dependencies.
- No new database migrations.

### Remaining Boundaries

- Production authentication and session lifecycle integration.
- Mandatory audited input and output guardrails.
- Runtime claim recovery and financial reconciliation.
- PostgreSQL orchestration integration testing.
- Production API exposure remains disabled.

- [X] 9.9.4 LangChain Prompt and Memory Integration

- Extended the existing LangChainMemoryAdapter with build_for_execution().
- Prompt construction now obtains customer, conversation and request identifiers from AgentExecutionState.
- Revalidates the trusted ToolAuthorization context before accessing memory.
- Checks the shared execution deadline before and after prompt construction.
- Reuses ConversationHistoryService and PromptBuilder without duplicating their validation logic.
- Preserves complete-turn history trimming and existing prompt token and byte limits.
- Accepts only INITIALIZED and RUNNING execution states.
- Does not invoke Gemini, execute tools, or persist conversation messages.
- No database migration or new dependency required.

- [ ] 9.9.5 Gemini Structured Invocation Integration
- [ ] 9.9.6 Agent Decision and Action Routing
- [ ] 9.9.7 Secure Tool Executor Integration
- [ ] 9.9.8 Iterative Agent Execution Loop
- [ ] 9.9.9 Execution Budget and Deadline Enforcement
- [ ] 9.9.10 Response and Conversation Persistence Integration
- [ ] 9.9.11 Failure Handling and Claim Recovery
- [ ] 9.9.12 Orchestration Unit Testing
- [ ] 9.9.13 Integration and Adversarial Testing
- [ ] 9.9.14 Final Verification and Documentation

## 11. Acceptance Criteria

- Existing Gemini and LangChain contracts are reused.
- Conversation ownership is enforced.
- All banking tool dispatch uses the secure executor.
- Shared execution limits are enforced.
- Invalid model actions cannot trigger unauthorized operations.
- Conversation persistence remains atomic.
- Failure handling preserves committed financial state.
- Unit, integration and adversarial tests pass.
- Full regression tests pass.
- Combined statement and branch coverage meets the existing 97% target.
- Technical documentation is completed.

## 12. Implementation Boundaries

Step 9.9 establishes orchestration components and controlled integration.

Full guardrail lifecycle integration remains Step 9.10.

Durable financial operation identity and recovery remain Step 9.11.

Financial response grounding remains Step 9.12.

REST API exposure remains Step 9.13.

No production endpoint may expose an incomplete security workflow.

## 13. Current Status

Architecture design prepared.

Local contract verification is required before completing Step 9.9.1.

No new production code, dependencies or database migrations are introduced in this substep.