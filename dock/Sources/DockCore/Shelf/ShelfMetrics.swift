import AppKit

enum ShelfMetrics {
    static let width: CGFloat = tile + 2 * sideMargin
    static let sideMargin: CGFloat = 4
    static let padding: CGFloat = 4
    static let tile: CGFloat = 64
    static let gap: CGFloat = 2
    static let sprite: CGFloat = 48
    static let caption: CGFloat = 12
    static let captionInset: CGFloat = 4
    static let captionY: CGFloat = 2
    static let spriteX: CGFloat = captionInset
    static let spriteY: CGFloat = captionY + caption
    static let dot: CGFloat = 6
    static let dotX: CGFloat = spriteX + sprite + 2
}

public func shelfSize(sessionCount: Int) -> CGSize {
    let count = CGFloat(max(sessionCount, 0))
    let gaps = CGFloat(max(sessionCount - 1, 0))
    let height = ShelfMetrics.padding * 2 + stripHeight + ShelfMetrics.tile * count + ShelfMetrics.gap * gaps
    return CGSize(width: ShelfMetrics.width, height: height)
}

public struct RowLayout: Equatable, Sendable {
    public let dot: CGRect
    public let sprite: CGRect
    public let caption: CGRect
}

public func rowLayout() -> RowLayout {
    let caption = CGRect(
        x: ShelfMetrics.captionInset, y: ShelfMetrics.captionY,
        width: ShelfMetrics.tile - 2 * ShelfMetrics.captionInset, height: ShelfMetrics.caption)
    let sprite = CGRect(
        x: ShelfMetrics.spriteX, y: caption.maxY, width: ShelfMetrics.sprite, height: ShelfMetrics.sprite)
    let dot = CGRect(
        x: ShelfMetrics.dotX, y: sprite.midY - ShelfMetrics.dot / 2,
        width: ShelfMetrics.dot, height: ShelfMetrics.dot)
    return RowLayout(dot: dot, sprite: sprite, caption: caption)
}
