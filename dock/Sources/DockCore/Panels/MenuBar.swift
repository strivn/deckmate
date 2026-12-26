import AppKit

public let menuBarIconHeight: CGFloat = 18

public func menuBarIcon(_ pose: Pose, art: CharacterArt) -> NSImage? {
    guard let frame = croppedFrames(of: pose, art: art).first, frame.height > 0 else { return nil }
    let width = menuBarIconHeight * CGFloat(frame.width) / CGFloat(frame.height)
    return NSImage(cgImage: frame, size: NSSize(width: width, height: menuBarIconHeight))
}

@MainActor
public func dressMenuBarButton(_ button: NSButton, icon: NSImage?) {
    if let icon { button.image = icon } else { button.title = "deckmate" }
    button.toolTip = "deckmate dock"
    button.setAccessibilityLabel("deckmate dock")
}

@MainActor
public final class DockMenu: NSObject, NSMenuDelegate {
    public let menu = NSMenu()

    private let dock: DockController
    private let dismissedCount: @MainActor () -> Int
    private let hideItem: NSMenuItem
    private let minimizeItem: NSMenuItem
    private let fullScreenItem: NSMenuItem
    private let restoreItem: NSMenuItem
    private var sessionItems: [NSMenuItem] = []

    public init(
        dock: DockController, dismissedCount: @escaping @MainActor () -> Int,
        restore: @escaping @MainActor () -> Void, quit: @escaping @MainActor () -> Void
    ) {
        self.dock = dock
        self.dismissedCount = dismissedCount
        hideItem = SessionMenuAction.item("") { dock.toggleHidden() }
        minimizeItem = SessionMenuAction.item("") { dock.toggleMinimized() }
        fullScreenItem = SessionMenuAction.item("Show over full-screen apps") { dock.toggleOverFullScreen() }
        restoreItem = SessionMenuAction.item("", perform: restore)
        super.init()
        menu.autoenablesItems = false
        let quitItem = SessionMenuAction.item("Quit deckmate dock", perform: quit)
        quitItem.subtitle = "Starts again when you log in, or with /deckmate:start dock"
        quitItem.toolTip = "In Codex, ask it to start the dock. In a clone, run .venv/bin/deckmate start dock."
        for item in [.separator(), hideItem, minimizeItem, fullScreenItem, restoreItem, quitItem] { menu.addItem(item) }
        menu.delegate = self
        menuNeedsUpdate(menu)
    }

    public func menuNeedsUpdate(_ menu: NSMenu) {
        refreshSessions()
        refreshTitles()
    }

    private func refreshSessions() {
        for item in sessionItems { menu.removeItem(item) }
        sessionItems = dock.plan.ordered.map { session in
            let title = "\(session.label): \(statusWords(session.status))"
            let item = SessionMenuAction.item(title) { [dock] in
                if let target = session.open { dock.open(target) }
            }
            item.isEnabled = session.open != nil
            item.toolTip = session.open == nil ? "Cannot open: \(noOpenReason)" : nil
            return item
        }
        if sessionItems.isEmpty {
            let title = dismissedCount() == 0 ? "No sessions running" : "No sessions shown"
            let none = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            none.isEnabled = false
            sessionItems = [none]
        }
        if dock.isStale {
            let gone = NSMenuItem(title: "No connection to the tracker", action: nil, keyEquivalent: "")
            gone.isEnabled = false
            sessionItems.insert(gone, at: 0)
        }
        for (index, item) in sessionItems.enumerated() { menu.insertItem(item, at: index) }
    }

    private func refreshTitles() {
        hideItem.title = dock.isHidden ? "Show dock" : "Hide dock"
        minimizeItem.title = dock.isMinimized ? "Expand dock" : "Minimize dock"
        fullScreenItem.state = dock.isOverFullScreen ? .on : .off
        let dismissed = dismissedCount()
        restoreItem.title = "Show dismissed (\(dismissed))"
        restoreItem.isHidden = dismissed == 0
        restoreItem.isEnabled = !dock.isStale
    }
}

public func statusWords(_ status: String) -> String {
    switch status {
    case "working": "Working"
    case "planning": "Planning"
    case "question": "Asks a question"
    case "permission": "Needs permission"
    case "plan-question": "Asks a question while planning"
    case "plan-permission": "Needs permission while planning"
    case "done": "Done"
    case "error": "Error"
    case "idle": "Idle"
    default: status.prefix(1).uppercased() + status.dropFirst()
    }
}
