import AppKit

public enum AppPlace: Equatable, Sendable, Decodable {
    case folder(String)
    case tty(String)

    private enum CodingKeys: String, CodingKey {
        case folder, tty
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        if let folder = try container.decodeIfPresent(String.self, forKey: .folder) {
            guard folder.hasPrefix("/") else {
                throw DecodingError.dataCorruptedError(forKey: .folder, in: container, debugDescription: "not absolute")
            }
            self = .folder(folder)
            return
        }
        let tty = try container.decode(String.self, forKey: .tty)
        guard tty.wholeMatch(of: /\/dev\/ttys[0-9]{3,5}/) != nil else {
            throw DecodingError.dataCorruptedError(forKey: .tty, in: container, debugDescription: "no terminal device")
        }
        self = .tty(tty)
    }
}

public enum OpenTarget: Equatable, Sendable, Decodable {
    case url(URL)
    case app(bundleID: String, place: AppPlace? = nil)

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: AnyKey.self)
        guard container.allKeys.count == 1, let key = container.allKeys.first else {
            throw DecodingError.dataCorrupted(.init(
                codingPath: decoder.codingPath, debugDescription: "an open target has exactly one of url, app"))
        }
        let value = try container.decode(String.self, forKey: key)
        switch key.stringValue {
        case "url":
            guard let url = URL(string: value, encodingInvalidCharacters: false), url.scheme != nil else {
                throw DecodingError.dataCorruptedError(forKey: key, in: container, debugDescription: "not a link: \(value)")
            }
            self = .url(url)
        case "app":
            guard !value.trimmingCharacters(in: .whitespaces).isEmpty else {
                throw DecodingError.dataCorruptedError(forKey: key, in: container, debugDescription: "empty bundle id")
            }
            self = .app(bundleID: value)
        default:
            throw DecodingError.dataCorruptedError(
                forKey: key, in: container, debugDescription: "unknown open target \(key.stringValue)")
        }
    }

    private struct AnyKey: CodingKey {
        let stringValue: String
        var intValue: Int? { nil }
        init(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { nil }
    }
}

public typealias SessionOpener = @MainActor (OpenTarget) -> Void

@MainActor
public protocol OnScreen {
    func open(_ url: URL) -> Bool
    func app(_ bundleID: String) -> URL?
    func open(folder: URL, in app: URL)
    func activate(_ app: URL, done: @escaping @MainActor () -> Void)
    func run(script: URL, argument: String)
}

@MainActor
public func openOnScreen(tabScript: URL, screen: any OnScreen = Workspace()) -> SessionOpener {
    { target in
        switch target {
        case .url(let url):
            if !screen.open(url) {
                logLine("nothing opened \(url.absoluteString)")
            }
        case .app(let bundleID, let place):
            guard let app = screen.app(bundleID) else {
                logLine("no app installed with bundle id \(bundleID)")
                return
            }
            if case .folder(let path) = place, isFolder(path) {
                screen.open(folder: URL(fileURLWithPath: path, isDirectory: true), in: app)
                return
            }
            screen.activate(app) {
                if case .tty(let tty) = place { screen.run(script: tabScript, argument: tty) }
            }
        }
    }
}

public struct Workspace: OnScreen {
    public nonisolated init() {}

    public func open(_ url: URL) -> Bool { NSWorkspace.shared.open(url) }

    public func app(_ bundleID: String) -> URL? {
        NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID)
    }

    public func open(folder: URL, in app: URL) {
        NSWorkspace.shared.open([folder], withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration())
    }

    public func activate(_ app: URL, done: @escaping @MainActor () -> Void) {
        NSWorkspace.shared.openApplication(at: app, configuration: NSWorkspace.OpenConfiguration()) { _, _ in
            Task { @MainActor in done() }
        }
    }

    public func run(script: URL, argument: String) {
        let osascript = Process()
        osascript.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        osascript.arguments = [script.path, argument]
        do {
            try osascript.run()
        } catch {
            logLine("could not run \(script.lastPathComponent): \(error)")
        }
    }
}
