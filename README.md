<p align="center">
  <img src="musichive_colour.svg" alt="MusicHive logo" width="128">
</p>

<h1 align="center">MusicHive</h1>

<p align="center">A desktop music player for people who still keep their music in folders.</p>

MusicHive plays your local library on Linux and Windows. It has the things I wanted from a
music player: proper playlists, lyrics that follow the song, a real equaliser,
Last.fm scrobbling and syncing to a portable player (my beloved iPod lol). Friends
at a party can add songs from their phones, and it can search and import from
your own Subsonic server. It's written in Python with Qt for the interface and GStreamer for the sound, and I run it on Fedora KDE
Plasma. Yes, this project is heavily inspired by [MusicBee](https://getmusicbee.com/).

<p align="center">
  <img src="promo_images/visualiser.png" alt="The Now Playing tab: rainbow bars with a glow behind lyrics that follow the song, with the library on the left and the upcoming songs, song information and cover on the right" width="900">
</p>

## What it does

### Your library

- Keep several libraries, each one pointing at its own folder, and switch between them from the sidebar.
- Plays MP3, FLAC, Ogg and WAV files.
- Browse by song, playlist, artist or album. The filter list next to each table can also group by album artist, genre, year or decade.
- Choose which tags the tables show, in what order, including any custom tag found in your files.
- Rate songs with stars. Ratings are written to the files, so they aren't locked inside the app.
- A History tab shows what you've been listening to.
- A Statistics tab shows your plays, hours, artists and songs for a week, a month, a
  year or all time, with plays over time, your top 10 artists, albums and songs, and
  a clock of when you listen. File → Import Play History brings in your whole
  history from ListenBrainz, Last.fm or an export file, so it goes back as far as
  you've been scrobbling.
- Year in Review, in the Statistics tab, looks back at a year: its top artist, album
  and song, the artist of each month, your busiest day, longest streak and new artists.
  It can be saved as an upright picture for a phone.
- The top charts in Statistics show how places changed since the period before.
- Tools → Re-link Files gives plays back to a song whose tags you've corrected since,
  suggesting the closest songs.
- Artist pictures and descriptions are fetched from the internet and kept on disk.
- Start typing in any list or table to jump to a matching song, searching the sorted column first.
- Sorting by Date Added keeps each album in one piece and in track order, at the time its first song was added.
- Right-click a song and use Go to to jump to its artist, album artist, album, year or genre, or to look it up on your Subsonic server.
- One search field next to the tabs searches the tab that is open: your songs, the
  open playlist, artists and albums with their songs, your history, radio stations,
  podcasts or your Subsonic server. Each tab keeps its own search.
- A strip of letters, # A to Z and 歌, runs down the side of the song tables and
  the artist and album lists: click one to jump there. Accents don't matter, Greek
  and Cyrillic names go under their Latin letter (α under A, Ж under Z), and names
  in other scripts under 歌.

### Playback

- Shuffle, repeat one or repeat all, and a queue with Play next and Add to queue.
- Smart shuffle (a setting) keeps the same artist or album from playing twice in a row, while the order stays random.
- An Upcoming list that shows exactly what's coming, where you can jump ahead or remove songs.
- Stop after a chosen song, or after the album that is playing.
- Crossfade between songs, optionally also when you skip. Tracks of an album that play in order can be left without a crossfade, for albums whose songs run into each other.
- Soft fades when pausing or stopping.
- Skips silence at the start and end of songs.
- Picks up where you left off, paused at the same spot in the same song. Your place is saved with every song and every 30 seconds, so it survives switching the computer off with MusicHive still open.
- Scroll over the volume icon to change the volume by 1%, or 10% with Shift held.
- A sleep timer that fades out music, podcasts and radio.
- Every action has a keyboard shortcut you can change.

### Sound

- 10 or 15 band equaliser with a pre-amp, built-in presets and your own saved ones.
- Left and right balance.
- Songs, albums and playlists can have their own equaliser preset. When a song plays from a playlist, the playlist's preset wins, unless the song is set to override it.
- Level Volume measures how loud your songs are and stores the result as standard ReplayGain tags, so a whole library plays at one volume and other players can use the numbers too.
- When an album plays in order, it can keep its own loud and quiet songs: the whole album gets one volume, from its album ReplayGain tag or worked out from its songs. Shuffled and mixed songs keep a volume of their own.

### Now Playing

- A live spectrum visualiser that follows the sound you actually hear, at up to 60 frames a second. You can set the number of bars, the gap, opacity, fall speed and glow, and colour them yourself, as a rainbow, as a pride flag, or from the album cover. The background can be a blurred copy of the cover.
- Visualiser presets, with a built-in Default. Like equaliser presets, they can be given to songs, albums and playlists.
- Pride flags are plain JSON files, so you can add your own to the `flags` folder in the data folder.
- Timed lyrics in LRC format, read from your files or from a `.lrc` file next to the song. The current line is highlighted and centred, and plain lyrics work too.
- Lyrics can have a text shadow, take a colour from the cover and grow with the window, which is nice on a TV.
- Japanese lyrics can show each line in romaji, in small print underneath, to sing along (needs the pykakasi package).
- Scrolling moves one line per wheel click. After you scroll, the lyrics stay put for a few seconds before following the song again.
- Lyrics that are a little early or late can be moved by a second or a tenth of a second in the tag editor. Plain lyrics can be timed there with Tap to Sync: the song plays, and you tap (or press Space) as each line starts.

### Podcasts

- Search for podcasts through Apple Podcasts and subscribe to them.
- New episodes can download by themselves, and played ones can be deleted by themselves.
- Progress is remembered for each episode and shown for each series. Episodes can also be streamed without downloading.

### Radio

<p align="center">
  <img src="promo_images/radio.png" alt="The Radio tab: favourite stations on the left, the playing station with what is on now, and a list of the songs heard on it" width="900">
</p>

- Thousands of internet radio stations from [Radio Browser](https://www.radio-browser.info), with favourites.
- Pause the radio and carry on from where you paused, or go back a few minutes in time.
- Tape a stream to a file, see a history of what played and remember songs you liked.
- Radio songs can be scrobbled to Last.fm if you want.
- Podcasts and stations can be pinned to the sidebar, and the sidebar's sections can be dragged into any order.

### Mini player

A small borderless window for when the main one is in the way. It shows the
title and artist with previous, play/pause and next buttons, a seek bar and a
volume icon you can scroll over or click to mute. The visualiser runs behind it
if you want it to, and right-clicking gives you shuffle, repeat and a way back to
the main window. It stays on top, stays out of the taskbar and remembers where
you left it.

On Wayland, those last three things depend on KDE's window manager. On other
Wayland desktops the mini player still works, but it won't stay on top or keep
its position.

### Casting

Send the music to your TV, from the cast button next to the equaliser or
Playback → Cast To…. That opens the Cast To window, which lists This Computer,
the TVs and speakers it finds and the web browser; click one to play there.
Songs, podcasts and radio all work, and going back to This Computer carries on
where the TV was. There are three ways to do it:

**Chromecasts and DLNA TVs or speakers.** MusicHive finds them on your network.
The TV shows the title, artist and cover, and the play button, seek bar and
volume in MusicHive control it. On a Chromecast, previous and next also work
from the TV, the phone notification and Google Home.

**With the visualiser and lyrics.** Turn on *Show visualiser and lyrics on the
TV* and MusicHive sends a video instead: your visualiser and the lyrics, with the
title and artist underneath. The sound goes through your equaliser, crossfade and
Level Volume, and the pictures are made together with it, so they stay in time
however long the TV buffers. Pausing and skipping take a few seconds to reach the
TV, though.

**In a web browser.** Pick *Web Browser* and open the address it shows (something
like `http://192.168.1.20:8471/482913/`) in your TV's browser, or any other
browser on your network. This is the nicest way to have the visualiser and lyrics
on a TV:

- The page plays the music itself and draws your visualiser and the lyrics at the
  TV's own resolution, in your colours and style, with the title, artist, cover
  and a progress bar.
- MusicHive works out each song's bars in advance (the next song while one plays),
  so the visualiser runs from the very first moment, and the TV doesn't have to
  do any of the work.
- Previous, play/pause and next buttons on the page work with the TV remote's
  arrows and OK, and with its media keys. They do the same as MusicHive's own
  buttons, so shuffle and the queue still decide what comes next.
- Level Volume applies on the page too, and the volume slider controls the page
  while you're casting.
- The address stays the same, so you can bookmark it. The browser asks for one
  press of OK before it plays sound.

The TV fetches the music from MusicHive itself, over ports 8471 to 8480. On
Fedora that works out of the box; with a stricter firewall, let those ports
through for your home network. Windows asks once whether MusicHive may use the
network: allow it for private networks. MusicHive only listens there while you're
casting, and only answers the device you're casting to (or, for the browser page,
whoever has its address). Chromecasts need the PyChromecast package; DLNA TVs need
an H.264 encoder such as openh264 for the video mode; the browser page needs
nothing extra. The AppImage and the Windows version have all of that built in.

### Suggestions

The Suggestions tab shows songs that fit what you've been listening to, picked
the way the party's Auto-DJ does: songs in your library by similar artists (with
Last.fm set up) or the same artists, songs of the same genre, and, from your
Subsonic server or Deezer, songs by similar artists you don't have yet. Nothing
happens by itself: play a suggestion next, add it to the queue, or download one
you don't have, and it joins the library and the queue. "Not This One" keeps a
song out of the suggestions for the rest of the session. Click a cover to choose it
(Ctrl+click for several) and an artist's name to see the artist.

