"""Measure note-rewrite decode speed on this machine, one configuration at a time.

Companion to the 2026-09-01 entry in ``experiments.md``, which established the
baseline: Qwen2.5-3B in 4-bit at 10.8-12.7 tok/s, a long note costing 33.4s of
decode after a 20s load. That entry closed with "the remaining 6-33 seconds is
decode, and on this card it is the price of running a 3B locally". This script
exists to test whether that is actually true, or only true of plain greedy decode.

The lever under test is **prompt-lookup decoding** - n-gram speculative decoding
with no draft model. It proposes the continuation of any n-gram it has already
seen in the running sequence, then verifies the proposal in a single forward pass.

Two properties make it the right lever for this particular workload:

- **It is lossless under greedy decode.** Proposals are accepted only where they
  match what the model would have produced anyway, so the output is identical
  token for token - not similar, identical. The script asserts this rather than
  assuming it.
- **This card is memory-bound, not compute-bound.** That is the same fact the
  1.5B experiment established from the other side: a smaller model ran *slower*
  because per-layer dequantisation dominates. Verifying ten tokens in one forward
  pass therefore costs almost what verifying one costs, so a miss is nearly free
  and a hit is nearly ten tokens of decode saved.

The note rewriter is an unusually good fit. Numbers, amounts, dates, URLs, course
codes and organisation names must survive verbatim by rule 3 of the prompt, and
the "claims" array restates the English text by rule 9 - so much of the output is
literally present earlier in the sequence.

Run serialised, with nothing else on the GPU:

    python scripts/benchmark_polish.py
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Same line as benchmark_planners.py: the repo root on sys.path, so this runs
# as `python scripts/benchmark_polish.py` from anywhere rather than only under
# pytest's pythonpath setting.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.committee.local_polish import SCHEMA_INSTRUCTION, LocalPolisher
from src.committee.polish import SYSTEM, build_prompt

# Sized to match the 2026-09-01 table so the figures are comparable: a short note
# of roughly 120 characters and a long one of roughly 840. Both are Hinglish with
# facts that must survive - amounts, dates, a URL, an identifier - because that is
# what a real note looks like and what the guard checks.
SHORT_NOTE = (
    "Maine 2026 me Infosys me 6 month ki internship ki thi, stipend 15000 per "
    "month mila. Certificate attach kiya hai."
)

LONG_NOTE = (
    "Sir, maine apni third year me ek NGO ke saath kaam kiya jiska naam Aasra "
    "Foundation hai, Jalandhar me. Ye kaam maine July 2025 se December 2025 tak "
    "kiya, total 6 mahine, aur usme se 4 mahine field work tha weekends pe. "
    "Humne 28 government school ke bachho ko basic computer literacy sikhayi, "
    "har week 2 session, ek session 90 minute ka. Total 12 volunteers the aur "
    "main unme se coordinator tha last 3 mahine ke liye. NGO ne mujhe ek "
    "certificate diya hai jisme 240 hours likha hua hai aur uska verification "
    "link https://aasra-foundation.org/verify/AF-2025-0412 hai. Iske alawa maine "
    "apna khud ka ek project bhi banaya tha, ek attendance tracking web app, "
    "jo abhi bhi NGO use kar raha hai, uska repo github pe hai. Mujhe koi "
    "stipend nahi mila, ye pura volunteer kaam tha, lekin travel ka kharcha "
    "NGO ne diya jo lagbhag 3000 rupees tha. Photos geo-tagged hai aur "
    "undertaking form bhi bhar diya hai."
)


def _generate(polisher: LocalPolisher, note: str, lookup: int) -> tuple[str, int, float]:
    """Run one rewrite. Returns the decoded reply, tokens produced, seconds taken."""
    import torch

    rendered = polisher._render(SYSTEM + SCHEMA_INSTRUCTION, build_prompt(note))
    inputs = polisher._tokenizer(rendered, return_tensors="pt").to(polisher._model.device)
    prompt_length = int(inputs["input_ids"].shape[-1])

    # Only pass the argument when it is switched on: a zero is not the same as an
    # absent value to every transformers version, and the baseline arm must be the
    # plain greedy path the 2026-09-01 figures were measured on.
    extra = {"prompt_lookup_num_tokens": lookup} if lookup else {}

    torch.cuda.synchronize() if torch.cuda.is_available() else None
    started = time.perf_counter()
    with torch.no_grad():
        generated = polisher._model.generate(
            **inputs,
            max_new_tokens=polisher._budget_for(build_prompt(note)),
            do_sample=False,
            pad_token_id=polisher._tokenizer.eos_token_id,
            stopping_criteria=polisher._stop_at_one_object(prompt_length),
            **extra,
        )
    torch.cuda.synchronize() if torch.cuda.is_available() else None
    elapsed = time.perf_counter() - started

    completion = generated[0][prompt_length:]
    reply = polisher._tokenizer.decode(completion, skip_special_tokens=True)
    return reply, int(completion.shape[-1]), elapsed


def main() -> None:
    """Measure each note under each lookup width and report tok/s against baseline."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--widths",
        type=int,
        nargs="+",
        default=[0, 5, 10, 15],
        help="prompt_lookup_num_tokens values to sweep; 0 is the plain greedy baseline",
    )
    arguments = parser.parse_args()

    polisher = LocalPolisher()
    print(f"Loading {polisher.model_name} in 4-bit ...")
    load_started = time.perf_counter()
    polisher._load()
    print(f"Loaded in {time.perf_counter() - load_started:.1f}s\n")

    # A discarded warm-up, so the first timed run does not pay for CUDA kernel
    # autotuning and lazy module initialisation.
    _generate(polisher, "Test note, 100 rupees.", 0)

    notes = {"short": SHORT_NOTE, "long": LONG_NOTE}
    baselines: dict[str, float] = {}

    for label, note in notes.items():
        print(f"--- {label} note ({len(note)} chars) ---")
        reference: str | None = None
        for width in arguments.widths:
            try:
                reply, tokens, elapsed = _generate(polisher, note, width)
            except ValueError as error:
                # A stateful model (Qwen3.5's gated-delta layers) refuses assisted
                # generation, which prompt lookup is. Say so and keep measuring.
                if width == 0 or "assisted generation" not in str(error):
                    raise
                print(f"  {'lookup=' + str(width):<18} not supported by this model")
                continue
            rate = tokens / elapsed if elapsed else 0.0
            if width == 0:
                baselines[label] = rate
                reference = reply
                speedup = ""
            else:
                speedup = f"  {rate / baselines[label]:.2f}x"
                # The claim that makes this safe to ship: identical text, not
                # merely comparable quality. A mismatch means the arm is not
                # lossless and the number below is not worth having.
                identical = "same output" if reply == reference else "*** OUTPUT DIFFERS ***"
                speedup += f"  ({identical})"
            name = "greedy baseline" if width == 0 else f"lookup={width}"
            print(f"  {name:<18} {tokens:>4} tok  {elapsed:>6.1f}s  {rate:>5.1f} tok/s{speedup}")
        print()


if __name__ == "__main__":
    main()
