import AppKit
import DockCore
import Testing

private func shelf(of dock: Dock) throws -> ShelfView {
    let shelf = try dock.shelf
    shelf.accessibleTiles = { dock.controller.accessibleTiles() }
    return shelf
}

private func buttons(_ shelf: ShelfView) throws -> [NSAccessibilityElement] {
    try #require(shelf.accessibilityChildren() as? [NSAccessibilityElement])
}

private func labels(_ shelf: ShelfView) throws -> [String?] {
    try buttons(shelf).map { $0.accessibilityLabel() }
}

@Test func voiceOverReadsEachTile() throws {
    let dock = Dock(try threeSessionsThirdNeedingPermission())
    let shelf = try shelf(of: dock)
    let found = try buttons(shelf)
    #expect(try labels(shelf) == ["a label, Working", "b label, Idle", "c label, Needs permission"])
    #expect(found.allSatisfy { $0.accessibilityRole() == .button })
    let onScreen = (0..<3).map { dock.panel.convertToScreen(shelf.convert(tileRect($0, count: 3), to: nil)) }
    #expect(found.map { $0.accessibilityFrame() } == onScreen)
    let centre = CGPoint(x: onScreen[1].midX, y: onScreen[1].midY)
    let hitsMiddleTile = shelf.accessibilityHitTest(centre) as? NSAccessibilityElement === found[1]
    #expect(hitsMiddleTile)
}

@Test func voiceOverOpensAndDismisses() throws {
    let dock = Dock([
        try boardSession(id: "a", open: desktopLink("local_a"), changedAt: 5), try boardSession(id: "b"),
    ])
    var dismissed: [String] = []
    dock.controller.onDismiss = { id, changedAt in
        dismissed.append("\(id) \(changedAt ?? 0)")
        return true
    }
    let found = try buttons(try shelf(of: dock))
    #expect(found[0].accessibilityPerformPress())
    #expect(!found[1].accessibilityPerformPress())
    #expect(dock.recorder.opened == [try #require(dock.sessions[0].open)])

    let actions = try #require(found[0].accessibilityCustomActions())
    #expect(actions.map(\.name) == ["Dismiss"])
    #expect(actions[0].handler?() == true)
    #expect(dismissed == ["a 5.0"])

    dock.controller.isStale = true
    #expect(found[0].accessibilityCustomActions() == [])
}

@Test func voiceOverFollowsTheShelf() throws {
    let dock = Dock(try threeSessionsThirdNeedingPermission())
    let shelf = try shelf(of: dock)
    dock.controller.toggleMinimized()
    #expect(try labels(shelf) == ["c label, Needs permission, and 2 more sessions"])
    dock.controller.toggleMinimized()

    let first = try buttons(shelf)[0]
    dock.drag(from: tileCentre(2, count: 3), to: tileCentre(0, count: 3))
    #expect(try labels(shelf) == ["c label, Needs permission", "a label, Working", "b label, Idle"])
    let keepsItsButton = try buttons(shelf)[1] === first
    #expect(keepsItsButton)

    dock.apply([try desktopSession("a", status: "done")])
    #expect(try labels(shelf) == ["a label, Done"])

    dock.controller.toggleHidden()
    #expect(try labels(shelf) == [])
}

@Test func aHeldVoiceOverButtonFollowsTheBoard() throws {
    let dock = Dock([try desktopSession("a")])
    let shelf = try shelf(of: dock)
    let held = try buttons(shelf)[0]

    dock.apply([try desktopSession("b"), try desktopSession("a", status: "permission")])
    #expect(held.accessibilityLabel() == "a label, Needs permission")
    #expect(held.accessibilityFrameInParentSpace() == tileRect(1, count: 2))
}
