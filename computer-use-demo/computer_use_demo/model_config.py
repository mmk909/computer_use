from dataclasses import dataclass
from typing import cast

from computer_use_demo.loop import APIProvider
from computer_use_demo.tools import ToolVersion

PROVIDER_TO_DEFAULT_MODEL_NAME: dict[APIProvider, str] = {
    APIProvider.ANTHROPIC: "claude-opus-4-8",
    APIProvider.BEDROCK: "anthropic.claude-3-5-sonnet-20241022-v2:0",
    APIProvider.VERTEX: "claude-3-5-sonnet-v2@20241022",
}


@dataclass(kw_only=True, frozen=True)
class ModelConfig:
    tool_version: ToolVersion
    max_output_tokens: int
    default_output_tokens: int
    # Thinking modes this model accepts, in preference order; the first entry is
    # the default. See ThinkingMode in loop.py.
    thinking_modes: tuple[str, ...] = ("off", "extended")


CLAUDE_4 = ModelConfig(
    tool_version="computer_use_20250429",
    max_output_tokens=64_000,
    default_output_tokens=1024 * 16,
    thinking_modes=("off", "extended"),
)

CLAUDE_4_5 = ModelConfig(
    tool_version="computer_use_20250124",
    max_output_tokens=128_000,
    default_output_tokens=1024 * 16,
    thinking_modes=("off", "extended"),
)

CLAUDE_4_WITH_ZOOMABLE_TOOL = ModelConfig(
    tool_version="computer_use_20251124",
    max_output_tokens=64_000,
    default_output_tokens=1024 * 16,
    thinking_modes=("off", "extended"),
)

HAIKU_4_5 = ModelConfig(
    tool_version="computer_use_20250124",
    max_output_tokens=1024 * 8,
    default_output_tokens=1024 * 4,
    thinking_modes=("off",),
)

# Claude Opus 4.6 / Sonnet 4.6 introduce adaptive thinking (the model decides
# how much to reason, steered by an effort level). They still accept the older
# extended-thinking budget for backwards compatibility, but adaptive is the
# recommended default.
CLAUDE_4_6 = ModelConfig(
    tool_version="computer_use_20251124",
    max_output_tokens=128_000,
    default_output_tokens=1024 * 16,
    thinking_modes=("adaptive", "extended", "off"),
)

# Claude Opus 4.7 and later only support adaptive thinking; requests with a
# manual thinking budget are rejected by the API.
CLAUDE_4_7 = ModelConfig(
    tool_version="computer_use_20251124",
    max_output_tokens=128_000,
    default_output_tokens=1024 * 16,
    thinking_modes=("adaptive", "off"),
)

# Fallback for model IDs not listed in MODEL_TO_MODEL_CONF. Thinking defaults to
# off (safe for any model), but every mode is selectable so newer models can be
# used by typing their ID and picking "adaptive" manually.
DEFAULT_MODEL_CONF = ModelConfig(
    tool_version="computer_use_20250429",
    max_output_tokens=64_000,
    default_output_tokens=1024 * 16,
    thinking_modes=("off", "adaptive", "extended"),
)

MODEL_TO_MODEL_CONF: dict[str, ModelConfig] = {
    "claude-opus-4-1-20250805": CLAUDE_4,
    "claude-opus-4-1": CLAUDE_4,
    "claude-sonnet-4-20250514": CLAUDE_4,
    "claude-opus-4-20250514": CLAUDE_4,
    "claude-sonnet-4-5-20250929": CLAUDE_4_5,
    "anthropic.claude-sonnet-4-5-20250929-v1:0": CLAUDE_4_5,
    "claude-sonnet-4-5@20250929": CLAUDE_4_5,
    "claude-sonnet-4-5": CLAUDE_4_5,
    "claude-haiku-4-5-20251001": HAIKU_4_5,
    "anthropic.claude-haiku-4-5-20251001-v1:0": HAIKU_4_5,  # Bedrock
    "claude-haiku-4-5@20251001": HAIKU_4_5,  # Vertex
    "claude-haiku-4-5": HAIKU_4_5,
    "claude-opus-4-5-20251101": CLAUDE_4_WITH_ZOOMABLE_TOOL,
    "claude-opus-4-5": CLAUDE_4_WITH_ZOOMABLE_TOOL,
    "claude-opus-4-6": CLAUDE_4_6,
    "claude-sonnet-4-6": CLAUDE_4_6,
    "claude-opus-4-7": CLAUDE_4_7,
    "claude-opus-4-8": CLAUDE_4_7,
}


def _lookup_model_conf(model: str) -> ModelConfig:
    """Resolve a model ID to its config.

    Tries an exact match first, then the longest known key that the ID starts
    with, so undated aliases, newly dated snapshots, and the Bedrock / Vertex
    forms of a known model family resolve to the right config instead of
    falling through to the permissive default. Offering a thinking mode the
    model doesn't support produces an API error, so a correct lookup matters.
    """
    if model in MODEL_TO_MODEL_CONF:
        return MODEL_TO_MODEL_CONF[model]
    # anthropic.claude-sonnet-4-5-20250929-v1:0 -> claude-sonnet-4-5-20250929...
    normalized = model.removeprefix("anthropic.").replace("@", "-")
    prefix_matches = [k for k in MODEL_TO_MODEL_CONF if normalized.startswith(k)]
    if prefix_matches:
        return MODEL_TO_MODEL_CONF[max(prefix_matches, key=len)]
    return DEFAULT_MODEL_CONF


def thinking_modes_for_model(model: str) -> list[str]:
    """Return the thinking modes the given model supports, in preference order."""
    return list(cast(ModelConfig, _lookup_model_conf(model)).thinking_modes)
