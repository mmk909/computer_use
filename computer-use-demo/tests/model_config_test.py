import pytest

from computer_use_demo.model_config import _lookup_model_conf


@pytest.mark.parametrize(
    ("model", "expected_modes"),
    [
        # Undated alias of an extended-only model: adaptive must not be offered.
        ("claude-sonnet-4-5", ["off", "extended"]),
        # Adaptive-only models: the manual thinking budget must not be offered.
        ("claude-opus-4-7", ["adaptive", "off"]),
        ("claude-opus-4-8", ["adaptive", "off"]),
        # Bedrock form of a known family resolves to that family's config.
        ("anthropic.claude-sonnet-4-5-20250929-v1:0", ["off", "extended"]),
        # Unknown model: every mode is selectable, defaulting to off.
        ("some-unknown-model", ["off", "adaptive", "extended"]),
    ],
)
def test_thinking_modes_follow_selected_model(model: str, expected_modes: list[str]):
    conf = _lookup_model_conf(model)
    assert list(conf.thinking_modes) == expected_modes
    assert conf.thinking_modes[0] == expected_modes[0]
