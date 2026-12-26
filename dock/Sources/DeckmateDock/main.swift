import AppKit
import DockCore

let repoDir = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .deletingLastPathComponent()

func resolveAssetsDir() -> URL {
    if let path = flagValue("--assets", in: CommandLine.arguments) {
        return URL(fileURLWithPath: path)
    }
    if let fromEnvironment = ProcessInfo.processInfo.environment["DECKMATE_ASSETS"], !fromEnvironment.isEmpty {
        return URL(fileURLWithPath: fromEnvironment)
    }
    return repoDir.appendingPathComponent("assets")
}

func resolveStyleFile() -> URL {
    if let path = styleFilePath(arguments: CommandLine.arguments) {
        return URL(fileURLWithPath: path)
    }
    return repoDir.appendingPathComponent("shared").appendingPathComponent("style.json")
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let art: CharacterArt
    private let style: DockStyle
    private let trackerSocket: String
    private var dock: DockController?
    private var connection: TrackerConnection?
    private var statusItem: NSStatusItem?
    private var dockMenu: DockMenu?

    init(art: CharacterArt, style: DockStyle, trackerSocket: String) {
        self.art = art
        self.style = style
        self.trackerSocket = trackerSocket
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let main = Self.displays().first
        let panel = makeDockPanel(
            frame: shelfFrame(visibleFrame: main?.visibleFrame ?? .zero, shelfSize: shelfSize(sessionCount: 0)))
        let defaults = UserDefaults.standard
        let dock = DockController(
            panel: panel, art: art, style: style, displays: Self.displays, present: presentOnScreen(panel),
            presentLabel: presentLabelOnScreen(), open: openOnScreen(tabScript: repoDir.appendingPathComponent("shared/select_terminal_tab.applescript")),
            savedPlace: loadDockPlace(from: defaults),
            savePlace: { saveDockPlace($0, to: defaults) },
            memory: loadShelfMemory(from: defaults), saveMemory: { saveShelfMemory($0, to: defaults) },
            presentPreview: presentDragPreviewOnScreen())
        self.dock = dock
        let shelf = panel.contentView as? ShelfView
        shelf?.onPointer = { dock.pointerMoved(to: $0) }
        shelf?.onTilePress = { dock.tilePressed(at: $0) }
        shelf?.onTileDrag = { dock.tileDragged(to: $0) }
        shelf?.onTileRelease = { dock.tileReleased(at: $0) }
        shelf?.onPress = { dock.gripPressed(at: $0) }
        shelf?.onGripDrag = { dock.gripDragged(by: $0) }
        shelf?.onGripRelease = { dock.gripReleased() }
        shelf?.onScroll = { dock.scroll(by: $0) }
        shelf?.onContextMenu = { dock.sessionMenu(at: $0) }
        shelf?.accessibleTiles = { dock.accessibleTiles() }

        let dockMenu = DockMenu(
            dock: dock, dismissedCount: { [weak self] in self?.connection?.dismissedCount ?? 0 },
            restore: { [weak self] in self?.connection?.restoreDismissed() }, quit: { NSApp.terminate(nil) })
        let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            let icon = menuBarIcon(style.pose(for: "idle", agent: .claude), art: art)
                ?? menuBarIcon(style.bundledPose(for: "idle", agent: .claude), art: art)
            dressMenuBarButton(button, icon: icon)
        }
        statusItem.menu = dockMenu.menu
        self.dockMenu = dockMenu
        self.statusItem = statusItem

        let connection = TrackerConnection(socketPath: trackerSocket) { sessions in
            dock.apply(sessions)
        }
        dock.onDismiss = { [weak connection] id, changedAt in
            connection?.dismiss(id: id, changedAt: changedAt) ?? false
        }
        connection.onStale = { dock.isStale = $0 }
        connection.start()
        self.connection = connection
    }

    func applicationDidChangeScreenParameters(_ notification: Notification) {
        guard let dock, let connection else { return }
        dock.apply(connection.sessions)
    }

    private static func displays() -> [Display] {
        let displays = screenDisplays()
        if displays.isEmpty {
            logLine("no display; the shelf stays where it is until one returns")
        }
        return displays
    }
}

guard let trackerSocket = flagValue("--tracker-socket", in: CommandLine.arguments) else {
    FileHandle.standardError.write(Data("\(missingTrackerSocketMessage)\n".utf8))
    // Exit 0, so launchd does not restart the dock in a loop.
    exit(0)
}

let assetsDir = resolveAssetsDir()
guard isFolder(assetsDir.path) else {
    logLine("assets folder not found at \(assetsDir.path); pass --assets <dir> or set DECKMATE_ASSETS")
    exit(1)
}

let userCharacters = userCharactersFolder(trackerSocket: trackerSocket)
let style: DockStyle
do {
    let loaded = try DockStyle.load(bundled: resolveStyleFile(), user: userCharacters.appendingPathComponent("style.json"))
    style = loaded.style
    if let warning = loaded.warning { logLine(warning) }
} catch {
    logLine("\(error)")
    // Exit 0, so launchd does not restart the dock in a loop.
    exit(0)
}

warnIfActiveGlassUnavailable(isAvailable: activeGlassAppearanceIsAvailable()) { line in
    FileHandle.standardError.write("\(line)\n".data(using: .utf8)!)
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = AppDelegate(
    art: CharacterArt(bundled: assetsDir, user: userCharacters), style: style, trackerSocket: trackerSocket)
app.delegate = delegate
app.run()
