import AppKit
import DockCore
import Foundation
import ImageIO
import Testing

nonisolated let repoRoot = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .deletingLastPathComponent()

let assetsDir = repoRoot.appendingPathComponent("assets")

let bundledCharacters = ["Kit", "Miso"]

let fixtureAssetsDir: URL = {
    let root = FileManager.default.temporaryDirectory
        .appendingPathComponent("deckmate-dock-tests-assets-\(ProcessInfo.processInfo.processIdentifier)", isDirectory: true)
    try? FileManager.default.removeItem(at: root)
    let files = FileManager.default
    for (characterIndex, character) in bundledCharacters.enumerated() {
        let frames = assetsDir.appendingPathComponent("\(character)/frames")
        let stems = ((try? files.contentsOfDirectory(atPath: frames.path)) ?? []).sorted()
        for (stemIndex, stem) in stems.enumerated() {
            let names = ((try? files.contentsOfDirectory(atPath: frames.appendingPathComponent(stem).path)) ?? [])
                .filter { $0.hasPrefix("frame_") && $0.hasSuffix(".png") }
            for (frameIndex, name) in names.enumerated() {
                let colour = [UInt8(frameIndex % 256), UInt8(stemIndex * 16 % 256), UInt8(characterIndex * 128), 255]
                let url = root.appendingPathComponent("\(character)/frames/\(stem)/\(name)")
                do {
                    try writePNG(try solidFrame(side: 8, rgba: colour), to: url)
                } catch {
                    fatalError("could not write the fixture frame \(url.path): \(error)")
                }
            }
        }
    }
    atexit { try? FileManager.default.removeItem(at: fixtureAssetsDir) }
    return root
}()

let repoStyleURL = repoRoot.appendingPathComponent("shared/style.json")

let repoStyle: DockStyle = {
    do {
        return try DockStyle.load(from: repoStyleURL)
    } catch {
        fatalError("shared/style.json does not load: \(error)")
    }
}()

let mainVisibleFrame = CGRect(x: 0, y: 0, width: 1728, height: 1080)

let mainDisplayID = "main"

let mainDisplay = Display(id: mainDisplayID, visibleFrame: mainVisibleFrame)

nonisolated final class MemoryDefaults: UserDefaults {
    private var values: [String: Any] = [:]

    override func object(forKey key: String) -> Any? { values[key] }
    override func data(forKey key: String) -> Data? { values[key] as? Data }
    override func set(_ value: Any?, forKey key: String) { values[key] = value }
}

struct LabelRequest: Equatable, CustomStringConvertible {
    let text: String
    let status: String
    let line: String?
    let tileFrame: CGRect

    init(text: String, status: String, line: String? = nil, tileFrame: CGRect) {
        self.text = text
        self.status = status
        self.line = line
        self.tileFrame = tileFrame
    }

    var description: String { "\"\(text)\" / \(status) / \(line.map { "\"\($0)\"" } ?? "no line") at \(tileFrame)" }
}

struct PreviewRequest: Equatable, CustomStringConvertible {
    let image: IOSurface?
    let at: CGPoint

    static func == (a: PreviewRequest, b: PreviewRequest) -> Bool { a.image === b.image && a.at == b.at }

    var description: String { "\(image.map { "\($0.width)x\($0.height) image" } ?? "no image") at \(at)" }
}

final class Recorder {
    var shelf: [CGRect?] = []
    var labels: [LabelRequest?] = []
    var opened: [OpenTarget] = []
    var savedPlaces: [DockPlace] = []
    var savedMemories: [ShelfMemory] = []
    var previews: [PreviewRequest?] = []
}

final class Dock {
    let panel: NSPanel
    let controller: DockController
    let recorder: Recorder
    var reducesMotion = false
    var now = 1792040300.0 + 300
    private(set) var sessions: [BoardSession] = []

