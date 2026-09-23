"""Tests for the hardware table in src/hardware.py.

The claim is that moving from the 4 GB laptop to a GPU lab needs no code change,
and that the laptop's own setup - the one experiments.md measured - does not move.
"""

from __future__ import annotations

import pytest

from src.hardware import Gpu, Hardware, local_model_choice, tier_for

LAPTOP = Hardware(gpus=(Gpu("NVIDIA GeForce RTX 3050 Laptop GPU", 4.0, (8, 6)),))
WORKSTATION = Hardware(gpus=(Gpu("NVIDIA RTX A4000", 16.0, (8, 6)),))
CARD_24 = Hardware(gpus=(Gpu("NVIDIA GeForce RTX 4090", 24.0, (8, 9)),))
LAB = Hardware(gpus=(Gpu("NVIDIA H100 80GB HBM3", 79.6, (9, 0)),))
OLD_PAIR = Hardware(gpus=(Gpu("Tesla V100", 32.0, (7, 0)), Gpu("Tesla V100", 32.0, (7, 0))))


@pytest.fixture(autouse=True)
def no_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """The table, not somebody's .env."""
    for name in ("POLISH_MODEL", "LOCAL_MODEL_TIER", "LOCAL_MODEL_4BIT"):
        monkeypatch.delenv(name, raising=False)


def test_the_laptop_keeps_the_measured_setup() -> None:
    choice = local_model_choice(LAPTOP)
    assert choice.model == "Qwen/Qwen2.5-3B-Instruct"
    assert choice.four_bit is True
    assert choice.dtype == "float16"  # as measured - bfloat16 would move the numbers
    assert choice.tier.measured


def test_no_gpu_runs_on_the_cpu_in_float32() -> None:
    choice = local_model_choice(Hardware())
    assert (choice.model, choice.four_bit, choice.dtype, choice.device_map) == (
        "Qwen/Qwen2.5-3B-Instruct",
        False,
        "float32",
        "cpu",
    )


@pytest.mark.parametrize(
    ("hardware", "tier"),
    [(LAPTOP, "small-gpu"), (WORKSTATION, "mid-gpu"), (CARD_24, "large-gpu"), (LAB, "lab-gpu")],
)
def test_a_bigger_card_gets_a_bigger_tier(hardware: Hardware, tier: str) -> None:
    assert tier_for(hardware).name == tier


def test_the_lab_runs_full_precision_in_bfloat16() -> None:
    choice = local_model_choice(LAB)
    assert choice.four_bit is False
    assert choice.dtype == "bfloat16"
    assert choice.model == "Qwen/Qwen3.8-27B"


def test_several_cards_count_together_and_shard() -> None:
    choice = local_model_choice(OLD_PAIR)
    assert choice.tier.name == "large-gpu"  # 64 GB together
    assert choice.device_map == "auto"
    assert choice.dtype == "float16"  # a V100 has no bfloat16


def test_an_explicit_model_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POLISH_MODEL", "Qwen/Qwen3.5-4B")
    choice = local_model_choice(LAB)
    assert choice.model == "Qwen/Qwen3.5-4B"
    assert "POLISH_MODEL" in choice.overridden


def test_a_forced_tier_and_quantisation_win(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_MODEL_TIER", "mid-gpu")
    monkeypatch.setenv("LOCAL_MODEL_4BIT", "0")
    choice = local_model_choice(LAPTOP)
    assert choice.model == "Qwen/Qwen3.5-9B"
    assert choice.four_bit is False


def test_four_bit_is_never_asked_of_a_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_MODEL_4BIT", "1")
    assert local_model_choice(Hardware()).four_bit is False


def test_thinking_is_removed_before_parsing() -> None:
    from src.committee.local_polish import without_thinking

    assert without_thinking('<think>\n{"a": 1} maybe\n</think>\n{"b": 2}') == '{"b": 2}'
    assert without_thinking('<think>still thinking {"a"') == ""
    assert without_thinking('{"b": 2}') == '{"b": 2}'
