"""Construct bounded model messages from backend-authorized inputs.

The caller must authenticate the customer, verify conversation ownership and
successfully audit the current input before calling this builder. This module
does not authenticate, persist audits, invoke the LLM or execute banking tools.
"""

import json
from collections.abc import Callable
from uuid import UUID

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import ValidationError

from app.agents.prompts.system_prompt import get_system_prompt
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG, GuardrailConfig
from app.guardrails.input_guard import InputGuard
from app.guardrails.privacy_guard import PrivacyGuard
from app.guardrails.prompt_guard import PromptGuard
from app.guardrails.scope_guard import ScopeGuard
from app.schemas.agent_conversation import ConversationMessageResponse, MessageRole
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool_result import (
    AccountsSuccess, AgentToolResult, BalanceSuccess, BeneficiariesSuccess,
    HistorySuccess, InitiateTransferSuccess, ToolFailure, TransactionStatusSuccess,
)
from app.schemas.guardrail import (
    GuardrailCheckResult, GuardrailDecision, GuardrailPolicyId,
    GuardrailReasonCode, GuardrailStage,
)

DEFAULT_HISTORY_LIMIT = 10
DEFAULT_PROMPT_TOKEN_LIMIT = 8192
MAX_PROMPT_BYTES = 32768

TokenCounter = Callable[[tuple[BaseMessage, ...]], int]

_TOOL_TYPES = (
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    TransactionStatusSuccess, InitiateTransferSuccess, ToolFailure,
)


class PromptBudgetExceeded(AgentException):
    """The prompt exceeds the configured context budget."""

    def __init__(self) -> None:
        super().__init__(AgentErrorCode.INVALID_REQUEST)


