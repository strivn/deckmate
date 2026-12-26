import AppKit

public struct Display: Equatable, Sendable {
    public let id: String
    public let visibleFrame: CGRect

    public init(id: String, visibleFrame: CGRect) {
        self.id = id
        self.visibleFrame = visibleFrame
    }
}

public struct DockPlace: Codable, Equatable, Sendable {
    public var display: String
    public var across: CGFloat
    public var down: CGFloat

    public init(display: String, across: CGFloat, down: CGFloat) {
        self.display = display
        self.across = across
        self.down = down
    }
}

public let dockPlaceKey = "deckmate.dock.place"

public func placementDisplay(for place: DockPlace?, among displays: [Display]) -> Display? {
    displays.first { $0.id == place?.display } ?? displays.first
}

public func dockPlace(of frame: CGRect, on display: Display) -> DockPlace {
    let visible = display.visibleFrame
    return DockPlace(
        display: display.id,
        across: visible.width > 0 ? (frame.minX - visible.minX) / visible.width : 0,
        down: visible.height > 0 ? (visible.maxY - frame.maxY) / visible.height : 0)
}

public func loadDockPlace(from defaults: UserDefaults) -> DockPlace? {
    load(dockPlaceKey, from: defaults)
}

public func saveDockPlace(_ place: DockPlace, to defaults: UserDefaults) {
    save(place, as: dockPlaceKey, to: defaults)
}

public struct ShelfMemory: Codable, Equatable, Sendable {
    public var minimized: Bool
    public var sessions: [String]?
    public var groups: [String]
    public var overFullScreen: Bool

    public init(
        minimized: Bool = false, sessions: [String]? = nil, groups: [String] = [], overFullScreen: Bool = true
    ) {
        self.minimized = minimized
        self.sessions = sessions
        self.groups = groups
        self.overFullScreen = overFullScreen
    }
}

public let shelfMemoryKey = "deckmate.dock.shelf"

public func loadShelfMemory(from defaults: UserDefaults) -> ShelfMemory {
    load(shelfMemoryKey, from: defaults) ?? ShelfMemory()
}

public func saveShelfMemory(_ memory: ShelfMemory, to defaults: UserDefaults) {
    save(memory, as: shelfMemoryKey, to: defaults)
}

private func load<Value: Decodable>(_ key: String, from defaults: UserDefaults) -> Value? {
    defaults.data(forKey: key).flatMap { try? JSONDecoder().decode(Value.self, from: $0) }
}

private func save(_ value: some Encodable, as key: String, to defaults: UserDefaults) {
    guard let data = try? JSONEncoder().encode(value) else { return }
    defaults.set(data, forKey: key)
}

@MainActor
public func screenDisplays() -> [Display] {
    NSScreen.screens.compactMap { screen in
        guard let number = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber,
              let uuid = CGDisplayCreateUUIDFromDisplayID(number.uint32Value)?.takeRetainedValue(),
              let id = CFUUIDCreateString(nil, uuid) as String?
        else { return nil }
        return Display(id: id, visibleFrame: screen.visibleFrame)
    }
}
