import AppKit

public typealias ShelfPresenter = @MainActor (_ frame: CGRect?) -> Void

@MainActor
public func presentOnScreen(_ panel: NSPanel) -> ShelfPresenter {
    { frame in
        guard let frame else {
            panel.orderOut(nil)
            return
        }
        panel.setFrame(frame, display: true)
        panel.orderFrontRegardless()
    }
}

@MainActor
public final class DockController {

    struct Sprite {
        let container: CALayer
        let image: CALayer
        let dot: CALayer
        let caption: CALayer
        let strip: CALayer
        let dash: CATextLayer
        var layers: [CALayer] { [container, dot, caption, dash] }
        var label: String?
        var captionWidth: CGFloat = 0
        var pose: Pose
        var standIn: Pose
        var shown: Pose?

        func remove() {
            for layer in layers { layer.removeFromSuperlayer() }
        }
    }

    struct Divider {
        let name: CATextLayer
        let line: CALayer

        var layers: [CALayer] { [name, line] }

        func remove() {
            for layer in layers { layer.removeFromSuperlayer() }
        }
    }

    let panel: NSPanel
    let art: CharacterArt
    let style: DockStyle
    let displays: @MainActor () -> [Display]
    let present: ShelfPresenter
    let presentLabel: LabelPresenter
    let open: SessionOpener
    let savePlace: @MainActor (DockPlace) -> Void
    let saveMemory: @MainActor (ShelfMemory) -> Void
    let presentPreview: DragPreviewPresenter
    var previewShown = false
    var dockPlace: DockPlace?
    var shownDisplay: String?
    var gripDrag: (from: CGRect, travel: CGVector, display: String?)?
    var shelved: [BoardSession] = []
    var manualOrder: [String]?
    public static let rememberedSessions = 200
    var plan = ShelfPlan()
    var heightLimit = CGFloat.infinity
    var scrolled: CGFloat = 0
    var dividers: [String: Divider] = [:]
    struct TilePress {
        let at: CGPoint
        let session: BoardSession?
        let grabOffset: CGFloat
        let group: String?
        let onMinimize: Bool
    }

    var tilePress: TilePress?
    var pressedID: String? {
        didSet { for (id, sprite) in sprites { fade(sprite, id, leaving: false) } }
    }
    var groupDrag: (group: String, belowTop: CGFloat, x: CGFloat)?
    var tileDrag: (grabbed: BoardSession, belowTop: CGFloat, grabOffset: CGFloat, x: CGFloat)? {
        didSet { if tileDrag == nil { hidePreview() } }
    }
    let minimizeButton = CAShapeLayer()
    let strip = CALayer()
    let gripBar = CALayer()
    lazy var badge = textLayer("", size: Badge.fontSize, colour: .white)
    var restingShelfFrame: CGRect?
    var pointer: CGPoint?
    var shownLabel: HoveredTile?
    let host = CALayer()
    var sprites: [String: Sprite] = [:]
    let frameQueue: FrameQueue
    let boxes = CropBoxes()
    var frames: [Pose: PoseFrames] = [:]
    var framesScale: CGFloat = 0
    var loading: Set<Pose> = []
    var missing: Set<Pose> = []
    // Safe: both observers are set once in init and read only in deinit.
    nonisolated(unsafe) private var backingObserver: NSObjectProtocol?
    nonisolated(unsafe) private var motionObserver: NSObjectProtocol?
    let now: @MainActor () -> Double
    let reducesMotion: @MainActor () -> Bool