class PromptBuilder:
    """Only trusted code may supply a token counter or backend identifiers."""

    def __init__(
        self,
        *,
        count_tokens: TokenCounter,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        max_prompt_tokens: int = DEFAULT_PROMPT_TOKEN_LIMIT,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:
        if (
            not callable(count_tokens)
            or type(history_limit) is not int
            or not 1 <= history_limit <= DEFAULT_HISTORY_LIMIT
            or type(max_prompt_tokens) is not int
            or not 1 <= max_prompt_tokens <= DEFAULT_PROMPT_TOKEN_LIMIT
            or not isinstance(config, GuardrailConfig)
        ):
            raise AgentException(AgentErrorCode.INVALID_REQUEST)
        self._count_tokens = count_tokens
        self._history_limit = history_limit
        self._max_prompt_tokens = max_prompt_tokens
        self._config = config
        self._input = InputGuard(config=config)
        self._prompt = PromptGuard(config=config)
        self._privacy = PrivacyGuard(config=config)
        self._scope = ScopeGuard(config=config)

    def _require_allowed(self, check: object, policy: GuardrailPolicyId,
                        stage: GuardrailStage) -> None:
        if type(check) is not GuardrailCheckResult:
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
        try:
            check = GuardrailCheckResult.model_validate({
                "policy_id": check.policy_id,
                "stage": check.stage,
                "policy_version": check.policy_version,
                "decision": check.decision,
                "reason_code": check.reason_code,
            }, strict=True)
        except ValidationError:
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE) from None
        if (
            check.policy_id != policy
            or check.stage != stage
            or check.policy_version != self._config.policy_version
        ):
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
        if (
            check.decision == GuardrailDecision.ALLOW
            and check.reason_code == GuardrailReasonCode.VALIDATION_PASSED
        ):
            return
        if (
            check.decision != GuardrailDecision.BLOCK
            or check.reason_code in {
                GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
                GuardrailReasonCode.VALIDATION_PASSED,
                GuardrailReasonCode.AUDIT_FAILURE,
            }
        ):
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
        raise AgentException(AgentErrorCode.INVALID_REQUEST)

    def _check_text(self, content: str, *, current: bool) -> None:
        # History can contain legitimate short replies such as "Yes"; scope
        # classification is for the current request, not each historical turn.
        try:
            for policy, validate in (
                (GuardrailPolicyId.INPUT_VALIDATION, self._input.validate),
                (GuardrailPolicyId.PROMPT_INJECTION, self._prompt.validate),
                (GuardrailPolicyId.SENSITIVE_INFORMATION, self._privacy.validate),
            ):
                self._require_allowed(validate(content), policy, GuardrailStage.INPUT)
            if current:
                self._require_allowed(
                    self._scope.validate(content), GuardrailPolicyId.BANKING_SCOPE,
                    GuardrailStage.INPUT,
                )
        except AgentException:
            raise
        except Exception:
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE) from None

    def build_messages(
        self,
        *,
        message: str,
        conversation_id: UUID,
        request_id: UUID,
        history: tuple[ConversationMessageResponse, ...] = (),
        tool_results: tuple[AgentToolResult, ...] = (),
    ) -> list[BaseMessage]:
        """Return a new message list, or raise a safe AgentException.

        History must be already authorized and data-minimized by the backend.
        Tool results must originate from the authorized executor, not the model.
        Identifier checks alone do not prove provenance.
        """
        try:
            if (
                type(conversation_id) is not UUID or conversation_id.int == 0
                or type(request_id) is not UUID or request_id.int == 0
                or type(message) is not str
                or type(history) is not tuple or len(history) > self._history_limit
                or type(tool_results) is not tuple
                or len(tool_results) > self._config.max_tool_calls
            ):
                raise AgentException(AgentErrorCode.INVALID_REQUEST)

            # Recheck text defensively; this is not a replacement for auditing.
            self._check_text(message, current=True)
            system_prompt = get_system_prompt()
            if type(system_prompt) is not str or not system_prompt.strip():
                raise AgentException(AgentErrorCode.INTERNAL_ERROR)
            messages: list[BaseMessage] = [SystemMessage(content=system_prompt)]

            previous = 0
            seen = set()
            for item in history:
                if type(item) is not ConversationMessageResponse:
                    raise AgentException(AgentErrorCode.INVALID_REQUEST)
                # Revalidate the instance itself before any serialization.
                # This avoids Pydantic serialization warnings containing
                # untrusted field values from a forged model instance.
                item = ConversationMessageResponse.model_validate(item, strict=True)
                if (
                    item.conversation_id != conversation_id
                    or item.request_id == request_id
                    or item.sequence_number <= previous
                    or item.message_id in seen
                ):
                    raise AgentException(AgentErrorCode.INVALID_REQUEST)
                previous = item.sequence_number
                seen.add(item.message_id)
                # Apply the existing input-sized prompt/injection/privacy
                # checks to every historical message, including assistant text.
                self._check_text(item.content, current=False)
                # The strictly revalidated role can only be USER or ASSISTANT.
                message_class = {
                    MessageRole.USER: HumanMessage,
                    MessageRole.ASSISTANT: AIMessage,
                }[item.role]
                messages.append(message_class(content=item.content))

            for result in tool_results:
                if type(result) not in _TOOL_TYPES:
                    raise AgentException(AgentErrorCode.INVALID_REQUEST)
                # Validate against the original concrete result class before
                # serialization; a forged discriminator cannot switch classes.
                result = type(result).model_validate(result, strict=True)
                if result.request_id != request_id:
                    raise AgentException(AgentErrorCode.INVALID_REQUEST)
                # Only the strict result contract is forwarded. No raw tool
                # output, errors, request IDs or caller-supplied role metadata.
                serialized = json.dumps(
                    {"kind": "backend_tool_result_data",
                    "result": result.model_dump(mode="json", exclude={"request_id"})},
                    ensure_ascii=False, separators=(",", ":"),
                )
                try:
                    self._require_allowed(
                        self._privacy.validate(serialized, stage=GuardrailStage.OUTPUT),
                        GuardrailPolicyId.SENSITIVE_INFORMATION, GuardrailStage.OUTPUT,
                    )
                except AgentException:
                    raise
                except Exception:
                    raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE) from None
                # Data envelope, not a SystemMessage or a fabricated ToolMessage.
                messages.append(HumanMessage(content=serialized))

            messages.append(HumanMessage(content=message))
            if sum(len(item.content.encode("utf-8")) for item in messages) > MAX_PROMPT_BYTES:
                raise PromptBudgetExceeded()
            tokens = self._count_tokens(tuple(messages))
            if type(tokens) is not int or tokens <= 0:
                raise AgentException(AgentErrorCode.INTERNAL_ERROR)
            if tokens > self._max_prompt_tokens:
                raise PromptBudgetExceeded()
            return messages
        except AgentException:
            raise
        except (ValidationError, UnicodeError):
            raise AgentException(AgentErrorCode.INVALID_REQUEST) from None
        except Exception:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR) from None
