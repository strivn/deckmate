import CoreGraphics

public func shelfFrame(visibleFrame: CGRect, shelfSize: CGSize) -> CGRect {
    let x = visibleFrame.maxX - shelfSize.width
    let y = visibleFrame.minY + (0.5 * visibleFrame.height - shelfSize.height / 2).rounded(.down)
    return keptInside(CGRect(x: x, y: y, width: shelfSize.width, height: shelfSize.height), visibleFrame)
}

public func shelfFrame(visibleFrame: CGRect, shelfSize: CGSize, place: DockPlace?) -> CGRect {
    guard let place else { return shelfFrame(visibleFrame: visibleFrame, shelfSize: shelfSize) }
    let x = visibleFrame.minX + (place.across * visibleFrame.width).rounded()
    let top = visibleFrame.maxY - (place.down * visibleFrame.height).rounded()
    let wanted = CGRect(x: x, y: top - shelfSize.height, width: shelfSize.width, height: shelfSize.height)
    return keptInside(wanted, visibleFrame)
}

func keptInside(_ frame: CGRect, _ visible: CGRect) -> CGRect {
    let x = max(min(frame.minX, visible.maxX - frame.width), visible.minX)
    let y = min(max(frame.minY, visible.minY), visible.maxY - frame.height)
    return CGRect(x: x, y: y, width: frame.width, height: frame.height)
}
