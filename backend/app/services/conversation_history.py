
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.prompts.prompt_builder import (
    DEFAULT_HISTORY_LIMIT,
    PromptBudgetExceeded,
    PromptBuilder,
    TokenCounter,
)
from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)
from app.schemas.agent_conversation import (
    ConversationMessageResponse,
    MessageRole,
)
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)
from app.services.conversation_authorization import (
    ConversationAuthorization,
)
from app.services.conversation_privacy import (
    ConversationPrivacyService,
)


class ConversationHistoryService:

    def __init__(
        self,
        db: Session,
        *,
        count_tokens: TokenCounter,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:

        self.builder = PromptBuilder(
            count_tokens=count_tokens,
            history_limit=history_limit,
            config=config,
        )

        self.db = db
        self.history_limit = history_limit
        self.config = config

        self.authorization = ConversationAuthorization(db)
        self.messages = ConversationMessageRepository(db)
        self.privacy = ConversationPrivacyService(config=config)

    @staticmethod
    def _validate_uuid(value: object) -> None:
        if type(value) is not UUID or value.int == 0:
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

    @staticmethod
    def _invalid_history() -> AgentException:
        return AgentException(
            AgentErrorCode.INVALID_REQUEST
        )

    def _validate_history(
        self,
        *,
        history: tuple[ConversationMessageResponse, ...],
        conversation_id: UUID,
        request_id: UUID,
    ) -> tuple[ConversationMessageResponse, ...]:

        if (
            type(history) is not tuple
            or len(history) > DEFAULT_HISTORY_LIMIT
            or len(history) % 2 != 0
        ):
            raise self._invalid_history()

        previous_sequence = 0
        seen_messages = set()
        seen_requests = set()
        validated = []

        for index in range(0, len(history), 2):

            user = history[index]
            assistant = history[index + 1]

            for item in (user, assistant):

                if type(item) is not ConversationMessageResponse:
                    raise self._invalid_history()

                try:
                    ConversationMessageResponse.model_validate(
                        item,
                        strict=True,
                    )
                except Exception:
                    raise self._invalid_history() from None

                if (
                    item.conversation_id != conversation_id
                    or item.request_id == request_id
                    or item.message_id in seen_messages
                    or item.sequence_number <= previous_sequence
                ):
                    raise self._invalid_history()

                previous_sequence = item.sequence_number
                seen_messages.add(item.message_id)

            if (
                user.role is not MessageRole.USER
                or assistant.role is not MessageRole.ASSISTANT
                or user.request_id != assistant.request_id
                or user.request_id in seen_requests
                or assistant.sequence_number
                != user.sequence_number + 1
            ):
                raise self._invalid_history()

            seen_requests.add(user.request_id)

            safe_turn = self.privacy.prepare_turn(
                user_message=user.content,
                assistant_message=assistant.content,
                input_approved=True,
                output_approved=True,
            )

            if safe_turn is None:
                raise self._invalid_history()

            if (
                safe_turn.user_message != user.content
                or safe_turn.assistant_message
                != assistant.content
            ):
                raise self._invalid_history()

            validated.extend((user, assistant))

        return tuple(validated)

    def select_history(
        self,
        *,
        message: str,
        conversation_id: UUID,
        request_id: UUID,
        history: tuple[ConversationMessageResponse, ...],
    ) -> tuple[ConversationMessageResponse, ...]:

        self._validate_uuid(conversation_id)
        self._validate_uuid(request_id)

        validated = self._validate_history(
            history=history,
            conversation_id=conversation_id,
            request_id=request_id,
        )

        # Validate the current request even when history is empty.
        self.builder.build_messages(
            message=message,
            conversation_id=conversation_id,
            request_id=request_id,
        )

        # Round down to preserve complete USER/ASSISTANT pairs.
        limit = self.history_limit - self.history_limit % 2

        candidates = validated[-limit:] if limit else ()

        while candidates:

            try:
                self.builder.build_messages(
                    message=message,
                    conversation_id=conversation_id,
                    request_id=request_id,
                    history=candidates,
                )

                return candidates

            except PromptBudgetExceeded:
                # Remove the oldest complete turn.
                candidates = candidates[2:]

        return ()

    def load_history(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        request_id: UUID,
        message: str,
    ) -> tuple[ConversationMessageResponse, ...]:

        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)
        self._validate_uuid(request_id)

        with self.db.begin():

            self.authorization.require_active_owner(
                user_id=user_id,
                conversation_id=conversation_id,
            )

            records = self.messages.list_recent_by_conversation_id(
                conversation_id=conversation_id,
                user_id=user_id,
                limit=DEFAULT_HISTORY_LIMIT,
            )

            try:
                history = tuple(
                    ConversationMessageResponse(
                        message_id=record.id,
                        conversation_id=record.conversation_id,
                        request_id=record.request_id,
                        role=MessageRole(record.role),
                        content=record.content,
                        sequence_number=record.sequence_number,
                        created_at=record.created_at,
                    )
                    for record in records
                )
            except Exception:
                raise self._invalid_history() from None

        # Token counting happens outside the database transaction.
        return self.select_history(
            message=message,
            conversation_id=conversation_id,
            request_id=request_id,
            history=history,
        )
