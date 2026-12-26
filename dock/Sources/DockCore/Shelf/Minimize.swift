import AppKit

public struct StripLayout: Equatable, Sendable {
    public let minimize: CGRect
    public let grip: CGRect
}

public let stripHeight: CGFloat = 20

func waitsForUser(_ status: String) -> Bool {
    ["question", "permission", "plan-question", "plan-permission"].contains(status)
}

enum Badge {
    static let fontSize = captionFontSize
    static let height: CGFloat = 13
    static let padding: CGFloat = 4
    static let inset: CGFloat = 2
}

public func stripLayout() -> StripLayout {
    let minimize = CGRect(x: ShelfMetrics.tile - stripHeight, y: 0, width: stripHeight, height: stripHeight)
    let grip = CGRect(x: 4, y: 0, width: minimize.minX - 4 - 4, height: stripHeight)
    return StripLayout(minimize: minimize, grip: grip)
}

public func mostUrgent(_ sessions: [BoardSession]) -> BoardSession? {
    func rank(_ session: BoardSession) -> Int {
        switch session.status {
        case let status where waitsForUser(status): return 0
        case "error": return 1
        case "done": return 2
        case "working", "planning": return 3
        default: return 4
        }
    }
    func key(_ session: BoardSession) -> (Int, Double) {
        (rank(session), -(session.changedAt ?? -.infinity))
    }
    return sessions.min { key($0) < key($1) }
}
