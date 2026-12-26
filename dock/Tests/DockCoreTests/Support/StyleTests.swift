import DockCore
import Foundation
import Testing

@Test func anUnknownStatusRanksWithIdle() throws {
    let unknown = try boardSession(id: "unknown", status: "unknown", changedAt: 200)
    let idle = try boardSession(id: "idle", status: "idle", changedAt: 100)
    let working = try boardSession(id: "working", status: "working", changedAt: 100)

    #expect(mostUrgent([unknown, working])?.id == "working", "board order unknown, working")
    #expect(mostUrgent([working, unknown])?.id == "working", "board order working, unknown")
    #expect(mostUrgent([unknown, idle])?.id == "unknown", "board order unknown, idle")
    #expect(mostUrgent([idle, unknown])?.id == "unknown", "board order idle, unknown")
}

@Test func aMissingStyleFileThrows() {
    let missing = FileManager.default.temporaryDirectory
        .appendingPathComponent("deckmate-dock-tests-\(UUID().uuidString)/style.json")
    #expect(throws: (any Error).self) { try DockStyle.load(from: missing) }
}

private func repoStyle(without key: String, under path: [String] = [], setting value: Any? = nil) throws -> URL {
    var style = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: repoStyleURL)) as? [String: Any])
    func removing(_ key: String, under path: [String], in object: [String: Any]) throws -> [String: Any] {
        var object = object
        guard let first = path.first else {
            try #require(object.removeValue(forKey: key) != nil, "the style file has no \(key)")
            object[key] = value
            return object
        }
        let inner = try #require(object[first] as? [String: Any], "the style file has no object \(first)")
        object[first] = try removing(key, under: Array(path.dropFirst()), in: inner)
        return object
    }
    style = try removing(key, under: path, in: style)
    let folder = FileManager.default.temporaryDirectory
        .appendingPathComponent("deckmate-dock-tests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let file = folder.appendingPathComponent("style.json")
    try JSONSerialization.data(withJSONObject: style).write(to: file)
    return file
}

@Test(arguments: [
    (key: "poses", path: [String]()),
    (key: "colours", path: []),
    (key: "marquee_gap", path: []),
    (key: "dock", path: ["colours"]),
])
func aStyleFileMissingAPartSaysWhich(key: String, path: [String]) throws {
    let file = try repoStyle(without: key, under: path)
    defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
    let error = try #require(throws: DockStyleError.self) { try DockStyle.load(from: file) }
    #expect(String(describing: error).contains(key), "error says \(String(describing: error)), wanted \(key)")
}

@Test func aStyleFileWithAWrongOrMissingValueSaysWhich() throws {
    let poses = ["poses", repoStyle.character(of: .claude)]
    let wrong: [(path: [String], key: String, value: Any?)] = [
        ([], "marquee_gap", 2.5), (["colours", "dock"], "idle", "grey"), (poses, "idle", ""),
        (["colours", "dock"], "idle", nil), (poses, "idle", nil),
    ]
    for (path, key, value) in wrong {
        let file = try repoStyle(without: key, under: path, setting: value)
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        let error = try #require(throws: DockStyleError.self) { try DockStyle.load(from: file) }
        let text = String(describing: error)
        #expect(path.allSatisfy(text.contains) && text.contains(key), "error says \(text), wanted \(path) \(key)")
    }
}

@Test func aStyleFileMissingSeveralPartsNamesEach() throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent("deckmate-style-\(UUID().uuidString).json")
    defer { try? FileManager.default.removeItem(at: file) }
    let characters = Dictionary(uniqueKeysWithValues: Agent.allCases.map { ($0.rawValue, repoStyle.character(of: $0)) })
    try JSONSerialization.data(withJSONObject: ["characters": characters]).write(to: file)

    let error = try #require(throws: DockStyleError.self) { try DockStyle.load(from: file) }

    let text = String(describing: error)
    for part in ["poses.", "colours.dock", "marquee_gap"] { #expect(text.contains(part), "error says \(text)") }
}
