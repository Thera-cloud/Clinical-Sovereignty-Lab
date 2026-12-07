"""A host request to look something up searches the topic already on the table."""

from app.services.studio_show_thread import apply_turn, lookup_query, needs_lookup


def test_a_bare_lookup_uses_the_topic_just_discussed():
    apply_turn("lookup-test", "host", "the school board vote this week", "new_topic", "")
    assert needs_lookup("host", "Nate, look that up so you get in alignment with the topic.")
    assert needs_lookup("host", "Search online and get in alignment with what we were talking about.")
    assert not needs_lookup("caller", "search that")
    q = lookup_query("lookup-test", "look that up")
    assert "school board" in q
    named = lookup_query("lookup-test", "search the county budget hearing")
    assert "county budget" in named
    assert "look that up" not in named
    asked = lookup_query(
        "lookup-test",
        "search up theEmma AI from Naunce Labs abd give me a report about her and compare it to you.",
    )
    assert "Emma" in asked and "Naunce" in asked
    assert "report" not in asked.lower()
    assert "compare" not in asked.lower()
