import AppKit

public enum ShelfRow: Equatable, Sendable {
    case divider(group: String)
    case tile(id: String, child: Bool)
}

public let othersGroup = "Others"

public func shelfRows(_ sessions: [BoardSession], groupOrder: [String] = []) -> [ShelfRow] {
    guard sessions.contains(where: { $0.group != nil }) else {
        return sessions.map { .tile(id: $0.id, child: false) }
    }
    let groups = orderedGroups(sessions, groupOrder: groupOrder)
    var rows: [ShelfRow] = []
    for group in groups {
        rows.append(.divider(group: group))
        let members = sessions.filter { ($0.group ?? othersGroup) == group }
        let claude = members.filter { Agent(sessionID: $0.id) == .claude }
        let codex = members.filter { Agent(sessionID: $0.id) == .codex }
        rows += clusterRows(claude) + clusterRows(codex)
    }
    return rows
}

private func orderedGroups(_ sessions: [BoardSession], groupOrder: [String]) -> [String] {
    var firstStart: [String: Double] = [:]
    var seen: [String] = []
    for session in sessions {
        let group = session.group ?? othersGroup
        if firstStart[group] == nil { seen.append(group) }
        firstStart[group] = min(firstStart[group] ?? .infinity, session.startedAt ?? 0)
    }
    let known = groupOrder.filter { firstStart[$0] != nil }
    let newestFirst = seen.filter { !known.contains($0) }.enumerated().sorted { a, b in
        let (startA, startB) = (firstStart[a.element]!, firstStart[b.element]!)
        return startA != startB ? startA > startB : a.offset < b.offset
    }
    return newestFirst.map(\.element) + known
}

private func clusterRows(_ cluster: [BoardSession]) -> [ShelfRow] {
    let ids = Set(cluster.map(\.id))
    let topIDs = Set(cluster.filter { $0.parent.map { !ids.contains($0) } ?? true }.map(\.id))
    let isChild = { (session: BoardSession) in session.parent.map(topIDs.contains) ?? false }
    var rows: [ShelfRow] = []
    for parent in cluster where !isChild(parent) {
        rows.append(.tile(id: parent.id, child: false))
        for child in cluster where child.parent == parent.id && isChild(child) {
            rows.append(.tile(id: child.id, child: true))
        }
    }
    return rows
}

enum GroupMetrics {
    static let divider: CGFloat = 14
    static let child: CGFloat = 48
    static let fontSize = captionFontSize
    static let nameAlpha: CGFloat = 0.7
    static let lineAlpha: CGFloat = 0.3
    static let space: CGFloat = 8
    static let lineGap: CGFloat = 4
}

func rowHeight(_ row: ShelfRow) -> CGFloat {
    switch row {
    case .divider: GroupMetrics.divider
    case .tile(_, let child): child ? GroupMetrics.child : ShelfMetrics.tile
    }
}

public func shelfGeometry(_ rows: [ShelfRow]) -> (size: CGSize, frames: [CGRect]) {
    let heights = rows.map(rowHeight)
    let spaced = rows.indices.map { index -> Bool in
        guard index > 0, case .divider = rows[index] else { return false }
        return true
    }
    let content = heights.reduce(0, +) + ShelfMetrics.gap * CGFloat(max(rows.count - 1, 0))
        + GroupMetrics.space * CGFloat(spaced.filter { $0 }.count)
    let size = CGSize(width: ShelfMetrics.width, height: ShelfMetrics.padding * 2 + stripHeight + content)
    var top = size.height - ShelfMetrics.padding - stripHeight
    var frames: [CGRect] = []
    for (height, isSpaced) in zip(heights, spaced) {
        if isSpaced { top -= GroupMetrics.space }
        frames.append(CGRect(x: ShelfMetrics.sideMargin, y: top - height, width: ShelfMetrics.tile, height: height))
        top -= height + ShelfMetrics.gap
    }
    return (size, frames)
}

public func childRowLayout() -> (row: RowLayout, dash: CGRect) {
    let caption = CGRect(x: 14, y: ShelfMetrics.captionY, width: 46, height: ShelfMetrics.caption)
    let side: CGFloat = 32
    let sprite = CGRect(x: caption.midX - side / 2, y: caption.maxY, width: side, height: side)
    let dot = CGRect(
        x: sprite.maxX + 2, y: sprite.midY - ShelfMetrics.dot / 2, width: ShelfMetrics.dot, height: ShelfMetrics.dot)
    let dash = CGRect(x: 2, y: sprite.midY - 7, width: 10, height: 14)
    return (RowLayout(dot: dot, sprite: sprite, caption: caption), dash)
}
