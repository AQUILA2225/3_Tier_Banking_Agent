
from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel

from app.agents.execution_state import AgentExecutionState
from app.agents.memory_adapter import LangChainMemoryAdapter
from app.agents.orchestration.decision_router import (
    AgentDecisionKind,
    AgentDecisionRouter,
)
from app.agents.orchestration.gemini_invoker import ExecutionLLMInvoker
from app.agents.orchestration.tool_result_verifier import ToolResultVerifier
from app.agents.tools.secure_tool_executor import ExecutedToolCall
from app.agents.tools.tool_execution_evidence import ToolExecutionState
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.services.conversation_claim import ConversationClaimService


class IterativeAgentExecutionLoop:
    """Execute an agent request through a bounded, verified tool loop.

    This class coordinates existing components. It does not implement
    authorization, tool dispatch, evidence creation, or persistence.
    """

    __slots__ = (
        "_memory",
        "_invoker",
        "_router",
        "_verifier",
        "_claims",
    )

    def __init__(
        self,
        *,
        memory: LangChainMemoryAdapter,
        invoker: ExecutionLLMInvoker,
        router: AgentDecisionRouter,
        verifier: ToolResultVerifier,
        claims: ConversationClaimService,
    ) -> None:
        self._memory = memory
        self._invoker = invoker
        self._router = router
        self._verifier = verifier
        self._claims = claims

    def _ensure_current_claim(
        self,
        state: AgentExecutionState,
    ) -> None:
        """Check the request deadline and conversation ownership."""

        state.deadline.ensure_active()

        context = state.context

        self._claims.require_current(
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            request_id=context.request_id,
            generation=state.claim_generation,
        )

        state.deadline.ensure_active()

    @staticmethod
    def _serialize_arguments(arguments: Any) -> dict[str, Any]:
        """Convert router-validated arguments into JSON-compatible data."""

        if not isinstance(arguments, BaseModel):
            raise AgentException(AgentErrorCode.INVALID_LLM_RESPONSE)

        try:
            serialized = arguments.model_dump(mode="json")
        except Exception:
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            ) from None

        if type(serialized) is not dict:
            raise AgentException(AgentErrorCode.INVALID_LLM_RESPONSE)

        return serialized

    def _handle_uncertain_execution(
        self,
        state: AgentExecutionState,
        outcome: ExecutedToolCall,
    ) -> None:
        """Stop the loop when a tool execution has an uncertain outcome."""

        if (
            outcome.state is ToolExecutionState.UNCERTAIN
            or state.reconciliation_required
        ):
            state.mark_reconciliation_required()

            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

    async def execute(
        self,
        state: AgentExecutionState,
    ):
        """Run the iterative agent execution workflow.

        Returns:
            AgentOutput: the final model response.

        Tool results are recorded only after evidence verification.
        Response persistence is intentionally handled elsewhere.
        """

        try:
            state.start()

            while True:
                # Check ownership before each model iteration.
                self._ensure_current_claim(state)

                # Build messages from authorized history and verified
                # tool results already recorded in execution state.
                messages = self._memory.build_for_execution(
                    state=state,
                )

                self._ensure_current_claim(state)

                # The invoker uses the existing shared LLM call budget.
                output = await self._invoker.invoke(
                    state=state,
                    messages=messages,
                )

                self._ensure_current_claim(state)

                # Route the validated structured model output.
                decision = self._router.route(output)

                if decision.kind is AgentDecisionKind.RESPOND:
                    if state.status.value != "OUTPUT_READY":
                        raise AgentException(
                            AgentErrorCode.INVALID_LLM_RESPONSE
                        )

                    return decision.output

                if decision.kind is not AgentDecisionKind.CALL_TOOL:
                    raise AgentException(
                        AgentErrorCode.INVALID_LLM_RESPONSE
                    )

                # A tool call must have a registered name and
                # router-validated Pydantic arguments.
                if decision.tool_name is None:
                    raise AgentException(
                        AgentErrorCode.INVALID_LLM_RESPONSE
                    )

                arguments_json = self._serialize_arguments(
                    decision.arguments
                )

                self._ensure_current_claim(state)

                # Only the secure executor may dispatch tools.
                outcome = await state.tool_executor.execute_async(
                    tool_name=decision.tool_name,
                    arguments_json=arguments_json,
                )

                if type(outcome) is not ExecutedToolCall:
                    raise AgentException(
                        AgentErrorCode.INTERNAL_ERROR
                    )

                # An uncertain financial result must never return
                # to the model as an ordinary tool result.
                self._handle_uncertain_execution(state, outcome)

                self._ensure_current_claim(state)

                # Verify the exact outcome against trusted execution
                # evidence before recording it in agent state.
                verified_result = self._verifier.verify(
                    state=state,
                    expected_tool=decision.tool_name,
                    outcome=outcome,
                )

                # Only verified results become available to memory.
                state.record_tool_result(verified_result.result)

        except asyncio.CancelledError:
            # The secure executor owns draining any submitted worker.
            # Never release the conversation claim here.
            try:
                if state.tool_executor.requires_reconciliation:
                    state.mark_reconciliation_required()
                else:
                    state.fail()
            finally:
                raise

        except AgentException:
            if state.tool_executor.requires_reconciliation:
                state.mark_reconciliation_required()
            elif not state.reconciliation_required:
                state.fail()

            raise

        except Exception:
            if state.tool_executor.requires_reconciliation:
                state.mark_reconciliation_required()
            elif not state.reconciliation_required:
                state.fail()

            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            ) from None
