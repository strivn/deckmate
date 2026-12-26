import AppKit
import DockCore
import Foundation
import Testing

private func drag(_ dock: Dock, _ row: ShelfRow, onto: ShelfRow) throws {
    dock.drag(from: try dock.centre(of: row), to: try dock.centre(of: onto))
}

private func tile(_ id: String) -> ShelfRow { .tile(id: id, child: false) }

@Test func aRestartedDockKeepsItsOrderAndStaysMinimized() throws {
    let sessions = try [("a", "one"), ("b", "one"), ("c", "two")].map { try boardSession(id: $0, group: $1) }
    let before = Dock(sessions)
    try #require(before.controller.shelfRowFrames.map(\.row).first == .divider(group: "one"))
    #expect(before.recorder.savedMemories.isEmpty)

    try drag(before, tile("b"), onto: tile("a"))
    try drag(before, .divider(group: "two"), onto: .divider(group: "one"))
    before.controller.toggleMinimized()
    let saved = before.recorder.savedMemories
    #expect(saved.map(\.minimized) == [false, false, true])
    #expect(saved.map(\.groups) == [[], ["two", "one"], ["two", "one"]])

    let after = Dock([], memory: try #require(saved.last))
    after.apply([sessions[0]])
    after.apply(sessions)
    #expect(after.controller.isMinimized)
    after.controller.toggleMinimized()
    #expect(after.controller.shelfRowFrames.map(\.row) == [
        .divider(group: "two"), tile("c"), .divider(group: "one"), tile("b"), tile("a"),
    ])
}

@Test func aNewSessionJoinsBelowTheRememberedOnes() throws {
    let (a, b, c) = (try desktopSession("a"), try desktopSession("b"), try desktopSession("c"))
    let dragged = Dock([c, a, b], memory: ShelfMemory(sessions: ["b", "a"]))
    #expect(dragged.controller.shelfOrder == ["b", "a", "c"])
    dragged.apply([a, b, try desktopSession("d"), c])
    #expect(dragged.controller.shelfOrder == ["b", "a", "c", "d"])

    let untouched = Dock([c, a, b])
    untouched.apply([a, b, c])
    #expect(untouched.controller.shelfOrder == ["a", "b", "c"])
}

@Test func aDragKeepsThePlacesOfWhatIsAway() throws {
    let sessions = try [("a", "one"), ("b", "one"), ("c", "one"), ("d", "two"), ("e", "three")].map {
        try boardSession(id: $0, group: $1)
    }
    let memory = ShelfMemory(sessions: ["c", "b", "a", "d", "e"], groups: ["three", "one", "two"])
    let dock = Dock([sessions[0], sessions[1], sessions[3]], memory: memory)
    try drag(dock, tile("a"), onto: tile("b"))
    try drag(dock, .divider(group: "two"), onto: .divider(group: "one"))
    #expect(dock.recorder.savedMemories.last?.sessions == ["c", "a", "b", "d", "e"])
    #expect(dock.recorder.savedMemories.last?.groups == ["three", "two", "one"])

    dock.apply(sessions)
    #expect(dock.controller.shelfRowFrames.map(\.row) == [
        .divider(group: "three"), tile("e"), .divider(group: "two"), tile("d"),
        .divider(group: "one"), tile("c"), tile("a"), tile("b"),
    ])
}

@Test func theRememberedOrderHasALimit() throws {
    let limit = DockController.rememberedSessions
    let known = ["a", "b"] + (0..<limit).map { "old\($0)" }
    let dock = Dock([try desktopSession("a"), try desktopSession("b")], memory: ShelfMemory(sessions: known))
    try drag(dock, tile("b"), onto: tile("a"))
    let kept = try #require(dock.recorder.savedMemories.last?.sessions)
    #expect(kept == ["b", "a"] + (2..<limit).map { "old\($0)" })
}

@Test func onlyAChangeIsSaved() throws {
    let dock = Dock(try ["a", "codex-b"].map { try boardSession(id: $0, group: "one") })
    try drag(dock, tile("a"), onto: tile("codex-b"))
    try drag(dock, tile("a"), onto: tile("a"))
    dock.controller.toggleHidden()
    #expect(dock.recorder.savedMemories.isEmpty)
}

@Test func shelfMemoryLoadsBack() {
    let defaults = MemoryDefaults()
    saveDockPlace(DockPlace(display: "B", across: 0.4, down: 0.3), to: defaults)
    #expect(loadShelfMemory(from: defaults) == ShelfMemory())

    let memory = ShelfMemory(minimized: true, sessions: ["b", "a"], groups: ["two"], overFullScreen: false)
    saveShelfMemory(memory, to: defaults)
    #expect(loadShelfMemory(from: defaults) == memory)
    #expect(loadDockPlace(from: defaults) == DockPlace(display: "B", across: 0.4, down: 0.3))

    defaults.set(Data("{}".utf8), forKey: shelfMemoryKey)
    #expect(loadShelfMemory(from: defaults) == ShelfMemory())
}
