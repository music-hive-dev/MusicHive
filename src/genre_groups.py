"""Main genres: the many genres of a library grouped into a few, such as every
genre with "jazz" in its name into Jazz.

A genre belongs to every main genre one of whose words it has ("Jazz Rock" is
both Jazz and Rock); a genre that has none of them is in Other. Case and accents
do not matter.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from src.i18n import QT_TR_NOOP


@dataclass(frozen=True)
class MainGenre:
    name: str  # in English, also its key; shown through tr()
    icon: str = ""  # its picture, a file in assets without ".svg"
    # Words that may also be joined to another word: "pop" finds "Synthpop" and
    # "K-Pop", "jazz" finds "Jazzfunk".
    parts: tuple[str, ...] = ()
    # Words that only count on their own: "dub" is not "Dubstep", "ska" not "Skate punk".
    words: tuple[str, ...] = ()
    # Whole genres that count only when they are all of it: "Progressive" alone is
    # Rock, but "Progressive House" is not.
    exact: tuple[str, ...] = ()
    # Genres with these words are not in it, whatever else they have: a "Rock Opera"
    # is no opera.
    unless: tuple[str, ...] = ()


# In the order the main genres of one song are listed. "Hardcore" is only named
# with its other words, as it can be punk ("Post-Hardcore") or dance music
# ("Happy Hardcore").
MAIN_GENRES = (
    MainGenre(QT_TR_NOOP("Alternative"), icon="genre-flame", parts=("alternative", "cabaret"),
              words=("alt rock", "alt country")),
    MainGenre(QT_TR_NOOP("Blues"), icon="genre-cloud-rain", parts=("blues",), words=("boogie woogie",)),
    MainGenre(QT_TR_NOOP("Christmas"), icon="genre-tree-pine", parts=("christmas", "xmas", "weihnacht")),
    MainGenre(QT_TR_NOOP("Classical"), icon="genre-piano",
              parts=("classical", "klassik", "baroque", "opera", "orchestra", "choral", "choir"),
              words=("chamber music", "concerto", "symphony", "sonata"),
              unless=("rock opera", "metal opera", "pop opera", "space opera")),
    MainGenre(QT_TR_NOOP("Comedy"), icon="genre-laugh", parts=("comedy", "parod", "kabarett")),
    MainGenre(QT_TR_NOOP("Country"), icon="genre-tractor", parts=("country", "bluegrass", "americana"), words=("honky tonk",)),
    MainGenre(QT_TR_NOOP("Electronic"), icon="genre-audio-waveform",
              parts=("electro", "techno", "house", "trance", "edm", "dubstep", "brostep", "dnb", "d&b",
                     "drum and bass", "drum n bass", "drum & bass", "lofi", "lo fi", "ambient", "idm",
                     "synthwave", "chillwave", "vaporwave", "breakbeat", "hardstyle", "downtempo",
                     "chillout", "disco", "eurodance", "eurobeat", "nightcore", "bass", "hardbag",
                     "chiptune", "breakcore", "speedcore", "dariacore", "donk", "mashup", "industrial",
                     "vocaloid"),
              words=("dance", "jungle", "trip hop", "garage", "new age", "club", "leftfield", "rave",
                     "hi nrg", "happy hardcore", "uk hardcore")),
    MainGenre(QT_TR_NOOP("Experimental"), icon="genre-flask-conical", parts=("experimental", "avant garde", "avantgarde")),
    MainGenre(QT_TR_NOOP("Folk"), icon="genre-trees", parts=("folk",),
              words=("singer songwriter", "singer & songwriter", "celtic", "stomp and holler")),
    MainGenre(QT_TR_NOOP("Hip-Hop"), icon="genre-boom-box", parts=("hiphop", "rap", "boom bap"),
              words=("hip hop", "grime", "drill", "hyphy")),
    MainGenre(QT_TR_NOOP("Indie"), icon="genre-headphones", parts=("indie",)),
    MainGenre(QT_TR_NOOP("Jazz"), icon="genre-martini", parts=("jazz", "bebop"), words=("swing", "big band", "bop", "lounge")),
    MainGenre(QT_TR_NOOP("Latin"), icon="genre-tree-palm",
              parts=("latin", "salsa", "reggaeton", "bachata", "cumbia", "merengue", "samba", "tango",
                     "flamenco", "mambo"),
              words=("bossa nova", "mpb")),
    MainGenre(QT_TR_NOOP("Metal"), icon="genre-skull", parts=("metal", "deathcore", "grindcore", "djent"),
              words=("thrash", "nwobhm", "neue deutsche harte")),
    MainGenre(QT_TR_NOOP("Pop"), icon="genre-sparkles", parts=("pop", "schlager", "anison", "denpa"),
              words=("ballad", "adult contemporary", "easy listening", "oldies", "new romantic",
                     "neue deutsche welle", "ndw", "contemporary christian")),
    MainGenre(QT_TR_NOOP("R&B / Soul"), icon="genre-heart-pulse", parts=("r&b", "rnb", "soul", "funk", "motown", "gospel"),
              words=("boogie", "doo wop"), unless=("boogie woogie",)),
    MainGenre(QT_TR_NOOP("Reggae"), icon="genre-sun", parts=("reggae", "dancehall", "ragga"),
              words=("ska", "dub", "rocksteady")),
    MainGenre(QT_TR_NOOP("Rock"), icon="genre-guitar",
              parts=("rock", "punk", "grunge", "shoegaze", "psychedel", "slowcore", "queercore", "skacore",
                     "darkwave"),
              words=("emo", "new wave", "aor", "glam", "prog", "goth", "gothic", "dark wave",
                     "post hardcore", "melodic hardcore", "paisley underground", "oi"),
              exact=("progressive",)),
    MainGenre(QT_TR_NOOP("Soundtrack"), icon="genre-clapperboard", parts=("soundtrack", "soundtrac", "soundtack", "videospiel"),
              words=("ost", "score", "film score", "video game", "game", "anime", "musical", "filme",
                     "touhou", "hamilton")),
)
OTHER = QT_TR_NOOP("Other")  # the genres no main genre has
OTHER_ICON = "genre-shapes"
_ICONS = {genre.name.casefold(): genre.icon for genre in MAIN_GENRES}


def main_genre_icon(key: str) -> str:
    """The picture of a main genre, by its key (its English name in lower case)."""
    return _ICONS.get(key, OTHER_ICON)


def _plain(text: str) -> str:
    """Lower case, without accents, and words apart: "Hip-Hop" gives "hip hop"."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9&]+", " ", text).split())


