"""Deterministic chat model for tests and the Phase 06 scenario runner.

Built on Pydantic AI's own `FunctionModel` rather than a hand-rolled stub, so the
message plumbing, the tool-call round trip and the usage accounting exercised by
the suite are THE SAME code paths production uses. A hand-written fake proves
only that the fake works.

The free-tier quota that blocked end-to-end testing in the legacy project is
designed around here: `pytest` makes zero network calls.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.usage import RequestUsage

FAKE_MODEL_NAME = "fake-chat-model"
# Used by the NON-streaming path only. Pydantic AI's `FunctionStreamedResponse`
# derives its own token estimate from the text it streams and ignores whatever a
# `ModelResponse` carried, so a streaming test cannot assert these exact numbers —
# it asserts the accounting is non-zero and internally consistent instead.
FAKE_TOKENS_IN = 100
FAKE_TOKENS_OUT = 20


@dataclass(slots=True)
class ScriptedTurn:
    """One model response: either free text, or a tool call, or both."""

    text: str | None = None
    tool_name: str | None = None
    tool_args: dict | None = None


@dataclass(slots=True)
class ScriptedModel:
    """Replays `turns` in order; repeats the last one if the agent keeps going.

    Repeating rather than raising matters: after a tool returns, the agent asks
    the model again, and a script that ran out mid-loop would fail the test with
    an unrelated error instead of the assertion under test.
    """

    turns: list[ScriptedTurn] = field(default_factory=list)
    calls: int = 0
    seen_messages: list[Sequence[ModelMessage]] = field(default_factory=list)

    def __call__(self, messages: Sequence[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.seen_messages.append(list(messages))
        index = min(self.calls, len(self.turns) - 1) if self.turns else 0
        self.calls += 1
        turn = self.turns[index] if self.turns else ScriptedTurn(text="Dạ em nghe ạ.")

        parts = []
        if turn.tool_name:
            parts.append(ToolCallPart(tool_name=turn.tool_name, args=turn.tool_args or {}))
        if turn.text or not parts:
            parts.append(TextPart(content=turn.text or "Dạ em nghe ạ."))
        return ModelResponse(
            parts=parts,
            usage=RequestUsage(input_tokens=FAKE_TOKENS_IN, output_tokens=FAKE_TOKENS_OUT),
            model_name=FAKE_MODEL_NAME,
        )


@dataclass(slots=True)
class ScriptedStream:
    """The streaming half of the same script.

    `FunctionModel` refuses to stream without one of these, and the orchestrator
    only ever streams — so without this the suite would test a code path
    production never takes.

    Text is emitted in small chunks rather than one blob, because a single chunk
    would hide any bug in how deltas are accumulated.
    """

    script: "ScriptedModel"
    chunk_size: int = 8

    async def __call__(self, messages: Sequence[ModelMessage], info: AgentInfo):
        response = self.script(messages, info)
        for part in response.parts:
            if isinstance(part, ToolCallPart):
                yield {
                    0: DeltaToolCall(
                        name=part.tool_name,
                        json_args=part.args_as_json_str(),
                        tool_call_id=part.tool_call_id,
                    )
                }
            elif isinstance(part, TextPart):
                text = part.content
                for start in range(0, len(text), self.chunk_size):
                    yield text[start : start + self.chunk_size]


def build_fake_model(
    turns: list[ScriptedTurn] | None = None,
) -> tuple[FunctionModel, ScriptedModel]:
    """A `FunctionModel` plus the script object, so a test can assert on what the
    model was actually shown (history window, RAG block, ordering)."""
    script = ScriptedModel(turns=turns or [])
    model = FunctionModel(
        script, stream_function=ScriptedStream(script), model_name=FAKE_MODEL_NAME
    )
    return model, script


def build_echo_model(reply: str = "Dạ em nghe ạ.") -> FunctionModel:
    """Simplest possible model: always the same sentence, never a tool."""
    model, _script = build_fake_model([ScriptedTurn(text=reply)])
    return model


def fake_price_entry() -> dict:
    """Price sheet for `FAKE_MODEL_NAME`.

    Config validation rejects a model with no price (H12), so a test that swaps
    in the fake model must publish a rate for it too. Non-zero on purpose: a zero
    rate would let a cost-accounting bug pass unnoticed.
    """
    return {
        "input_per_1m_usd": 1.0,
        "output_per_1m_usd": 2.0,
        "cached_input_per_1m_usd": 0.1,
    }


TurnFactory = Callable[[], list[ScriptedTurn]]
