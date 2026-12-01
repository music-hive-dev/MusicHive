"""Deciding which track plays next: play order, queue, shuffle and repeat.

No GUI code lives here. Tracks are identified by their row number in the
library.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass

SMART_SHUFFLE_LOOKAHEAD = 60  # how far ahead a song by someone else is looked for


@dataclass(slots=True)
class Placeholder:
    """A song a party guest asked for that is still on its way from the server.
    It holds its place in the queue until it is there."""

    key: str
    title: str
    artist: str


@dataclass(slots=True)
class Entry:
    row: int  # library row of the track; -1 while it is a placeholder
    queued: bool  # True if the user queued it (Play next / Add to queue)
    uid: int  # identifies this entry; the same track can appear more than once
    guest: str = ""  # the name of the party guest who queued it ("" for the user)
    placeholder: Placeholder | None = None  # set until the song has arrived


class PlayOrder:
    """The sequence of tracks that plays, with a pointer to the playing one.

    `_entries` is the whole sequence, history included. `_position` is where
    the playing track is in it (-1 when nothing is playing).
    """

    REPEAT_MODES = ("off", "all", "one")

    def __init__(self) -> None:
        self.shuffle = False
        # Smart shuffle spreads out songs of one artist or album; `group_of` gives
        # a row's (artist, album), both "" when unknown. main.py sets it.
        self.smart_shuffle = False
        self.group_of: Callable[[int], tuple[str, str]] | None = None
        self.repeat = "off"
        self._entries: list[Entry] = []
        self._position = -1
        self._count = 0  # number of tracks in the library
        self._context: list[int] = []  # library rows in the order the table showed them
        self._next_uid = 0
        self._stop_after: int | None = None  # uid of the entry playback ends after

    # ----- reading the state -----

    @property
    def current_row(self) -> int:
        """Library row of the playing track, or -1 if nothing is playing."""
        if 0 <= self._position < len(self._entries):
            return self._entries[self._position].row
        return -1

    @property
    def previous_row(self) -> int:
        """Library row of the track that played before this one, or -1."""
        if 1 <= self._position < len(self._entries):
            return self._entries[self._position - 1].row
        return -1

    @property
    def next_row(self) -> int:
        """Library row of the track that comes after this one, or -1."""
        if 0 <= self._position < len(self._entries) - 1:
            return self._entries[self._position + 1].row
        return -1

    def upcoming_rows(self) -> list[int]:
        """The playing track, followed by the tracks that come after it."""
        if self._position < 0:
            return []
        return [entry.row for entry in self._entries[self._position :]]

    def upcoming_placeholders(self) -> list[Placeholder | None]:
        """For each of upcoming_rows(), the song still on its way (row -1), or None."""
        if self._position < 0:
            return []
        return [entry.placeholder for entry in self._entries[self._position :]]

    def queued_ahead(self) -> int:
        """How many queued songs (songs on their way included) wait after the playing one."""
        if self._position < 0:
            return 0
        return sum(1 for entry in self._entries[self._position + 1 :] if entry.queued)

    def own_ahead(self) -> int:
        """How many songs that no party guest (or the Auto-DJ) asked for come after
        the playing one: the rest of a playlist, or songs the user queued."""
        if self._position < 0:
            return 0
        return sum(1 for entry in self._entries[self._position + 1 :] if not entry.guest)

    def queued_rows(self) -> set[int]:
        """The library rows queued after the playing one."""
        if self._position < 0:
            return set()
        return {e.row for e in self._entries[self._position + 1 :] if e.queued and e.row >= 0}

    def upcoming_uids(self) -> list[int]:
        """Each of upcoming_rows()'s entry, by an id that stays while songs move."""
        if self._position < 0:
            return []
        return [entry.uid for entry in self._entries[self._position :]]

    def upcoming_offset_of(self, uid: int) -> int:
        """Where the entry `uid` is down the Upcoming list, or -1."""
        for offset, entry_uid in enumerate(self.upcoming_uids()):
            if entry_uid == uid:
                return offset
        return -1

    def upcoming_guests(self) -> list[str]:
        """Who queued each of upcoming_rows() at a party ("" for the user)."""
        if self._position < 0:
            return []
        return [entry.guest for entry in self._entries[self._position :]]

    def stop_after_offset(self) -> int:
        """Where in upcoming_rows() playback is set to end, or -1."""
        if self._stop_after is None or self._position < 0:
            return -1
        for offset, entry in enumerate(self._entries[self._position :]):
            if entry.uid == self._stop_after:
                return offset
        return -1

    # ----- changing the library or the modes -----

    def reset(self, track_count: int) -> None:
        """Start over for a library of `track_count` tracks; nothing playing."""
        self._count = track_count
        self._context = list(range(track_count))
        self._entries = [self._new_entry(row) for row in self._context]
        self._position = -1
        self._stop_after = None

    def reshuffle(self) -> None:
        """Shuffle the songs after the playing one again (smart shuffle was switched),
        keeping the queue as it is."""
        current = self.current_row
        if self.shuffle and current >= 0:
            self._rebuild(first=current, context=self._context)

    def set_shuffle(self, enabled: bool) -> None:
        """Turn shuffle on or off, keeping the playing track.

        The queue still comes right after it. Turning shuffle on mixes the
        queue too; turning it off leaves the queue in its current order.
        """
        self.shuffle = enabled
        current = self.current_row
        if current >= 0:
            self._rebuild(first=current, context=self._context, shuffle_queue=enabled)

    def set_repeat(self, mode: str) -> None:
        if mode in self.REPEAT_MODES:
            self.repeat = mode

    def library_rows_added(self, count: int) -> None:
        """Tracks were added after the others: they can be queued, and the order
        that follows the whole library takes them in from its next start."""
        self._count += count

    def library_row_removed(self, row: int) -> None:
        """A library track was deleted: drop its entries and renumber the rest.

        If it is the playing track, the track after it becomes the current one (so
        Upcoming keeps going from there); at the end of the order, none is."""
        entries: list[Entry] = []
        position = self._position
        current_gone = False
        for index, entry in enumerate(self._entries):
            if entry.row == row:
                if index < self._position:
                    position -= 1
                elif index == self._position:
                    current_gone = True
                continue
            if entry.row > row:
                entry.row -= 1
            entries.append(entry)
        self._entries = entries
        self._context = [r - 1 if r > row else r for r in self._context if r != row]
        self._count = max(0, self._count - 1)
        if current_gone and not 0 <= position < len(entries):
            position = -1  # it was the last: nothing comes after it
        self._position = position

    # ----- choosing a track -----

    def start_at(self, row: int, context: list[int] | None = None) -> None:
        """The user picked `row` from the library: play it, then what follows.

        `context` is the library rows in the order the table shows them; the
        tracks after `row` in that order come next. Without it, the order of
        the last start is used. With shuffle on, the other tracks get a fresh
        random order. Tracks the user queued after the playing one are kept.
        """
        if 0 <= row < self._count:
            self._rebuild(
                first=row, context=self._context if context is None else context
            )

    def set_context(self, rows: list[int]) -> None:
        """Set the order used when the play order is rebuilt or starts over."""
        self._context = list(rows)

    def context_changed(self, rows: list[int]) -> None:
        """The list being played was edited: what follows the playing track now
        follows `rows`. A shuffled order is left alone, and so is everything
        when the playing track is no longer in the list."""
        current = self.current_row
        if self.shuffle or current not in rows:
            self._context = list(rows)
            return
        stop_row = next((e.row for e in self._entries if e.uid == self._stop_after), None)
        self._rebuild(first=current, context=rows)
        if stop_row is not None:
            upcoming = self._entries[self._position :]
            self._stop_after = next((e.uid for e in upcoming if e.row == stop_row), None)

    def jump_to_upcoming(self, offset: int) -> int:
        """The user picked the item `offset` places down the Upcoming list.

        Returns that track's library row (the order itself is kept), or -1.
        """
        position = self._position + offset
        if self._position < 0 or not 0 <= position < len(self._entries):
            return -1
        if self._entries[position].placeholder is not None:
            return -1  # still on its way
        self._position = position
        return self._entries[position].row

    # ----- the queue -----

    def play_next(self, row: int) -> None:
        """Queue `row` to play right after the playing track, ahead of anything
        queued earlier."""
        if self._position >= 0 and 0 <= row < self._count:
            self._entries.insert(self._position + 1, self._new_entry(row, queued=True))

    def set_current_guest(self, guest: str) -> None:
        """Note that a party guest asked for the playing track."""
        if 0 <= self._position < len(self._entries):
            self._entries[self._position].guest = guest

    def add_to_queue(self, row: int, guest: str = "") -> None:
        """Queue `row` after the other queued tracks, ahead of the rest. `guest` is
        the party guest who asked for it."""
        if self._position < 0 or not 0 <= row < self._count:
            return
        index = self._position + 1
        while index < len(self._entries) and self._entries[index].queued:
            index += 1
        entry = self._new_entry(row, queued=True)
        entry.guest = guest
        self._entries.insert(index, entry)

    def _party_slot(self) -> int:
        """Where a party guest's song goes: right after the playing song, behind the
        songs guests asked for before, but ahead of everything else, songs the user
        queued too (a whole playlist may be queued, and would swallow it)."""
        index = self._position + 1
        while index < len(self._entries) and self._entries[index].guest:
            index += 1
        return index

    def add_party_song(self, row: int, guest: str) -> None:
        """Queue a song a party guest (or the Auto-DJ) asked for, at _party_slot()."""
        if self._position < 0 or not 0 <= row < self._count:
            return
        entry = self._new_entry(row, queued=True)
        entry.guest = guest
        self._entries.insert(self._party_slot(), entry)

    def add_placeholder(self, placeholder: Placeholder, guest: str) -> bool:
        """Queue a party song that is still on its way, where add_party_song would put
        it. Returns False if nothing plays, so there is no queue to hold its place."""
        if self._position < 0:
            return False
        entry = self._new_entry(-1, queued=True)
        entry.guest = guest
        entry.placeholder = placeholder
        self._entries.insert(self._party_slot(), entry)
        return True

    def fill_placeholder(self, key: str, row: int) -> bool:
        """The song has arrived as library row `row`: it takes the placeholder's
        place. False if the placeholder was removed meanwhile."""
        if not 0 <= row < self._count:
            return False
        for entry in self._entries[max(self._position, 0) :]:
            if entry.placeholder is not None and entry.placeholder.key == key:
                entry.row = row
                entry.placeholder = None
                return True
        return False

    def drop_placeholder(self, key: str) -> None:
        """The song could not be fetched: its placeholder goes."""
        self._entries = [
            entry for index, entry in enumerate(self._entries)
            if not (
                index > self._position
                and entry.placeholder is not None
                and entry.placeholder.key == key
            )
        ]

    def _step_over_placeholders(self) -> bool:
        """The next entries are songs still on their way: the first ready one moves
        in front of them, so they stay next in line. False if none is ready."""
        index = self._position + 1
        while index < len(self._entries) and self._entries[index].placeholder is not None:
            index += 1
        if index >= len(self._entries):
            return False
        self._entries.insert(self._position + 1, self._entries.pop(index))
        return True

    def add_to_end(self, row: int) -> None:
        """Queue `row` at the very end of the Upcoming list, after everything else."""
        if self._position >= 0 and 0 <= row < self._count:
            self._entries.append(self._new_entry(row, queued=True))

    def insert_upcoming(self, offset: int, rows: list[int]) -> None:
        """Queue `rows`, in this order, `offset` places down the Upcoming list
        (never above the playing track; past the end means at the end)."""
        if self._position < 0:
            return
        index = min(max(self._position + offset, self._position + 1), len(self._entries))
        entries = [self._new_entry(row, queued=True) for row in rows if 0 <= row < self._count]
        self._entries[index:index] = entries

    def move_upcoming(self, offsets: list[int], offset: int) -> bool:
        """Move the entries `offsets` places down the Upcoming list so they sit,
        in their current order, where `offset` was. The playing track (offset 0)
        stays where it is. Returns True if anything moved."""
        if self._position < 0:
            return False
        start = self._position
        indexes = sorted({start + o for o in offsets if o > 0 and start + o < len(self._entries)})
        if not indexes:
            return False
        target = min(max(start + offset, start + 1), len(self._entries))
        moving = [self._entries[index] for index in indexes]
        # Taking them out shifts the target up by however many were above it.
        target -= sum(1 for index in indexes if index < target)
        taken = set(indexes)
        rest = [entry for index, entry in enumerate(self._entries) if index not in taken]
        rest[target:target] = moving
        if rest == self._entries:
            return False
        self._entries = rest
        return True

    def remove_upcoming(self, offset: int) -> bool:
        """Remove the entry `offset` places down the Upcoming list.

        The playing track (offset 0) cannot be removed.
        """
        index = self._position + offset
        if self._position < 0 or offset < 1 or index >= len(self._entries):
            return False
        entry = self._entries.pop(index)
        if entry.uid == self._stop_after:
            self._stop_after = None
        return True

    def toggle_stop_after(self, offset: int) -> bool:
        """Mark (or unmark) the entry `offset` places down the Upcoming list as
        the one playback ends after. Returns True if it is now marked."""
        index = self._position + offset
        if self._position < 0 or offset < 0 or index >= len(self._entries):
            return False
        uid = self._entries[index].uid
        self._stop_after = None if self._stop_after == uid else uid
        return self._stop_after is not None

    def take_stop_after(self) -> bool:
        """True, once, if playback should end after the playing track."""
        if self._position < 0 or self._stop_after is None:
            return False
        if self._entries[self._position].uid != self._stop_after:
            return False
        self._stop_after = None
        return True

    def ends_after_current(self) -> bool:
        """True if playback will not move on by itself after the playing track."""
        if self.stop_after_offset() == 0:
            return True
        if self.repeat in ("one", "all"):
            return False
        # Songs still on their way from the server can't follow yet.
        return all(entry.placeholder is not None for entry in self._entries[self._position + 1 :])

    # ----- moving through the order -----

    def next(self, ended_naturally: bool = False) -> int | None:
        """Move to the next track and return its row, or None at the end.

        Repeat-one only applies when a track ends by itself: pressing Next
        still moves on.
        """
        if self._position < 0 or not self._entries:
            return None
        if ended_naturally and self.repeat == "one":
            return self.current_row
        following = self._position + 1
        if following < len(self._entries) and self._entries[following].placeholder is not None:
            if not self._step_over_placeholders():
                return None  # only songs on their way are left: they are kept
        if self._position + 1 < len(self._entries):
            self._position += 1
            return self.current_row
        if self.repeat == "all":
            self._wrap_around()
            return self.current_row
        return None

    def previous(self) -> int | None:
        """Move back one track and return its row, or None at the start."""
        if self._position > 0:
            self._position -= 1
            return self.current_row
        return None

    # ----- saving and restoring -----

    def snapshot(self) -> tuple[list[int], list[bool], int, int]:
        """Rows, queued flags, playing position and stop-after position. Songs still
        on their way are left out: they are not in the library yet."""
        kept = [entry for entry in self._entries if entry.placeholder is None]
        playing = self._entries[self._position].uid if 0 <= self._position < len(self._entries) else None
        position = next((i for i, e in enumerate(kept) if e.uid == playing), -1)
        stop_index = next((i for i, e in enumerate(kept) if e.uid == self._stop_after), -1)
        return (
            [entry.row for entry in kept],
            [entry.queued for entry in kept],
            position,
            stop_index,
        )

    def restore(
        self,
        rows: list[int],
        queued: list[bool],
        position: int,
        stop_after_index: int,
    ) -> bool:
        """Put back a saved order. Returns False, changing nothing, if it
        does not fit the current library."""
        if (
            len(rows) != len(queued)
            or any(not 0 <= row < self._count for row in rows)
            or not 0 <= position < len(rows)
            or stop_after_index >= len(rows)
        ):
            return False
        self._entries = [self._new_entry(row, flag) for row, flag in zip(rows, queued)]
        self._position = position
        self._stop_after = (
            self._entries[stop_after_index].uid if stop_after_index >= 0 else None
        )
        return True

    # ----- internal -----

    def _new_entry(self, row: int, queued: bool = False) -> Entry:
        entry = Entry(row, queued, self._next_uid)
        self._next_uid += 1
        return entry

    def _rebuild(self, first: int, context: list[int], shuffle_queue: bool = False) -> None:
        """Make `first` the playing track and order the library around it.

        `context` is the library rows in the order the table shows them.
        Tracks the user queued after the playing one are kept, right after it.
        """
        queued: list[Entry] = []
        if self._position >= 0:
            queued = [e for e in self._entries[self._position + 1 :] if e.queued]
            if shuffle_queue:
                # Party guests' songs stay first, in the order they were asked for;
                # only the user's own queued songs are mixed.
                party = [e for e in queued if e.guest]
                own = [e for e in queued if not e.guest]
                random.shuffle(own)
                queued = party + own

        context = list(context)
        if first not in context:
            context.insert(0, first)
        self._context = context

        if self.shuffle:
            rest = [row for row in context if row != first]
            random.shuffle(rest)
            rows = [first] + self._spread(rest, after=first)
            position = 0
        else:
            rows = context
            position = context.index(first)

        entries = [self._new_entry(row) for row in rows]
        entries[position + 1 : position + 1] = queued
        self._entries = entries
        self._position = position

    def _spread(self, rows: list[int], after: int | None) -> list[int]:
        """With smart shuffle on, reorder a shuffled list as little as needed so
        that no song follows one by the same artist or from the same album: each
        place takes the first song a little further on that differs from the one
        before. When none does (a list of mostly one artist), the next one comes."""
        if not self.smart_shuffle or self.group_of is None or len(rows) < 2:
            return rows
        groups = {row: self.group_of(row) for row in rows}
        last = self.group_of(after) if after is not None and after >= 0 else ("", "")

        def clashes(group: tuple[str, str]) -> bool:
            same_artist = bool(group[0]) and group[0] == last[0]
            same_album = bool(group[1]) and group[1] == last[1]
            return same_artist or same_album

        pending = list(rows)
        spread: list[int] = []
        while pending:
            pick = 0
            for index in range(min(SMART_SHUFFLE_LOOKAHEAD, len(pending))):
                if not clashes(groups[pending[index]]):
                    pick = index
                    break
            row = pending.pop(pick)
            spread.append(row)
            last = groups[row]
        return spread

    def _wrap_around(self) -> None:
        """Start again after the last track (repeat all)."""
        rows = list(self._context) or list(range(self._count))
        if not rows:
            return
        last = self._entries[-1].row
        if self.shuffle and len(rows) > 1:
            random.shuffle(rows)
            if rows[0] == last:  # don't play the same track twice in a row
                swap = random.randrange(1, len(rows))
                rows[0], rows[swap] = rows[swap], rows[0]
            rows = self._spread(rows, after=last)
        self._entries = [self._new_entry(row) for row in rows]
        self._position = 0
        self._stop_after = None