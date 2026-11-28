// The Party Mode page: search the host's library, add songs, vote to skip.
// Everything other people typed (names, and tags from the files) is shown with
// textContent, never as HTML.
"use strict";

const $ = (id) => document.getElementById(id);
const SEARCH_DELAY_MS = 250;

let texts = {};
let guestId = load("musichive-party-guest");
const MAX_NAME = 15; // as in party.py
let guestName = load("musichive-party-name").slice(0, MAX_NAME);
let lastState = null;
let events = null;
let searchTimer = 0;
let searchNumber = 0; // only the newest search's results are shown
let toastTimer = 0;
let votedFor = ""; // the song this guest voted to skip
let hostKey = load("musichive-party-host"); // set while this phone is in host mode
let draggingVolume = false; // the slider isn't moved by news while a finger is on it
// The Browse tab: how far down the library it has loaded, and for which genre.
const browse = {
  offset: 0, total: null, loading: false, started: false,
  genre: "", sort: load("musichive-party-sort") || "artist", group: "",
};

if (!guestId) {
  guestId = randomId();
  save("musichive-party-guest", guestId);
}

function load(key) {
  try { return localStorage.getItem(key) || ""; } catch (e) { return ""; }
}
function save(key, value) {
  try { localStorage.setItem(key, value); } catch (e) { /* private window */ }
}
function randomId() {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
function text(key, values = {}) {
  let result = texts[key] || "";
  for (const [name, value] of Object.entries(values)) {
    result = result.split(`{${name}}`).join(String(value));
  }
  return result;
}

// ----- talking to MusicHive -----

function connect() {
  events = new EventSource(`events?guest=${encodeURIComponent(guestId)}`);
  events.addEventListener("open", () => { $("banner").hidden = true; });
  events.addEventListener("error", () => {
    if (!$("endedScreen").hidden) return;
    $("banner").textContent = texts.lost || "…";
    $("banner").hidden = false;
  });
  events.addEventListener("texts", (event) => {
    texts = JSON.parse(event.data);
    showTexts();
    if (lastState) showState(lastState);
  });
  events.addEventListener("state", (event) => {
    lastState = JSON.parse(event.data);
    showState(lastState);
  });
  events.addEventListener("notice", (event) => toast(JSON.parse(event.data).message));
  events.addEventListener("reaction", (event) => floatReaction(JSON.parse(event.data).emoji));
  events.addEventListener("ended", (event) => {
    events.close();
    $("banner").hidden = true;
    showRecap(event.data ? JSON.parse(event.data) : {});
    $("endedScreen").hidden = false;
  });
}

// MusicHive's answer, {message} or {error}; its words are shown as a toast.
async function send(what, body) {
  try {
    const answer = await fetch(what, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ guest: guestId, name: guestName, key: hostKey, ...body }),
    });
    const reply = await answer.json();
    toast(reply.error || reply.message || "");
    if (reply.relogin && what !== "host") { // the PIN changed: ask for it again
      leaveHost();
      askPin();
    }
    return reply;
  } catch (e) {
    toast(texts.lost || "…");
    return { error: "lost" };
  }
}

async function post(what, body) {
  return !(await send(what, body)).error;
}

// ----- showing things -----

function showTexts() {
  for (const element of document.querySelectorAll("[data-text]")) {
    if (texts[element.dataset.text]) element.textContent = texts[element.dataset.text];
  }
  for (const element of document.querySelectorAll("[data-placeholder]")) {
    if (texts[element.dataset.placeholder]) element.placeholder = texts[element.dataset.placeholder];
  }
  for (const element of document.querySelectorAll("[data-label]")) {
    if (texts[element.dataset.label]) element.setAttribute("aria-label", texts[element.dataset.label]);
  }
}

