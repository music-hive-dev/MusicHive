Name:           musichive
Version:        1.18.2
Release:        1%{?dist}
Summary:        Simple local music player
License:        GPL-3.0-or-later
URL:            https://github.com/music-hive-dev/MusicHive
Vendor:         MusicHive
Packager:       MusicHive
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3-devel

Requires:       python3
Requires:       python3-pyside6
Requires:       python3-mutagen
Requires:       python3-gobject
Requires:       gstreamer1
Requires:       gstreamer1-plugins-base
Requires:       gstreamer1-plugins-good
Requires:       curl
Requires:       rsms-inter-fonts
# Volume changes take effect more smoothly with this; the app works without it.
Recommends:     gstreamer1-plugins-bad-free
# More audio formats, such as AAC.
Recommends:     gstreamer1-plugin-libav
Recommends:     gstreamer1-plugins-ugly-free
# For casting to Chromecasts (DLNA TVs and speakers work without it).
Recommends:     python3-pychromecast
# The QR code guests scan in Party Mode (they can type the address without it).
Recommends:     python3-segno
# Romaji under Japanese lyrics.
Recommends:     python3-pykakasi
# For casting the visualiser and lyrics to a DLNA TV (H.264 video).
Recommends:     gstreamer1-plugin-openh264
# For ejecting and opening portable devices.
Recommends:     udisks2
Recommends:     dolphin

%description
MusicHive is a local music player with playlists, an equaliser, lyrics,
Last.fm scrobbling and a mini player.

%prep
%autosetup

%build
# Nothing to build: the program is Python.

%install
install -d %{buildroot}%{_datadir}/%{name}
cp -a main.py days.json *.svg *.png src ui assets translations %{buildroot}%{_datadir}/%{name}/
%py_byte_compile %{__python3} %{buildroot}%{_datadir}/%{name}

install -d %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/%{name} <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /usr/share/musichive/main.py "$@"
EOF
chmod 755 %{buildroot}%{_bindir}/%{name}

install -Dm644 musichive_colour.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/%{name}.svg

# The file name must match setDesktopFileName in main.py.
install -Dm644 packaging/musichive.desktop \
    %{buildroot}%{_datadir}/applications/%{name}.desktop

# What software centres show about it, such as its author.
install -Dm644 packaging/musichive.metainfo.xml \
    %{buildroot}%{_metainfodir}/io.github.music_hive_dev.MusicHive.metainfo.xml

%files
%license LICENSE
%{_bindir}/%{name}
%{_datadir}/%{name}/
%{_datadir}/applications/%{name}.desktop
%{_metainfodir}/io.github.music_hive_dev.MusicHive.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/%{name}.svg

