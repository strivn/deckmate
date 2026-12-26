import AppKit

public final class ShelfView: NSView {
    public private(set) var backgroundView: NSGlassEffectView?

    public static let glassEdgeRoom: CGFloat = 1

    public static let glassVariant = 3

    public private(set) var spriteHostView = NSView()

    public var onPointer: (@MainActor (CGPoint?) -> Void)?

    private var pointerTracking: NSTrackingArea?

    public var onPress: (@MainActor (CGPoint) -> Bool)?
    public var onGripDrag: (@MainActor (CGVector) -> Void)?
    public var onGripRelease: (@MainActor () -> Void)?

    public var onTilePress: (@MainActor (CGPoint) -> Void)?
    public var onTileDrag: (@MainActor (CGPoint) -> Void)?
    public var onTileRelease: (@MainActor (CGPoint) -> Void)?

    public var onContextMenu: (@MainActor (CGPoint) -> NSMenu?)?

    public var onScroll: (@MainActor (CGFloat) -> Void)?

    public var accessibleTiles: (@MainActor () -> [AccessibleTile])?

    private var tileElements: [String: TileElement] = [:]

    private var isTilePress = false

    private var gripDragStart: CGPoint?

    public override func resizeSubviews(withOldSize oldSize: NSSize) {
        super.resizeSubviews(withOldSize: oldSize)
        placeGlass()
    }

    private func placeGlass() {
        guard let glass = backgroundView, let content = glass.contentView else { return }
        let host = spriteHostView
        let length = bounds.height - 2 * Self.glassEdgeRoom
        glass.frameCenterRotation = 0
        glass.frame = CGRect(x: bounds.midX - length / 2, y: bounds.midY - bounds.width / 2, width: length, height: bounds.width)
        glass.frameCenterRotation = 90
        content.frame = glass.bounds
        host.frameCenterRotation = 0
        host.frame = CGRect(x: content.bounds.midX - bounds.width / 2, y: content.bounds.midY - bounds.height / 2,
                            width: bounds.width, height: bounds.height)
        host.frameCenterRotation = -90
    }

    public override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        let glass = makeGlass()
        addSubview(glass, positioned: .below, relativeTo: subviews.first)
        backgroundView = glass
        spriteHostView.wantsLayer = true
        glass.contentView?.addSubview(spriteHostView)
        placeGlass()
        trackPointer()
    }

    private func trackPointer() {
        if let pointerTracking { removeTrackingArea(pointerTracking) }
        let area = NSTrackingArea(
            rect: .zero, options: [.mouseMoved, .mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self, userInfo: nil)
        addTrackingArea(area)
        pointerTracking = area
    }

    public override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackPointer()
    }

    public override func mouseEntered(with event: NSEvent) {
        onPointer?(convert(event.locationInWindow, from: nil))
    }

    public override func mouseMoved(with event: NSEvent) {
        onPointer?(convert(event.locationInWindow, from: nil))
    }

    public override func mouseExited(with event: NSEvent) {
        onPointer?(nil)
    }

    private func makeGlass() -> NSGlassEffectView {
        let glass = NSGlassEffectView()
        glass.cornerRadius = 14
        glass.style = .regular
        glass.tintColor = nil
        // Ask first: setting an unknown key raises an exception Swift cannot catch.
        if glass.responds(to: NSSelectorFromString("set_variant:")) {
            glass.setValue(Self.glassVariant, forKey: "_variant")
        }
        let content = NSView()
        content.wantsLayer = true
        glass.contentView = content
        return glass
    }

    @available(*, unavailable)
    public required init?(coder: NSCoder) {
        fatalError("ShelfView is built in code, not from a nib")
    }

    public override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        true
    }

    public override func mouseDown(with event: NSEvent) {
        gripDragStart = nil
        isTilePress = false
        if event.modifierFlags.contains(.control) {
            showContextMenu(for: event)
            return
        }
        let down = convert(event.locationInWindow, from: nil)
        if onPress?(down) == true {
            gripDragStart = NSEvent.mouseLocation
            return
        }
        isTilePress = true
        onTilePress?(down)
    }

    public override func rightMouseDown(with event: NSEvent) {
        showContextMenu(for: event)
    }

    private func showContextMenu(for event: NSEvent) {
        guard let menu = onContextMenu?(convert(event.locationInWindow, from: nil)) else { return }
        onPointer?(nil)
        NSMenu.popUpContextMenu(menu, with: event, for: self)
    }

    public override func mouseDragged(with event: NSEvent) {
        if let gripDragStart {
            let now = NSEvent.mouseLocation
            onGripDrag?(CGVector(dx: now.x - gripDragStart.x, dy: now.y - gripDragStart.y))
        } else if isTilePress {
            onTileDrag?(convert(event.locationInWindow, from: nil))
        }
    }

    public override func mouseUp(with event: NSEvent) {
        if gripDragStart != nil {
            gripDragStart = nil
            onGripRelease?()
            return
        }
        guard isTilePress else { return }
        isTilePress = false
        onTileRelease?(convert(event.locationInWindow, from: nil))
    }

    public override func scrollWheel(with event: NSEvent) {
        onScroll?(-event.scrollingDeltaY * (event.hasPreciseScrollingDeltas ? 1 : Self.lineScroll))
    }

    private static let lineScroll: CGFloat = 10

    public override func hitTest(_ point: NSPoint) -> NSView? {
        super.hitTest(point) == nil ? nil : self
    }

    func refreshAccessibleTiles() {
        guard !tileElements.isEmpty else { return }
        _ = accessibilityChildren()
        NSAccessibility.post(element: self, notification: .layoutChanged)
    }

    public override func isAccessibilityElement() -> Bool { true }
    public override func accessibilityRole() -> NSAccessibility.Role? { .group }
    public override func accessibilityLabel() -> String? { "deckmate dock" }

    public override func accessibilityChildren() -> [Any]? {
        let tiles = accessibleTiles?() ?? []
        let known = tileElements
        tileElements = [:]
        return tiles.map { tile in
            let element = known[tile.id] ?? TileElement()
            element.show(tile, on: self)
            tileElements[tile.id] = element
            return element
        }
    }
}
