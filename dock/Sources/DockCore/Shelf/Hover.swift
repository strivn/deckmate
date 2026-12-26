import AppKit

public enum HoverLabel {
    public static let height: CGFloat = 26
    public static let cornerRadius: CGFloat = 8
    public static let padding: CGFloat = 12
    public static let arrowLength: CGFloat = 6
    public static let arrowBase: CGFloat = 10
    public static let gap: CGFloat = 4
    public static let fontSize: CGFloat = 13
    public static let maxTextWidth: CGFloat = 320
    public static let maxLines = 2
    public static let lineHeight: CGFloat = 16
    public static let lineAlpha: CGFloat = 0.7
}

public func statusLine(for session: BoardSession, now: Double) -> String {
    let words = statusWords(session.status)
    guard let since = session.changedAt, let lasted = durationWords(now - since) else { return words }
    return "\(words) · \(lasted)"
}

private func durationWords(_ seconds: Double) -> String? {
    guard let minutes = Int(exactly: (max(seconds, 0) / 60).rounded(.down)) else { return nil }
    let (hours, days) = (minutes / 60, minutes / (24 * 60))
    if days > 0 { return days == 1 ? "1 day" : "\(days) days" }
    if hours > 0 { return minutes % 60 == 0 ? "\(hours) h" : "\(hours) h \(minutes % 60) min" }
    return minutes > 0 ? "\(minutes) min" : "under 1 min"
}