    init(
        _ sessions: [BoardSession]? = nil, savedPlace: DockPlace? = nil, style: DockStyle? = nil,
        assets: URL = fixtureAssetsDir, user: URL? = nil, memory: ShelfMemory = ShelfMemory(),
        frameQueue: @escaping FrameQueue = immediateFrameQueue,
        displays: @escaping @MainActor () -> [Display] = { [mainDisplay] }
    ) {
        _ = NSApplication.shared
        panel = makeDockPanel(frame: CGRect(origin: .zero, size: shelfSize(sessionCount: sessions?.count ?? 0)))
        let recorder = Recorder()
        self.recorder = recorder
        weak var dock: Dock?
        controller = DockController(
            panel: panel, art: CharacterArt(bundled: assets, user: user), style: style ?? repoStyle, displays: displays,
            present: { recorder.shelf.append($0) },
            presentLabel: {
                recorder.labels.append($0.map {
                    LabelRequest(text: $0.text, status: $0.status, line: $0.line, tileFrame: $0.tileFrame)
                })
            },
            open: { recorder.opened.append($0) },
            savedPlace: savedPlace,
            savePlace: { recorder.savedPlaces.append($0) },
            memory: memory, saveMemory: { recorder.savedMemories.append($0) },
            presentPreview: { recorder.previews.append($0.map { PreviewRequest(image: $0.image, at: $0.at) }) },
            frameQueue: frameQueue, reducesMotion: { dock?.reducesMotion ?? false }, now: { dock?.now ?? 0 })
        dock = self
        if let sessions { apply(sessions) }
    }

    isolated deinit {
        panel.close()
    }

    func apply(_ sessions: [BoardSession]) {
        self.sessions = sessions
        controller.apply(sessions)
    }

    var restingFrame: CGRect? { recorder.shelf.first ?? nil }
    var lastLabel: LabelRequest?? { recorder.labels.last }

    func click(at point: CGPoint) {
        controller.tilePressed(at: point)
        controller.tileReleased(at: point)
    }

    func drag(from start: CGPoint, to end: CGPoint) {
        controller.tilePressed(at: start)
        controller.tileDragged(to: end)
        controller.tileReleased(at: end)
    }

    func centre(of row: ShelfRow) throws -> CGPoint {
        try #require(controller.shelfRowFrames.first { $0.row == row }).frame.centre
    }

    func centre(of id: String) throws -> CGPoint {
        try centre(of: .tile(id: id, child: false))
    }

