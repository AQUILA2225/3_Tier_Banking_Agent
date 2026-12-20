# Step 9.8.1 – Conversation Architecture and Contract Verification

Status: design and contract verification prepared; local pytest and Git commit pending.

## Scope and existing contracts

Follow sections 24–26 and 50–51 of agent_architecture.md. PostgreSQL is the source of truth; LangChain receives bounded, sanitized history, not authorization evidence. Reuse the existing Python 3.12, SQLAlchemy, Alembic, Pydantic, Guardrails AI and LangChain dependencies.

| Existing component | Contract |
|---|---|
| app.schemas.agent_conversation.ConversationStatus | ACTIVE, CLOSED |
| app.schemas.agent_conversation.MessageRole | USER, ASSISTANT only |
| ConversationResponse | conversation_id, status, created_at, updated_at |
| ConversationMessageResponse | message_id, conversation_id, request_id, role, content, sequence_number, created_at |
| ConversationListResponse / ConversationHistoryResponse | Immutable bounded pages; limit 1–100, offset 0–10000, has_more; history identifiers and order validated |
| app.core.config.Settings | agent_history_limit (default 10, maximum 10), agent_retention_days (default 30, maximum 30); existing guardrail-derived input/output/tool limits |
| app.agents.prompts.prompt_builder.PromptBuilder | Trusted token counter, history limit at most 10, prompt budget at most 8192 tokens, content budget 32768 UTF-8 bytes; validates conversation/request IDs and order; USER -> HumanMessage, ASSISTANT -> AIMessage |
| app.agents.tools.tool_authorization.ToolAuthorization | An already-authenticated active customer and a verified conversation owner are required; the context is not independent proof of ownership |
| app.agents.tools.secure_tool_executor.SecureToolExecutor | Existing audited banking execution boundary; no direct model access or authorization from conversational text |

Response schemas are not persistence models. Existing schema validation and prompt builder checks do not authenticate a conversation or establish the provenance of stored content. No production code change or migration is required at 9.8.1.

## Data model design (to be implemented in 9.8.2–9.8.4)

Use project model conventions and the existing declarative Base. Preserve existing financial records and foreign keys.

### conversations

- UUID primary key id; nonzero identifier.
- Non-null user_id referencing users.id; use the existing restrictive deletion conventions, verify owner index.
- status: ACTIVE or CLOSED; default ACTIVE.
- Timezone-aware created_at and updated_at; updated_at >= created_at.
- Deterministic listing order updated_at DESC, id DESC; composite owner/list index.
- Store or derive monotonically allocated last sequence; protect sequence allocation by locking the owning conversation in a short DB transaction. INT32 upper bound 2147483647 matches schema.
- Proposed additional request-lease metadata: active request UUID, expiry, monotonically increasing fencing generation (or a similarly safe persistent claim token). Finalize in 9.8.2/9.8.13; no local-process-only lock for production concurrency. Lease metadata must not be public.

### conversation_messages

- UUID primary key id; nonzero identifier.
- Non-null conversation_id referencing conversations.id; dependent message deletion only through conversation lifecycle.
- role USER or ASSISTANT; no SYSTEM, TOOL, privileged instructions or tool traces.
- Non-null sanitized content with role-specific length checks (USER <=2000; ASSISTANT <=4000 per default guardrails), positive sequence_number <=2147483647, nonzero trusted request_id, timezone-aware created_at.
- Unique (conversation_id, sequence_number); unique (conversation_id, request_id, role); stable ascending sequence retrieval. A request ID is server-established, not model authorization.
- No raw rejected prompts, invalid outputs, credential values, raw tool traces, model reasoning or persistent financial authorization evidence. Do not serialize internal IDs into model text.
- Consider indexes for owner-scoped lists, recent history and retention scans; confirm actual schema/migration against the installed DB at 9.8.4. Database constraints complement, not replace, service validation.

## Lifecycle and secure memory contract

