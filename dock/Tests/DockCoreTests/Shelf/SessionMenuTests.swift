import AppKit
import DockCore
import Testing

@Test func noSessionMenuWhileATileIsDragged() throws {
    let dock = Dock(try threeShelfSessions())
    let press = tileCentre(2, count: 3)
    try #require(dock.controller.sessionMenu(at: press) != nil, "no menu before the drag")
    dock.controller.tilePressed(at: press)
    for step in 1...3 { dock.controller.tileDragged(to: CGPoint(x: press.x, y: press.y + CGFloat(step * 10))) }
    let pointer = CGPoint(x: press.x, y: press.y + 30)
    #expect(dock.controller.sessionMenu(at: pointer) == nil, "a menu was built mid-drag")
    #expect(dock.controller.sessionMenu(at: press) == nil, "a menu was built mid-drag at the pressed tile")
}

@Test func sessionMenuSaysWhyItCannotOpen() throws {
    let dock = Dock([try boardSession(id: "a"), try desktopSession("b")])
    let items = try (0..<2).map { index in
        let menu = try #require(dock.controller.sessionMenu(at: tileCentre(index, count: 2)))
        return try #require(menu.items.first { $0.title.hasPrefix("Open") })
    }
    #expect(items.map(\.title) == ["Open (terminal app not known)", "Open"])
    #expect(items.map(\.isEnabled) == [false, true])
}

@Test(arguments: [
    ("working", "Working"), ("planning", "Planning"), ("permission", "Needs permission"),
    ("question", "Asks a question"), ("plan-question", "Asks a question while planning"),
    ("plan-permission", "Needs permission while planning"),
    ("done", "Done"), ("error", "Error"), ("idle", "Idle"),
])
func aStatusReadsInPlainWords(status: String, words: String) {
    #expect(statusWords(status) == words, "\(status) reads \"\(statusWords(status))\"")
}
