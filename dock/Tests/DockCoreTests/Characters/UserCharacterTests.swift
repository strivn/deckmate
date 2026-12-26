import AppKit
import DockCore
import Foundation
import Testing

private nonisolated struct LookupCase: Decodable {
    struct Expected: Decodable, Equatable {
        let character: String
        let working: String
        let from: String
    }
    let name: String
    let userStyle: UserStyle?
    let userFrames: [String]
    let warns: Bool
    let expect: [String: Expected]
}

private nonisolated enum UserStyle: Decodable {
    case text(String)
    case json(Data)

    init(from decoder: any Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let text = try? container.decode(String.self) {
            self = .text(text)
        } else {
            self = .json(try JSONSerialization.data(withJSONObject: try container.decode(JSONValue.self).object))
        }
    }

    var data: Data {
        switch self {
        case .text(let text): Data(text.utf8)
        case .json(let data): data
        }
    }
}

private nonisolated struct JSONValue: Decodable {
    let object: Any

    init(from decoder: any Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let value = try? container.decode([String: JSONValue].self) {
            object = value.mapValues(\.object)
        } else if let value = try? container.decode([JSONValue].self) {
            object = value.map(\.object)
        } else if let value = try? container.decode(Bool.self) {
            object = value
        } else if let value = try? container.decode(Double.self) {
            object = value
        } else {
            object = try container.decode(String.self)
        }
    }
}

private nonisolated let lookupCases: [LookupCase] = {
    struct Table: Decodable { let cases: [LookupCase] }
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let url = repoRoot.appendingPathComponent("tests/fixtures/character_lookup.json")
    do {
        return try decoder.decode(Table.self, from: Data(contentsOf: url)).cases
    } catch {
        fatalError("tests/fixtures/character_lookup.json does not decode: \(error)")
    }
}()

@Test(arguments: lookupCases.map(\.name))
func theSharedLookupTableResolvesAsListed(name: String) throws {
    let lookup = try #require(lookupCases.first { $0.name == name })
    let user = FileManager.default.temporaryDirectory.appendingPathComponent("deckmate-lookup-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: user, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: user) }
    let styleFile = user.appendingPathComponent("style.json")
    try lookup.userStyle?.data.write(to: styleFile)
    for character in lookup.userFrames {
        try FileManager.default.createDirectory(
            at: user.appendingPathComponent("\(character)/frames"), withIntermediateDirectories: true)
    }

    let (style, warning) = try DockStyle.load(bundled: repoStyleURL, user: styleFile)
    let art = CharacterArt(bundled: assetsDir, user: user)
    for agent in Agent.allCases {
        let character = style.character(of: agent)
        let folder = art.framesFolder(of: character).standardizedFileURL
        let from = [
            user.appendingPathComponent("\(character)/frames").standardizedFileURL: "user",
            assetsDir.appendingPathComponent("\(character)/frames").standardizedFileURL: "bundled",
        ][folder] ?? folder.path
        let got = LookupCase.Expected(
            character: character, working: style.pose(for: "working", agent: agent).stem, from: from)
        #expect(got == lookup.expect[agent.rawValue], "\(name): \(agent)")
    }
    #expect((warning?.contains(styleFile.path) ?? false) == lookup.warns, "\(name): warning \(warning ?? "nil")")
}

@Test func theUserCharactersFolderSitsBesideTheTrackerSocket() {
    let folder = userCharactersFolder(trackerSocket: "/Users/alex/Library/Application Support/app.id/tracker.sock")
    #expect(folder.path == "/Users/alex/Library/Application Support/app.id/characters")
}

@Test func theBundledCharacterStandsInForMissingFrames() throws {
    let (folder, style) = try brambleCharacter(
        stem: { "Bramble-\($0)" }, frames: ["Bramble-idle": [[1, 2, 3, 255]]])
    defer { try? FileManager.default.removeItem(at: folder) }
    let dock = Dock(style: style, user: folder)
    let kit = repoStyle.pose(for: "working", agent: .claude)

    for id in ["a", "b"] {
        dock.apply([
            try desktopSession(id, status: "working"), try desktopSession("c", status: "idle"),
            try desktopSession("codex-d", status: "working"),
        ])
        #expect(Set(dock.controller.heldFrames.keys) == [
            kit, Pose(character: "Bramble", stem: "Bramble-idle"), repoStyle.pose(for: "working", agent: .codex),
        ])
        let sprite = try #require(try dock.sprite(id).sublayers?.first)
        let drawn = try #require(sprite.contents) as AnyObject
        let isHeldFrame = drawn === dock.controller.heldFrames[kit]?.frames.first
        #expect(isHeldFrame)
    }
    #expect(style.poses(of: "Kit") == repoStyle.poses(of: "Kit"))
}

@Test func aDockWithoutAnyFramesDrawsNoFigure() throws {
    let dock = Dock(assets: temporaryPath())
    dock.apply([try desktopSession("a")])
    dock.apply([try desktopSession("a", status: "done")])
    #expect(dock.controller.heldFrames.isEmpty)
    #expect(!dock.controller.isLoadingFrames)
}
