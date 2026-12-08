"""A host request to look something up searches the topic already on the table."""

from app.services.studio_show_thread import (
    apply_turn,
    lookup_query,
    needs_lookup,
    read_show,
    restore_show,
)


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


def test_the_television_is_not_the_host():
    from app.services.studio_show_thread import hearing

    movie = (
        "I will drown you in death, and you'll never entertain the thought "
        "of walking with us again. That's the name of our mission."
    )
    lyric = "And I don't know what y'all make of us, don't know if I make love, but it's only love."
    assert hearing(movie) == "room"
    assert hearing("HOST: " + movie) == "room"
    assert hearing(lyric) == "room"
    assert hearing("Is it root beer?") == "aside"
    assert hearing("Oh my Lord!") == "aside"
    assert hearing("Can you hear me okay?") == "bid"
    assert hearing("Today, we're going to talk about Emma, the AI.") == "bid"
    assert hearing("What does my screen look like?") == "bid"
    assert hearing("How about you search up Emma the AI from Newsom Labs?") == "bid"
    story = (
        "The school board voted last night and the parents are furious "
        "about the new policy tonight."
    )
    assert hearing(story) == "room"
    assert hearing(story, topic="the school board vote") == "aside"
    assert hearing(movie, topic="Emma the AI from Newsom Labs") == "room"
    soft = (
        "I think the school board was wrong about the vote last night "
        "and the parents will be furious."
    )
    assert hearing(soft, topic="the school board vote") == "aside"
    assert hearing("Who is Emma?") == "bid"
    assert hearing(
        "What is the name of our mission and why does it matter to everyone here tonight?"
    ) == "room"


def test_look_online_keeps_the_name_and_drops_the_polite_wrapper():
    apply_turn("lookup-vague", "host", "the school board vote this week", "new_topic", "")
    asked = lookup_query(
        "lookup-test",
        "How about you search up Emma the AI from Newsom Labs and tell me about her?",
    )
    assert "Emma" in asked
    assert "Newsom" in asked
    assert "how about" not in asked.lower()
    vague = lookup_query(
        "lookup-vague",
        "Have you looked online to determine what the big story is?",
    )
    assert "school board" in vague
    restore_show(
        "restart-show",
        [
            "ROOM: I will drown you in death, and you'll never entertain the thought of walking with us again tonight.",
            "HOST: Today, we're going to talk about Emma, the AI from Newsom Labs.",
        ],
    )
    assert "Emma" in read_show("restart-show")["topic"]
    assert needs_lookup("host", "Have you looked online to determine what the big story is?")
    assert needs_lookup("host", "Did you find information on Emma?")
    assert needs_lookup("host", "Who is Emma?")
    assert not needs_lookup(
        "host",
        "What is the name of our mission and why does it matter to everyone here tonight?",
    )
