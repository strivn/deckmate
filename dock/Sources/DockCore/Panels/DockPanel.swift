import AppKit

public final class DockPanel: NSPanel {
    public override var canBecomeKey: Bool { false }
    public override var canBecomeMain: Bool { false }

    // Private AppKit methods, so the glass draws active while the panel never takes focus.
    @objc public func _hasActiveAppearance() -> Bool { true }
    @objc public func _hasActiveAppearanceIgnoringKeyFocus() -> Bool { true }
}

@MainActor
public func makeDockPanel(frame: CGRect) -> DockPanel {
    let panel = makeFloatingPanel(frame: frame)
    panel.acceptsMouseMovedEvents = true
    panel.contentView = ShelfView(frame: CGRect(origin: .zero, size: frame.size))
    return panel
}

@MainActor
func makeFloatingPanel(frame: CGRect) -> DockPanel {
    let panel = DockPanel(
        contentRect: frame,
        styleMask: [.nonactivatingPanel, .borderless],
        backing: .buffered,
        defer: false
    )
    panel.isFloatingPanel = true
    panel.hidesOnDeactivate = false
    panel.level = .screenSaver
    panel.collectionBehavior = spacesBehavior(overFullScreen: true)
    panel.backgroundColor = .clear
    panel.isOpaque = false
    panel.hasShadow = false
    return panel
}

func spacesBehavior(overFullScreen: Bool) -> NSWindow.CollectionBehavior {
    let everySpace: NSWindow.CollectionBehavior = [.canJoinAllSpaces, .stationary]
    return everySpace.union(overFullScreen ? [.canJoinAllApplications, .fullScreenAuxiliary] : .fullScreenNone)
}

public func activeGlassAppearanceIsAvailable() -> Bool {
    NSPanel.instancesRespond(to: #selector(DockPanel._hasActiveAppearance))
        && NSPanel.instancesRespond(to: #selector(DockPanel._hasActiveAppearanceIgnoringKeyFocus))
}

public func warnIfActiveGlassUnavailable(isAvailable: Bool, log: (String) -> Void) {
    guard !isAvailable else { return }
    log("deckmate-dock: this macOS no longer offers panels an active appearance; the glass will look flat")
}