%changelog
* Mon Dec 21 2026 MusicHive - 1.18.2-1
- A play button right after the name of a playlist, artist or album, which plays its songs
- Add songs to an auto-playlist by hand, even if they don't match its rules: with Add to playlist, by dragging or pasting them, or by searching for them in its settings
- Exclude songs from an auto-playlist: right-click a song and choose Exclude from playlist. Its settings list the added and the excluded songs
- An auto-playlist's settings are sorted into tabs, so its rules have much more room
- A warning when a song you add is already in the playlist
- The mouse wheel no longer changes a dropdown it happens to pass over; it scrolls the page instead
* Sun Dec 06 2026 MusicHive - 1.18.1-1
- View > Nyan Cat Progress Bar: Nyan Cat flies along the progress bar, with its rainbow streaming out behind it, in the window and the mini player
- A song with Nyan Cat in its title, artist or album brings out the cat by itself while it plays
* Sun Dec 06 2026 MusicHive - 1.18.0-1
- The Suggestions tab is laid out in shelves, each with a large heading and Show all: Jump back in (albums you played lately), Picked for you, New from your artists, Coming soon, Worth downloading and On this day
- New releases: albums, EPs and singles by the artists in your library from the last three months, and those announced for the next six, with their covers, from MusicBrainz. Find It looks for one on your Subsonic server, or opens it on MusicBrainz. Not This One hides a release for good
- Worth downloading only suggests songs your Subsonic server doesn't have itself, from Deezer or another service behind it
- Song cards: right-click a song and choose Share Song Card to get a picture of it to share, on its cover's colour, with how often and how long you listened to it, since when, and its place among your most played songs. Copy it into a chat or save it
- Tooltips wait a little longer before they show up
* Fri Dec 04 2026 MusicHive - 1.17.2-1
- When ListenBrainz shows a browser check instead of answering, MusicHive says so and tries again later, instead of "ListenBrainz sent something unexpected"
* Thu Dec 03 2026 MusicHive - 1.17.1-1
- Auto-Tag writes the date it last checked a song into the file (MUSICHIVECHECKED) and skips such songs next time, if you like. Force Look Up looks them up again
* Thu Dec 03 2026 MusicHive - 1.17.0-1
- The Subsonic tab has pages: click an artist or album anywhere in it to open theirs, with Back and Browse. The start page shows albums added lately, played lately, played most and picked at random, and your artists; an artist's page has the newest albums, popular songs, similar artists and a description
- The Suggestions tab shows covers side by side. Click a song or album to choose it (Ctrl+click for several), or an artist's name to see the artist
- On this day: Suggestions starts with the albums in your library that were released on today's date in earlier years
- Artist descriptions come from Wikipedia where Last.fm has none, in Suggestions and in the Artists tab
- Two artists with the same name are listed apart, each with its own songs, picture and text, if the files hold their MusicBrainz IDs
- Auto-Tag, Everything else: fills in all other tags MusicBrainz knows, where a song has none yet, such as composers, lyricists, producers, musicians, ISRC and language. Songs with a MusicBrainz album ID also get the label, catalogue number, barcode and country of their edition
- Artists without a picture show one of their covers, and artist pictures are round
* Wed Dec 02 2026 MusicHive - 1.16.0-1
- Year in Review (the Statistics tab): look back at a year of music, with its artist, album and song, the artist of each month, plays by month, your busiest day, longest streak, favourite hour and the song you had on repeat. With enough history it also compares with the year before and lists the artists you played for the first time
- Save as Image makes an upright picture of the whole year in the shape of a phone screen, ready to share
- The top charts in Statistics show how places changed since the period before: up, down or new
- Last.fm takes no plays older than two weeks, so old plays from an imported player log are sent to it with made-up times. MusicHive now remembers the real ones, and importing your play history no longer brings the made-up ones in.
- Check Tags can hand songs without a year, genre or publisher to Auto-Tag, one album or the whole list, and looks for songs without an album artist, publisher or MusicBrainz ID if you want
- German texts for everything new here and in 1.15.0
* Wed Dec 02 2026 MusicHive - 1.15.0-1
- A Statistics tab (New Tab, Statistics): your plays, hours of music, artists and songs for the last week, month, 90 days, 12 months, this year, last year or all time, plays over time, your top 10 artists, albums and songs with their pictures (double-click one to play it), and a clock of when you listen. Everything Last.fm shows you, without asking for a subscription
- File, Import Play History brings in every play you ever made, with its time, from your ListenBrainz account, your Last.fm account (Pro only, sadly) or an export file, so the statistics go back as far as your history does. Plays already there are recognised, so it can be run again any time, and play counts only ever go up
- Tools, Re-link Files: plays that no longer match a song, because you corrected its tags since, can be given back to it. MusicHive suggests the three closest songs, Localised names included, and moves on to the next one after each link. Grey entries in the statistics open it too
- Tools, Fix Listens on ListenBrainz replaces listens that still carry a song's old names with ones under the names your library has now. You see the list first and choose what changes. Last.fm can't do this: it lets no program remove scrobbles or send ones older than two weeks
- Radio buttons and the tick boxes in lists look like the rest of MusicHive
* Wed Dec 02 2026 MusicHive - 1.14.0-1
- Scrobbling has one window now: Tools, Scrobbling (Settings, Online too) holds Last.fm and ListenBrainz side by side, each with its own switch, its state and how to set it up. Importing an iPod's scrobble log works with either of them, no longer only with Last.fm
- Download your play counts from ListenBrainz, as you could from Last.fm: every listen is counted, and songs with MusicBrainz IDs are matched exactly, even where the title is written another way
- A word about Last.fm: it now wants a paid Pro subscription before it hands you your own listening history. To get mine out I had to pay them for a month. Bloodsuckers. ListenBrainz gives you your history for free, and MusicHive now does everything with it that it does with Last.fm
- Look Up on MusicBrainz saves the MusicBrainz IDs into the files, the way MusicBrainz Picard does (switch it off in the lookup window). Songs that already have them, from Picard or an earlier lookup, go straight to their release
- Plays sent to ListenBrainz carry the song's MusicBrainz IDs, so it knows exactly which recording you played
- MusicHive keeps every play with the time it started, not only how many there were and the last one, so your listening history stays on your own computer
- Japanese and Korean text matches the rest: kana, kanji and hangul come from Pretendard JP, made to sit next to Inter, instead of a mix of system fonts where kana and hangul looked bold and kanji thin

