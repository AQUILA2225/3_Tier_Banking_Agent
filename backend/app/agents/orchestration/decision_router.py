
"""Validate and route structured agent decisions."""

from dataclasses import dataclass
from enum import Enum

from pydantic import ValidationError

from app.agents.tools.tool_registry import get_tool_definition
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import AgentOutput
from app.schemas.agent_tool import AgentToolName, ToolArguments


class AgentDecisionKind(str, Enum):
    RESPOND = "RESPOND"
    CALL_TOOL = "CALL_TOOL"


@dataclass(frozen=True, slots=True)
class AgentDecision:
    """Validated backend decision; never executes a tool."""

    kind: AgentDecisionKind
    output: AgentOutput
    tool_name: AgentToolName | None = None
    arguments: ToolArguments | None = None


class AgentDecisionRouter:
    """Convert an LLM output into a validated agent decision."""

    def route(self, output: AgentOutput) -> AgentDecision:

        if type(output) is not AgentOutput:
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            )

        try:
            validated_output = AgentOutput.model_validate(
                output.model_dump(),
                strict=True,
            )

            tool_call = validated_output.tool_call

            if tool_call is None:
                return AgentDecision(
                    kind=AgentDecisionKind.RESPOND,
                    output=validated_output,
                )

            definition = get_tool_definition(
                tool_call.name
            )

            validated_arguments = (
                definition.argument_model.model_validate(
                    tool_call.arguments
                )
            )

        except (ValidationError, ValueError, TypeError):
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            ) from None

        return AgentDecision(
            kind=AgentDecisionKind.CALL_TOOL,
            output=validated_output,
            tool_name=tool_call.name,
            arguments=validated_arguments,
        )
