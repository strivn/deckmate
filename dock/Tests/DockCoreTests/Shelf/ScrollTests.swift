import AppKit
import DockCore
import Testing

private let low = Display(id: "low", visibleFrame: CGRect(x: 0, y: 50, width: 1000, height: 500))

private func tallDock(displays: [Display] = [low]) throws -> Dock {
    Dock(try (0..<20).map { try desktopSession("s\($0)") }, displays: { displays })
}

private func drawn(_ dock: Dock, _ id: String) throws -> (sprite: CGRect, clipped: CGRect?) {
    let host = try dock.host
    return (try dock.shelfLayer.convert(try dock.sprite(id).frame, from: host), host.masksToBounds ? host.frame : nil)
}

@Test func aTallShelfEndsAtTheScreenAndScrollsToItsEnd() throws {
    let dock = try tallDock()
    #expect(dock.restingFrame == CGRect(x: 928, y: 50, width: 72, height: 500))
    #expect(try dock.centre(of: "s0").y == 500 - 4 - 20 - 32)

    dock.controller.scroll(by: 10_000)
    #expect(try dock.centre(of: "s19").y == 4 + 32)
    dock.controller.scroll(by: -10_000)
    #expect(try dock.centre(of: "s0").y == 500 - 4 - 20 - 32)
    #expect(try drawn(dock, "s0").clipped == CGRect(x: 0, y: 4, width: 72, height: 472))
}

@Test func everythingFindsTheScrolledCharacter() throws {
    let dock = try tallDock()
    dock.controller.scroll(by: 330)
    let place = try dock.centre(of: "s7")
    #expect(try drawn(dock, "s7").sprite == rowLayout().sprite.offsetBy(dx: place.x - 32, dy: place.y - 32))

    dock.click(at: place)
    #expect(dock.recorder.opened == [try #require(dock.sessions[7].open)])
    #expect(dock.controller.sessionMenu(at: place)?.items.first?.title == "s7 label")
    dock.controller.pointerMoved(to: place)
    #expect(dock.lastLabel??.text == "s7 label")
    #expect(dock.lastLabel??.tileFrame == CGRect(x: 932, y: 50 + place.y - 32, width: 64, height: 64))
    let tile = try #require(dock.controller.accessibleTiles().first { $0.id == "s7" })
    #expect(tile.frame == CGRect(x: 4, y: place.y - 32, width: 64, height: 64))

    dock.controller.scroll(by: 66)
    #expect(dock.lastLabel??.text == "s8 label")
}

@Test func aCharacterBehindTheStripIsOutOfReach() throws {
    let dock = try tallDock()
    dock.controller.scroll(by: 30)
    let strip = CGPoint(x: 4 + 42, y: 500 - 4 - 10)
    let first = try #require(dock.controller.shelfRowFrames.first)
    try #require(first.frame.contains(strip))
    dock.click(at: strip)
    #expect(dock.recorder.opened.isEmpty)
    #expect(dock.controller.sessionMenu(at: strip) == nil)
    dock.controller.pointerMoved(to: strip)
    #expect(dock.recorder.labels.isEmpty)
}

@Test func aDragOnAScrolledShelfDropsWhereItIsLetGo() throws {
    let dock = try tallDock()
    dock.controller.scroll(by: 330)
    let (from, to) = (try dock.centre(of: "s6"), try dock.centre(of: "s9"))
    dock.controller.tilePressed(at: from)
    dock.controller.tileDragged(to: to)
    #expect(try drawn(dock, "s6").sprite.midY == to.y - 32 + rowLayout().sprite.midY)
    #expect(try drawn(dock, "s7").sprite.midY == from.y - 32 + rowLayout().sprite.midY)
    dock.controller.tileReleased(at: to)
    #expect(dock.controller.shelfOrder[5...9] == ["s5", "s7", "s8", "s9", "s6"])
    #expect(try dock.centre(of: "s6") == to)
}

@Test func aDragPastTheRowsInSightStopsAtTheirEdge() throws {
    let edges = [(CGPoint(x: 36, y: 498), 500 - 4 - 20 - 32), (CGPoint(x: 36, y: 1), 4 + 32)] as [(CGPoint, CGFloat)]
    for (pointer, middle) in edges {
        let dock = try tallDock()
        dock.controller.scroll(by: 330)
        dock.controller.tilePressed(at: try dock.centre(of: "s7"))
        dock.controller.tileDragged(to: pointer)
        #expect(try drawn(dock, "s7").sprite.midY == middle - 32 + rowLayout().sprite.midY)
        let inSight = dock.controller.shelfRowFrames.filter { $0.frame.minY < 476 && $0.frame.maxY > 4 }.map(\.row)
        dock.controller.tileReleased(at: pointer)
        let slot = try #require(dock.controller.shelfOrder.firstIndex(of: "s7"))
        #expect(slot != 7)
        #expect(inSight.contains(.tile(id: "s\(slot)", child: false)))
    }
}

@Test func voiceOverStaysOnTheShelf() throws {
    let dock = try tallDock()
    dock.controller.scroll(by: 330)
    let frames = dock.controller.accessibleTiles().map(\.frame)
    #expect(frames.count == dock.sessions.count)
    #expect(frames.first?.maxY == CGFloat(476))
    #expect(frames.last?.minY == CGFloat(4))
}

@Test func aShelfThatFitsDoesNotScroll() throws {
    let dock = try tallDock()
    dock.controller.scroll(by: 10_000)
    dock.controller.toggleMinimized()
    #expect(dock.recorder.shelf.last == minimizedShelf(from: try #require(dock.restingFrame)))
    dock.controller.toggleMinimized()
    #expect(try dock.centre(of: "s0").y == 500 - 4 - 20 - 32)

    dock.controller.scroll(by: 10_000)
    dock.apply(Array(dock.sessions.prefix(3)))
    dock.controller.scroll(by: 20)
    #expect(try dock.centre(of: "s0") == tileCentre(0, count: 3))
    #expect(try drawn(dock, "s0").clipped == nil)
}

@Test func aTallShelfGrowsOnAHigherDisplay() throws {
    let high = Display(id: "high", visibleFrame: CGRect(x: 1000, y: 0, width: 1000, height: 900))
    let dock = try tallDock(displays: [low, high])
    try #require(dock.controller.gripPressed(at: CGPoint(x: 20, y: 500 - 4 - 10)))
    dock.controller.gripDragged(by: CGVector(dx: 500, dy: 0))
    dock.controller.gripReleased()
    #expect(dock.recorder.shelf.last??.height == 900)
    #expect(dock.recorder.savedPlaces.last?.display == "high")
}

@Test(arguments: [(CGScrollEventUnit.pixel, 25), (.line, 30)] as [(CGScrollEventUnit, CGFloat)])
func scrollingDownMovesTheRowsUp(unit: CGScrollEventUnit, points: CGFloat) throws {
    let shelf = ShelfView(frame: CGRect(x: 0, y: 0, width: 72, height: 500))
    var scrolled: [CGFloat] = []
    shelf.onScroll = { scrolled.append($0) }
    let event = try #require(CGEvent(
        scrollWheelEvent2Source: nil, units: unit, wheelCount: 1, wheel1: unit == .line ? -3 : -25, wheel2: 0, wheel3: 0))
    shelf.scrollWheel(with: try #require(NSEvent(cgEvent: event)))
    #expect(scrolled == [points])
}