* Tue Dec 01 2026 MusicHive - 1.13.0-1
- Send what you listen to ListenBrainz, the free and open alternative to Last.fm scrobbling: add your token in the secrets file and tick Send to ListenBrainz in the Playback menu or in Settings, Online. Plays that cannot be sent wait and go out later, and plays from an imported player log are sent too
- Gapless playback: the next song starts the moment the last one ends, with no pause between them, for live albums, DJ mixes and albums whose songs run into each other. On by default (Settings, Playback); crossfades, where they happen, come first
- The music folder is watched: new, changed, moved and deleted songs show up on their own, without a rescan, and moved or renamed songs keep their plays, rating and places in playlists. On network drives the folder is looked over every few minutes instead. On by default (Settings, Libraries)
- Windows: the keyboard's media keys (Play/Pause, Next, Previous, Stop) control MusicHive even when it is not in front, as they already did on Linux. Keys another program holds are left to it; switch it off in Settings, Shortcuts to leave them all to another player
- Import songs: drop song files or folders on the window, or use File, Import Songs or Import Folder. The Import window picks the library (the open one by default), copies or moves them in, keeping their folders or sorted by your Organise Files naming template, and can then Auto-Tag them, level their volume and add them to a new or existing playlist
- Sadly, Last.fm changed its API: it now only answers people who pay for Last.fm Pro. Genres are therefore looked up on MusicBrainz, which needs no account, so finding them takes a lot longer and may turn up fewer genres. Last.fm is still asked last if you have Pro
- Genres also come from Discogs (with a free token of your own) and TheAudioDB, and MusicBrainz tags that are genres written another way count too; Auto-Tag looks each album up once instead of every song, which saves a lot of time
- Auto-Tag Genres and Find Lyrics are now one Auto-Tag in the Tools menu: tick what to look up for the selected songs, from genres, mood, BPM and key, year, publisher and names in Latin letters to lyrics. Everything but genres and lyrics is only filled in where a song has none yet
- BPM and key can be found on GetSongBPM (with a free key of your own) and the mood on TheAudioDB, also in the tag editor
- The found-genres window and Auto-Tag can add the found genres to the ones a song has, keeping its own, or replace them
- Clearer messages when MusicBrainz or Last.fm cannot be reached, and when Last.fm refuses a key because it needs Last.fm Pro
- Deleting the song that is playing no longer empties Upcoming: the next song takes its place, playing or paused as before
- Fewer pauses while songs are imported, tagged or levelled: the tabs and playlists are brought up to date once after a burst of changes rather than after every batch, and sorting names is quicker
- Several songs can be deleted at once (Delete files in the right-click menu), and several playlists selected with Ctrl or Shift in the side list to delete them or move them to a folder together
- The title of the song playing is bigger in the player bar
- The mini player and the player bar no longer change height for songs with Japanese, Chinese or Korean titles
- The selected tab in the tag editor and other windows is a tidy pill again, with its name in the middle
- Settings, Online has an Online Services section that lists every service MusicHive uses, with links to get the keys some of them need

* Mon Nov 30 2026 MusicHive - 1.12.5-1
- On KDE with Wayland, moving the mini player no longer moves where the main window opens, and the mini player remembers its own place

* Mon Nov 30 2026 MusicHive - 1.12.4-1
- The Fedora, Debian/Ubuntu and Arch packages install updates themselves: the new package is downloaded, checked and installed by the system's package manager after asking for the administrator's password, then MusicHive starts again
- Download in the update window opens the release page reliably, and shows the link when no browser can be opened

* Mon Nov 30 2026 MusicHive - 1.12.3-1
- German for everything new: the update window, tabs, Main Genres and the new filter lists

* Mon Nov 30 2026 MusicHive - 1.12.2-1
- MusicHive tells you when a new version is out: it asks GitHub once a day (Settings > Online > Updates turns this off), and Help > Check for Updates asks at once; the new version's changes are shown, and a version can be skipped
- The Windows installer's version and the AppImage can install the update themselves: the download is checked against the release's checksums, then MusicHive starts again as the new version
- Each release has a SHA256SUMS file with the checksum of every package
- The About window always shows the right version

