import AppKit
import DockCore
import Testing

private func sessionItems(_ dockMenu: DockMenu) -> [NSMenuItem] {
    dockMenu.menuNeedsUpdate(dockMenu.menu)
    return Array(dockMenu.menu.items.prefix { !$0.isSeparatorItem })
}

private func makeMenu(_ dock: Dock, dismissed: Int = 0) -> DockMenu {
    DockMenu(dock: dock.controller, dismissedCount: { dismissed }, restore: {}, quit: {})
}

@Test func menuListsAndOpensEverySession() throws {
    let dock = Dock(try threeSessionsThirdNeedingPermission())
    let dockMenu = makeMenu(dock)
    let titles = ["a label: Working", "b label: Idle", "c label: Needs permission"]
    #expect(sessionItems(dockMenu).map(\.title) == titles)

    dock.controller.toggleMinimized()
    dock.controller.toggleHidden()
    #expect(sessionItems(dockMenu).map(\.title) == titles)

    dockMenu.menu.performActionForItem(at: 1)
    #expect(dock.recorder.opened == [try #require(dock.sessions[1].open)])
}

@Test func menuFollowsTheDraggedOrder() throws {
    let dock = Dock(try threeShelfSessions())
    dock.drag(from: tileCentre(2, count: 3), to: tileCentre(0, count: 3))
    #expect(sessionItems(makeMenu(dock)).map(\.title)
        == ["gamma: Working", "alpha: Working", "Deckmate display UI concepts: Idle"])
}

@Test func menuDisablesWhatItCannotOpen() throws {
    let dock = Dock([try boardSession(id: "a"), try desktopSession("b")])
    let dockMenu = makeMenu(dock)
    #expect(sessionItems(dockMenu).map(\.isEnabled) == [false, true])
    #expect(sessionItems(dockMenu).map(\.toolTip) == ["Cannot open: terminal app not known", nil])

    dock.apply([])
    let empty = sessionItems(dockMenu)
    #expect(empty.map(\.title) == ["No sessions running"])
    #expect(empty.map(\.isEnabled) == [false])
    #expect(sessionItems(makeMenu(dock, dismissed: 2)).map(\.title) == ["No sessions shown"])
}

@Test(arguments: [true, false])
func menuBarButtonHasAName(hasIcon: Bool) {
    let button = NSButton()
    button.title = ""
    dressMenuBarButton(button, icon: hasIcon ? NSImage(size: NSSize(width: 18, height: 18)) : nil)
    #expect(button.accessibilityLabel() == "deckmate dock")
    #expect(button.toolTip == "deckmate dock")
    #expect((button.image != nil) == hasIcon)
    #expect(button.title == (hasIcon ? "" : "deckmate"))
}

@Test func theUserCanKeepTheDockOffFullScreenApps() throws {
    let flags: NSWindow.CollectionBehavior = [.fullScreenAuxiliary, .canJoinAllApplications]
    let dock = Dock(try threeShelfSessions())
    let dockMenu = makeMenu(dock)
    let item = try #require(dockMenu.menu.items.first { $0.title == "Show over full-screen apps" })
    #expect(item.state == .on)
    #expect(dock.panel.collectionBehavior.isSuperset(of: flags))

    dockMenu.menu.performActionForItem(at: dockMenu.menu.index(of: item))
    dockMenu.menuNeedsUpdate(dockMenu.menu)
    #expect(item.state == .off)
    #expect(dock.panel.collectionBehavior == [.canJoinAllSpaces, .stationary, .fullScreenNone])

    let after = Dock(try threeShelfSessions(), memory: try #require(dock.recorder.savedMemories.last))
    #expect(!after.controller.isOverFullScreen)
    #expect(after.panel.collectionBehavior.isDisjoint(with: flags))
    after.controller.toggleOverFullScreen()
    #expect(after.panel.collectionBehavior.isSuperset(of: flags))
}

@Test func quitSaysHowToStartTheDockAgain() throws {
    let quit = try #require(makeMenu(Dock([])).menu.items.last)
    #expect(quit.title == "Quit deckmate dock")
    #expect(quit.subtitle?.contains("/deckmate:start dock") == true)
    #expect(quit.toolTip?.contains(".venv/bin/deckmate start dock") == true)
}

@Test func menuHidesShowsMinimizesAndQuits() throws {
    let dock = Dock(try threeShelfSessions())
    var quits = 0
    let dockMenu = DockMenu(dock: dock.controller, dismissedCount: { 0 }, restore: {}, quit: { quits += 1 })
    func choose(_ title: String) throws {
        dockMenu.menuNeedsUpdate(dockMenu.menu)
        let index = dockMenu.menu.indexOfItem(withTitle: title)
        try #require(index >= 0, "no item \(title)")
        dockMenu.menu.performActionForItem(at: index)
    }

    try choose("Hide dock")
    #expect(dock.controller.isHidden)
    try choose("Show dock")
    #expect(!dock.controller.isHidden)
    try choose("Minimize dock")
    #expect(dock.controller.isMinimized)
    try choose("Quit deckmate dock")
    #expect(quits == 1)
}

private final class Asked {
    var count = 0
    var restores = 0
}

@Test func menuBringsDismissedSessionsBack() throws {
    let asked = Asked()
    let dock = Dock(try threeShelfSessions())
    let dockMenu = DockMenu(
        dock: dock.controller, dismissedCount: { asked.count },
        restore: { asked.restores += 1 }, quit: {})
    let menu = dockMenu.menu
    let item = try #require(menu.items.first { $0.title.hasPrefix("Show dismissed") })
    #expect(item.isHidden)

    asked.count = 3
    dockMenu.menuNeedsUpdate(menu)
    #expect(!item.isHidden)
    #expect(item.title == "Show dismissed (3)")

    menu.performActionForItem(at: menu.index(of: item))
    #expect(asked.restores == 1)
    withExtendedLifetime(dock) {}
}
