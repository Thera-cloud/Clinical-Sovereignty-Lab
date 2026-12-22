from app.services.chat_history_search import is_conversation_history_search


def test_history_search_is_not_a_web_search():
    assert is_conversation_history_search(
        "Search for pride and shame in our conversation history."
    )
    assert is_conversation_history_search(
        "Find pride and shame in our conversation history"
    )


def test_plain_web_search_stays_web():
    assert not is_conversation_history_search("Search for grounding techniques online")
    assert not is_conversation_history_search("How do I pin a conversation?")
    assert not is_conversation_history_search("")
