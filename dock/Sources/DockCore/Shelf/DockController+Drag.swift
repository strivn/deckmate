import AppKit

extension DockController {
    public func gripPressed(at point: CGPoint) -> Bool {
        guard let shelf = restingShelfFrame, placedStrip(shelfHeight: plan.size.height).grip.contains(point)
        else { return false }
        gripDrag = (from: shelf, travel: .zero, display: shownDisplay)
        updateLabel()
        return true
    }

    public func gripDragged(by travel: CGVector) {
        guard gripDrag != nil else { return }
        gripDrag?.travel = travel
        presentDragged(size: plan.size, displays: displays())
    }

    func presentDragged(size: CGSize, displays: [Display]) {
        guard let drag = gripDrag else { return }
        let top = (drag.from.maxY + drag.travel.dy).rounded()
        let moved = CGRect(
            x: (drag.from.minX + drag.travel.dx).rounded(), y: top - size.height, width: size.width, height: size.height)
        let grip = placedStrip(shelfHeight: size.height).grip
        let gripOnScreen = CGPoint(x: moved.minX + grip.midX, y: moved.minY + grip.midY)
        guard let display = displays.first(where: { $0.visibleFrame.contains(gripOnScreen) })
            ?? displays.first(where: { $0.id == drag.display }) ?? displays.first
        else { return }
        let frame = keptInside(moved, display.visibleFrame)
        gripDrag?.display = display.id
        shownDisplay = display.id
        restingShelfFrame = frame
        present(frame)
    }

    public func gripReleased() {
        guard let drag = gripDrag else { return }
        gripDrag = nil
        pointer?.x += drag.travel.dx
        pointer?.y += drag.travel.dy
        guard drag.travel != .zero, let shelf = restingShelfFrame,
              let display = displays().first(where: { $0.id == (drag.display ?? shownDisplay) })
        else { return }
        let placed = DockCore.dockPlace(of: shelf, on: display)
        dockPlace = placed
        savePlace(placed)
        if display.visibleFrame.height != heightLimit { apply(shelved) }
    }

    public var shelfOrder: [String] {
        plan.ordered.map(\.id)
    }

    public var shelfRowFrames: [(row: ShelfRow, frame: CGRect)] {
        zip(plan.rows, plan.rowFrames).map { (row: $0, frame: $1) }
    }

