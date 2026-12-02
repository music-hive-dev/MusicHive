from src.link_plays import candidate, closest_songs


def test_closest_songs():
    songs = [
        candidate(0, "本当だよ (feat. 花本朔)", ["ナツノセ"], "Hontou da yo", ["Natsunose"]),
        candidate(1, "Primo Victoria", ["Sabaton"]),
        candidate(2, "Primo Victoria (Live)", ["Sabaton"]),
        candidate(3, "Something Else Entirely", ["Nobody"]),
    ]
    # The artist changed, but the old one is named in the title: still the best.
    assert [row for _s, row in closest_songs("花本朔", "本当だよ", songs)] == [0]
    # A changed spelling of the title finds the song, and the live one after it.
    assert [row for _s, row in closest_songs("Sabaton", "Primo Victoria (Remastered)", songs)][:2] == [1, 2]
    # The Localised names count too.
    assert closest_songs("Natsunose", "Hontou da yo", songs)[0][1] == 0
    assert closest_songs("Someone", "Unrelated", songs) == []


def test_at_most_three():
    songs = [candidate(row, f"Song {row}", ["Band"]) for row in range(10)]
    assert len(closest_songs("Band", "Song", songs)) == 3


def test_translated_titles():
    songs = [candidate(0, "エレクトリック・エンジェル", ["ヤスオP"]), candidate(1, "Angel", ["Someone"])]
    assert closest_songs("Yasuo-P", "エレクトリック・エンジェル - Electric Angel", songs)[0][1] == 0
