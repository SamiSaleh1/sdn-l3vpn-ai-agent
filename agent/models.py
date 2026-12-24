"""The language models: Claude (Anthropic) and GPT (OpenAI), used in the same way.

A chat keeps the whole conversation, because the model remembers nothing between two requests:
    turn = chat.ask()               send the conversation, get the next answer
    chat.add_results(turn, [...])   add the answers of the tools that the model asked for

The libraries read the keys from the variables ANTHROPIC_API_KEY and OPENAI_API_KEY.
"""
import json
from dataclasses import dataclass, field

import anthropic
import openai

MAX_OUTPUT_TOKENS = 16_000
# Above this size, some models have a higher price than the one in MODELS.
MAX_PROMPT_TOKENS = 100_000
EFFORT = "medium"


class ModelError(Exception):
    """The model gave no usable answer."""


class Unavailable(ModelError):
    """The company did not answer the request: wrong key, no credit, no connection."""


@dataclass(frozen=True)
class Model:
    """Prices in US dollars per million tokens, read on 2026-12-24."""

    company: str
    new_input: float
    cache_write: float
    cache_read: float
    output: float


MODELS = {
    "claude-haiku-5-5": Model("anthropic", 0.10, 0.125, 0.01, 0.50),
    "claude-sonnet-5-6": Model("anthropic", 2.00, 2.50, 0.10, 10.00),
    "gpt-6-luna": Model("openai", 0.10, 0.125, 0.01, 0.50),
    "gpt-6.2-sol": Model("openai", 2.00, 2.50, 0.10, 10.00),
}


@dataclass
class Usage:
    """Tokens of one request. The three kinds of input tokens have different prices."""

    new_input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0

    @property
    def prompt(self) -> int:
        return self.new_input + self.cache_write + self.cache_read

    def cost(self, model: Model) -> float:
        return sum(getattr(self, kind) * getattr(model, kind) for kind in vars(self)) / 1_000_000


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict | None  # None: the model wrote incorrect JSON


@dataclass
class Turn:
    """One answer of the model: tools to call, or the final text."""

    usage: Usage
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    problem: str = ""


@dataclass
class ToolResult:
    text: str
    is_error: bool = False


class ClaudeChat:
    def __init__(self, model: str, system: str, tools: list, question: str, client=None) -> None:
        self.client = client or anthropic.Anthropic()
        self.model, self.system = model, system
        self.tools = [
            {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
            for tool in tools
        ]
        self.messages = [{"role": "user", "content": question}]

    def ask(self) -> Turn:
        try:
            answer = self.client.messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=self.system,
                tools=self.tools,
                messages=self.messages,
                output_config={"effort": EFFORT},
                cache_control={"type": "ephemeral"},  # the repeated part costs less
            )
        except anthropic.AuthenticationError as err:
            raise Unavailable("Anthropic refused the key. Check ANTHROPIC_API_KEY") from err
        except anthropic.APIStatusError as err:
            raise Unavailable(f"Anthropic answered with the error {err.status_code}: {err.message}") from err
        except TypeError as err:
            if "authentication" not in str(err):
                raise
            raise Unavailable("There is no key for Anthropic. Set ANTHROPIC_API_KEY") from err
        except anthropic.AnthropicError as err:
            raise Unavailable(f"No answer from Anthropic: {err}") from err
        used = answer.usage
        turn = Turn(
            Usage(
                used.input_tokens,
                used.cache_creation_input_tokens or 0,
                used.cache_read_input_tokens or 0,
                used.output_tokens,
            )
        )
        # The complete answer goes back in the next request, including its thinking blocks.
        self.messages.append({"role": "assistant", "content": answer.content})
        turn.text = "\n".join(block.text for block in answer.content if block.type == "text")
        if answer.stop_reason == "tool_use":
            turn.calls = [ToolCall(b.id, b.name, b.input) for b in answer.content if b.type == "tool_use"]
        elif answer.stop_reason != "end_turn":
            turn.problem = f"The model stopped early: {answer.stop_reason}"
        return turn

    def add_results(self, turn: Turn, results: list[ToolResult]) -> None:
        content = [
            {"type": "tool_result", "tool_use_id": call.id, "content": result.text, "is_error": result.is_error}
            for call, result in zip(turn.calls, results, strict=True)
        ]
        self.messages.append({"role": "user", "content": content})


class OpenAIChat:
    def __init__(self, model: str, system: str, tools: list, question: str, client=None) -> None:
        try:
            self.client = client or openai.OpenAI()
        except openai.OpenAIError as err:
            raise Unavailable("There is no key for OpenAI. Set OPENAI_API_KEY") from err
        self.model, self.system = model, system
        # strict is off: the tool server checks the arguments of both companies' models itself.
        self.tools = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
                "strict": False,
            }
            for tool in tools
        ]
        self.items = [{"role": "user", "content": question}]

    def ask(self) -> Turn:
        try:
            answer = self.client.responses.create(
                model=self.model,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                instructions=self.system,
                tools=self.tools,
                input=self.items,
                reasoning={"effort": EFFORT},
                store=False,  # OpenAI does not keep the conversation for later requests
            )
        except openai.AuthenticationError as err:
            raise Unavailable("OpenAI refused the key. Check OPENAI_API_KEY") from err
        except openai.APIStatusError as err:
            raise Unavailable(f"OpenAI answered with the error {err.status_code}: {err.message}") from err
        except openai.OpenAIError as err:
            raise Unavailable(f"No answer from OpenAI: {err}") from err
        used, details = answer.usage, answer.usage.input_tokens_details
        # OpenAI counts the cached tokens inside input_tokens; Anthropic counts them apart.
        read, written = details.cached_tokens, details.cache_write_tokens or 0
        turn = Turn(Usage(used.input_tokens - read - written, written, read, used.output_tokens))
        self.items += [item.to_dict() for item in answer.output]
        turn.text = answer.output_text
        parts = [part for item in answer.output if item.type == "message" for part in item.content]
        if answer.status != "completed":
            reason = answer.incomplete_details.reason if answer.incomplete_details else answer.status
            turn.problem = f"The model stopped early: {reason}"
        elif any(part.type == "refusal" for part in parts):
            turn.problem = "The model stopped early: refusal"
        else:
            turn.calls = [
                ToolCall(item.call_id, item.name, _json_object(item.arguments))
                for item in answer.output
                if item.type == "function_call"
            ]
        return turn

    def add_results(self, turn: Turn, results: list[ToolResult]) -> None:
        self.items += [
            {
                "type": "function_call_output",
                "call_id": call.id,
                "output": f"Error: {result.text}" if result.is_error else result.text,
            }
            for call, result in zip(turn.calls, results, strict=True)
        ]


def _json_object(text: str) -> dict | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


CHATS = {"anthropic": ClaudeChat, "openai": OpenAIChat}
