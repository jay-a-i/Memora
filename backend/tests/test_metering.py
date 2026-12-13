"""The per-turn meter is pure bookkeeping; the chat endpoint settles it."""

from __future__ import annotations

from services.metering import UsageMeter


def test_totals_sum_llm_and_flat_charges():
    meter = UsageMeter()
    meter.add_llm(model="test/llm", input_tokens=10, output_tokens=5, units=3)
    meter.add_flat("web_search", 1000)

    assert meter.total_units == 1003
    assert meter.breakdown() == {
        "total_units": 1003,
        "llm": [
            {
                "model": "test/llm",
                "input_tokens": 10,
                "output_tokens": 5,
                "units": 3,
                "estimated": False,
            }
        ],
        "flat": [{"name": "web_search", "units": 1000}],
    }


def test_an_interrupted_call_is_estimated_from_prompt_and_streamed_text():
    meter = UsageMeter()
    meter.begin_call(1000)
    meter.add_streamed_text("x" * 400)

    # (1000 * $1 + 100 * $2) / 1M * 1M units/USD = 1_200 units.
    assert meter.finalize_interrupted("test/llm") == 1_200
    assert meter.llm_calls[0].estimated is True
    assert meter.llm_calls[0].input_tokens == 1000
    assert meter.llm_calls[0].output_tokens == 100
    assert meter.total_units == 1_200


def test_finalizing_twice_does_not_charge_twice():
    meter = UsageMeter()
    meter.begin_call(1000)
    meter.add_streamed_text("x" * 400)

    assert meter.finalize_interrupted("test/llm") == 1_200
    assert meter.finalize_interrupted("test/llm") == 0
    assert meter.total_units == 1_200


def test_a_cancellation_before_any_text_is_free():
    meter = UsageMeter()
    meter.begin_call(3000)

    assert meter.finalize_interrupted("test/llm") == 0
    assert meter.total_units == 0
    assert meter.llm_calls == []
    assert meter.active is False
    # Idempotent even after the zero-text branch cleared the call.
    assert meter.finalize_interrupted("test/llm") == 0


def test_aborting_a_call_drops_it_without_billing():
    meter = UsageMeter()
    meter.begin_call(3000)
    meter.add_streamed_text("partial")

    meter.abort_call()

    assert meter.active is False
    assert meter.total_units == 0
    assert meter.llm_calls == []
    assert meter.finalize_interrupted("test/llm") == 0


def test_a_completed_call_is_not_estimated():
    meter = UsageMeter()
    meter.begin_call(1000)
    meter.add_llm(model="test/llm", input_tokens=1000, output_tokens=10, units=1)

    assert meter.finalize_interrupted("test/llm") == 0
    assert len(meter.llm_calls) == 1
