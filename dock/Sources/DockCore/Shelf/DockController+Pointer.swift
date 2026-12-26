import AppKit

@MainActor
final class SessionMenuAction: NSObject {
    private let perform: @MainActor () -> Void

    private init(_ perform: @escaping @MainActor () -> Void) {
        self.perform = perform
    }

    static func item(_ title: String, perform: @escaping @MainActor () -> Void) -> NSMenuItem {
        let action = SessionMenuAction(perform)
        let item = NSMenuItem(title: title, action: #selector(run), keyEquivalent: "")
        item.target = action
        item.representedObject = action
        return item
    }

    @objc private func run() {
        perform()
    }
}

let noOpenReason = "terminal app not known"

extension DockController {
    public func sessionMenu(at point: CGPoint) -> NSMenu? {
        guard !isHidden, gripDrag == nil, tileDrag == nil, groupDrag == nil, let index = tileIndex(at: point)
        else { return nil }
        let clicked = plan.shown[index]
        let menu = NSMenu()
        menu.autoenablesItems = false
        let name = NSMenuItem(title: clicked.label, action: nil, keyEquivalent: "")
        name.isEnabled = false
        let status = NSMenuItem(title: statusWords(clicked.status), action: nil, keyEquivalent: "")
        status.isEnabled = false
        let openItem = SessionMenuAction.item(clicked.open == nil ? "Open (\(noOpenReason))" : "Open") { [weak self] in
            guard let self, let target = clicked.open else { return }
            self.open(target)
        }
        openItem.isEnabled = clicked.open != nil
        let dismissItem = SessionMenuAction.item("Dismiss") { [weak self] in
            _ = self?.dismiss(clicked)
        }
        dismissItem.isEnabled = !isStale
        let minimizeItem = SessionMenuAction.item(isMinimized ? "Expand dock" : "Minimize dock") { [weak self] in
            self?.toggleMinimized()
        }
        for item in [name, status, .separator(), openItem, dismissItem, .separator(), minimizeItem] {
            menu.addItem(item)
        }
        return menu
    }

    func dismiss(_ session: BoardSession) -> Bool {
        let asked = onDismiss?(session.id, session.changedAt) ?? false
        if !asked { refuse(session.id) }
        return asked
    }

    public func toggleHidden() {
        isHidden.toggle()
        guard isHidden else {
            apply(shelved)
            return
        }
        gripDrag = nil
        tilePress = nil
        pressedID = nil
        tileDrag = nil
        groupDrag = nil
        restingShelfFrame = nil
        shownDisplay = nil
        pointer = nil
        present(nil)
        updateLabel()
        (panel.contentView as? ShelfView)?.refreshAccessibleTiles()
    }

    public func toggleMinimized() {
        isMinimized.toggle()
        keepMemory()
        apply(shelved)
    }

    public func toggleOverFullScreen() {
        isOverFullScreen.toggle()
        panel.collectionBehavior = spacesBehavior(overFullScreen: isOverFullScreen)
        keepMemory()
    }

    func keepMemory() {
        saveMemory(ShelfMemory(
            minimized: isMinimized, sessions: manualOrder, groups: groupOrder, overFullScreen: isOverFullScreen))
    }

    public func pointerMoved(to point: CGPoint?) {
        pointer = point.flatMap(screenPoint)
        updateLabel()
    }

    struct HoveredTile: Equatable {
        let id: String
        let text: String
        let status: String
        let line: String?
        let frame: CGRect
    }

    func updateLabel() {
        let hovered = hoveredTile()
        guard hovered != shownLabel else { return }
        shownLabel = hovered
        presentLabel(hovered.map { (text: $0.text, status: $0.status, line: $0.line, tileFrame: $0.frame) })
    }

    private func hoveredTile() -> HoveredTile? {
        guard gripDrag == nil, tileDrag == nil, groupDrag == nil, let pointer, let shelf = restingShelfFrame,
              let index = tileIndex(at: CGPoint(x: pointer.x - shelf.minX, y: pointer.y - shelf.minY))
        else { return nil }
        let session = plan.shown[index]
        let rect = plan.tiles[index].frame.intersection(rowsArea)
        return HoveredTile(
            id: session.id, text: session.label, status: statusLine(for: session, now: now()),
            line: hoverLine(for: session),
            frame: rect.offsetBy(dx: shelf.minX, dy: shelf.minY))
    }
}
