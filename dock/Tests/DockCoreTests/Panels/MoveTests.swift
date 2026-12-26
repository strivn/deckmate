import AppKit
import DockCore
import Foundation
import Testing

private func threeSessionDock() throws -> Dock {
    let dock = Dock(try threeShelfSessions())
    try #require(dock.recorder.shelf.count == 1, "shelf requests \(dock.recorder.shelf)")
    return dock
}

@Test(arguments: [
    (CGRect(x: 0, y: 0, width: 1728, height: 1080), 0.25, 0.75),
    (CGRect(x: 0, y: 70, width: 1728, height: 1010), 0.25, 0.75),
    (CGRect(x: 1728, y: 0, width: 2560, height: 1415), 0.4, 0.3),
    (CGRect(x: -1440, y: -900, width: 1440, height: 875), 0.5, 0.5),
] as [(CGRect, CGFloat, CGFloat)])
func aPlacePutsTheShelfsTopLeftCorner(visible: CGRect, across: CGFloat, down: CGFloat) {
    let size = CGSize(width: 72, height: 224)
    let place = DockPlace(display: "any", across: across, down: down)

    let frame = shelfFrame(visibleFrame: visible, shelfSize: size, place: place)
    let shorter = shelfFrame(visibleFrame: visible, shelfSize: CGSize(width: 72, height: 92), place: place)

    #expect(frame.minX == visible.minX + (across * visible.width).rounded(), "frame \(frame)")
    #expect(frame.maxY == visible.maxY - (down * visible.height).rounded(), "frame \(frame)")
    #expect(frame.size == size, "frame \(frame)")
    #expect(shorter.maxY == frame.maxY, "the 92-point shelf's top \(shorter.maxY), the 224-point shelf's \(frame.maxY)")
}

@Test func placesAtTheEndsKeepTheShelfOnScreen() {
    let visible = CGRect(x: 0, y: 70, width: 1728, height: 1010)
    let size = CGSize(width: 72, height: 224)
    func frame(_ across: CGFloat, _ down: CGFloat) -> CGRect {
        shelfFrame(visibleFrame: visible, shelfSize: size, place: DockPlace(display: "any", across: across, down: down))
    }

    #expect(frame(0.5, 1).minY == visible.minY, "down 1 gives \(frame(0.5, 1))")
    #expect(frame(0.5, 0).maxY == visible.maxY, "down 0 gives \(frame(0.5, 0))")
    #expect(frame(0, 0.5).minX == visible.minX, "across 0 gives \(frame(0, 0.5))")
    #expect(frame(1, 0.5).maxX == visible.maxX, "across 1 gives \(frame(1, 0.5))")
    for (across, down) in [(-0.2, -0.2), (1.2, 1.2), (0, 1), (1, 0)] as [(CGFloat, CGFloat)] {
        let placed = frame(across, down)
        #expect(visible.contains(placed), "across \(across), down \(down) gives \(placed)")
        #expect(placed.size == size, "frame \(placed)")
    }
}

@Test(arguments: [
    CGRect(x: 1656, y: 445, width: 72, height: 260),
    CGRect(x: 0, y: 70, width: 72, height: 92),
    CGRect(x: 913, y: 301, width: 72, height: 224),
])
func aPlaceRoundTrips(frame: CGRect) {
    let display = Display(id: "A", visibleFrame: CGRect(x: 0, y: 70, width: 1728, height: 1010))

    let place = dockPlace(of: frame, on: display)

    #expect(place.display == "A", "place \(place)")
    #expect(shelfFrame(visibleFrame: display.visibleFrame, shelfSize: frame.size, place: place) == frame, "place \(place)")
}

@Test func aPlaceFindsItsDisplayOrTheMainOne() {
    let a = Display(id: "A", visibleFrame: CGRect(x: 0, y: 0, width: 1728, height: 1080))
    let b = Display(id: "B", visibleFrame: CGRect(x: 1728, y: 0, width: 2560, height: 1415))
    let onB = DockPlace(display: "B", across: 0.5, down: 0.5)

    #expect(placementDisplay(for: onB, among: [a, b]) == b)
    #expect(placementDisplay(for: onB, among: [a]) == a)
    #expect(placementDisplay(for: nil, among: [a, b]) == a)
    #expect(placementDisplay(for: onB, among: []) == nil)
}

@Test func nothingSavedIsNoPlace() {
    let defaults = MemoryDefaults()

    #expect(loadDockPlace(from: defaults) == nil)
    #expect(defaults.object(forKey: dockPlaceKey) == nil)
}

@Test func aDamagedSavedPlaceIsNoPlace() {
    let defaults = MemoryDefaults()
    defaults.set(Data(#"{"display": "B"}"#.utf8), forKey: dockPlaceKey)

    #expect(loadDockPlace(from: defaults) == nil)
}

@Test func pressingTheGripTakesAShownLabelAway() throws {
    let dock = try threeSessionDock()
    dock.controller.pointerMoved(to: tileCentre(1, count: 3))
    try #require(dock.lastLabel != nil && dock.lastLabel! != nil, "label requests \(dock.recorder.labels)")

    let pressed = dock.controller.gripPressed(at: gripCentre(count: 3))

    #expect(pressed, "a press on the grip did not start a drag")
    #expect(dock.lastLabel == .some(nil), "label requests \(dock.recorder.labels)")
}

@Test func theLabelWorksAgainAfterTheGripIsLetGo() throws {
    let dock = try threeSessionDock()
    try #require(dock.controller.gripPressed(at: gripCentre(count: 3)), "a press on the grip did not start a drag")
    dock.controller.gripDragged(by: CGVector(dx: 0, dy: -200))
    dock.controller.gripReleased()

    dock.controller.pointerMoved(to: tileCentre(1, count: 3))

    let moved = try #require(dock.restingFrame).offsetBy(dx: 0, dy: -200)
    let expected = LabelRequest(
        text: dock.sessions[1].label, status: "Idle · 5 min",
        tileFrame: CGRect(x: moved.minX + 4, y: moved.minY + tileRect(1, count: 3).minY, width: 64, height: 64))
    #expect(dock.lastLabel == .some(expected), "label requests \(dock.recorder.labels), wanted \(expected)")
}
