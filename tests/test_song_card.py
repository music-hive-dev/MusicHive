"""The song card's facts."""

from datetime import datetime

from src.song_card import SongCard, facts, listened_text, rank_of


def test_rank_shares_places():
    counts = [50, 30, 30, 10, 0]
    assert rank_of(50, counts) == 1
    assert rank_of(30, counts) == 2
    assert rank_of(10, counts) == 4
    assert rank_of(0, counts) == 0


def test_listened():
    assert listened_text(8 * 3600 + 8 * 60 + 30) == "8 h 8 min"
    assert listened_text(59 * 60) == "59 min"


def test_facts_of_a_played_song():
    card = SongCard("Song", plays=137, seconds=137 * 214, first_played=datetime(2025, 11, 3), rank=4)
    captions = [caption for _value, caption in facts(card)]
    assert captions == ["Plays", "Listened", "Listening since", "Most played"]
    assert facts(card)[3][0] == "#4"


def test_facts_of_a_song_never_played():
    card = SongCard("Song", added=datetime(2026, 1, 5))
    assert [caption for _value, caption in facts(card)] == ["Plays", "In my library since"]
