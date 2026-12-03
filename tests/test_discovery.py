"""Wikipedia descriptions and albums released on this day."""

import datetime

from src import wikipedia
from src.library_groups import TrackGroup
from src.on_this_day import albums_on, release_date

MBID = "a74b1b7f-71a5-4011-9441-d0b5e4122711"


def entity(*names, **links):
    return {
        "labels": {str(i): {"value": n} for i, n in enumerate(names)},
        "sitelinks": {f"{code}wiki": {"title": title} for code, title in links.items()},
    }


def asker(entities, extract="An English rock band.", log=None):
    def ask(url, params):
        if log is not None:
            log.append((url, params))
        if params.get("list") == "search":
            return {"query": {"search": [{"title": k} for k in entities]}}
        if params["action"] == "wbgetentities":
            return {"entities": entities}
        return {"query": {"pages": [{"extract": extract}]}}
    return ask


def test_by_id_in_the_wanted_language():
    log = []
    ask = asker({"Q1": entity("Radiohead", en="Radiohead", de="Radio Head")}, log=log)
    text, url = wikipedia.fetch_description(ask, "anything", MBID, "de")
    assert text == "An English rock band."
    assert url == "https://de.wikipedia.org/wiki/Radio_Head"
    assert log[0][1]["srsearch"] == f"haswbstatement:P434={MBID}"


def test_english_when_the_language_has_no_article():
    ask = asker({"Q1": entity("Radiohead", en="Radiohead")})
    assert wikipedia.fetch_description(ask, "radiohead", "", "de")[1].startswith("https://en.")


def test_two_artists_of_one_name_are_not_guessed():
    ask = asker({"Q1": entity("Nirvana", en="A"), "Q2": entity("Nirvana", en="B")})
    assert wikipedia.fetch_description(ask, "Nirvana") == ("", "")


def test_only_exact_names_count():
    ask = asker({"Q1": entity("Nirvana Tribute", en="A")})
    assert wikipedia.fetch_description(ask, "Nirvana") == ("", "")


def test_shorten_ends_with_a_sentence():
    text = wikipedia.shorten("A sentence here. " * 200)
    assert len(text) <= wikipedia.MAX_LENGTH and text.endswith(".")


def test_release_date():
    assert release_date({"originaldate": "1997-05-21", "date": "2017-06-23"}) == datetime.date(1997, 5, 21)
    assert release_date({"originaldate": "1997", "date": "1997-06-16"}) == datetime.date(1997, 6, 16)
    assert release_date({"date": "1997-01-01"}) is None  # only the year was known
    assert release_date({"date": "1997-13-40"}) is None


def test_albums_on_this_day():
    albums = [TrackGroup(str(i), str(i), [i]) for i in range(4)]
    dates = ["2000-12-03", "1990-12-03", "2026-12-03", "1990-12-04"]
    found = albums_on(datetime.date(2026, 12, 3), albums, lambda row: {"date": dates[row]})
    assert [(years, a.name) for years, a in found] == [(36, "1"), (26, "0")]