    func inShelfOrder(_ sessions: [BoardSession]) -> [BoardSession] {
        guard let manualOrder else { return sessions }
        let rank = Dictionary(manualOrder.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
        let known = sessions.filter { rank[$0.id] != nil }.sorted { rank[$0.id]! < rank[$1.id]! }
        return known + sessions.filter { rank[$0.id] == nil }
    }

    public func tilePressed(at point: CGPoint) {
        if tileDrag != nil || groupDrag != nil {
            tileDrag = nil
            groupDrag = nil
            tilePress = nil
            apply(shelved)
        }
        guard !isHidden else {
            tilePress = nil
            pressedID = nil
            return
        }
        let index = tileIndex(at: point)
        tilePress = TilePress(
            at: onScreen(point), session: index.map { plan.shown[$0] },
            grabOffset: index.map { point.y - plan.tiles[$0].frame.midY } ?? 0, group: dividerGroup(at: point),
            onMinimize: placedStrip(shelfHeight: plan.size.height).minimize.contains(point))
        pressedID = tilePress?.session?.id
    }

    public func tileDragged(to point: CGPoint) {
        if pressedID != nil, let press = tilePress, !isClick(press, at: point) {
            pressedID = nil
        }
        if let press = tilePress, let group = press.group, !isMinimized {
            pointer = screenPoint(point)
            if groupDrag == nil {
                guard !isClick(press, at: point) else { return }
                groupDrag = (group: group, belowTop: 0, x: point.x)
                updateLabel()
            }
            groupDrag?.belowTop = plan.size.height - point.y
            groupDrag?.x = point.x
            sliding { layOutGroupDrag() }
            return
        }
        guard let press = tilePress, let id = press.session?.id, !isMinimized,
              let from = plan.shown.firstIndex(where: { $0.id == id })
        else { return }
        let height = plan.size.height
        pointer = screenPoint(point)
        if tileDrag == nil {
            guard !isClick(press, at: point) else { return }
            tileDrag = (grabbed: plan.shown[from], belowTop: 0, grabOffset: press.grabOffset, x: point.x)
            updateLabel()
            if let sprite = sprites[plan.shown[from].id] {
                for layer in [sprite.container, sprite.dot, sprite.caption] { layer.removeAnimation(forKey: "position") }
            }
        }
        tileDrag?.belowTop = height - point.y
        tileDrag?.x = point.x
        sliding(except: tileDrag?.grabbed.id) { layOutTileDrag() }
        updatePreview()
    }

    func updatePreview() {
        guard let drag = tileDrag, let pointer, isOutside(x: drag.x, belowTop: drag.belowTop) else {
            hidePreview()
            return
        }
        previewShown = true
        presentPreview((image: sprites[drag.grabbed.id]?.image.contents as? IOSurface, at: pointer))
    }

    func hidePreview() {
        guard previewShown else { return }
        previewShown = false
        presentPreview(nil)
    }

    public func tileReleased(at point: CGPoint) {
        pressedID = nil
        guard let press = tilePress else { return }
        tilePress = nil
        pointer = screenPoint(point)
        if let drag = groupDrag {
            groupDrag = nil
            if !isOutside(x: point.x, belowTop: plan.size.height - point.y) {
                groupOrder = groupOrder.reordered(to: groupsInOrder(moving: drag.group, toY: point.y))
                keepMemory()
            }
            sliding { apply(shelved) }
            return
        }
        guard let drag = tileDrag else {
            guard isClick(press, at: point) else { return }
            if press.onMinimize {
                toggleMinimized()
            } else if let session = press.session {
                if let target = session.open { open(target) } else { refuse(session.id) }
            }
            return
        }
        tileDrag = nil
        // Dismiss as grabbed: a later change time would let the tracker hide a moved-on session.
        if isOutside(x: point.x, belowTop: plan.size.height - point.y) {
            apply(shelved)
            _ = dismiss(drag.grabbed)
            return
        }
        guard let from = plan.shown.firstIndex(where: { $0.id == drag.grabbed.id }) else { return }
        let ids = reordered(from: from, to: dropSlot(y: point.y, from: from))
        if let ids {
            manualOrder = (manualOrder ?? []).reordered(to: ids)
            keepMemory()
        }
        sliding { apply(shelved) }
        if ids == nil { refuse(drag.grabbed.id) }
    }

    public static let refusalDuration: CFTimeInterval = 0.35

    func refuse(_ id: String) {
        guard let sprite = sprites[id] else { return }
        let still = reducesMotion()
        let answer = CAKeyframeAnimation(keyPath: still ? "opacity" : "transform.translation.x")
        answer.values = still ? [1, 0.3, 1] : [0, -4, 4, -3, 3, 0]
        answer.duration = Self.refusalDuration
        for layer in sprite.layers {
            layer.add(answer, forKey: "refused")
        }
    }

    public static let slideDuration: CFTimeInterval = 0.2

    private func sliding(except: String? = nil, _ layout: () -> Void) {
        guard !reducesMotion() else {
            layout()
            return
        }
        let layers = sprites.filter { $0.key != except }.values.flatMap(\.layers)
            + dividers.values.flatMap(\.layers)
        let before = layers.map { (model: $0.position, drawn: ($0.presentation() ?? $0).position) }
        layout()
        for (layer, start) in zip(layers, before) where layer.position != start.model {
            let slide = CABasicAnimation(keyPath: "position")
            slide.fromValue = NSValue(point: start.drawn)
            slide.toValue = NSValue(point: layer.position)
            slide.duration = Self.slideDuration
            slide.timingFunction = CAMediaTimingFunction(name: .easeOut)
            layer.add(slide, forKey: "position")
        }
    }

    private func dropSlot(y pointerY: CGFloat, from: Int) -> Int {
        let y = min(max(pointerY, rowsArea.minY), rowsArea.maxY)
        for (slot, rect) in plan.tiles.map(\.frame).enumerated() {
            guard y >= rect.minY else { continue }
            if y <= rect.maxY || slot == 0 { return slot }
            return from < slot ? slot - 1 : slot
        }
        return max(plan.tiles.count - 1, 0)
    }

    private func reordered(from: Int, to: Int) -> [String]? {
        let ids = plan.shown.map(\.id)
        guard ids.indices.contains(from), ids.indices.contains(to) else { return nil }
        let parentOf = shownParents()
        let moved = ids[from]
        var target = ids[to]
        if parentOf[moved] == nil, let parent = parentOf[target] { target = parent }
        guard target != moved else { return ids }
        guard reorderScope(of: moved, parentOf) == reorderScope(of: target, parentOf),
              let targetIndex = ids.firstIndex(of: target)
        else { return nil }
        let withChildren = { (id: String) in [id] + ids.filter { parentOf[$0] == id } }
        var rest = ids.filter { !withChildren(moved).contains($0) }
        guard let at = rest.firstIndex(of: target) else { return nil }
        rest.insert(contentsOf: withChildren(moved), at: from < targetIndex ? at + withChildren(target).count : at)
        return rest
    }

    private func reorderScope(of id: String, _ parentOf: [String: String]) -> String {
        guard plan.rows.contains(where: { if case .divider = $0 { true } else { false } }),
              let session = plan.shown.first(where: { $0.id == id })
        else { return "" }
        return "\(session.group ?? othersGroup)|\(Agent(sessionID: id))|\(parentOf[id] ?? "")"
    }

    private func shownParents() -> [String: String] {
        var parents: [String: String] = [:]
        var parent: String?
        for row in plan.rows {
            guard case .tile(let id, let child) = row else { continue }
            if child { parents[id] = parent } else { parent = id }
        }
        return parents
    }

    func shownGroups(_ rows: [ShelfRow]) -> [String] {
        rows.compactMap { if case .divider(let group) = $0 { group } else { nil } }
    }

    private func groupsInOrder(moving group: String, toY y: CGFloat) -> [String] {
        let dividerTops = zip(plan.rows, plan.rowFrames).compactMap { row, frame -> (String, CGFloat)? in
            if case .divider(let name) = row { (name, frame.maxY) } else { nil }
        }
        var groups = dividerTops.map(\.0)
        guard let from = groups.firstIndex(of: group) else { return groups }
        let to = dividerTops.lastIndex { $0.1 >= y } ?? 0
        groups.remove(at: from)
        groups.insert(group, at: to)
        return groups
    }

    private func dividerGroup(at point: CGPoint) -> String? {
        guard rowsArea.contains(point) else { return nil }
        return zip(plan.rows, plan.rowFrames).first { row, frame in
            if case .divider = row { frame.contains(point) } else { false }
        }.flatMap { row, _ in if case .divider(let group) = row { group } else { nil } }
    }

    private func isOutside(x: CGFloat, belowTop: CGFloat) -> Bool {
        return x < 0 || x > plan.size.width || belowTop < 0 || belowTop > plan.size.height
    }

    func layOutTileDrag() {
        guard let drag = tileDrag, let from = plan.shown.firstIndex(where: { $0.id == drag.grabbed.id }),
              let first = plan.tiles.first?.frame, let last = plan.tiles.last?.frame
        else { return }
        let top = min(first.midY, rowsArea.maxY - first.height / 2)
        let bottom = max(last.midY, rowsArea.minY + last.height / 2)
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let pointerY = plan.size.height - drag.belowTop
        let offShelf = isOutside(x: drag.x, belowTop: drag.belowTop)
        let resting = plan.shown.map(\.id)
        let ids = offShelf ? resting : reordered(from: from, to: dropSlot(y: pointerY, from: from)) ?? resting
        let byID = Dictionary(plan.shown.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let dragRows = shelfRows(ids.compactMap { byID[$0] }, groupOrder: shownGroups(plan.rows))
        let frames = geometry(of: dragRows).frames
        for (row, frame) in zip(dragRows, frames) {
            guard case .tile(let id, let child) = row, let sprite = sprites[id] else { continue }
            var tile = frame
            if id == drag.grabbed.id {
                tile.origin.y = min(max(pointerY - drag.grabOffset, bottom), top) - tile.height / 2
            }
            place(sprite, in: tile, child: child)
            lift(sprite, id == drag.grabbed.id)
            fade(sprite, id, leaving: id == drag.grabbed.id && offShelf)
        }
        placeDividers(dragRows, frames)
    }

    func layOutGroupDrag() {
        guard let drag = groupDrag else { return }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let order = isOutside(x: drag.x, belowTop: drag.belowTop)
            ? shownGroups(plan.rows) : groupsInOrder(moving: drag.group, toY: plan.size.height - drag.belowTop)
        let dragRows = shelfRows(plan.ordered, groupOrder: order)
        let frames = geometry(of: dragRows).frames
        for (row, frame) in zip(dragRows, frames) {
            guard case .tile(let id, let child) = row, let sprite = sprites[id] else { continue }
            place(sprite, in: frame, child: child)
        }
        placeDividers(dragRows, frames)
    }

    func fade(_ sprite: Sprite, _ id: String, leaving: Bool) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let opacity = leaving ? Self.offShelfOpacity : id == pressedID ? Self.pressedOpacity : 1
        for layer in sprite.layers { layer.opacity = opacity }
    }

    func lift(_ sprite: Sprite, _ lifted: Bool) {
        let z: CGFloat = lifted ? 3 : 0
        sprite.container.zPosition = z
        sprite.caption.zPosition = z
        sprite.dash.zPosition = z
        sprite.dot.zPosition = z + 1
    }

    private func isClick(_ press: TilePress, at point: CGPoint) -> Bool {
        let now = onScreen(point)
        return hypot(now.x - press.at.x, now.y - press.at.y) <= 4
    }

    private func onScreen(_ point: CGPoint) -> CGPoint {
        screenPoint(point) ?? point
    }

    func screenPoint(_ point: CGPoint) -> CGPoint? {
        restingShelfFrame.map { CGPoint(x: point.x + $0.minX, y: point.y + $0.minY) }
    }

    public static let offShelfOpacity: Float = 0.5

    public static let pressedOpacity: Float = 0.75
}