// The phone remote (MusicHive's Phone Remote window): the host's own phone. It
// needs no name, has no reactions or votes, and asks for the PIN at once.
let remoteShown = null;
let askedName = false;
function showMode(state) {
  const remote = Boolean(state.remote);
  if (remote !== remoteShown) {
    remoteShown = remote;
    document.body.classList.toggle("remote", remote);
    $("brand").textContent = remote ? (texts.remoteTitle || "MusicHive Remote") : "MusicHive Party";
    $("pinAsk").textContent = remote ? (texts.remoteAskPin || "") : (texts.hostAskPin || "");
    document.title = $("brand").textContent;
  }
  if (remote) {
    $("nameDialog").hidden = true;
    if (!hostKey && $("pinDialog").hidden) askPin();
  } else if (!guestName && !askedName) {
    askedName = true;
    askName();
  }
}

function showState(state) {
  showMode(state);
  const playing = Boolean(state.title);
  $("nowLabel").textContent = playing
    ? (state.playing ? text("nowPlaying") : text("paused"))
    : text("nothingPlaying");
  $("nowTitle").textContent = state.title;
  $("nowArtist").textContent = state.artist;
  showGuest($("nowGuest"), state.guest);
  $("nowCover").hidden = !state.cover;
  $("nowPlaceholder").hidden = Boolean(state.cover);
  if (state.cover && $("nowCover").getAttribute("src") !== state.cover) {
    $("nowCover").src = state.cover;
  }

  $("skip").hidden = !(state.voteSkip && playing);
  const voted = votedFor === songKey(state);
  $("voteSkip").disabled = voted;
  $("voteSkip").textContent = voted ? text("voted") : text("voteSkip");
  $("votes").textContent = state.votes
    ? text("votes", { votes: state.votes, needed: state.votesNeeded })
    : "";

  // Host mode: the controls, and a remove button on each song coming up.
  $("hostButton").hidden = !state.hostRemote;
  if (!state.hostRemote && hostKey) leaveHost();
  const host = Boolean(hostKey);
  $("hostButton").classList.toggle("on", host);
  $("hostBar").hidden = !host;
  $("hostPlayPause").classList.toggle("playing", Boolean(state.playing));
  if (!draggingVolume) $("hostVolume").value = state.volume || 0;

  const list = $("upcoming");
  list.replaceChildren(...state.upcoming.map((song) => songRow(
    song, null, host && song.uid !== undefined ? () => hostDo("remove", song.uid) : null
  )));
  $("nothingNext").hidden = state.upcoming.length > 0;
}

function showGuest(element, name) {
  element.hidden = !name;
  element.textContent = name ? text("addedBy", { name }) : "";
}

function songRow(song, onAdd, onRemove = null) {
  const row = document.createElement("li");
  if (song.cover) {
    const cover = document.createElement("img");
    cover.src = song.cover;
    cover.alt = "";
    cover.loading = "lazy";
    row.append(cover);
  } else {
    const placeholder = document.createElement("div");
    placeholder.className = "cover-placeholder";
    placeholder.textContent = "♪";
    row.append(placeholder);
  }
  const words = document.createElement("div");
  words.className = "song-text";
  const title = document.createElement("div");
  title.textContent = song.title;
  const second = document.createElement("div");
  second.className = "dimmed";
  // Where the song is (the library, the server, a streaming service), as a label.
  if (song.badge && song.badge.text) {
    const badge = document.createElement("span");
    badge.className = `badge ${["library", "server", "stream"].includes(song.badge.kind) ? song.badge.kind : "server"}`;
    badge.textContent = song.badge.text;
    second.append(badge);
  }
  second.append([song.artist, song.album, song.note].filter(Boolean).join(" · "));
  words.append(title, second);
  if (song.guest) {
    const guest = document.createElement("div");
    guest.className = "guest";
    showGuest(guest, song.guest);
    words.append(guest);
  }
  row.append(words);
  if (onAdd) {
    const add = document.createElement("button");
    add.className = "pill accent";
    add.textContent = text("add") || "+";
    add.addEventListener("click", async () => {
      add.disabled = true;
      if (await onAdd()) {
        add.textContent = "✓";
      } else {
        add.disabled = false;
      }
    });
    row.append(add);
  }
  if (onRemove) {
    const remove = document.createElement("button");
    remove.className = "remove";
    remove.textContent = "✕";
    remove.setAttribute("aria-label", text("remove") || "Remove");
    remove.addEventListener("click", () => { remove.disabled = true; onRemove(); });
    row.append(remove);
  }
  return row;
}

