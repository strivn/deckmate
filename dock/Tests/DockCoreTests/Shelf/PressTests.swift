import AppKit
import DockCore
import Testing

private func opacities(_ dock: Dock) throws -> [String: Set<Float>] {
    try dock.bySession(\.opacity)
}

private let pressed: Set<Float> = [DockController.pressedOpacity]

@Test func pressedTileDimsUntilRelease() throws {
    let dock = Dock(try threeShelfSessions())
    #expect(DockController.pressedOpacity != DockController.offShelfOpacity)
    dock.controller.tilePressed(at: tileCentre(1, count: 3))
    #expect(try opacities(dock) == ["a": [1], "b": pressed, "c": [1]])

    dock.apply(dock.sessions + [try desktopSession("d")])
    #expect(try opacities(dock) == ["a": [1], "b": pressed, "c": [1], "d": [1]])

    dock.controller.tileReleased(at: tileCentre(1, count: 4))
    #expect(try opacities(dock).values.allSatisfy { $0 == [1] })
}

@Test func pressEndsWithADragAndWorksMinimized() throws {
    let dock = Dock(try threeSessionsThirdNeedingPermission())
    let centre = tileCentre(1, count: 3)
    dock.controller.tilePressed(at: centre)
    dock.controller.tileDragged(to: CGPoint(x: centre.x, y: centre.y + 10))
    #expect(try opacities(dock)["b"] == [1])
    dock.controller.tileReleased(at: centre)

    dock.controller.toggleMinimized()
    dock.controller.tilePressed(at: tileCentre(0, count: 1))
    #expect(try opacities(dock) == ["c": pressed])
    dock.controller.tileDragged(to: CGPoint(x: 200, y: 200))
    #expect(try opacities(dock) == ["c": [1]])
    dock.controller.tileReleased(at: CGPoint(x: 200, y: 200))

    dock.controller.tilePressed(at: tileCentre(0, count: 1))
    dock.controller.toggleHidden()
    dock.controller.toggleHidden()
    #expect(try opacities(dock) == ["c": [1]])
}