* Mon Nov 30 2026 MusicHive - 1.12.1-1
- The installed app looks the same as on every other system: it always uses Qt's Fusion style instead of the desktop's, such as KDE's Breeze, which changed row heights, spacing and highlights

* Mon Nov 30 2026 MusicHive - 1.12.0-1
- Tabs can be opened, closed, moved and pinned; a new tab offers what it can show, and several tabs can show the same thing, such as two playlists to drag songs between
- A tab takes the name and icon of what it shows, and remembers its playlist, filter, search and scroll position between runs
- A middle click on a playlist, podcast, station or device in the side list opens it in a new tab
- Main Genre groups the library's genres into a few, such as everything with "jazz" in its name into Jazz, each with its own icon; it is in every filter, in Go to and in auto-playlist rules
- Genres and Main Genres tabs
- Every filter list and every song table has the # A-Z letters
- The search field says what it searches, such as the playlist's name
- The Windows build works again: Qt is only held back when PySide6 needs it

* Mon Nov 30 2026 MusicHive - 1.11.3-1
- Rounded corners stay round at every size
- The window fits onto small screens and remembers its size and place
- Ctrl+W closes the window
- A tidier player bar with the stars beside the title

* Mon Nov 30 2026 MusicHive - 1.11.2-1
- The visualiser uses much less processing power: a faster spectrum shared by all visualisers, lyrics drawn from a kept picture instead of on every frame, and no work while no visualiser is on screen
- Fewer hitches: the device check no longer asks every mounted drive, and saving the session and play counts no longer waits for a library scan
- Device sync and export refuse a folder that overlaps the library, so its songs can never be deleted or overwritten
- Party Mode counts votes, song limits and reactions per phone, and limits how much one phone can ask for
- Podcast episodes with the same name no longer share one file

* Sat Nov 28 2026 MusicHive - 1.11.1-1
- Software centres such as Discover show MusicHive's author, description, links and screenshots (AppStream metadata in every Linux package)
- The RPM, .deb and Arch package name the project's homepage

* Sat Nov 28 2026 MusicHive - 1.11.0-1
- A playlist's settings can always sort it by a field, up or down; clicking a column title then leaves it alone, and it plays in that order
- Sorting by Date Added keeps each album together, in track order, at the time its first song was added
- Playlists can be pinned to the top of the side list, above a line
- Stop after the current album, in the Playback menu and the playing song's menu
- Tap to Sync in the tag editor: the song plays and each tap times the next lyrics line; Back takes a tap back
- Go to has an On Subsonic submenu that searches the server for the song's title, artist or album; Go to lists Title, Artist, Album artist, Album, Year, Genre
- New icons for auto-playlists and the Suggestions tab; the open tab's icon sits in the middle of the pill's round end
- Ctrl+A selects everything in the list you are in (such as Upcoming) instead of jumping to the song table
- Songs without an album are no longer taken for one album when playing albums in order
- The Windows build works again with MSYS2's newest Qt

* Sat Nov 28 2026 MusicHive - 1.10.1-1
- The party page and the phone remote keep the same address every time (port 8480), so they can be bookmarked on a TV; casting's browser page always gets port 8471
- New Address in the Party Mode and Phone Remote windows makes a fresh one, so earlier guests can't get back in

* Sat Nov 28 2026 MusicHive - 1.10.0-1
- Party Mode: a host PIN turns your phone into the party's remote (play, pause, skip, volume, removing songs)
- Party guests can browse the whole library, sorted by artist, album artist, title, album, genre, year or decade, and search by genre
- Party reactions: 🔥 💃 🕺 💩 👍 👎 float up over the visualiser, on the TV and on every phone
- An Auto-DJ keeps a party's queue going with songs like the guests' picks, from the library first; it waits while a playlist plays
- A party recap when it ends, with the songs that played kept as a playlist (a tickbox)
- Guests' songs always go right after the playing song, ahead of a queued playlist
- The Party Mode window scrolls
- A Suggestions tab: songs that fit what you've been listening to, to queue or download, and a weekly "Discover" playlist
- One search field next to the tabs searches the tab that is open
- A # A–Z 歌 strip beside the lists jumps to a letter; Greek and Cyrillic names sort and jump under their Latin letter
- The tag editor's Localised tab holds names written another way (such as in Latin letters), with a MusicBrainz lookup; searches, Subsonic, Find Duplicates and online lookups use them
- Romaji under Japanese lyrics (with the pykakasi package)
- A phone remote at home: Playback > Phone Remote
- Songs played from the Subsonic server are scrobbled, and count for the library's own copy
- An imported Rockbox scrobble log also counts its plays in the library
- German for everything new

