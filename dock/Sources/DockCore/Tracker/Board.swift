import Foundation

public struct BoardSession: Decodable, Equatable, Sendable {
    public let id: String
    public let label: String
    public let short: String?
    public let surface: String
    public let status: String
    public let startedAt: Double?
    public let changedAt: Double?
    public let open: OpenTarget?
    public let said: String?
    public let ask: String?
    public let group: String?
    public let parent: String?
}

extension BoardSession {
    private enum CodingKeys: String, CodingKey {
        case id, label, short, surface, status, startedAt, changedAt, open, place, said, ask, group, parent
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        label = try container.decode(String.self, forKey: .label)
        short = try? container.decodeIfPresent(String.self, forKey: .short)
        surface = try container.decode(String.self, forKey: .surface)
        status = try container.decodeIfPresent(String.self, forKey: .status) ?? "idle"
        startedAt = try container.decodeIfPresent(Double.self, forKey: .startedAt)
        changedAt = try container.decodeIfPresent(Double.self, forKey: .changedAt)
        let target = try? container.decodeIfPresent(OpenTarget.self, forKey: .open)
        if case .app(let bundleID, _) = target {
            open = .app(bundleID: bundleID, place: try? container.decodeIfPresent(AppPlace.self, forKey: .place))
        } else {
            open = target
        }
        said = try? container.decodeIfPresent(String.self, forKey: .said)
        ask = try? container.decodeIfPresent(String.self, forKey: .ask)
        group = try? container.decodeIfPresent(String.self, forKey: .group)
        parent = try? container.decodeIfPresent(String.self, forKey: .parent)
    }
}

public struct Board: Decodable, Equatable, Sendable {
    public let version: Int
    public let sessions: [BoardSession]
    public let dismissed: Int
}

extension Board {
    private enum CodingKeys: String, CodingKey {
        case version, sessions, dismissed
    }

    private struct Skipped: Decodable {
        init(from decoder: any Decoder) throws {}
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        version = try container.decode(Int.self, forKey: .version)
        var list = try container.nestedUnkeyedContainer(forKey: .sessions)
        var sessions: [BoardSession] = []
        while !list.isAtEnd {
            if let session = try? list.decode(BoardSession.self) {
                sessions.append(session)
            } else {
                _ = try list.decode(Skipped.self)
            }
        }
        self.sessions = sessions
        dismissed = (try? container.decodeIfPresent(Int.self, forKey: .dismissed)) ?? 0
    }
}

public func decodeBoard(_ data: Data) throws -> Board {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    return try decoder.decode(Board.self, from: data)
}

public let supportedBoardVersion = 4
