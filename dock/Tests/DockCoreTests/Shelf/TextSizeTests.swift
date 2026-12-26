import AppKit
import DockCore
import Foundation
import Testing

private func groupedSessions() throws -> [BoardSession] {
    let session = { (id: String, group: String, parent: Any) -> [String: Any] in
        ["id": id, "label": id, "surface": "app", "status": "idle", "group": group, "parent": parent,
         "started_at": 1.0, "changed_at": 1.0]
    }
    let board = ["version": 4, "sessions": [
        session("top", "one", NSNull()), session("child", "one", "top"), session("other", "two", NSNull()),
    ]] as [String: Any]
    return try decodeBoard(try JSONSerialization.data(withJSONObject: board)).sessions
}

private func texts(_ layer: CALayer) -> [CATextLayer] {
    allLayers(layer).compactMap { $0 as? CATextLayer }
}

@Test func noTextOnTheShelfIsSmallerThanTenPoints() throws {
    let dock = Dock(try groupedSessions())

    let shelfLayer = try dock.shelfLayer
    for minimized in [false, true] {
        if minimized { dock.controller.toggleMinimized() }
        let found = texts(shelfLayer)
        let words = Set(found.compactMap { $0.string as? String })
        #expect(words.isSuperset(of: minimized ? ["top", "+2"] : ["top", "child", "other", "-", "one", "two"]))
        for text in found where !text.isHidden && text.superlayer?.superlayer?.isHidden != true {
            #expect(text.fontSize >= 10, "\(text.string ?? "")")
            #expect(text.frame.height >= 12, "\(text.string ?? "")")
            if let word = text.string as? String, ["-", "+2"].contains(word) {
                #expect(text.frame.width >= captionTextWidth(word), "\(word)")
            }
        }
    }
}

@Test func aNameTooWideForItsCaptionScrollsAsTwoWholeCopies() throws {
    let dock = Dock(try threeShelfSessions())

    let captions = texts(try dock.shelfLayer)
    let long = captions.filter { $0.string as? String == "Deckmate display UI concepts" }
    #expect(long.count == 2)
    #expect(captions.filter { $0.string as? String == "alpha" }.count == 1)
    for text in long { #expect(text.frame.width >= text.preferredFrameSize().width - 1) }
}

@Test func everyTextIsDrawnAtTheScreensScale() throws {
    let dock = Dock(try groupedSessions())
    let shelfLayer = try dock.shelfLayer
    let scale = dock.panel.backingScaleFactor
    for minimized in [false, true] {
        if minimized { dock.controller.toggleMinimized() }
        #expect(texts(shelfLayer).allSatisfy { $0.contentsScale == scale })
        for text in texts(shelfLayer) { text.contentsScale = scale + 1 }
        NotificationCenter.default.post(name: NSWindow.didChangeBackingPropertiesNotification, object: dock.panel)
        #expect(texts(shelfLayer).allSatisfy { $0.contentsScale == scale })
    }
}

@Test func aChildsDashShowsUntilTheChildLeavesTheBoard() throws {
    let sessions = try groupedSessions()
    let dock = Dock(sessions)
    let shelfLayer = try dock.shelfLayer
    let dashes = { texts(shelfLayer).filter { $0.string as? String == "-" && !$0.isHidden }.count }
    #expect(dashes() == 1)

    dock.apply(sessions.filter { $0.id != "child" })

    #expect(dashes() == 0)
}
