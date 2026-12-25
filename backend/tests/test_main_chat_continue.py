"""Offline checks for truncated main-chat continuation."""

from app.services.main_chat_continue import (
    continuation_budget,
    continuation_user_message,
    merge_continuation,
    remainder_after,
    reply_looks_truncated,
)


def test_colon_and_open_list_count_as_truncated():
    assert reply_looks_truncated(
        "The scene holds two pulls. Examples tailored to you:"
    )
    assert reply_looks_truncated(
        "Practice it now with one small step. **Practice it now (1-min step):**"
    )
    assert reply_looks_truncated(
        "What happens as these land together in you? Three threads from this scene:"
    )


def test_mid_word_stop_counts_as_truncated():
    assert reply_looks_truncated(
        "I sit down to paint and I am frozen. Your reply to him, short an"
    )
    assert reply_looks_truncated(
        "Where does that land in this picture? +"
    )


def test_finished_reply_is_left_alone():
    assert not reply_looks_truncated("That landing makes sense. What wants attention now?")
    assert not reply_looks_truncated("Yes.")
    assert not reply_looks_truncated("I'm having trouble connecting right now. Please try again in a moment.")


def test_merge_keeps_only_the_missing_remainder():
    partial = "Examples tailored to you:"
    joined = merge_continuation(partial, "Examples tailored to you:\nThe bridge is the first step.")
    assert joined.startswith(partial)
    assert "bridge is the first step" in joined
    assert remainder_after(partial, joined) == "The bridge is the first step."


def test_continuation_prompt_forbids_repeat():
    prompt = continuation_user_message("Examples tailored to you:", "finish the examples")
    assert "Do not repeat" in prompt
    assert "Examples tailored to you:" in prompt
    assert "finish the examples" in prompt
    assert continuation_budget(350) == 900
    assert continuation_budget(1200) == 1200


def test_finish_returns_only_the_unseen_remainder():
    import asyncio
    from app.services.main_chat_continue import finish_truncated_reply

    async def _fake_generate(system_prompt, user_message, **kwargs):
        assert "Do not repeat" in user_message
        assert "Examples tailored to you:" in user_message
        return "The first example is the pause before you answer.", "grok"

    joined, remainder, provider = asyncio.run(
        finish_truncated_reply(
            "The scene holds two pulls. Examples tailored to you:",
            "give me examples",
            _fake_generate,
            system_prompt="You are Little Nate.",
        )
    )
    assert provider == "grok"
    assert remainder == "The first example is the pause before you answer."
    assert joined.endswith(remainder)
    assert "Examples tailored to you:" in joined
