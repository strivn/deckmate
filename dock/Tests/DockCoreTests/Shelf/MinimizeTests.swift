import AppKit
import DockCore
import Foundation
import Testing

private func minimizedThreeSessionDock() throws -> Dock {
    let dock = Dock(try threeSessionsThirdNeedingPermission())
    let full = shelfFrame(visibleFrame: mainVisibleFrame, shelfSize: shelfSize(sessionCount: 3))
    try #require(dock.recorder.shelf == [full], "shelf requests \(dock.recorder.shelf)")
    dock.controller.toggleMinimized()
    try #require(dock.controller.isMinimized)
    return dock
}

@Test func aMissingChangedAtLosesATie() throws {
    let unknown = try boardSession(id: "unknown", status: "done", changedAt: nil)
    let known = try boardSession(id: "known", status: "done", changedAt: 100)

    #expect(mostUrgent([unknown, known])?.id == "known", "board order unknown, known")
    #expect(mostUrgent([known, unknown])?.id == "known", "board order known, unknown")
}

@Test func noSessionsHaveNoMostUrgent() {
    #expect(mostUrgent([]) == nil)
}

@Test func hoveringTheShownTileWhileMinimizedLabelsIt() throws {
    let dock = try minimizedThreeSessionDock()
    let full = shelfFrame(visibleFrame: mainVisibleFrame, shelfSize: shelfSize(sessionCount: 3))
    let minimized = minimizedShelf(from: full)
    let tileY = tileRect(0, count: 1).minY

    dock.controller.pointerMoved(to: CGPoint(x: 36, y: tileY + 32))

    let expected = LabelRequest(
        text: dock.sessions[2].label, status: "Needs permission · 5 min",
        tileFrame: CGRect(x: minimized.minX + 4, y: minimized.minY + tileY, width: 64, height: 64))
    #expect(dock.lastLabel == .some(expected), "label requests \(dock.recorder.labels)")
}

@Test func clickingTheShownTileWhileMinimizedOpensIt() throws {
    let dock = try minimizedThreeSessionDock()
    let expected = try #require(dock.sessions[2].open)

    let tile = CGPoint(x: 36, y: tileRect(0, count: 1).minY + 32)
    dock.click(at: tile)

    #expect(dock.recorder.opened == [expected], "opened \(dock.recorder.opened), expected only \(expected)")
}

private func badge(_ dock: Dock) throws -> (text: String?, colour: NSColor) {
    let badge = try #require(try dock.host.sublayers?.first { $0.name == "badge" } as? CATextLayer)
    let colour = try #require(badge.backgroundColor.flatMap(NSColor.init(cgColor:))?.usingColorSpace(.sRGB))
    return (badge.isHidden ? nil : badge.string as? String, colour)
}

@Test(arguments: ["question", "permission", "plan-question", "plan-permission"])
func theMinimizedDockShowsThatAnotherSessionWaits(status: String) throws {
    let dock = try minimizedThreeSessionDock()
    let quiet = try badge(dock)
    #expect(quiet.text == "+2")
    #expect(quiet.colour.redComponent == 0)

    dock.apply([try desktopSession("a", status: status)] + dock.sessions.dropFirst())
    let waiting = try badge(dock)
    #expect(waiting.text == "+2 !")
    #expect(waiting.colour.redComponent > 0.7 && waiting.colour.greenComponent < 0.2, "\(waiting.colour)")
    let hidden = "and 2 more sessions, 1 waiting for you"
    #expect(dock.controller.accessibleTiles().map(\.label).first?.hasSuffix(hidden) == true)

    dock.apply([try desktopSession("a"), try desktopSession("c", status: "permission")])
    #expect(try badge(dock).text == "+1")
    #expect(try badge(dock).colour.redComponent == 0)
    #expect(dock.controller.accessibleTiles().map(\.label) == ["c label, Needs permission, and 1 more session"])
    dock.controller.toggleMinimized()
    #expect(try badge(dock).text == nil)
}

@Test func theShortNameShowsOnlyUnderItsGroup() throws {
    let session = { (group: String?) in
        try boardSession(id: "a", label: "deckmate \u{b7} 3f", group: group, short: "3f")
    }
    let dock = Dock([try session("deckmate")])
    #expect(try caption(dock, "a") == "3f")
    #expect(dock.controller.accessibleTiles().first?.label.hasPrefix("deckmate \u{b7} 3f") == true)
    dock.controller.pointerMoved(to: tileCentre(0, count: 1))
    #expect(dock.lastLabel??.text == "deckmate \u{b7} 3f")

    dock.controller.toggleMinimized()
    #expect(try caption(dock, "a") == "deckmate \u{b7} 3f")
    dock.controller.toggleMinimized()
    dock.apply([try session(nil)])
    #expect(try caption(dock, "a") == "deckmate \u{b7} 3f")
    dock.apply([try boardSession(id: "a", label: "My chat", group: "deckmate")])
    #expect(try caption(dock, "a") == "My chat")
}

private func caption(_ dock: Dock, _ id: String) throws -> String? {
    let caption = try #require(allLayers(try dock.shelfLayer).first { $0.name == "caption:\(id)" })
    return allLayers(caption).lazy.compactMap { $0 as? CATextLayer }.first?.string as? String
}
