"""Per-turn usage metering held on the agent's run context.

The meter records what the turn consumed; it does not touch the database.
The chat endpoint reads ``total_units`` and ``breakdown()`` when it settles the
ledger in its outermost ``finally``. Keeping the meter free of I/O also means a
cancelled stream still has everything needed to charge for work already done.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from services.pricing import llm_cost_units


@dataclass(frozen=True)
class LlmUsage:
    model: str
    input_tokens: int
    output_tokens: int
    units: int
    estimated: bool = False


@dataclass(frozen=True)
class FlatUsage:
    name: str
    units: int


@dataclass
class UsageMeter:
    llm_calls: list[LlmUsage] = field(default_factory=list)
    flat_charges: list[FlatUsage] = field(default_factory=list)
    # State for the call currently awaiting a response. If the stream is
    # cancelled, ``finalize_interrupted`` bills an estimate from these values.
    prompt_tokens: int = 0
    streamed_chars: int = 0
    active: bool = False
    # Per-run budget reserved at the chat gate: the agent stops calling the
    # model once recorded usage reaches it. ``None`` (directives constructed
    # outside the endpoint, e.g. tests and scripts) falls back to the global
    # MAX_TURN_CREDIT_UNITS cap in the agent node.
    budget_units: int | None = None

    @property
    def total_units(self) -> int:
        return sum(usage.units for usage in self.llm_calls) + sum(
            usage.units for usage in self.flat_charges
        )

    def begin_call(self, prompt_tokens: int) -> None:
        """Mark a model call as in flight and reset per-call stream tracking."""
        self.prompt_tokens = max(0, int(prompt_tokens))
        self.streamed_chars = 0
        self.active = True

    def add_streamed_text(self, text: str) -> None:
        self.streamed_chars += len(text)

    def abort_call(self) -> None:
        """Drop the in-flight call without billing it.

        Used when ``ainvoke`` raises before any text was streamed. The provider
        may still charge for whatever it processed, but we cannot know its
        token counts, and the user received no answer. Not billing is the
        documented policy for a call that failed before producing output.
        """
        self.prompt_tokens = 0
        self.streamed_chars = 0
        self.active = False

    def add_llm(
        self,
        *,
        model: str,
        input_tokens: int,
        output_tokens: int,
        units: int,
        estimated: bool = False,
    ) -> None:
        self.llm_calls.append(
            LlmUsage(
                model=model,
                input_tokens=max(0, int(input_tokens)),
                output_tokens=max(0, int(output_tokens)),
                units=max(0, int(units)),
                estimated=estimated,
            )
        )
        self.active = False

    def add_flat(self, name: str, units: int) -> None:
        self.flat_charges.append(FlatUsage(name=name, units=max(0, int(units))))

    def finalize_interrupted(self, model: str) -> int:
        """Bill an estimate for an in-flight call and return the added units.

        Used when the stream ended before the model returned usage metadata,
        either by client cancellation or a mid-stream provider error: the
        approximate prompt size plus the text already streamed (four
        characters per token) is charged and marked ``estimated``. A
        cancellation before any text is free: an unstarted stream usually
        means the provider did not bill it either, and the user got no output.
        Idempotent because it clears ``active``.
        """
        if not self.active:
            return 0

        if self.streamed_chars == 0:
            self.abort_call()
            return 0

        output_tokens = self.streamed_chars // 4
        units = llm_cost_units(model, self.prompt_tokens, output_tokens)
        self.add_llm(
            model=model,
            input_tokens=self.prompt_tokens,
            output_tokens=output_tokens,
            units=units,
            estimated=True,
        )
        return units

    def breakdown(self) -> dict[str, Any]:
        """A JSON-safe summary for the ledger row."""
        return {
            "total_units": self.total_units,
            "llm": [
                {
                    "model": usage.model,
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "units": usage.units,
                    "estimated": usage.estimated,
                }
                for usage in self.llm_calls
            ],
            "flat": [
                {"name": charge.name, "units": charge.units}
                for charge in self.flat_charges
            ],
        }
