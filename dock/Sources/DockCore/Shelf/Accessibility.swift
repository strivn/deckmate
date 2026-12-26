import AppKit

public struct AccessibleTile {
    public let id: String
    public let label: String
    public let frame: CGRect
    public let open: (@MainActor () -> Void)?
    public let dismiss: (@MainActor () -> Bool)?
}

extension DockController {
    public func accessibleTiles() -> [AccessibleTile] {
        guard !isHidden else { return [] }
        let rest = isMinimized ? hiddenWords(hidden(shelved, showing: plan.shown)) : ""
        return zip(plan.shown, plan.tiles.map(\.frame)).map { session, tile in
            var frame = tile
            frame.origin.y = min(max(tile.minY, rowsArea.minY), rowsArea.maxY - tile.height)
            var open: (@MainActor () -> Void)?
            if let target = session.open { open = { [weak self] in self?.open(target) } }
            var dismiss: (@MainActor () -> Bool)?
            if !isStale { dismiss = { [weak self] in self?.dismiss(session) ?? false } }
            return AccessibleTile(
                id: session.id, label: "\(session.label), \(statusWords(session.status))\(rest)", frame: frame, open: open,
                dismiss: dismiss)
        }
    }
}

private func hiddenWords(_ hidden: [BoardSession]) -> String {
    guard !hidden.isEmpty else { return "" }
    let waiting = hidden.count { waitsForUser($0.status) }
    return ", and \(hidden.count) more \(hidden.count == 1 ? "session" : "sessions")"
        + (waiting > 0 ? ", \(waiting) waiting for you" : "")
}

@MainActor
final class TileElement: NSAccessibilityElement {
    // Safe: AppKit presses on the main thread, though its types do not say so.
    private nonisolated(unsafe) var tile: AccessibleTile?

    func show(_ tile: AccessibleTile, on shelf: ShelfView) {
        self.tile = tile
        setAccessibilityParent(shelf)
        setAccessibilityRole(.button)
        setAccessibilityLabel(tile.label)
        setAccessibilityFrameInParentSpace(tile.frame)
        setAccessibilityEnabled(tile.open != nil)
        setAccessibilityCustomActions(tile.dismiss == nil ? [] : [
            NSAccessibilityCustomAction(name: "Dismiss") { [weak self] in
                MainActor.assumeIsolated { self?.tile?.dismiss?() ?? false }
            }
        ])
    }

    override func accessibilityPerformPress() -> Bool {
        guard let open = tile?.open else { return false }
        MainActor.assumeIsolated { open() }
        return true
    }
}