* Fri Nov 27 2026 MusicHive - 1.9.1-1
- Search results say where a song is: in your library, on the Subsonic server, or from Deezer and the like
- Party guests aren't offered songs from the server or Deezer that the library already has, and a request for one queues the library's copy instead of downloading it
- Import to Library leaves out songs the library already has
- Doubles are found by artist and title, also when one has "feat." or a remaster note in its title

* Fri Nov 27 2026 MusicHive - 1.9.0-1
- Party Mode: guests on the same Wi-Fi scan a QR code and add songs to the queue from their phones, with their name next to each song
- Party guests can vote to skip a song, and you can limit how many songs each guest has waiting
- The party's QR code and who added a song can be shown on the TV while casting
- A Subsonic tab: search your Subsonic server (such as Navidrome, with octo-fiesta for Deezer, Qobuz and more), download songs on the server, play them from it, or import them into the library
- Imported songs can have their volume levelled and their lyrics found on the way in
- Party guests can ask for songs from the Subsonic server too; they keep their place in the queue while they download, and are tagged guestdownload=true
- Casting now has its own Cast To window instead of a menu
- Uses less memory: covers are decoded at screen size, and on Linux freed memory goes back to the system
- German translation of everything new

* Wed Nov 25 2026 MusicHive - 1.8.0-1
- MusicHive can be translated: choose the language in Settings > Interface, or follow the desktop's language
- German translation, by music-hive-dev
- Translations are made with Qt Linguist; translations/update.sh starts a new language and keeps them up to date
- Texts with a number now say "1 song" and "2 songs" properly in every language
- Fixed the mini player not keeping its place and staying on top when its title is translated
- The About window lists the translators

* Wed Nov 25 2026 MusicHive - 1.7.2-1
- MusicHive is now free software under the GNU General Public License, version 3 or later
- The About window is larger, and scrolls when its text does not fit

* Wed Nov 25 2026 MusicHive - 1.7.1-1
- The tray icon can be chosen in Settings: automatic, dark, light or colour
- Windows: switching the sound output moves playback to the new device straight away

* Wed Nov 25 2026 MusicHive - 1.7.0-1
- New Tools > Check Covers: lists albums whose cover is missing, unreadable, not square, too small, very large or not shared by all their songs
- From that list: edit an album's tags, search for its cover straight away, open its folder, or copy or save the list
- Shows every different cover of an album; one can be stretched to a square or used for the whole album
- Songs can be marked to skip the cover check, with a tag saved in the files
- New Tools > Check Tags: missing tags, duplicate or missing track numbers, albums whose songs disagree, and artists written more than one way; a tag can be made the same for a whole album, and tracks numbered again
- Albums can be looked up on MusicBrainz, one or all in a row, choosing which tags to take over; dates can be written as just the year
- New Tools > Find Duplicates: songs in the library more than once, with their quality side by side; keeping one moves the others to the Trash and passes on their plays, rating and places in playlists
- Edit > Tag Change History: the last 50 tag saves, each of which can be undone (and an undo undone again)
- Smart shuffle (a setting): the same artist or album no longer plays twice in a row
- Albums that play in order can keep one volume for the whole album, and can be left without a crossfade between their tracks
- The playing song and its place are saved with every song and every 30 seconds, and when the computer shuts down with MusicHive open
- The headers of playlists, artists, albums and podcasts sit in a rounded box coloured from their picture, with rounded pictures, small icon buttons and text that fits beside the picture; a playlist can have a colour of its own
- Auto-playlists show a closed lock
- No more thin seam between the visualiser's bars and their glow

* Tue Nov 24 2026 MusicHive - 1.6.11-1
- The builds on GitHub use the current versions of GitHub's actions

* Tue Nov 24 2026 MusicHive - 1.6.10-1
- Windows: Discord Rich Presence connects
- Windows: organising no longer leaves a copy of a song that is playing; it is skipped with a note
- Windows: the volume mixer remembers MusicHive's volume

* Tue Nov 24 2026 MusicHive - 1.6.9-1
- Every package is built on GitHub, and pushing a version tag makes the release

* Tue Nov 24 2026 MusicHive - 1.6.8-1
- Windows: only the GStreamer plugins and Qt parts MusicHive uses are bundled, without FFmpeg

* Tue Nov 24 2026 MusicHive - 1.6.7-1
- Windows: no longer aborts at startup when GStreamer loads FFmpeg's Whisper library twice

