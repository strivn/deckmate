import AppKit
import DockCore
import Testing

private func animations(_ dock: Dock) throws -> Set<String> {
    Set(allLayers(try dock.shelfLayer).flatMap { $0.animationKeys() ?? [] })
}

private func captionTexts(_ dock: Dock, _ id: String) throws -> [CATextLayer] {
    let caption = try #require(allLayers(try dock.host).first { $0.name == "caption:\(id)" })
    return allLayers(caption).compactMap { $0 as? CATextLayer }
}

private func setReduceMotion(_ on: Bool, _ dock: Dock) {
    dock.reducesMotion = on
    NSWorkspace.shared.notificationCenter.post(
        name: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil)
}

@Test func reduceMotionHoldsTheShelfStill() throws {
    let dock = Dock(try threeShelfSessions())
    #expect(try animations(dock) == ["frames", "marquee"])
    #expect(try captionTexts(dock, "b").count == 2)

    setReduceMotion(true, dock)
    #expect(try animations(dock) == [])
    let name = try captionTexts(dock, "b")
    #expect(name.count == 1)
    #expect(name.first?.truncationMode == .end)
    #expect(name.first?.frame.width == rowLayout().caption.width)
    let sprites = allLayers(try dock.host).filter { $0.name?.hasPrefix("sprite:") == true }
    #expect(sprites.count == 3 && sprites.allSatisfy { $0.sublayers?.first?.contents != nil })

    setReduceMotion(false, dock)
    #expect(try animations(dock) == ["frames", "marquee"])
}

@Test(arguments: [true, false])
func reduceMotionStopsSliding(reduced: Bool) throws {
    let dock = Dock(try threeShelfSessions())
    setReduceMotion(reduced, dock)
    dock.controller.tilePressed(at: tileCentre(2, count: 3))
    dock.controller.tileDragged(to: tileCentre(0, count: 3))
    #expect(try animations(dock).contains("position") == !reduced)
}

private final class Decoder {
    var runs = true
}

@Test func reduceMotionStopsAPoseThatIsBeingReplaced() throws {
    let decoder = Decoder()
    let dock = Dock(frameQueue: { work, done in if decoder.runs { immediateFrameQueue(work, done) } })
    dock.apply([try desktopSession("a")])
    decoder.runs = false
    dock.apply([try desktopSession("a", status: "done")])
    try #require(try animations(dock) == ["frames"])

    setReduceMotion(true, dock)
    #expect(try animations(dock) == [])
}
