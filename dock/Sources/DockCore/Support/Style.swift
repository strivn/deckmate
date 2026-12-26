import CoreGraphics
import Foundation

public struct DockStyle: Sendable {
    public static let statuses = [
        "working", "planning", "question", "permission", "plan-question", "plan-permission", "done", "error", "idle",
    ]

    public let marqueeGap: CGFloat
    public let framesPerSecond: Double
    private let characters: [Agent: String]
    private let poses: [Agent: [String: Pose]]
    private let bundledPoses: [Agent: [String: Pose]]
    private let dotColours: [String: UInt32]

    public static func load(from url: URL) throws -> DockStyle {
        let data: Data
        do {
            data = try Data(contentsOf: url)
        } catch {
            throw DockStyleError("cannot read style file \(url.path): \(error.localizedDescription)")
        }
        return try parse(data, path: url.path)
    }

    private static func parse(_ data: Data, path: String, over bundled: DockStyle? = nil) throws -> DockStyle {
        let file = try decodeFile(data, path: path)
        let characters = try chosenCharacters(in: file, path: path)
        let (gap, poses, dotColours) = try resolveStatuses(file, characters: characters, path: path)
        let framesPerSecond = try readFramesPerSecond(data, path: path)
        return DockStyle(
            marqueeGap: gap, framesPerSecond: framesPerSecond, characters: characters, poses: poses,
            bundledPoses: bundled?.poses ?? poses, dotColours: dotColours)
    }

    private struct File: Decodable {
        struct Colours: Decodable { let dock: [String: String]? }
        let characters: [String: String]?
        let poses: [String: [String: String]]?
        let colours: Colours?
        let marqueeGap: CGFloat?
    }

    private static func decodeFile(_ data: Data, path: String) throws -> File {
        let file: File
        do {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            file = try decoder.decode(File.self, from: data)
        } catch {
            throw DockStyleError("cannot read style file \(path): \(error.localizedDescription)")
        }
        return file
    }

    private static func chosenCharacters(in file: File, path: String) throws -> [Agent: String] {
        var characters: [Agent: String] = [:]
        for agent in Agent.allCases {
            let name = file.characters?[agent.rawValue]
            guard let name, isFolderName(name) else {
                let found = name.map { "\"\($0)\"" } ?? "missing"
                throw DockStyleError("style file \(path): characters.\(agent.rawValue) is \(found), not one folder name")
            }
            characters[agent] = name
        }
        return characters
    }

    private static func resolveStatuses(
        _ file: File, characters: [Agent: String], path: String
    ) throws -> (gap: CGFloat, poses: [Agent: [String: Pose]], dotColours: [String: UInt32]) {
        let stems = file.poses ?? [:]
        let colours = file.colours?.dock ?? [:]
        let missingColours = statuses.filter { colours[$0] == nil }
        var missing: [String] = []
        for character in Set(characters.values).sorted() {
            guard let byStatus = stems[character] else {
                missing.append("poses.\(character)")
                continue
            }
            let missingPoses = statuses.filter { byStatus[$0] == nil }
            if !missingPoses.isEmpty {
                missing.append("poses.\(character) for \(missingPoses.joined(separator: ", "))")
            }
        }
        if !missingColours.isEmpty { missing.append("colours.dock for \(missingColours.joined(separator: ", "))") }
        if file.marqueeGap == nil { missing.append("marquee_gap") }
        guard missing.isEmpty, let gap = file.marqueeGap else {
            throw DockStyleError("style file \(path) is missing \(missing.joined(separator: "; "))")
        }
        guard gap >= 0, gap == gap.rounded() else {
            throw DockStyleError("style file \(path): marquee_gap is \(gap), not a whole number from 0 up")
        }
        var poses: [Agent: [String: Pose]] = [:]
        var dotColours: [String: UInt32] = [:]
        for status in statuses {
            for (agent, character) in characters {
                let stem = stems[character]![status]!
                guard !stem.isEmpty else {
                    throw DockStyleError("style file \(path): poses.\(character).\(status) is empty, not a pose")
                }
                poses[agent, default: [:]][status] = Pose(character: character, stem: stem)
            }
            let text = colours[status]!
            guard let colour = parseHexColour(text) else {
                throw DockStyleError("style file \(path): colours.dock.\(status) is \"\(text)\", not #RRGGBB")
            }
            dotColours[status] = colour
        }
        return (gap, poses, dotColours)
    }

    private static func readFramesPerSecond(_ data: Data, path: String) throws -> Double {
        let dockFPS = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["dock_fps"]
        switch dockFPS {
        case nil:
            return defaultFramesPerSecond
        case let number as NSNumber where CFGetTypeID(number) == CFNumberGetTypeID() && number.doubleValue > 0:
            return number.doubleValue
        case let other?:
            throw DockStyleError("style file \(path): dock_fps is \(other), not a number above 0")
        }
    }

    public static func load(bundled: URL, user: URL) throws -> (style: DockStyle, warning: String?) {
        let base = try load(from: bundled)
        guard FileManager.default.fileExists(atPath: user.path) else { return (base, nil) }
        do {
            var merged = try JSONSerialization.jsonObject(with: Data(contentsOf: bundled)) as? [String: Any] ?? [:]
            guard let override = try JSONSerialization.jsonObject(with: Data(contentsOf: user)) as? [String: Any] else {
                throw DockStyleError("style file \(user.path) is not a JSON object")
            }
            for key in ["characters", "poses"] where override[key] != nil {
                guard let entries = override[key] as? [String: Any] else {
                    throw DockStyleError("style file \(user.path): \(key) is not an object")
                }
                merged[key] = (merged[key] as? [String: Any] ?? [:]).merging(entries) { $1 }
            }
            return (try parse(try JSONSerialization.data(withJSONObject: merged), path: user.path, over: base), nil)
        } catch {
            return (base, "not using your style file \(user.path) (\(error)); using the bundled style")
        }
    }

    public func character(of agent: Agent) -> String {
        characters[agent]!
    }

    public func pose(for status: String, agent: Agent) -> Pose {
        let byStatus = poses[agent]!
        return byStatus[status] ?? byStatus["permission"]!
    }

    public func bundledPose(for status: String, agent: Agent) -> Pose {
        let byStatus = bundledPoses[agent]!
        return byStatus[status] ?? byStatus["permission"]!
    }

    public func poses(of character: String) -> Set<Pose> {
        Set((Array(poses.values) + Array(bundledPoses.values)).flatMap(\.values).filter { $0.character == character })
    }

    public func dotColour(for status: String) -> CGColor {
        let value = dotColours[status] ?? dotColours["permission"]!
        return CGColor(
            srgbRed: CGFloat((value >> 16) & 0xFF) / 255,
            green: CGFloat((value >> 8) & 0xFF) / 255,
            blue: CGFloat(value & 0xFF) / 255,
            alpha: 1
        )
    }
}

public struct DockStyleError: Error, CustomStringConvertible {
    public let description: String
    init(_ description: String) { self.description = description }
}

private func isFolderName(_ name: String) -> Bool {
    !name.isEmpty && !name.contains("/") && !name.hasPrefix(".")
}

private func parseHexColour(_ text: String) -> UInt32? {
    let digits = text.dropFirst()
    guard text.hasPrefix("#"), digits.count == 6, digits.allSatisfy(\.isHexDigit) else { return nil }
    return UInt32(digits, radix: 16)
}

public func styleFilePath(arguments: [String]) -> String? {
    flagValue("--style", in: arguments)
}