// ----- host mode -----

async function hostDo(action, value = 0) {
  const reply = await send("host", { key: hostKey, action, value });
  if (reply.relogin) {
    leaveHost();
    askPin();
  }
}

function askPin() {
  $("pinInput").value = "";
  $("pinDialog").hidden = false;
  $("pinInput").focus();
}

function leaveHost() {
  hostKey = "";
  save("musichive-party-host", "");
  if (lastState) showState(lastState);
}

$("hostButton").addEventListener("click", () => (hostKey ? leaveHost() : askPin()));
$("leaveHost").addEventListener("click", leaveHost);
$("pinCancel").addEventListener("click", () => { $("pinDialog").hidden = true; });
$("pinForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const reply = await send("host/login", { pin: $("pinInput").value.trim() });
  if (reply.key) {
    hostKey = reply.key;
    save("musichive-party-host", hostKey);
    $("pinDialog").hidden = true;
    if (lastState) showState(lastState);
  } else {
    $("pinInput").select();
  }
});
$("hostPrevious").addEventListener("click", () => hostDo("previous"));
$("hostPlayPause").addEventListener("click", () => hostDo("playpause"));
$("hostNext").addEventListener("click", () => hostDo("next"));
const volume = $("hostVolume");
volume.addEventListener("pointerdown", () => { draggingVolume = true; });
volume.addEventListener("pointercancel", () => { draggingVolume = false; });
volume.addEventListener("change", () => {
  draggingVolume = false;
  hostDo("volume", Number(volume.value));
});

function toast(message) {
  if (!message) return;
  const element = $("toast");
  element.textContent = message;
  element.classList.add("shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("shown"), 2600);
}

// ----- searching -----

$("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(search, SEARCH_DELAY_MS);
});

async function search() {
  const query = $("search").value.trim();
  const number = ++searchNumber;
  if (!query) {
    $("results").replaceChildren();
    $("noResults").hidden = true;
    return;
  }
  try {
    const answer = await fetch(`search?q=${encodeURIComponent(query)}`);
    const reply = await answer.json();
    if (number !== searchNumber) return; // a newer search is on its way
    if (reply.error) {
      toast(reply.error);
      return;
    }
    const results = reply.results || [];
    $("results").replaceChildren(
      ...results.map((song) => songRow(song, () => post("add", { id: song.id })))
    );
    $("noResults").hidden = results.length > 0;
  } catch (e) {
    toast(texts.lost || "…");
  }
}

// ----- browsing the whole library -----

function showTab(browsing) {
  $("searchTab").classList.toggle("on", !browsing);
  $("browseTab").classList.toggle("on", browsing);
  $("searchPage").hidden = browsing;
  $("browsePage").hidden = !browsing;
  if (browsing && !browse.started) {
    browse.started = true;
    loadLibrary(true);
  }
}
$("searchTab").addEventListener("click", () => showTab(false));
$("browseTab").addEventListener("click", () => showTab(true));

$("genre").addEventListener("change", () => {
  browse.genre = $("genre").value;
  loadLibrary(true);
});
$("sort").value = browse.sort;
$("sort").addEventListener("change", () => {
  browse.sort = $("sort").value;
  save("musichive-party-sort", browse.sort);
  loadLibrary(true);
});

