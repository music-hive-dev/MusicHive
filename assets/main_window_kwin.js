// Run by KWin when the main window opens (see src/window_place.py). On Wayland a
// program cannot place its own window or see where it is.
// MusicHive's process, so that only its own window is moved: filled in by window_place.py.
var pid = __PID__;
var saved = __SAVED_POSITION__; // filled in by window_place.py; null to leave it where it opens

// The main window's title is "MusicHive", or "MusicHive – Title – Artist" while a song plays.
function isMainWindow(window) {
    var caption = window.caption || "";
    return window.pid === pid
        && window.normalWindow
        && !window.transient
        && (caption === "MusicHive" || caption.indexOf("MusicHive – ") === 0);
}

function isOnAScreen(x, y) {
    var screens = workspace.screens || [];
    for (var i = 0; i < screens.length; i++) {
        var area = screens[i].geometry;
        if (x >= area.x && y >= area.y && x < area.x + area.width && y < area.y + area.height) {
            return true;
        }
    }
    return false; // its monitor may have been unplugged since
}

var placed = false; // once per run: the script runs again each time the window opens

function setUp(mainWindow) {
    if (placed) {
        return;
    }
    placed = true;
    if (saved && isOnAScreen(saved.x, saved.y)) {
        mainWindow.frameGeometry = {
            x: saved.x,
            y: saved.y,
            width: mainWindow.width,
            height: mainWindow.height
        };
    }
    mainWindow.interactiveMoveResizeFinished.connect(function () {
        var place = mainWindow.frameGeometry;
        var position = Math.round(place.x) + "," + Math.round(place.y);
        callDBus("org.musichive.MainWindow", "/MainWindow", "", "savePosition", position);
    });
}

var windows = workspace.windowList ? workspace.windowList() : workspace.clientList();
for (var i = 0; i < windows.length; i++) {
    if (isMainWindow(windows[i])) {
        setUp(windows[i]);
    }
}

// The window usually reaches KWin only after this script has started.
var windowAdded = workspace.windowAdded || workspace.clientAdded;
windowAdded.connect(function (added) {
    if (isMainWindow(added)) {
        setUp(added);
    }
});
