import AppKit
import DockCore
import Testing

private func still(_ point: CGPoint, since before: CGRect, _ dock: Dock) throws -> CGPoint {
    let now = try #require(dock.recorder.shelf.last ?? nil)
    return CGPoint(x: point.x + before.minX - now.minX, y: point.y + before.minY - now.minY)
}

@Test func aClickOpensThePressedSession() throws {
    let sessions = try threeSessionsThirdNeedingPermission()
    let dock = Dock(sessions)
    let before = try #require(dock.restingFrame)
    let press = tileCentre(1, count: 3)
    dock.controller.tilePressed(at: press)

    dock.apply([try desktopSession("new")] + sessions)
    let mouse = try still(press, since: before, dock)
    try #require(mouse != press && tileRect(1, count: 4).contains(mouse))
    let moved = CGPoint(x: mouse.x + 1, y: mouse.y)
    dock.controller.tileDragged(to: moved)
    #expect(dock.controller.sessionMenu(at: moved) != nil, "the tiny movement started a drag")
    dock.controller.tileReleased(at: moved)
    #expect(dock.recorder.opened == [try #require(sessions[1].open)])
}

@Test func aClickOnTheMinimizedDockOpensThePressedSession() throws {
    let sessions = [try desktopSession("a", status: "done"), try desktopSession("b", status: "idle")]
    let dock = Dock(sessions)
    dock.controller.toggleMinimized()
    let press = tileCentre(0, count: 1)
    dock.controller.tilePressed(at: press)
    dock.controller.tileReleased(at: CGPoint(x: press.x + 5, y: press.y))
    #expect(dock.recorder.opened.isEmpty)

    dock.controller.tilePressed(at: press)
    dock.apply([sessions[0], try desktopSession("b", status: "permission")])
    dock.controller.tileReleased(at: press)
    #expect(dock.recorder.opened == [try #require(sessions[0].open)])
}

@Test func aPressOnNoSessionOpensNothing() throws {
    let sessions = [try desktopSession("a")]
    let dock = Dock(sessions)
    let before = try #require(dock.restingFrame)
    let press = CGPoint(x: tileRect(0, count: 1).midX, y: 1)
    dock.controller.tilePressed(at: press)
    dock.apply(sessions + [try desktopSession("b")])
    let mouse = try still(press, since: before, dock)
    try #require(dock.controller.sessionMenu(at: mouse) != nil, "no character came under the mouse")
    dock.controller.tileReleased(at: mouse)
    #expect(dock.recorder.opened.isEmpty)
}

@Test func pressingTheMinimizeButtonStillMinimizes() throws {
    let dock = Dock(try threeShelfSessions())
    let button = inStrip(stripLayout().minimize, count: 3)
    dock.click(at: button.centre)
    #expect(dock.controller.isMinimized)
    #expect(dock.recorder.opened.isEmpty)
}

@Test func aDragAfterANewBoardKeepsTheGrabPoint() throws {
    let sessions = try threeSessionsThirdNeedingPermission()
    let dock = Dock(sessions)
    let before = try #require(dock.restingFrame)
    let centre = tileCentre(1, count: 3)
    let press = CGPoint(x: centre.x, y: centre.y + 10)
    dock.controller.tilePressed(at: press)
    dock.apply([try desktopSession("new")] + sessions)
    var mouse = try still(press, since: before, dock)
    mouse.y -= 20
    dock.controller.tileDragged(to: mouse)

    let sprite = try dock.sprite("b")
    #expect(sprite.frame.minY == mouse.y - 10 - 32 + rowLayout().sprite.minY)
}

@Test func aDragShowsItsCharactersPreviewUntilTheTileLeavesTheBoard() throws {
    let sessions = try threeShelfSessions()
    let dock = Dock(sessions)
    dock.controller.tilePressed(at: tileCentre(2, count: 3))
    dock.controller.tileDragged(to: CGPoint(x: -200, y: 50))
    let request = try #require(dock.recorder.previews.last)
    let preview = try #require(request)
    #expect(preview.image != nil)

    dock.apply(Array(sessions.prefix(2)))

    #expect(dock.recorder.previews.last == .some(nil))
}

@Test func aDragOffTheShelfDismissesTheSessionAsGrabbed() throws {
    let dock = Dock([try boardSession(id: "a", changedAt: 1)])
    var dismissed: [Double?] = []
    dock.controller.onDismiss = { _, changedAt in
        dismissed.append(changedAt)
        return true
    }
    let offShelf = CGPoint(x: -50, y: 50)
    dock.controller.tilePressed(at: tileCentre(0, count: 1))
    dock.controller.tileDragged(to: offShelf)
    dock.apply([try boardSession(id: "a", changedAt: 2)])
    dock.controller.tileReleased(at: offShelf)
    #expect(dismissed == [1])
}

@Test func aGroupDragEndsWhenItsDividerLeavesTheBoard() throws {
    let sessions = try [("a", "one"), ("b", "two")].map { try boardSession(id: $0, group: $1) }
    let dock = Dock(sessions)
    let first = try dock.centre(of: .divider(group: "one"))
    let second = try dock.centre(of: .divider(group: "two"))
    dock.controller.tilePressed(at: second)
    dock.controller.tileDragged(to: first)

    dock.apply([sessions[0]])
    dock.apply(sessions)
    dock.controller.tileReleased(at: first)

    #expect(dock.recorder.savedMemories.isEmpty)
}
