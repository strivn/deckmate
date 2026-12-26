import AppKit
import IOSurface

public typealias DragPreviewPresenter = @MainActor (_ preview: (image: IOSurface?, at: CGPoint)?) -> Void

public enum DragPreviewMetrics {
    public static let size: CGFloat = ShelfMetrics.tile
    public static let badge: CGFloat = 20
}

@MainActor
public final class DragPreview {
    public let panel: DockPanel
    private let sprite = CALayer()
    private let badge = CAShapeLayer()

    private static let side = DragPreviewMetrics.size + DragPreviewMetrics.badge

    public init() {
        let frame = CGRect(x: 0, y: 0, width: Self.side, height: Self.side)
        panel = makeFloatingPanel(frame: frame)
        panel.ignoresMouseEvents = true
        let content = NSView(frame: frame)
        content.wantsLayer = true
        let inset = DragPreviewMetrics.badge / 2
        sprite.name = "preview-sprite"
        sprite.frame = CGRect(x: inset, y: inset, width: DragPreviewMetrics.size, height: DragPreviewMetrics.size)
        sprite.contentsGravity = .resizeAspect
        let diameter = DragPreviewMetrics.badge
        badge.name = "dismiss-badge"
        badge.frame = CGRect(x: sprite.frame.maxX - diameter / 2, y: sprite.frame.maxY - diameter / 2,
                             width: diameter, height: diameter)
        badge.path = CGPath(ellipseIn: CGRect(x: 0, y: 0, width: diameter, height: diameter), transform: nil)
        badge.fillColor = NSColor.systemRed.cgColor
        let cross = CAShapeLayer()
        let arm = diameter * 0.2
        let crossPath = CGMutablePath()
        crossPath.move(to: CGPoint(x: diameter / 2 - arm, y: diameter / 2 - arm))
        crossPath.addLine(to: CGPoint(x: diameter / 2 + arm, y: diameter / 2 + arm))
        crossPath.move(to: CGPoint(x: diameter / 2 - arm, y: diameter / 2 + arm))
        crossPath.addLine(to: CGPoint(x: diameter / 2 + arm, y: diameter / 2 - arm))
        cross.path = crossPath
        cross.strokeColor = NSColor.white.cgColor
        cross.lineWidth = 2
        cross.lineCap = .round
        badge.addSublayer(cross)
        content.layer?.addSublayer(sprite)
        content.layer?.addSublayer(badge)
        panel.contentView = content
    }

    public func show(image: IOSurface?, at: CGPoint) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        sprite.contents = image
        sprite.contentsScale = panel.backingScaleFactor
        CATransaction.commit()
        let half = Self.side / 2
        panel.setFrameOrigin(CGPoint(x: (at.x - half).rounded(), y: (at.y - half).rounded()))
    }
}

@MainActor
public func presentDragPreviewOnScreen() -> DragPreviewPresenter {
    var preview: DragPreview?
    return { request in
        guard let request else {
            preview?.panel.orderOut(nil)
            return
        }
        let current = preview ?? DragPreview()
        preview = current
        current.show(image: request.image, at: request.at)
        current.panel.orderFrontRegardless()
    }
}
