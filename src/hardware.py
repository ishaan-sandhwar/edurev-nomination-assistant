"""What this machine can run, and which local model that means.

Every local-model default in this project was chosen, and measured, on one card: a
4 GB RTX 3050 laptop GPU. Qwen2.5-3B in 4-bit decodes at 10.8-12.7 tokens a second
there, and a smaller model measured *slower*, because decode on that card is bound
by per-layer dequantisation rather than arithmetic (experiments.md).

That is the right answer for the laptop and the wrong one for a GPU lab. A default
pinned to the smallest card would leave a 24 GB or 80 GB card running a 3B model in
4-bit - the one precision chosen only because nothing larger fits. So the choice is
made from the hardware when the model is first loaded:

    no CUDA device   Qwen2.5-3B-Instruct   float32 on the CPU (today's fallback)
    under 8 GB       Qwen2.5-3B-Instruct   4-bit       <- measured on the RTX 3050
    8 GB and up      Qwen3.5-9B            4-bit
    20 GB and up     Qwen3.8-27B           4-bit
    72 GB and up     Qwen3.8-27B           bfloat16, no quantisation

Several cards count together: the model is sharded across them with
``device_map="auto"``, so two 24 GB cards are treated as 48 GB.

**Explicit settings always win.** ``POLISH_MODEL`` names a model outright,
``LOCAL_MODEL_TIER`` forces a tier by name, and ``LOCAL_MODEL_4BIT`` forces the
quantisation either way. A lab that has measured something better sets it and this
table is not consulted.

Only the two tiers at the bottom have been measured on real hardware. The larger
ones follow the sizes the weights need - a 27B model in 4-bit is about 16 GB, in
bfloat16 about 54 GB - and have not been run by this project. Run
``scripts/benchmark_polish.py`` on the lab's card before quoting a number from one.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache

logger = logging.getLogger(__name__)

# torch logs a warning the first time its FLOP counter is imported on a machine
# without Triton - "triton not found; flop counting will not work for triton
# kernels". Triton has no Windows build, and nothing in this project counts FLOPs
# or compiles kernels with it: the 4-bit weights run on bitsandbytes and attention
# on torch's own SDPA. The line is true and changes nothing, but in a server log
# during a demo it reads like a fault. Errors from that logger still show.
logging.getLogger("torch.utils.flop_counter").setLevel(logging.ERROR)

BYTES_PER_GB = 1024**3

# bfloat16 needs compute capability 8.0 (Ampere) or later. Older data-centre cards -
# a V100 is 7.0, a T4 is 7.5 - get float16 instead.
BF16_MIN_CAPABILITY = (8, 0)

TIER_ENV = "LOCAL_MODEL_TIER"
FOUR_BIT_ENV = "LOCAL_MODEL_4BIT"

_TRUE = {"1", "on", "true", "yes"}
_FALSE = {"0", "off", "false", "no"}


@dataclass(frozen=True)
class Gpu:
    """One CUDA device, as torch reports it."""

    name: str
    memory_gb: float
    capability: tuple[int, int]


@dataclass(frozen=True)
class Hardware:
    """Every CUDA device this process can see. Empty on a machine without one."""

    gpus: tuple[Gpu, ...] = ()

    @property
    def has_cuda(self) -> bool:
        """True when at least one CUDA device is usable."""
        return bool(self.gpus)

    @property
    def memory_gb(self) -> float:
        """Memory across every card, since the model is sharded over all of them."""
        return round(sum(gpu.memory_gb for gpu in self.gpus), 1)

    @property
    def supports_bf16(self) -> bool:
        """True when every card can compute in bfloat16."""
        return self.has_cuda and all(gpu.capability >= BF16_MIN_CAPABILITY for gpu in self.gpus)

    def describe(self) -> str:
        """One line for the log and the health report."""
        if not self.gpus:
            return "no CUDA device - local models run on the CPU"
        if len(self.gpus) == 1:
            gpu = self.gpus[0]
            return f"{gpu.name}, {gpu.memory_gb:.1f} GB"
        names = ", ".join(gpu.name for gpu in self.gpus)
        return f"{len(self.gpus)} GPUs ({names}), {self.memory_gb:.1f} GB together"


@dataclass(frozen=True)
class ModelTier:
    """One row of the table in the module docstring."""

    name: str
    min_memory_gb: float
    model: str
    four_bit: bool
    # The measured small tier computes in float16 and stays that way, so moving
    # this table in did not change a single number in experiments.md. The larger
    # tiers use bfloat16 where the card has it: same memory, wider range.
    prefers_bf16: bool
    measured: bool
    why: str


CPU_TIER = ModelTier(
    name="cpu",
    min_memory_gb=0.0,
    model="Qwen/Qwen2.5-3B-Instruct",
    four_bit=False,
    prefers_bf16=False,
    measured=True,
    why="No CUDA device. 4-bit needs one, so the model loads in float32 on the CPU.",
)

GPU_TIERS: tuple[ModelTier, ...] = (
    ModelTier(
        name="small-gpu",
        min_memory_gb=0.0,
        model="Qwen/Qwen2.5-3B-Instruct",
        four_bit=True,
        prefers_bf16=False,
        measured=True,
        why=(
            "Measured on the 4 GB RTX 3050: 10.8-12.7 tokens a second in 4-bit, and "
            "faster than a 1.5B on the same card (experiments.md)."
        ),
    ),
    ModelTier(
        name="mid-gpu",
        min_memory_gb=8.0,
        model="Qwen/Qwen3.5-9B",
        four_bit=True,
        prefers_bf16=True,
        measured=False,
        why="About 6 GB in 4-bit, leaving room for the Stage C encoder beside it.",
    ),
    ModelTier(
        name="large-gpu",
        min_memory_gb=20.0,
        model="Qwen/Qwen3.8-27B",
        four_bit=True,
        prefers_bf16=True,
        measured=False,
        why="About 16 GB in 4-bit: the newest dense Qwen that fits a 24 GB card.",
    ),
    ModelTier(
        name="lab-gpu",
        min_memory_gb=72.0,
        model="Qwen/Qwen3.8-27B",
        four_bit=False,
        prefers_bf16=True,
        measured=False,
        why=(
            "About 54 GB in bfloat16. Full precision removes the per-layer "
            "dequantisation that bounds decode speed on the small card."
        ),
    ),
)

ALL_TIERS: tuple[ModelTier, ...] = (CPU_TIER, *GPU_TIERS)


@dataclass(frozen=True)
class LocalModelChoice:
    """Which model to load, how, and why - the answer this module exists to give."""

    model: str
    four_bit: bool
    dtype: str  # "float32", "float16" or "bfloat16"
    device_map: str  # "cpu", "cuda" or "auto"
    tier: ModelTier
    hardware: Hardware
    overridden: tuple[str, ...] = ()  # the environment variables that decided it

    def describe(self) -> str:
        """One line for the log and the health report."""
        precision = "4-bit" if self.four_bit else self.dtype
        line = f"{self.model} ({precision}) on {self.hardware.describe()} - tier {self.tier.name}"
        if self.overridden:
            line += f", set by {', '.join(self.overridden)}"
        elif not self.tier.measured:
            line += ", not yet measured on this card"
        return line


@lru_cache(maxsize=1)
def detect() -> Hardware:
    """Ask torch what CUDA devices exist. Cached for the life of the process.

    Never raises: a machine without torch, or with a CPU-only wheel, is a machine
    without a usable GPU, and that is an answer rather than an error.
    """
    try:
        import torch
    except ImportError:
        return Hardware()
    try:
        if not torch.cuda.is_available():
            return Hardware()
        gpus = []
        for index in range(torch.cuda.device_count()):
            properties = torch.cuda.get_device_properties(index)
            gpus.append(
                Gpu(
                    name=properties.name,
                    memory_gb=round(properties.total_memory / BYTES_PER_GB, 1),
                    capability=(properties.major, properties.minor),
                )
            )
        return Hardware(gpus=tuple(gpus))
    except Exception as error:  # a driver that fails the query is a CPU machine
        logger.warning("Could not read the CUDA devices: %s", error)
        return Hardware()


def tier_for(hardware: Hardware) -> ModelTier:
    """The largest tier the hardware can hold."""
    if not hardware.has_cuda:
        return CPU_TIER
    fitting = [tier for tier in GPU_TIERS if tier.min_memory_gb <= hardware.memory_gb]
    return max(fitting, key=lambda tier: tier.min_memory_gb)


def _forced_tier() -> ModelTier | None:
    """The tier named by LOCAL_MODEL_TIER, when it names one."""
    wanted = os.environ.get(TIER_ENV, "").strip().lower()
    if not wanted:
        return None
    for tier in ALL_TIERS:
        if tier.name == wanted:
            return tier
    known = ", ".join(tier.name for tier in ALL_TIERS)
    logger.warning("%s=%s is not one of: %s. Choosing from the hardware.", TIER_ENV, wanted, known)
    return None


def local_model_choice(hardware: Hardware | None = None) -> LocalModelChoice:
    """Which local model this machine should load, read at call time.

    Read at call time rather than into a constant for the reason local_polish.py
    gives: ``src/env.py`` loads .env after modules are imported, so a value fixed
    at import would ignore what .env says.
    """
    hardware = detect() if hardware is None else hardware
    overridden: list[str] = []

    tier = _forced_tier()
    if tier is not None:
        overridden.append(TIER_ENV)
    else:
        tier = tier_for(hardware)

    model = os.environ.get("POLISH_MODEL", "").strip()
    if model:
        overridden.append("POLISH_MODEL")
    else:
        model = tier.model

    four_bit = tier.four_bit
    forced_bits = os.environ.get(FOUR_BIT_ENV, "").strip().lower()
    if forced_bits in _TRUE | _FALSE:
        four_bit = forced_bits in _TRUE
        overridden.append(FOUR_BIT_ENV)
    if not hardware.has_cuda:
        # bitsandbytes 4-bit needs a CUDA device; asking for it on a CPU would fail
        # the load rather than run slowly.
        four_bit = False

    if not hardware.has_cuda:
        dtype = "float32"
    elif tier.prefers_bf16 and hardware.supports_bf16:
        dtype = "bfloat16"
    else:
        dtype = "float16"

    if not hardware.has_cuda:
        device_map = "cpu"
    elif len(hardware.gpus) > 1:
        device_map = "auto"
    else:
        device_map = "cuda"

    return LocalModelChoice(
        model=model,
        four_bit=four_bit,
        dtype=dtype,
        device_map=device_map,
        tier=tier,
        hardware=hardware,
        overridden=tuple(overridden),
    )


__all__ = [
    "ALL_TIERS",
    "CPU_TIER",
    "GPU_TIERS",
    "Gpu",
    "Hardware",
    "LocalModelChoice",
    "ModelTier",
    "detect",
    "local_model_choice",
    "tier_for",
]