public func hoverLine(for session: BoardSession) -> String? {
    let said = ["done", "idle"].contains(session.status) ? session.said : nil
    let folded = [session.ask, said].map { $0?.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
    return folded.compactMap { $0 }.first { !$0.isEmpty }
}

public struct LabelLayout: Equatable, Sendable {
    public let name: String
    public let lines: [String]
}

public func layoutLabel(
    name: String, status: String, line: String?, width: (String) -> CGFloat = labelTextWidth
) -> LabelLayout {
    var lines: [String] = []
    var rest = Substring(line ?? "").drop { $0 == " " }.trimmingTrailingSpaces()
    while !rest.isEmpty {
        guard lines.count < HoverLabel.maxLines - 1, width(String(rest)) > HoverLabel.maxTextWidth else {
            lines.append(cutToFit(String(rest), width: width))
            break
        }
        let fits = rest.prefix(longestFittingPrefix(rest, suffix: "", width: width))
        let breakAt = rest[fits.endIndex...].first == " " ? fits.endIndex : lastBreak(in: fits) ?? fits.endIndex
        lines.append(String(rest[..<breakAt].trimmingTrailingSpaces()))
        rest = rest[breakAt...].drop { $0 == " " }
    }
    return LabelLayout(name: cutToFit(name, width: width), lines: [cutToFit(status, width: width)] + lines)
}

private func lastBreak(in text: Substring) -> Substring.Index? {
    text.indices.reversed().lazy
        .compactMap { index in text[index] == " " ? index : text[index] == "/" ? text.index(after: index) : nil }
        .first { $0 > text.startIndex }
}

private func cutToFit(_ text: String, width: (String) -> CGFloat) -> String {
    guard width(text) > HoverLabel.maxTextWidth else { return text }
    let count = longestFittingPrefix(Substring(text), suffix: "…", width: width)
    return String(text.prefix(count).trimmingTrailingSpaces()) + "…"
}

private func longestFittingPrefix(_ text: Substring, suffix: String, width: (String) -> CGFloat) -> Int {
    var (low, high) = (1, text.count)
    while low < high {
        let mid = (low + high + 1) / 2
        if width(String(text.prefix(mid)) + suffix) <= HoverLabel.maxTextWidth { low = mid } else { high = mid - 1 }
    }
    return low
}

extension Substring {
    fileprivate func trimmingTrailingSpaces() -> Substring {
        var trimmed = self
        while trimmed.last == " " { trimmed.removeLast() }
        return trimmed
    }
}

public func labelFrame(
    layout: LabelLayout, tileFrame: CGRect, visibleFrame: CGRect? = nil,
    width: (String) -> CGFloat = labelTextWidth
) -> CGRect {
    let textWidth = ([layout.name] + layout.lines).map(width).max() ?? 0
    let height = HoverLabel.height + HoverLabel.lineHeight * CGFloat(layout.lines.count)
    let labelWidth = textWidth + 2 * HoverLabel.padding + HoverLabel.arrowLength
    var frame = CGRect(
        x: tileFrame.minX - HoverLabel.gap - labelWidth, y: tileFrame.midY - height / 2,
        width: labelWidth, height: height)
    if let visibleFrame, frame.minX < visibleFrame.minX { frame.origin.x = tileFrame.maxX + HoverLabel.gap }
    return frame
}

public func labelTextWidth(_ text: String) -> CGFloat {
    textWidth(text, size: HoverLabel.fontSize)
}

public typealias LabelPresenter = @MainActor (
    _ label: (text: String, status: String, line: String?, tileFrame: CGRect)?
) -> Void

@MainActor
public func presentLabelOnScreen() -> LabelPresenter {
    var parts: LabelParts?
    return { label in
        guard let label else {
            parts?.panel.orderOut(nil)
            return
        }
        let current = parts ?? LabelParts()
        parts = current
        let layout = layoutLabel(name: label.text, status: label.status, line: label.line)
        let tileCentre = CGPoint(x: label.tileFrame.midX, y: label.tileFrame.midY)
        let screen = NSScreen.screens.first { $0.frame.contains(tileCentre) }
        let frame = labelFrame(layout: layout, tileFrame: label.tileFrame, visibleFrame: screen?.visibleFrame)
        let opensRight = frame.minX > label.tileFrame.midX
        let shape = labelShape(size: frame.size, arrowOnLeft: opensRight)

        CATransaction.begin()
        CATransaction.setDisableActions(true)
        current.panel.setFrame(frame, display: false)
        current.material.maskImage = NSImage(size: frame.size, flipped: false) { _ in
            guard let context = NSGraphicsContext.current?.cgContext else { return false }
            context.addPath(shape)
            context.setFillColor(.black)
            context.fillPath()
            return true
        }
        current.rim.frame = CGRect(origin: .zero, size: frame.size)
        current.rim.path = shape
        let rows = [layout.name] + layout.lines
        let textHeight = current.name.fittingSize.height
        let bottom = ((frame.height - textHeight - HoverLabel.lineHeight * CGFloat(layout.lines.count)) / 2).rounded()
        for (index, field) in ([current.name] + current.lines).enumerated() {
            field.isHidden = index >= rows.count
            guard index < rows.count else { continue }
            field.stringValue = rows[index]
            field.frame = CGRect(
                x: opensRight ? HoverLabel.arrowLength : 0,
                y: bottom + HoverLabel.lineHeight * CGFloat(rows.count - 1 - index),
                width: frame.width - HoverLabel.arrowLength, height: textHeight)
        }
        CATransaction.commit()
        current.panel.display()
        current.panel.orderFrontRegardless()
    }
}

@MainActor
private struct LabelParts {
    let panel: DockPanel
    let material: NSVisualEffectView
    let rim: CAShapeLayer
    let name: NSTextField
    let lines: [NSTextField]

    init() {
        let start = CGRect(x: 0, y: 0, width: HoverLabel.height, height: HoverLabel.height)
        panel = makeFloatingPanel(frame: start)
        panel.ignoresMouseEvents = true

        let container = NSView(frame: start)
        container.wantsLayer = true
        container.autoresizingMask = [.width, .height]

        material = NSVisualEffectView(frame: start)
        material.material = .hudWindow
        material.blendingMode = .behindWindow
        material.state = .active
        material.appearance = NSAppearance(named: .darkAqua)
        material.autoresizingMask = [.width, .height]
        container.addSubview(material)

        rim = CAShapeLayer()
        rim.fillColor = nil
        rim.strokeColor = NSColor.white.withAlphaComponent(0.25).cgColor
        rim.lineWidth = 1
        rim.zPosition = 1
        container.layer?.addSublayer(rim)

        name = makeLabelRow(color: .white)
        lines = (0..<1 + HoverLabel.maxLines).map { _ in
            makeLabelRow(color: NSColor.white.withAlphaComponent(HoverLabel.lineAlpha))
        }
        for row in [name] + lines { container.addSubview(row) }

        panel.contentView = container
    }
}

@MainActor
private func makeLabelRow(color: NSColor) -> NSTextField {
    let row = NSTextField(labelWithString: "")
    row.font = NSFont.systemFont(ofSize: HoverLabel.fontSize)
    row.textColor = color
    row.alignment = .center
    row.lineBreakMode = .byClipping
    return row
}

private func labelShape(size: CGSize, arrowOnLeft: Bool) -> CGPath {
    let bounds = CGRect(origin: .zero, size: size).insetBy(dx: 0.5, dy: 0.5)
    let bubble = CGPath(
        roundedRect: CGRect(
            x: bounds.minX, y: bounds.minY, width: bounds.width - HoverLabel.arrowLength, height: bounds.height),
        cornerWidth: HoverLabel.cornerRadius, cornerHeight: HoverLabel.cornerRadius, transform: nil)
    let arrowBase = min(HoverLabel.arrowBase, bounds.height - 2 * HoverLabel.cornerRadius)
    let arrow = CGMutablePath()
    let base = bounds.maxX - HoverLabel.arrowLength
    arrow.move(to: CGPoint(x: base, y: bounds.midY - arrowBase / 2))
    arrow.addLine(to: CGPoint(x: bounds.maxX, y: bounds.midY))
    arrow.addLine(to: CGPoint(x: base, y: bounds.midY + arrowBase / 2))
    arrow.closeSubpath()
    let shape = bubble.union(arrow)
    guard arrowOnLeft else { return shape }
    var mirror = CGAffineTransform(translationX: size.width, y: 0).scaledBy(x: -1, y: 1)
    return shape.copy(using: &mirror) ?? shape
}