def _pattern(genre: MainGenre) -> re.Pattern:
    before, after = r"(?<![a-z0-9&])", r"(?![a-z0-9&])"
    parts = [re.escape(_plain(part)) for part in genre.parts]
    words = [re.escape(_plain(word)) for word in genre.words]
    choices = [f"{before}{part}|{part}{after}" for part in parts]
    choices += [f"{before}{word}{after}" for word in words]
    choices += [f"^{re.escape(_plain(whole))}$" for whole in genre.exact]
    return re.compile("|".join(choices))


def _unless(genre: MainGenre) -> re.Pattern | None:
    if not genre.unless:
        return None
    words = "|".join(re.escape(_plain(word)) for word in genre.unless)
    return re.compile(rf"(?<![a-z0-9&])(?:{words})(?![a-z0-9&])")


_PATTERNS = [(genre.name, _pattern(genre), _unless(genre)) for genre in MAIN_GENRES]


@lru_cache(maxsize=4096)
def main_genres_of(genre: str) -> tuple[str, ...]:
    """The main genres (English names) of one genre; (OTHER,) if it has none."""
    plain = _plain(genre)
    found = tuple(
        name
        for name, pattern, unless in _PATTERNS
        if pattern.search(plain) and not (unless and unless.search(plain))
    )
    return found or (OTHER,)


def main_genres(genres: list[str]) -> list[str]:
    """The main genres of a song with these genres, each once, in MAIN_GENRES order
    with Other last. None for a song without a genre."""
    found = {name for genre in genres if genre.strip() for name in main_genres_of(genre.strip())}
    ordered = [genre.name for genre in MAIN_GENRES if genre.name in found]
    return ordered + [OTHER] if OTHER in found else ordered