async function loadLibrary(fromStart) {
  if (fromStart) {
    browse.offset = 0;
    browse.total = null;
    browse.group = "";
    browse.loading = false;
    $("library").replaceChildren();
  }
  if (browse.loading || (browse.total !== null && browse.offset >= browse.total)) return;
  browse.loading = true;
  const genre = browse.genre, sort = browse.sort;
  const current = () => genre === browse.genre && sort === browse.sort;
  try {
    const answer = await fetch(
      `browse?offset=${browse.offset}&genre=${encodeURIComponent(genre)}&sort=${encodeURIComponent(sort)}`
    );
    const reply = await answer.json();
    if (!current()) return; // another genre or order was picked meanwhile
    if (reply.genres) showGenres(reply.genres);
    const rows = [];
    for (const song of reply.songs || []) {
      if (song.group !== browse.group) { // A, B, C… or Rock, Pop… or 1990s… as it goes
        browse.group = song.group;
        const heading = document.createElement("li");
        heading.className = "heading";
        heading.textContent = song.group;
        rows.push(heading);
      }
      rows.push(songRow(song, () => post("add", { id: song.id })));
    }
    $("library").append(...rows);
    browse.offset += (reply.songs || []).length;
    browse.total = reply.total || 0;
    $("moreLibrary").hidden = browse.offset >= browse.total;
    $("moreLibrary").textContent = browse.total ? "…" : (texts.noResults || "");
    if (!browse.total) $("moreLibrary").hidden = false;
  } catch (e) {
    toast(texts.lost || "…");
  } finally {
    if (current()) browse.loading = false;
  }
}

function showGenres(genres) {
  const select = $("genre");
  const chosen = select.value;
  select.replaceChildren(select.options[0]);
  for (const genre of genres) {
    const option = document.createElement("option");
    option.value = genre;
    option.textContent = genre;
    select.append(option);
  }
  select.value = chosen;
}

// More of the library loads when the end of the list comes into view.
new IntersectionObserver((entries) => {
  if (entries.some((entry) => entry.isIntersecting) && browse.started) loadLibrary(false);
}, { rootMargin: "600px" }).observe($("moreLibrary"));

// ----- reactions -----

for (const button of document.querySelectorAll(".react")) {
  button.addEventListener("click", () => send("react", { emoji: button.dataset.emoji }));
}

function floatReaction(emoji) {
  if (document.querySelectorAll(".floating").length > 30) return;
  const item = document.createElement("div");
  item.className = "floating";
  item.textContent = emoji;
  item.style.left = `${8 + Math.random() * 84}vw`;
  item.addEventListener("animationend", () => item.remove());
  document.body.append(item);
}

// ----- the end of the party -----

function showRecap(recap) {
  const lines = [];
  if (recap.songs) lines.push(text("recapSongs", { songs: recap.songs, minutes: recap.minutes || 0 }));
  if (recap.topGuest) lines.push(text("recapTopGuest", { name: recap.topGuest, count: recap.topGuestSongs }));
  if (recap.loved) lines.push(text("recapLoved", { song: recap.loved }));
  if (recap.topEmoji) lines.push(text("recapEmoji", { emoji: recap.topEmoji }));
  $("recapLines").replaceChildren(...lines.map((line) => {
    const item = document.createElement("li");
    item.textContent = line;
    return item;
  }));
  $("recap").hidden = lines.length === 0;
}

// ----- voting and the name -----

function songKey(state) {
  return state ? `${state.title}\n${state.artist}\n${state.guest}` : "";
}

$("voteSkip").addEventListener("click", async () => {
  const key = songKey(lastState);
  if (await post("vote", {})) {
    votedFor = key;
    if (lastState) showState(lastState);
  }
});

function askName() {
  $("nameInput").value = guestName;
  $("nameDialog").hidden = false;
  $("nameInput").focus();
}

$("nameForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("nameInput").value.trim().replace(/\s+/g, " ").slice(0, MAX_NAME);
  if (!name) return;
  guestName = name;
  save("musichive-party-name", name);
  $("nameDialog").hidden = true;
});
$("changeName").addEventListener("click", askName);

connect(); // the name is asked for once MusicHive says whether this is a party
