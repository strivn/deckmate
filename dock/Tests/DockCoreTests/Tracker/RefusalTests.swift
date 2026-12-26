import AppKit
import DockCore
import Testing

private func refusals(_ dock: Dock) throws -> [String: Set<String>] {
    try dock.bySession { ($0.animation(forKey: "refused") as? CAKeyframeAnimation)?.keyPath }
}

private let shakes: Set<String> = ["transform.translation.x"]

@Test(arguments: [false, true])
func aClickWithNowhereToOpenIsRefused(reduced: Bool) throws {
    let dock = Dock([try boardSession(id: "a"), try desktopSession("b")])
    dock.reducesMotion = reduced
    for index in [1, 0] {
        #expect(try refusals(dock) == [:])
        dock.click(at: tileCentre(index, count: 2))
    }
    #expect(dock.recorder.opened.count == 1)
    #expect(try refusals(dock) == ["a": reduced ? ["opacity"] : shakes])
}

@Test(arguments: [false, true])
func aDismissWithoutATrackerIsRefused(connected: Bool) throws {
    let dock = Dock(try threeShelfSessions())
    dock.controller.onDismiss = { _, _ in connected }
    dock.drag(from: tileCentre(1, count: 3), to: CGPoint(x: -50, y: 50))
    #expect(try refusals(dock) == (connected ? [:] : ["b": shakes]))
}

@Test func theMenusDismissIsRefusedWithoutATracker() throws {
    let dock = Dock(try threeShelfSessions())
    dock.controller.onDismiss = { _, _ in false }
    let dismissItem = {
        let menu = try #require(dock.controller.sessionMenu(at: tileCentre(2, count: 3)))
        return try #require(menu.items.first { $0.title == "Dismiss" })
    }
    let item = try dismissItem()
    #expect(item.isEnabled)
    _ = item.target?.perform(item.action)
    #expect(try refusals(dock) == ["c": shakes])

    dock.controller.isStale = true
    #expect(try !dismissItem().isEnabled)
}

@Test func showDismissedNeedsATracker() throws {
    let dock = Dock([])
    let dockMenu = DockMenu(dock: dock.controller, dismissedCount: { 2 }, restore: {}, quit: {})
    let restore = try #require(dockMenu.menu.items.first { $0.title == "Show dismissed (2)" })
    #expect(restore.isEnabled)
    dock.controller.isStale = true
    dockMenu.menuNeedsUpdate(dockMenu.menu)
    #expect(!restore.isEnabled)
}

@Test func aDropOutsideItsOwnClusterIsRefused() throws {
    let sessions = try ["a", "b", "codex-c"].map { try boardSession(id: $0, group: "deckmate") }
    let dock = Dock(sessions)
    for (moved, onto, refused) in [("b", "a", false), ("a", "codex-c", true)] {
        dock.drag(from: try dock.centre(of: moved), to: try dock.centre(of: onto))
        #expect(dock.controller.shelfOrder == ["b", "a", "codex-c"])
        #expect(try refusals(dock) == (refused ? [moved: shakes] : [:]))
    }
}
