import AppKit

public let captionFontSize: CGFloat = 10

public enum Marquee {
    public static let hold: TimeInterval = 8
    public static let speed: CGFloat = 24
}

public func captionTextWidth(_ label: String) -> CGFloat {
    textWidth(label, size: captionFontSize)
}

func textWidth(_ text: String, size: CGFloat, weight: NSFont.Weight = .regular) -> CGFloat {
    let font = NSFont.systemFont(ofSize: size, weight: weight)
    return NSAttributedString(string: text, attributes: [.font: font]).size().width.rounded(.up)
}

public func marqueeAnimation(textWidth: CGFloat, windowWidth: CGFloat, gap: CGFloat) -> CAKeyframeAnimation? {
    guard textWidth > windowWidth else { return nil }
    let distance = textWidth + gap
    let duration = Marquee.hold + distance / Marquee.speed
    let scroll = CAKeyframeAnimation(keyPath: "transform.translation.x")
    scroll.values = [0, 0, -distance]
    scroll.keyTimes = [0, NSNumber(value: Marquee.hold / duration), 1]
    scroll.calculationMode = .linear
    scroll.duration = duration
    scroll.repeatCount = .infinity
    scroll.isRemovedOnCompletion = false
    return scroll
}
