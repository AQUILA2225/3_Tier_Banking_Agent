# Step 9.7.1 – Secure Tool Execution Architecture and Contract Verification

Status: original design approved; implementation and testing through 9.7.14 and associated commits subsequently confirmed by the user. Final closure is conditional on 9.7.15 verification and documentation commit.

## Existing contracts

| Tool | Arguments | Success | Service method |
|---|---|---|---|
| get_accounts | GetAccountsArguments | AccountsSuccess | AccountService.list_accounts |
| get_account_balance | GetAccountBalanceArguments | BalanceSuccess | AccountService.get_balance |
| get_beneficiaries | GetBeneficiariesArguments | BeneficiariesSuccess | BeneficiaryService.list_beneficiaries |
| get_transaction_history | GetTransactionHistoryArguments | HistorySuccess | TransactionHistoryService.list_transactions |
| get_transaction_status | GetTransactionStatusArguments | TransactionStatusSuccess | TransactionHistoryService.get_transaction |
| initiate_transfer | InitiateTransferArguments | InitiateTransferSuccess | TransferService.initiate_transfer |

All handlers require keyword-only context, arguments and service. Transfer additionally requires a trusted UUID idempotency_key. All return their concrete success type or ToolFailure. No model-supplied identity or key. Existing schemas remain unchanged.

## Execution contract

1. Establish authenticated customer and authorized conversation context at trusted entry point. Context is not proof of authentication. Do not accept it from the model. Invalid context must not reach a service; use safe rejection and audit only with verified identifiers.
2. Acquire request-scoped non-reentrant execution ownership; reject overlapping calls. Check deadline. Reserve attempt before evaluating an untrusted proposal; use pre-reservation count as completed_calls. Default limit five. Rejected attempts consume available budget; exhausted proposals cannot dispatch and must be audited. Counters cannot be reset by model input. Do not allow concurrent calls to evade accounting.
3. Call GuardrailService.evaluate_tool_audited(tool_name, arguments_json, completed_calls=previous_count, user_id=context.user_id, request_id=context.request_id). Reuse existing allowlist, JSON limits, argument schemas, description privacy and injection checks. Validate evaluation stage, decision, checks and exact argument class. Require mandatory independent audit success. Permission rejection and other early failures require safe audit handling; never fabricate an ALLOW audit for a rejected operation. Do not release arguments after audit failure.
4. Resolve only immutable approved registry entries; enforce AGENT_USE and tool-specific permission. No dynamic import or arbitrary callable from model. No direct LangChain binding of service handlers.
5. Open a clean short-lived banking session only after validation and audit. Existing services own db.begin() and commit/rollback. Close resources on every path. No open DB transaction while awaiting LLM. Independent audit uses its own SessionLocal.begin().
6. For transfer, require trusted operation identity and validated intent binding; reuse key for same operation, reject conflicting payloads, never derive identity solely from identical financial details. No automatic retries. No confirmation, approval or execution methods exposed. Durable cross-request identity/recovery remains 9.11; until then mutation dispatch requires trusted operation information, not an LLM guess.
7. Invoke exactly one handler. Validate exact concrete result class, status, tool name, request ID and nested data. Revalidate from trusted typed fields without coercing Decimal to float or exposing descriptions. Unknown tool names cannot be represented by ToolFailure; use existing safe AgentException instead. Treat all service failures after mutation dispatch conservatively; no inference of rollback from failure code. Preserve recovery requirement even if result validation or evidence recording fails.
8. Record request-bound execution evidence from verified results only; distinguish attempted, blocked, dispatched, successful and uncertain outcomes. Evidence is backend-only; no model fabrication. Safe logs omit raw payloads, secrets and exception messages. Release execution ownership and close session in finally. Deadline expiration after commit cannot undo committed effects.

## Roadmap and acceptance

9.7.1 contract verification; 9.7.2 immutable registry; 9.7.3 trusted context and authorization; 9.7.4 budget and sequential execution; 9.7.5 validation and guardrails; 9.7.6 mandatory auditing; 9.7.7 dispatch; 9.7.8 mutation protection; 9.7.9 result validation; 9.7.10 evidence; 9.7.11 assembly; 9.7.12 reliability; 9.7.13 adversarial tests; 9.7.14 database integration; 9.7.15 final verification and documentation.

All TE01–TE12 remain mandatory. No new dependency or migration proposed for this design step. At the original 9.7.1 design stage, no production executor was implemented. The contract tests check signatures, exact allowlist, schema metadata, customer permission mapping, audited interface and default budget; they do not prove runtime security. Later implementation and local pytest completion through 9.7.14 were confirmed by the user. Historical 9.5.8 closure remains unconfirmed. Step 9.6 final documentation and commit confirmed by user.


## Final implementation notes (Step 9.7.15)

The original TE01–TE12 contract remains unchanged. See agent_architecture.md, sections 50–51, for the implemented module map, execution lifecycle, requirement traceability and closure gate.

The final corrected database suite distinguishes successfully validated initiation from settlement: a successful initiation retains reconciliation status. A post-dispatch uncertainty must not lead to automatic retries. Rebuilding the executor with the same trusted operation ID is permitted by the idempotency contract, but durable operation ownership and restart-safe recovery remain Step 9.11 requirements.

The user confirmed testing and Git commits through 9.7.14. Exact aggregate counts and coverage for Step 9.7 were not provided. Commit this closure documentation only after the final full regression and coverage gate succeed. Conversation ownership persistence, end-to-end orchestration, API exposure and full financial grounding remain later implementation requirements.