    public init(
        panel: NSPanel, art: CharacterArt, style: DockStyle,
        displays: @escaping @MainActor () -> [Display],
        present: @escaping ShelfPresenter,
        presentLabel: @escaping LabelPresenter = { _ in },
        open: @escaping SessionOpener = { _ in },
        savedPlace: DockPlace? = nil,
        savePlace: @escaping @MainActor (DockPlace) -> Void = { _ in },
        memory: ShelfMemory = ShelfMemory(),
        saveMemory: @escaping @MainActor (ShelfMemory) -> Void = { _ in },
        presentPreview: @escaping DragPreviewPresenter = { _ in },
        frameQueue: @escaping FrameQueue = backgroundFrameQueue(),
        reducesMotion: @escaping @MainActor () -> Bool = {
            NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        },
        now: @escaping @MainActor () -> Double = { Date().timeIntervalSince1970 }
    ) {
        self.now = now
        self.reducesMotion = reducesMotion
        self.panel = panel
        self.art = art
        self.frameQueue = frameQueue
        self.style = style
        self.displays = displays
        self.present = present
        self.presentLabel = presentLabel
        self.open = open
        self.savePlace = savePlace
        self.saveMemory = saveMemory
        self.isMinimized = memory.minimized
        self.manualOrder = memory.sessions
        self.groupOrder = memory.groups
        self.isOverFullScreen = memory.overFullScreen
        panel.collectionBehavior = spacesBehavior(overFullScreen: memory.overFullScreen)
        self.presentPreview = presentPreview
        self.dockPlace = savedPlace
        let hostView = (panel.contentView as? ShelfView)?.spriteHostView ?? panel.contentView
        hostView?.wantsLayer = true
        host.zPosition = 1
        strip.zPosition = 1
        hostView?.layer?.addSublayer(host)
        hostView?.layer?.addSublayer(strip)
        minimizeButton.name = "minimize"
        minimizeButton.fillColor = nil
        minimizeButton.strokeColor = NSColor.white.withAlphaComponent(0.85).cgColor
        minimizeButton.lineWidth = 1.5
        minimizeButton.lineCap = .round
        minimizeButton.lineJoin = .round
        strip.addSublayer(minimizeButton)
        gripBar.name = "grip"
        gripBar.backgroundColor = NSColor.white.withAlphaComponent(0.5).cgColor
        gripBar.cornerRadius = 1.5
        strip.addSublayer(gripBar)
        badge.name = "badge"
        badge.cornerRadius = Badge.height / 2
        badge.alignmentMode = .center
        badge.zPosition = 2
        badge.isHidden = true
        host.addSublayer(badge)
        backingObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.didChangeBackingPropertiesNotification, object: panel, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.followBackingScale() }
        }
        motionObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.followMotionSetting() }
        }
    }

    public var heldFrames: [Pose: PoseFrames] { frames }

    public var isLoadingFrames: Bool { !loading.isEmpty }

    deinit {
        if let backingObserver { NotificationCenter.default.removeObserver(backingObserver) }
        if let motionObserver { NSWorkspace.shared.notificationCenter.removeObserver(motionObserver) }
    }

    private func followMotionSetting() {
        for (id, sprite) in sprites {
            if reducesMotion() { sprite.image.removeAnimation(forKey: "frames") }
            sprites[id]?.shown = nil
            sprites[id]?.label = nil
        }
        apply(shelved)
    }

    private func followBackingScale() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let texts = sprites.values.flatMap { ($0.strip.sublayers ?? []) + [$0.dash] }
            + dividers.values.map(\.name) + [badge]
        for text in texts { text.contentsScale = panel.backingScaleFactor }
        if framesScale != 0, framesScale != panel.backingScaleFactor {
            for id in sprites.keys { sprites[id]?.shown = nil }
            showWantedFrames()
        }
    }

    public internal(set) var groupOrder: [String]

    public var onDismiss: (@MainActor (_ id: String, _ changedAt: Double?) -> Bool)?

    public internal(set) var isHidden = false

    public internal(set) var isOverFullScreen: Bool

    public var isStale = false {
        didSet {
            for layer in [host, strip] { layer.opacity = isStale ? Self.staleOpacity : 1 }
            (panel.contentView as? ShelfView)?.refreshAccessibleTiles()
        }
    }

    public static let staleOpacity: Float = 0.4

    public internal(set) var isMinimized: Bool

    func place(_ sprite: Sprite, in tile: CGRect, child: Bool) {
        let (row, dash) = child ? childRowLayout() : (rowLayout(), CGRect.zero)
        sprite.container.frame = row.sprite.offsetBy(dx: tile.minX, dy: tile.minY)
        sprite.image.frame = sprite.container.bounds
        sprite.dot.frame = row.dot.offsetBy(dx: tile.minX, dy: tile.minY)
        sprite.caption.frame = row.caption.offsetBy(dx: tile.minX, dy: tile.minY)
        sprite.dash.frame = dash.offsetBy(dx: tile.minX, dy: tile.minY)
        sprite.dash.isHidden = !child || sprite.container.isHidden
    }

    func placedStrip(shelfHeight: CGFloat) -> StripLayout {
        let strip = stripLayout()
        let (dx, dy) = (ShelfMetrics.sideMargin, shelfHeight - ShelfMetrics.padding - stripHeight)
        return StripLayout(
            minimize: strip.minimize.offsetBy(dx: dx, dy: dy), grip: strip.grip.offsetBy(dx: dx, dy: dy))
    }

    func tileIndex(at point: CGPoint) -> Int? {
        guard rowsArea.contains(point) else { return nil }
        return plan.tiles.firstIndex { $0.frame.contains(point) }
    }

    var rowsArea: CGRect { rowsArea(on: plan.size) }

    private func rowsArea(on size: CGSize) -> CGRect {
        CGRect(
            x: 0, y: ShelfMetrics.padding, width: size.width,
            height: max(size.height - 2 * ShelfMetrics.padding - stripHeight, 0))
    }

    func geometry(of rows: [ShelfRow]) -> (size: CGSize, overflow: CGFloat, frames: [CGRect]) {
        let (full, frames) = shelfGeometry(rows)
        let height = min(full.height, max(heightLimit, shelfSize(sessionCount: 1).height))
        let overflow = full.height - height
        let rise = min(max(scrolled, 0), overflow) - overflow
        return (CGSize(width: full.width, height: height), overflow, frames.map { $0.offsetBy(dx: 0, dy: rise) })
    }

    public func scroll(by distance: CGFloat) {
        let target = min(max(scrolled + distance, 0), geometry(of: plan.rows).overflow)
        guard !isHidden, target != scrolled else { return }
        scrolled = target
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        layOut(shelved)
        followDrags()
        followRows()
    }

    public func apply(_ sessions: [BoardSession]) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }

        let displays = displays()
        let display = displays.first { $0.id == gripDrag?.display } ?? placementDisplay(for: dockPlace, among: displays)
        heightLimit = display?.visibleFrame.height ?? heightLimit
        dropSprites(notOn: sessions)
        layOut(sessions)
        defer { followRows() }
        followDrags()

        guard !isHidden else { return }
        presentShelf(sessions, size: plan.size, displays: displays)
    }

    private func layOut(_ sessions: [BoardSession]) {
        plan = planShelf(for: sessions)
        drawShelf(for: sessions)
        shelved = sessions
    }

    private func followRows() {
        updateLabel()
        (panel.contentView as? ShelfView)?.refreshAccessibleTiles()
    }

    private func dropSprites(notOn sessions: [BoardSession]) {
        let liveIDs = Set(sessions.map(\.id))
        for (id, sprite) in sprites where !liveIDs.contains(id) {
            sprite.remove()
            sprites[id] = nil
        }
    }

    struct ShelfPlan {
        var ordered: [BoardSession] = []
        var shown: [BoardSession] = []
        var rows: [ShelfRow] = []
        var rowFrames: [CGRect] = []
        var size = CGSize.zero
        var scrolls = false
        var tiles: [(id: String, child: Bool, frame: CGRect)] = []
    }

    private func planShelf(for sessions: [BoardSession]) -> ShelfPlan {
        let byID = Dictionary(sessions.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let expanded = shelfRows(inShelfOrder(sessions), groupOrder: groupOrder)
        let inOrder = expanded.compactMap { row -> BoardSession? in
            if case .tile(let id, _) = row { byID[id] } else { nil }
        }
        if let order = manualOrder {
            let all = order + Set(order).missing(from: inOrder.map(\.id))
            let gone = Set(all.filter { byID[$0] == nil }.prefix(max(all.count - Self.rememberedSessions, 0)))
            manualOrder = gone.missing(from: all)
        }
        if !groupOrder.isEmpty { groupOrder = Set(groupOrder).missing(from: shownGroups(expanded)) + groupOrder }
        let shownRows = isMinimized ? mostUrgent(sessions).map { [ShelfRow.tile(id: $0.id, child: false)] } ?? [] : expanded
        let (size, overflow, frames) = geometry(of: shownRows)
        scrolled = min(scrolled, overflow)
        let shownTiles = zip(shownRows, frames).compactMap { row, frame -> (id: String, child: Bool, frame: CGRect)? in
            if case .tile(let id, let child) = row { (id, child, frame) } else { nil }
        }
        let showing = shownTiles.compactMap { byID[$0.id] }
        return ShelfPlan(
            ordered: inOrder, shown: showing, rows: shownRows, rowFrames: frames, size: size, scrolls: overflow > 0,
            tiles: shownTiles)
    }

    private func drawShelf(for sessions: [BoardSession]) {
        let (size, shownTiles) = (plan.size, plan.tiles)
        strip.frame = CGRect(origin: .zero, size: size)
        host.frame = rowsArea(on: size)
        host.bounds = host.frame
        host.masksToBounds = plan.scrolls
        placeStrip(shelfHeight: size.height)
        placeBadge(hiding: hidden(sessions, showing: plan.shown), on: shownTiles.first?.frame)

        for session in plan.ordered {
            var current = sprites[session.id] ?? makeSprite()
            let agent = Agent(sessionID: session.id)
            let wanted = style.pose(for: session.status, agent: agent)
            current.standIn = style.bundledPose(for: session.status, agent: agent)
            current.pose = missing.contains(wanted) ? current.standIn : wanted
            current.container.name = "sprite:\(session.id)"
            current.dot.name = "dot:\(session.id)"
            current.caption.name = "caption:\(session.id)"
            current.dash.name = "dash:\(session.id)"
            let tile = shownTiles.first { $0.id == session.id }
            for layer in current.layers { layer.isHidden = tile == nil }
            let child = tile?.child ?? false
            place(current, in: tile?.frame ?? shownTiles.first?.frame ?? .zero, child: child)
            lift(current, false)
            fade(current, session.id, leaving: false)
            current.dot.backgroundColor = style.dotColour(for: session.status)
            let caption = child ? childRowLayout().row.caption.size : rowLayout().caption.size
            let name = isMinimized || session.group == nil ? session.label : session.short ?? session.label
            if current.label != name || current.captionWidth != caption.width {
                fillStrip(current.strip, label: name, window: caption)
                current.label = name
                current.captionWidth = caption.width
            }
            sprites[session.id] = current
        }
        placeDividers(plan.rows, plan.rowFrames)
        showWantedFrames()
    }

    func hidden(_ sessions: [BoardSession], showing: [BoardSession]) -> [BoardSession] {
        let ids = Set(showing.map(\.id))
        return sessions.filter { !ids.contains($0.id) }
    }

    private func followDrags() {
        if let drag = tileDrag {
            if !isHidden, !isMinimized, plan.shown.contains(where: { $0.id == drag.grabbed.id }) {
                layOutTileDrag()
                updatePreview()
            } else {
                tilePress = nil
                tileDrag = nil
            }
        }
        if let drag = groupDrag {
            if !isHidden, !isMinimized, plan.rows.contains(.divider(group: drag.group)) {
                layOutGroupDrag()
            } else {
                tilePress = nil
                groupDrag = nil
            }
        }
    }

    private func presentShelf(_ sessions: [BoardSession], size: CGSize, displays: [Display]) {
        guard !sessions.isEmpty else {
            gripDrag = nil
            restingShelfFrame = nil
            shownDisplay = nil
            pointer = nil
            present(nil)
            return
        }
        guard let display = placementDisplay(for: dockPlace, among: displays) else { return }
        guard gripDrag == nil else {
            presentDragged(size: size, displays: displays)
            return
        }
        let frame = shelfFrame(visibleFrame: display.visibleFrame, shelfSize: size, place: dockPlace)
        if dockPlace == nil {
            dockPlace = DockCore.dockPlace(of: frame, on: display)
        }
        shownDisplay = display.id
        restingShelfFrame = frame
        present(frame)
    }
}

extension [String] {
    func reordered(to order: [String]) -> [String] {
        let moved = Set(order).intersection(self)
        var next = order.filter(moved.contains).makeIterator()
        return map { moved.contains($0) ? next.next() ?? $0 : $0 } + order.filter { !moved.contains($0) }
    }
}

extension Set {
    fileprivate func missing(from elements: [Element]) -> [Element] {
        elements.filter { !contains($0) }
    }
}