At the top are the albums in your library that were released on today's date in
earlier years, if their tags hold the full date. Choose a song or album to read
about its artist: from Last.fm, or from Wikipedia where Last.fm has nothing (also
in the Artists tab). Songs with MusicBrainz IDs find the right article for sure;
others go by name, and a name several artists share is left alone.

Two artists with the same name in your library are listed apart, each with its own
text and picture, if their songs have MusicBrainz IDs (Look Up on MusicBrainz saves them).

Every week a playlist called "Discover" gets 25 songs from your library that fit
what you played that week (and that you haven't played this month). Songs from
the server or Deezer that would fit are listed in its description. A tickbox in
the Suggestions tab turns it off.

### Subsonic and octo-fiesta

Connect MusicHive to your own Subsonic server, such as Navidrome, in Settings →
Subsonic, and search it from the Subsonic tab. With
[octo-fiesta](https://github.com/V1ck3s/octo-fiesta) in front of the server, a
search also finds songs on Deezer, Qobuz and other services; those are marked
"from Deezer" and so on. For that, enter octo-fiesta's address and port, not
Navidrome's, with your usual Navidrome login (octo-fiesta passes it on).

Click an artist's or album's name anywhere in the tab to open its page: an artist's
newest five albums (and a link to all of them), popular songs, similar artists and
description, or an album's songs. Back returns to where you were, and Browse shows
albums added lately, played lately, played most and picked at random, and the
artists, five of each with a link to more. Popular songs and similar artists need a server that looks them up.

- **Download on Server** has the server download songs or whole albums into
  octo-fiesta's folder. Whether one song or its whole album comes down is
  octo-fiesta's own setting. Nothing is saved on your computer.
- **Download and Play** plays a song straight from the server. When it ends, or
  you press Next, the library carries on where it was. It's scrobbled to Last.fm,
  and if your library has the same song, that copy's play count goes up too.
- **Import to Library** copies songs from the server into the open library,
  named with the Organise Files template, and adds them without a rescan. If
  you want (two tickboxes in Settings → Subsonic), each one's volume is levelled
  and its lyrics are looked up on the way in, as Level Volume and Find Lyrics do.
- Go to → On Subsonic in a song's right-click menu searches the server for
  its title, artist or album.
- Party guests can search the server too (a setting). Their song is imported,
  tagged `guestdownload=true` so you can find those later, and queued with their
  name. It keeps its place in the queue while it downloads, shown as "fetching…";
  if it isn't there by its turn, the next song plays and it stays next in line.

The password is kept in the secrets file, not with the other settings, so it
isn't part of a settings export. MusicHive logs in with Subsonic's token login,
so the password itself never travels over the network.

### Party Mode

Let your friends pick the music. Playback → Party Mode shows a QR code with the
MusicHive logo in the middle; guests on the same Wi-Fi scan it with their phone
camera, type their name once and get a page where they can:

- see what's playing and what's coming up,
- search your library by song, artist, album or genre, or browse all of it A to Z
  (with a genre picker), and add songs to the queue,
- react to the playing song with 🔥 💃 🕺 💩 👍 👎, which float up over the
  visualiser on your computer, on the TV and on every phone,
- vote to skip the playing song. It's skipped once more than half of the guests
  vote for it, and you can turn voting off.

With a Subsonic server set up, guests can also search that (see above). In the
Party Mode window you can limit how many songs each guest can have waiting; once
one of theirs has played, they can add another.

Turn on the Auto-DJ in the Party Mode window and the queue never runs dry: when
nothing is queued, it adds a song like the ones guests picked. It prefers your
library (songs by similar artists, using Last.fm if you've set it up, or by the
same artists), and only when the library has nothing that fits does it fetch one
from the Subsonic server or Deezer. Its songs say "added by Auto-DJ", and it never
repeats a song from the same party.

When you end the party, MusicHive keeps the songs that played as a playlist
("Party" and the date) and shows a short recap: how long it went, the top DJ,
the most loved song and the favourite reaction. The guests' phones get the recap
too.

Set a host PIN in the Party Mode window to run the party from your own phone:
tap Host on the party page and enter it, and you get play and pause, previous
and next (skipping without a vote), a volume slider, and a remove button on
every song coming up. Five wrong PINs from one phone make it wait five minutes,
and changing the PIN locks out the phones that had it.

Their songs show up in your Upcoming list with "added by" and their name, and
you can move or remove them like any other. While you cast to a web browser or
with the visualiser and lyrics, the TV shows who added the song too, and *Show on
TV* puts the QR code in a corner of the TV so people can join from there. The
browser page also gets a QR button next to play and pause. The page uses the same ports as
casting (8471 to 8480): casting's browser page always gets 8471 and the party
8480, and each keeps its address from one time to the next, so you can bookmark
them on a TV. The party page only answers while a party is on. New Address in
the Party Mode window makes a fresh one, so earlier guests can't get back in.

### Phone remote

Playback → Phone Remote… shows a QR code: scan it with your phone, enter the PIN,
and your phone controls MusicHive: play and pause, previous and next, the volume,
the queue (remove songs from it) and searching or browsing your library to queue
songs. It's the same page as Party Mode's, with only the host's parts, and the PIN
is the same as Party Mode's host PIN. Its address stays the same too (port 8480), so you
can bookmark it.

### Playlists

<p align="center">
  <img src="promo_images/playlist.png" alt="A playlist with its own picture, description and song count in a box coloured from the picture, and its songs in a table below" width="900">
</p>

- Normal playlists with their own image and description. Animated GIFs work as playlist images.
- The box behind a playlist's, artist's or album's header takes its colour from the picture. A playlist can have a colour of your own instead.
- Auto-playlists that fill themselves from rules such as "Genre contains Rock", "Year is greater than 1999" or a play count. A new one starts with every song. Songs that don't match the rules can be added by hand, and songs that do can be excluded.
- A playlist can always be sorted by a field, such as Date Added newest first. It then shows and plays in that order, and only its settings change it.
- Pin playlists to the top of the sidebar, above a line.
- Import and export M3U and M3U8 files.
- Drag songs between lists. Hold a song over a tab and that tab opens.

### Tags and file tools

- A tag editor for one song or many at once. When editing several songs, a field they disagree on stays empty and is only written if you type in it, so nothing changes by accident.
- The tag editor's Localised tab holds a song's names written another way, such as
  "Miracle Musical" for ミラクルミュージカル (in the tags TITLELATIN, ARTISTLATIN,
  ALBUMARTISTLATIN and ALBUMLATIN). Searching finds songs by either, the double
  check for downloads and Find Duplicates know both, and online lookups (lyrics,
  covers, genres, artist info, MusicBrainz) try them when the usual names find
  nothing. Its Find online button fills them in from MusicBrainz, for you to check.
- Find album covers, genres and lyrics online. Nothing is saved until you've approved it in a side by side comparison.
- Auto-Tag Genres does the same for a whole set of songs, and lyrics can be found for many songs at once. Instrumentals get tagged `haslyrics=false` so they aren't searched again.
- Check Covers lists albums whose cover is missing, unreadable, not square, too small, a very big file, or not the same for every song. It shows an album's different covers side by side, can stretch one to a square or give it to the whole album, and opens the tag editor with the cover search already running.
- Auto-Tag's "Everything else" fills in the remaining tags MusicBrainz knows, where a song has none yet: composers, lyricists, producers, musicians, ISRC, language, original date and more. Songs with a MusicBrainz album ID (Check Tags can save it) also get the label, catalogue number, barcode and country of their edition; other songs have to match exactly by artist, album and title.
- Auto-Tag writes the date it last checked a song into the file (`MUSICHIVECHECKED`) and skips such songs next time; Force Look Up looks them up again.
- Check Tags lists songs with missing tags, albums with duplicate or missing track numbers or songs that disagree on the year or album artist, and artists written more than one way ("The Beatles" and "Beatles"). It can make a tag the same for a whole album and number an album's tracks again.
- From Check Tags, albums can be looked up on [MusicBrainz](https://musicbrainz.org), one at a time or the whole list in a row. You see every tag it would change next to what the songs have now and tick the ones you want, and dates can be written as just the year. The MusicBrainz IDs are saved into the files the way Picard does it, so the next lookup goes straight to the right release. No account is needed.
- Find Duplicates finds songs that are in the library more than once, with their format, size, plays and rating side by side, so you can listen to each and keep the best. The others go to the Trash, and their plays, rating and places in playlists pass to the one you keep.
- Albums, songs or artists that are fine as they are can be marked to skip in each of these checks. The mark is a tag in the files, so it stays with them.
- Edit → Tag Change History lists the last 50 times tags were saved, from the tag editor, these tools, MusicBrainz or the genre and lyrics searches, and can undo any of them. An undo can be undone again.
- Organise Files moves a library into a folder structure from a naming template like `<albumartist>/<album>/<trackno> - <title>`.
- Convert Files makes copies in MP3, Ogg Vorbis, Opus or FLAC.

### Devices

<p align="center">
  <img src="promo_images/devices.png" alt="The Devices tab: an iPod running Rockbox with its details and free space, the sync settings, and a sync in progress" width="900">
</p>

Plug in a USB drive, an iPod or anything else that shows up as storage and
MusicHive can sync a library to it. It can keep the original files or convert
them with a quality profile, rename folders with a template, shrink embedded
artwork and copy your playlists across. Before it deletes anything from the
device, it shows you exactly which files would go.

Rockbox players get some extra attention: the device details show up in the
Devices tab, and the plays in a `.scrobbler.log` can be sent to Last.fm and
ListenBrainz. Last.fm limits how many scrobbles it accepts in a day, so a big log
goes out a day's worth at a time. The same plays count in your library too: songs you have get their
play count and "last played" from the player (other spellings included), and a
log imported twice never counts a play twice.

On Windows, MusicHive lists drives that Windows calls removable (USB sticks and
most music players; some external hard drives count as fixed and don't show up).
It can't read the hardware details or battery there, only what a Rockbox player
writes about itself.

### Connected to your desktop

- Scrobbling to Last.fm and ListenBrainz (Tools → Scrobbling), now playing updates, and downloading your play counts from either. Songs with MusicBrainz IDs tell ListenBrainz exactly which recording you played.
- Tools → Fix Listens on ListenBrainz replaces listens that still carry a song's old names with the names your library has now, after showing you the list.
- Discord Rich Presence with the album cover.
- MPRIS support, so desktop widgets and media keys can see and control it (Linux only).
- A tray icon, minimizing to the tray and starting hidden in the tray.

### Small things

- Dark and light mode, with a highlight colour of your choice.
- Settings can be exported to a file and imported again.
- The data folder can be moved somewhere else.
- Some small easter eggs for you to find. :)

## Installing

Each [release](https://github.com/music-hive-dev/MusicHive/releases) has ready-made
packages: an RPM for Fedora, a `.deb` for Debian and Ubuntu, an Arch package, an
AppImage and a Windows installer. The sections below also show how to build each of
them yourself.

### Fedora

Build the RPM from a clone of this repository:

```
sudo dnf install rpm-build python3-devel
./packaging/build-rpm.sh
```

The package ends up in `dist/`, built from the latest commit. Install it with:

```
sudo dnf install ./dist/musichive-*.noarch.rpm
```

`dnf` brings in everything else it needs, and MusicHive then shows up in your
application menu. The package is built for the Fedora release you build it on.

### Debian and Ubuntu

The `.deb` needs `dpkg-deb`, which Debian-based systems already have (on Fedora,
install `dpkg`):

```
./packaging/build-deb.sh
sudo apt install ./dist/musichive_*_all.deb
```

It needs a release that packages PySide6, such as Debian 13 or Ubuntu 24.10 and
later.

### Arch Linux

On Arch the script uses `makepkg`. On any other distribution it builds inside an
Arch Linux container, so you only need `podman`:

```
./packaging/build-arch.sh
sudo pacman -U ./dist/musichive-*-any.pkg.tar.zst
```

### AppImage

The AppImage carries its own Python, Qt and GStreamer, so it runs without
installing anything. It's built inside a Debian 12 container with `podman`:

```
./packaging/build-appimage.sh
./dist/MusicHive-*-x86_64.AppImage
```

It runs on 64-bit PCs with a distribution at least as new as Debian 12 (Fedora
37, Ubuntu 23.04 and Arch all qualify). Unlike the packages, it doesn't add
MusicHive to your application menu by itself.

### Windows

Each release has a Windows installer (`MusicHive-*-windows-x64-setup.exe`) and a
portable zip for 64-bit Windows 10 and 11. Like the AppImage, they carry their own
Python, Qt and GStreamer, but only the parts MusicHive uses. The installer isn't
signed, so Windows warns about it the first time: choose *More info*, then *Run
anyway*.

They're built on GitHub Actions with MSYS2 and PyInstaller. To
build one yourself, run this in an [MSYS2](https://www.msys2.org) UCRT64 shell (the
installer also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)):

```
./packaging/windows/build.sh
```

Differences from Linux:

- Media keys and desktop widgets don't work, as they go through MPRIS, which
  Windows doesn't have.
- Show in File Manager and opening a device use Explorer.
- The first start takes a little longer while GStreamer looks at its plugins.
- If MusicHive doesn't start, `MusicHive-debug.exe` next to it shows what goes
  wrong in a console window, and `%LOCALAPPDATA%\MusicHive\musichive.log` keeps
  what it printed the last time it ran.

## Running from source

On Fedora, the libraries are all available as system packages:

```
sudo dnf install python3-pyside6 python3-mutagen python3-gobject \
    gstreamer1-plugins-good gstreamer1-plugins-bad-free rsms-inter-fonts \
    python3-pychromecast python3-segno python3-pykakasi
python3 main.py
```

On another distribution you'll need the equivalent packages. Python 3 with
PySide6, Mutagen and PyGObject, plus GStreamer and its good plugins, should be
enough. The interface uses the Inter font if it's installed, PyChromecast is
only needed for casting to Chromecasts, segno only for the QR codes (without it,
phones type the address) and pykakasi only for romaji under Japanese lyrics. `pip install -r requirements.txt` installs
the Python ones.

## Translating

MusicHive is written in English and can be translated into other languages. The
language is chosen in Settings → Interface → Language; "System default" uses the
desktop's language when there is a translation for it.

To start a translation, run `translations/update.sh` with the language's code,
for example `translations/update.sh de` for German. This makes
`translations/musichive_de.ts`, with every text of the program in it. Translate
it in Qt Linguist (`pyside6-linguist translations/musichive_de.ts`), then run
`translations/update.sh` again: it brings every translation up to date with the
code and makes the `.qm` files MusicHive reads. Restart MusicHive to see the
changes.

A few things to keep in mind:

- Words in braces, like `{name}` or `{count}`, are filled in by the program. Keep
  them as they are, wherever they belong in the sentence.
- Texts with `%n` have a form for each plural: "%n song(s)" becomes "1 song" and
  "2 songs" in English. Qt Linguist shows a field for each form your language has.
- Texts that are not translated yet are shown in English.

When the code changes, add texts with `tr("...")` (from `src/i18n.py`), never with
an f-string inside it: `tr("Saved {name}").format(name=name)`, so that
`update.sh` can find them. Texts in the `.ui` files are found automatically.

## Making a release

GitHub builds every package after each push to `master` (Actions → Build, under
Artifacts). To publish a release, raise the version in `packaging/musichive.spec`,
add a `%changelog` entry, then push a tag with that version:

```
git tag 1.9.0
git push origin 1.9.0
```

GitHub then builds all packages and makes the release, with the changelog entries
since the previous release as its text.

## Last.fm setup

Last.fm needs an API key, which isn't included in this repository. Get one from
Last.fm, then put it in `~/Music/.musichive/secrets` (Settings, Online has a
button that opens this file):

```json
{
  "lastfm_api_key": "your key",
  "lastfm_api_secret": "your secret"
}
```

Restart MusicHive and log in from the Last.fm window.

The same file holds your Subsonic password (`subsonic_password`). MusicHive
writes that one itself when you enter it in Settings → Subsonic.

## Where your data lives

Libraries, playlists and cached images are kept in `~/Music/.musichive`
(`%USERPROFILE%\Music\.musichive` on Windows), unless you've moved that folder in
the settings. Other settings are in `~/.config/MusicHive`, and on Windows in the
registry under `HKEY_CURRENT_USER\Software\MusicHive`. Uninstalling the app leaves
all of them alone.

MusicHive is a local player, but a few features do use the internet. Artist
pictures and album searches go to Deezer and iTunes, artist descriptions come
from Last.fm or [Wikipedia](https://www.wikipedia.org) (found through
[Wikidata](https://www.wikidata.org); its texts are under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)), lyrics come from
[LRCLIB](https://lrclib.net), album details for Check Tags from
[MusicBrainz](https://musicbrainz.org), podcasts from Apple Podcasts and radio stations from
Radio Browser, and Last.fm and ListenBrainz get your plays if you've turned scrobbling on.
The Subsonic tab only talks to the server you set up; with octo-fiesta, that
server in turn fetches songs from the streaming services it's set up for.
Party Mode's page is only offered on your own network, while a party is on.
Discord can only show images that are online, so with Rich Presence on, the cover
of the current song is uploaded to a file host:
[Litterbox](https://litterbox.catbox.moe), with [Catbox](https://catbox.moe) and
[Uguu](https://uguu.se) as fallbacks.

## Built with

- [PySide6](https://doc.qt.io/qtforpython-6/) (Qt for Python), LGPL-3.0
- [GStreamer](https://gstreamer.freedesktop.org/), LGPL-2.1
- [PyGObject](https://pygobject.gnome.org/), LGPL-2.1
- [Mutagen](https://mutagen.readthedocs.io/), GPL-2.0-or-later
- [PyChromecast](https://github.com/home-assistant-libs/pychromecast), MIT License
- [segno](https://github.com/heuer/segno), BSD-3-Clause
- [pykakasi](https://codeberg.org/miurahr/pykakasi), GPL-3.0-or-later
- Icons from [Lucide](https://lucide.dev/), ISC License, some derived from Feather, MIT License
- Emoji from [Twemoji](https://github.com/twitter/twemoji), CC BY 4.0, in the Twemoji Mozilla font
- Album data from [MusicBrainz](https://musicbrainz.org), CC0 (public domain)
- Artist info from [Wikipedia](https://www.wikipedia.org), CC BY-SA 4.0, found through [Wikidata](https://www.wikidata.org), CC0
- The [Inter](https://rsms.me/inter/) font, SIL Open Font License 1.1, included in the Windows version
- The [Pretendard JP](https://github.com/orioncactus/pretendard) font for Japanese and Korean, SIL Open Font License 1.1
- [Nyan Cat](https://www.nyan.cat) by Chris Torres (prguitarman), for View > Nyan Cat Progress Bar; all rights remain with its creator

## Licence

MusicHive is free software: you can use it, change it and share it under the
[GNU General Public License](LICENSE), version 3 or (at your option) any later
version. It comes with no warranty.
