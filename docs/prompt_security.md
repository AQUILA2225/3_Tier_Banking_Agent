# Step 9.5 — Prompt engineering and banking scope restriction

## Request flow

1. The backend authenticates the customer, verifies agent access and validates the chat request.
2. Call GuardrailService.evaluate_input_audited with trusted user and request IDs. Stop on any block, failed audit or invalid audit receipt. Return a clarification for BANKING_CLARIFICATION_REQUIRED. Reject unsupported requests without invoking Gemini.
3. Verify conversation ownership before loading history. Supply only authorized, minimized messages and executor-produced results for the current request.
4. Use PromptBuilder.build_messages to construct LangChain messages. Its defensive checks do not persist audits. Never use the builder alone as the authorization or audit boundary.
5. During integration, enforce execution budgets and audit tool calls and customer-facing outputs. The model can propose a transfer. Only the backend may confirm, review or execute it.

## Implemented components

| Component | Responsibility |
| --- | --- |
| app/agents/prompts/system_prompt.py | Supplies the trusted system instructions through get_system_prompt(). |
| app/agents/prompts/scope_classifier.py | Classifies supported, unsupported, mixed and ambiguous requests deterministically. |
| app/guardrails/scope_guard.py | Maps classification to GR004 input decisions and safe reason codes. |
| app/services/guardrail_service.py | Runs GR001 input validation, GR002 injection checks, GR003 privacy checks and GR004 scope checks in order. Stops at the first block. |
| app/services/guardrail_audit_service.py | Persists guardrail records. Scope denials use GUARDRAIL_SCOPE_BLOCKED. An unavailable classifier maps to GUARDRAIL_EVALUATION_FAILED. |
| app/agents/prompts/prompt_builder.py | Revalidates roles, ordering, identifiers, typed tool results and guardrail metadata before constructing bounded messages. |

## Prompt boundaries

- One backend SystemMessage comes first. Validated USER and ASSISTANT history maps to HumanMessage and AIMessage. The current customer message comes last.
- History is checked for input validity, injection and sensitive information. Only the current message receives scope classification. Short historical replies cannot establish confirmation or approval.
- History defaults to at most 10 messages. Pass the configured agent_history_limit when constructing the builder. Assistant history is also subject to the input length limit.
- Tool results are JSON data in HumanMessage envelopes. The request ID is excluded. Financial fields and entity identifiers can still be present. A matching request ID does not prove authorization or origin.
- The builder allows up to 8,192 prompt tokens by default and 32,768 UTF-8 bytes of message content. The trusted counter must account for message formatting. Reserve space for provider-specific tool definitions and response schemas separately.
- Treat every model proposal as untrusted. The approved tools are get_accounts, get_account_balance, get_beneficiaries, get_transaction_history, get_transaction_status and initiate_transfer. Tool permissions and transaction controls remain backend responsibilities.

## Verification

From the repository root, with the project environment active and PostgreSQL test database available, run:

    python backend/scripts/verify_step_9_5.py

The verifier runs pip check and one full backend pytest run. It checks that the prompt builder and adversarial suites executed, treats Pydantic serializer warnings as errors, and reports statement and branch coverage for the five selected modules. Review skipped tests and missing branches. The verifier does not impose a new percentage threshold. It uses temporary coverage files and does not commit changes.

## Integration work remaining

Wire the trusted Gemini token counter, authorized history retrieval, approved tool executor and mandatory audit calls into orchestration. These tests do not verify live Gemini behavior or establish protection against every multi-turn injection.