* Tue Nov 24 2026 MusicHive - 1.6.6-1
- Windows: MusicHive-debug.exe shows what happens at startup in a console window

* Mon Nov 23 2026 MusicHive - 1.6.5-1
- Windows: the log starts before Qt and GStreamer, and GStreamer's plugin list is kept per user

* Mon Nov 23 2026 MusicHive - 1.6.4-1
- Windows: restarting starts a fresh copy, and crashes and a stuck startup are written to the log

* Mon Nov 23 2026 MusicHive - 1.6.3-1
- D-Bus is only loaded on Linux, since the Windows build's Qt does not have it

* Mon Nov 23 2026 MusicHive - 1.6.2-1
- The Windows build installs the Qt parts MusicHive uses

* Mon Nov 23 2026 MusicHive - 1.6.1-1
- The Windows version is built after every push

* Mon Nov 23 2026 MusicHive - 1.6.0-1
- A Windows version: an installer and a portable zip, built on GitHub Actions

* Mon Nov 23 2026 MusicHive - 1.5.0-1
- Casting to Chromecasts and DLNA TVs and speakers, with previous and next on Chromecasts
- Casting with the visualiser and lyrics as a video
- Casting to a web browser on a TV, with the visualiser, lyrics and buttons for the remote
- Screenshots and the new casting features in the README

* Mon Nov 23 2026 MusicHive - 1.4.3-1
- Updated logos and requirements

* Mon Nov 23 2026 MusicHive - 1.4.2-1
- The Last.fm window can open the secrets file and explains how to set up Last.fm
- Tests for the parts that do not need the window (run with pytest)

* Thu Nov 12 2026 MusicHive - 1.4.1-1
- The visualiser can draw 60 frames a second

* Thu Nov 12 2026 MusicHive - 1.4.0-1
- Songs, albums and playlists can have their own equaliser and visualiser presets
- Visualiser presets, with a built-in Default
- Lyrics for many songs at once; instrumentals are tagged haslyrics=false
- The lyrics can take a colour from the cover, and the bars can glow
- Cover colours are remembered, so they show without delay
- Visualiser flags are JSON files, and you can add your own
- Dragging songs shows just their title and artist
- The shortcuts are in two columns, grouped by menu, and the settings tabs have icons
- Settings, Online explains how to set up Last.fm and opens the secrets file

* Thu Nov 12 2026 MusicHive - 1.3.2-1
- The visualiser can take its colours from the cover
- The lyrics can grow with the window, for big screens and TVs

* Thu Nov 12 2026 MusicHive - 1.3.1-1
- Podcasts and radio stations can be pinned to the sidebar
- The sidebar's sections can be put in another order by dragging

* Thu Nov 12 2026 MusicHive - 1.3.0-1
- Added podcasts: search, subscriptions, automatic downloads and deleting, progress
- Added internet radio with pausing back in time, taping, history and remembered songs
- Added a sleep timer
- Added settings for the visualiser, lyrics and keyboard shortcuts, and regrouped the settings
- Added type to find in lists and tables
- Auto-playlists start with every song and can use the play count
- Fixed Discord covers that stopped showing after two days

* Wed Nov 11 2026 MusicHive - 1.2.5-1
- Fixed the icon of the application menu entry

* Wed Nov 11 2026 MusicHive - 1.2.4-1
- Added a build script for an AppImage

* Wed Nov 11 2026 MusicHive - 1.2.3-1
- Added build scripts for Debian and Arch packages

* Wed Nov 11 2026 MusicHive - 1.2.2-1
- The mini player opens again after a reboot if it was open before

* Tue Nov 10 2026 MusicHive - 1.2.1-1
- The About window shows the version and a fuller description

* Tue Nov 10 2026 MusicHive - 1.2.0-1
- Added an Interface settings tab with dark and light mode
- The highlight colour can be chosen, with a default for each mode
- Offers to restart when the look is changed
- Number boxes are text fields, fixing how they were drawn
- The Last.fm window fits its contents
- Fixed a crash and a warning when quitting

* Tue Nov 10 2026 MusicHive - 1.1.1-1
- Added "Add to end of queue" to the right-click menus
- Delete removes the selected songs from the Upcoming list
- Songs can be dragged into the Upcoming list and rearranged within it

* Tue Nov 10 2026 MusicHive - 1.1-1
- Adjusted a button icon size

* Tue Nov 10 2026 MusicHive - 1.0-1
- First release