    var shelf: ShelfView { get throws { try #require(panel.contentView as? ShelfView) } }
    var shelfLayer: CALayer { get throws { try #require(try shelf.spriteHostView.layer) } }
    var host: CALayer { get throws { try #require(try shelfLayer.sublayers?.first) } }

    func sprite(_ id: String) throws -> CALayer {
        try #require(try host.sublayers?.first { $0.name == "sprite:\(id)" })
    }

    func bySession<Value: Hashable>(_ value: (CALayer) -> Value?) throws -> [String: Set<Value>] {
        var found: [String: Set<Value>] = [:]
        for layer in try host.sublayers ?? [] where !layer.isHidden {
            guard let name = layer.name, let colon = name.firstIndex(of: ":"), let read = value(layer) else { continue }
            found[String(name[name.index(after: colon)...]), default: []].insert(read)
        }
        return found
    }
}

func allLayers(_ layer: CALayer) -> [CALayer] {
    [layer] + (layer.sublayers ?? []).flatMap(allLayers)
}

func boardSession(
    id: String, label: String? = nil, status: String = "working",
    surface: String = "app", open: [String: String]? = nil, changedAt: Double? = 1792040300.0,
    said: String? = nil, ask: String? = nil, group: String? = nil, short: String? = nil
) throws -> BoardSession {
    let session: [String: Any] = [
        "id": id, "label": label ?? "\(id) label", "surface": surface, "status": status,
        "open": open ?? NSNull(), "started_at": 1792040200.0, "changed_at": changedAt ?? NSNull(),
        "active_at": 1792040310.0, "said": said ?? NSNull(), "ask": ask ?? NSNull(),
        "group": group ?? NSNull(), "short": short ?? NSNull(),
    ]
    let data = try JSONSerialization.data(withJSONObject: ["version": 4, "sessions": [session]])
    return try #require(try decodeBoard(data).sessions.first)
}

func desktopLink(_ host: String) -> [String: String] {
    ["url": "claude://code/continue?session=\(host)"]
}

func desktopSession(_ id: String, label: String? = nil, status: String = "working") throws -> BoardSession {
    try boardSession(id: id, label: label, status: status, open: desktopLink("local_\(id)"))
}

func shelfHost(_ letter: String) -> String { "local_00000000-0000-4000-8000-00000000000\(letter)" }

func threeShelfSessions() throws -> [BoardSession] {
    [
        try boardSession(id: "a", label: "alpha", open: desktopLink(shelfHost("a"))),
        try boardSession(
            id: "b", label: "Deckmate display UI concepts", status: "idle", open: desktopLink(shelfHost("b"))),
        try boardSession(id: "c", label: "gamma", open: desktopLink(shelfHost("c"))),
    ]
}

func threeSessionsThirdNeedingPermission() throws -> [BoardSession] {
    [
        try desktopSession("a"),
        try desktopSession("b", status: "idle"),
        try desktopSession("c", status: "permission"),
    ]
}

func tileRect(_ index: Int, count: Int) -> CGRect {
    let bottom = shelfSize(sessionCount: count).height - 4 - 20 - 64 - CGFloat(index) * 66
    return CGRect(x: 4, y: bottom, width: 64, height: 64)
}

func tileCentre(_ index: Int, count: Int) -> CGPoint {
    tileRect(index, count: count).centre
}

extension CGRect {
    var centre: CGPoint { CGPoint(x: midX, y: midY) }
}

func inStrip(_ rect: CGRect, count: Int) -> CGRect {
    rect.offsetBy(dx: 4, dy: shelfSize(sessionCount: count).height - 4 - 20)
}

func gripCentre(count: Int) -> CGPoint {
    inStrip(stripLayout().grip, count: count).centre
}

func minimizedShelf(from full: CGRect) -> CGRect {
    let size = shelfSize(sessionCount: 1)
    return CGRect(x: full.minX, y: full.maxY - size.height, width: size.width, height: size.height)
}

func temporaryPath() -> URL {
    FileManager.default.temporaryDirectory.appendingPathComponent("deckmate-dock-tests-\(UUID().uuidString)")
}

func brambleCharacter(
    stem: (String) -> String, frames: [String: [[UInt8]]]
) throws -> (folder: URL, style: DockStyle) {
    let folder = temporaryPath()
    for (pose, colours) in frames {
        for (index, colour) in colours.enumerated() {
            let name = String(format: "Bramble/frames/%@/frame_%02d.png", pose, index)
            try writePNG(try solidFrame(side: 8, rgba: colour), to: folder.appendingPathComponent(name))
        }
    }
    let poses = Dictionary(uniqueKeysWithValues: DockStyle.statuses.map { ($0, stem($0)) })
    let choice: [String: Any] = ["characters": ["claude": "Bramble"], "poses": ["Bramble": poses]]
    let file = folder.appendingPathComponent("style.json")
    try JSONSerialization.data(withJSONObject: choice).write(to: file)
    return (folder, try DockStyle.load(bundled: repoStyleURL, user: file).style)
}

func solidFrame(side: Int, height: Int? = nil, rgba: [UInt8]) throws -> CGImage {
    let rows = height ?? side
    let bytes = (0..<side * rows).flatMap { _ in rgba }
    let provider = try #require(CGDataProvider(data: Data(bytes) as CFData))
    return try #require(CGImage(
        width: side, height: rows, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: side * 4,
        space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
        provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent))
}

func writePNG(_ image: CGImage, to url: URL) throws {
    try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    let destination = try #require(CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil))
    CGImageDestinationAddImage(destination, image, nil)
    try #require(CGImageDestinationFinalize(destination), "could not write \(url.path)")
}