1. Authenticate the caller and check active customer/AGENT_USE permission. Query by both conversation ID and owner; never derive owner from request text or a public schema. Unknown/foreign IDs fail uniformly without revealing existence.
2. Create an ACTIVE conversation with server identifiers, or load an owned conversation. CLOSED conversations are read-only until deletion/expiry; no reopen or new turn unless a future explicitly authorized feature defines this.
3. Claim the conversation for a single request in a short transaction; acquire a row-level lock only for claim/update. A second request cannot overwrite history. No open SQLAlchemy session transaction or PostgreSQL lock during external LLM calls.
4. Load only committed, authorized history in deterministic sequence order; public lists/history have bounded pagination separate from model memory. Validate persisted roles, IDs, size, order and current-request exclusion. Treat text as untrusted, even when written by an assistant.
5. Build memory from the most recent complete permitted USER/ASSISTANT turns (at most ten messages and configured lower limit). Preserve ordering and use trusted system instructions, current input and verified results via the existing PromptBuilder; do not duplicate current input or manufacture privileged messages. Do not use memory as confirmation, approval or idempotency evidence. Retrieve financial facts fresh through the authorized executor.
6. Use the existing privacy and prompt/injection checks and audited current input/output decisions at the orchestration boundary. No raw blocked content enters memory. At 9.8.9 define data minimization: preferably omit sensitive financial result content from memory; persist only permitted sanitized messages, with no account numbers, passwords, PINs, OTPs, tokens or unnecessary exact financial values. Do not claim a response was persisted if policy disallows it.
7. Stored assistant output may validly be 4000 characters, but the current PromptBuilder validates historical assistant text against the input-sized limit (2000). In 9.8.10 handle this explicitly: omit whole permitted turns that cannot fit the history context, do not truncate them into misleading instructions and do not weaken the builder. Treat a corrupted/unsafe stored record as a safe failure, not merely a token-budget problem. Reuse the 8192-token / 32768-byte whole-prompt bounds. If the trusted current request and system prompt alone cannot fit, fail safely. Provider-specific token counting is integrated with orchestration; the adapter must use the injected counter and never pass off an inaccurate count as authoritative.
8. Atomically persist an accepted, sanitized USER/ASSISTANT pair after the validated response. Both or neither commit. Allocate sequence numbers while holding the owner row lock, verify claim generation, update activity and release claim. Retry of an already committed persistence request must not duplicate messages; conflicting contents fail. A blocked request or incomplete response is not stored as a completed pair. Failure to store conversation history cannot justify retry of a financial mutation.
9. Release or retire the claim after completion/failure; a stale worker cannot append or release a newer claim. Expiry alone is not proof a worker or banking mutation stopped: recover conservatively, prevent stale dispatch and do not automatically retry any financial operation. A potentially unresolved mutation remains subject to trusted reconciliation (9.11); 9.8 builds conversation coordination, not a durable transaction intent store.
10. Retention: default 30 days from last successful conversation activity; use UTC cutoff, bounded cleanup batches and protect active/uncertain claims. Close/delete must coordinate with active processing; authorized deletion removes conversation content only. Retention must not remove financial records, audit logs, fraud reviews or transfer confirmation evidence. Design cleanup entry point/test it in 9.8.14; schedule operational execution later.

## Security traceability

| Policy | Implementation and planned verification |
|---|---|
| CM01 ownership | owner-scoped repository and cross-user tests, 9.8.5/9.8.8 |
| CM02 retrieval/modification authorization | lifecycle service and uniform denied access, 9.8.7/9.8.8 |
| CM03 bounded authorized history | message repository, context budget, adapter, 9.8.6/9.8.10/9.8.11 |
| CM04 credential persistence prevention | privacy checks and adversarial persistence tests, 9.8.9/9.8.15 |
| CM05 exclude rejected/invalid content | persist validated completed turns only, 9.8.9/9.8.12 |
| CM06 historical content untrusted | strict schemas and prompt validation, 9.8.9–9.8.11 |
| CM07 no memory-based financial authorization | existing trusted executor, no stored system/tool roles, 9.8.11/9.8.15 |
| CM08 fresh financial data | existing authorized services; full orchestration in 9.9–9.12 |
| CM09 deterministic order | unique indexes and atomic sequence allocation, 9.8.3/9.8.12 |
| CM10 concurrency safety | persistent claim/fencing, recovery and concurrent DB tests, 9.8.13/9.8.16 |
| CM11 retention/deletion | bounded cleanup, financial record preservation, 9.8.14/9.8.16 |
| CM12 no sensitive logging | safe errors/metadata only, no content or raw exceptions with secrets, 9.8.9/9.8.15 |

## Approved 17-substep roadmap

9.8.1 Architecture and Contract Verification; 9.8.2 Conversation Model; 9.8.3 Message Model; 9.8.4 Migration and Integrity; 9.8.5 Conversation Repository; 9.8.6 Message Repository; 9.8.7 Lifecycle Service; 9.8.8 Ownership and Authorization; 9.8.9 Privacy and Sanitization; 9.8.10 History and Context Budget; 9.8.11 LangChain Memory Adapter; 9.8.12 Atomic Persistence; 9.8.13 Concurrency and Recovery; 9.8.14 Retention and Deletion; 9.8.15 Adversarial Testing; 9.8.16 PostgreSQL Integration; 9.8.17 Final Verification and Documentation.

## Acceptance boundary

Contract checks exercise existing configuration, schema, authorization and prompt construction only; no real conversation persistence exists from this design step. Require targeted tests, existing schema/settings/prompt/authorization regression and Git commit. Final real DB and coverage verification are 9.8.16–9.8.17. The precise ORM names, migration revision and transaction APIs will use the actual repository conventions rather than fabricated imports. No fresh dependencies are planned.

Next: Step 9.8.2 – Conversation Database Model.
