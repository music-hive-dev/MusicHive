import threading

from src import fix_listens, listenbrainz
from src.fix_listens import apply_corrections, find_outdated, make_song


def listen(when, artist, title, msid):
    return {"listened_at": when, "recording_msid": msid, "track_metadata": {"artist_name": artist, "track_name": title}}


SONGS = {
    "s.flac": make_song(
        {"artist": "ナツノセ", "title": "本当だよ (feat. 花本朔)", "album": "", "duration": 200, "mbids": {}},
        ["ナツノセ", "Natsunose"], ["本当だよ (feat. 花本朔)", "Hontou da yo"],
    ),
    "p.flac": make_song(
        {"artist": "Sabaton", "title": "Primo Victoria", "album": "", "duration": 250, "mbids": {}},
        ["Sabaton"], ["Primo Victoria"],
    ),
}


def test_find_outdated():
    log = [(100.0, "s.flac"), (200.0, "s.flac"), (300.0, "p.flac"), (400.0, "p.flac"), (400.4, "s.flac")]
    listens = [
        listen(100, "花本朔", "本当だよ", "m1"),  # old names: outdated
        listen(200, "花本朔", "本当だよ", "m2"),
        listen(200, "ナツノセ", "本当だよ (feat. 花本朔)", "m3"),  # already sent right: only remove m2
        listen(300, "SABATON", "Primo Victoria (Remastered)", "m4"),  # the same names, written otherwise
        listen(330, "花本朔", "本当だよ", "m5"),  # no play at that second: not ours
        listen(400, "Someone", "Else", "m6"),  # two songs at that second: left alone
        listen(500, "Natsunose", "Hontou da yo", "m7"),  # not in the log
    ]
    groups = find_outdated(listens, log, SONGS)
    assert len(groups) == 1
    group = groups[0]
    assert (group.artist, group.title, group.rel_path) == ("花本朔", "本当だよ", "s.flac")
    assert [(c.msid, c.resend) for c in group.corrections] == [("m1", True), ("m2", False)]


def test_apply_sends_before_removing(monkeypatch):
    calls = []
    monkeypatch.setattr(listenbrainz, "submit", lambda token, entries, kind: calls.append(
        ("submit", kind, [(e["artist"], e["timestamp"]) for e in entries])
    ))
    monkeypatch.setattr(listenbrainz, "delete_listen", lambda token, when, msid: calls.append(("delete", when, msid)))
    groups = find_outdated(
        [listen(100, "花本朔", "本当だよ", "m1"), listen(200, "花本朔", "本当だよ", "m2"),
         listen(200, "ナツノセ", "本当だよ (feat. 花本朔)", "m3")],
        [(100.0, "s.flac"), (200.0, "s.flac")],
        SONGS,
    )
    progress = []
    done = apply_corrections("token", groups[0].corrections, SONGS, lambda d, t: progress.append(d), threading.Event())
    assert done == 2 and progress == [1, 2]
    assert calls == [
        ("submit", "import", [("ナツノセ", 100)]),  # m2's right listen is there already
        ("delete", 100, "m1"),
        ("delete", 200, "m2"),
    ]


def test_stop(monkeypatch):
    monkeypatch.setattr(listenbrainz, "submit", lambda *args: None)
    stop = threading.Event()
    monkeypatch.setattr(listenbrainz, "delete_listen", lambda *args: stop.set())
    corrections = [fix_listens.Correction(t, f"m{t}", "a", "b", "p.flac") for t in range(5)]
    assert apply_corrections("token", corrections, SONGS, lambda d, t: None, stop) == 1


def test_another_song_at_the_same_second_stays():
    # Two players at once, or a portable player's log: a quite different title is
    # another play, not this one renamed.
    log = [(100.0, "p.flac"), (200.0, "p.flac")]
    listens = [listen(100, "Kenny Loggins", "Footloose", "m1"), listen(200, "Sabaton", "Primo Victoria!", "m2")]
    assert [c.msid for g in find_outdated(listens, log, SONGS) for c in g.corrections] == ["m2"]


def test_linked_plays_count_whatever_their_title():
    from src.subsonic import match_key

    songs = {"p.flac": make_song(SONGS["p.flac"].entry, ["Sabaton"], ["Primo Victoria"],
                                 frozenset({match_key("Old Band", "Working Title")}))}
    groups = find_outdated([listen(100, "Old Band", "Working Title", "m1")], [(100.0, "p.flac")], songs)
    assert [c.msid for g in groups for c in g.corrections] == ["m1"]
