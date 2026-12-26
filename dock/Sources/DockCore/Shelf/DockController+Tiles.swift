import AppKit

extension DockController {
    func placeStrip(shelfHeight: CGFloat) {
        let strip = placedStrip(shelfHeight: shelfHeight)
        gripBar.frame = CGRect(x: strip.grip.midX - 9, y: strip.grip.midY - 1.5, width: 18, height: 3)
        let button = strip.minimize
        minimizeButton.frame = button
        let mid = CGPoint(x: button.width / 2, y: button.height / 2)
        let tip: CGFloat = isMinimized ? 2.5 : -2.5
        let chevron = CGMutablePath()
        chevron.move(to: CGPoint(x: mid.x - 5, y: mid.y - tip))
        chevron.addLine(to: CGPoint(x: mid.x, y: mid.y + tip))
        chevron.addLine(to: CGPoint(x: mid.x + 5, y: mid.y - tip))
        minimizeButton.path = chevron
    }

    func placeBadge(hiding hidden: [BoardSession], on tile: CGRect?) {
        badge.isHidden = !isMinimized || hidden.isEmpty
        guard !badge.isHidden, let tile else { return }
        let waits = hidden.contains { waitsForUser($0.status) }
        let text = waits ? "+\(hidden.count) !" : "+\(hidden.count)"
        let red = NSColor(cgColor: style.dotColour(for: "permission"))?.blended(withFraction: 0.2, of: .black)
        badge.backgroundColor = (waits ? red : nil)?.cgColor ?? NSColor.black.withAlphaComponent(0.55).cgColor
        badge.string = text
        badge.frame = CGRect(
            x: tile.minX + Badge.inset, y: tile.maxY - Badge.inset - Badge.height,
            width: max(textWidth(text, size: Badge.fontSize) + 2 * Badge.padding, Badge.height), height: Badge.height)
    }

    func makeSprite() -> Sprite {
        let image = CALayer()
        image.frame = CGRect(x: 0, y: 0, width: ShelfMetrics.sprite, height: ShelfMetrics.sprite)
        image.contentsGravity = .resizeAspect
        image.magnificationFilter = .nearest

        let container = CALayer()
        container.addSublayer(image)

        let dot = CALayer()
        dot.cornerRadius = ShelfMetrics.dot / 2
        dot.zPosition = 1

        let caption = CALayer()
        caption.masksToBounds = true
        let strip = CALayer()
        caption.addSublayer(strip)

        let dash = textLayer("-", size: GroupMetrics.fontSize, colour: .white.withAlphaComponent(0.85))
        dash.alignmentMode = .center
        dash.isHidden = true

        host.addSublayer(container)
        host.addSublayer(dot)
        host.addSublayer(caption)
        host.addSublayer(dash)
        return Sprite(
            container: container, image: image, dot: dot, caption: caption, strip: strip, dash: dash, label: nil,
            pose: style.pose(for: "idle", agent: .claude), standIn: style.bundledPose(for: "idle", agent: .claude),
            shown: nil)
    }

    func placeDividers(_ rows: [ShelfRow], _ frames: [CGRect]) {
        var placed: Set<String> = []
        for (row, frame) in zip(rows, frames) {
            switch row {
            case .divider(let group):
                let divider = dividers[group] ?? makeDivider(group)
                dividers[group] = divider
                placed.insert(group)
                let width = textWidth(group, size: GroupMetrics.fontSize, weight: .semibold)
                let nameWidth = min(width, frame.width - GroupMetrics.lineGap)
                divider.name.frame = CGRect(x: frame.minX, y: frame.minY, width: nameWidth, height: frame.height)
                let lineX = frame.minX + nameWidth + GroupMetrics.lineGap
                divider.line.frame = CGRect(x: lineX, y: frame.midY - 0.5, width: max(frame.maxX - lineX, 0), height: 1)
            case .tile:
                continue
            }
        }
        for (group, divider) in dividers where !placed.contains(group) {
            divider.remove()
            dividers[group] = nil
        }
    }

    private func makeDivider(_ group: String) -> Divider {
        let name = textLayer(
            group, size: GroupMetrics.fontSize, weight: .semibold,
            colour: .white.withAlphaComponent(GroupMetrics.nameAlpha))
        name.name = "divider:\(group)"
        name.truncationMode = .end
        let line = CALayer()
        line.name = "dividerLine:\(group)"
        line.backgroundColor = NSColor.white.withAlphaComponent(GroupMetrics.lineAlpha).cgColor
        for layer in [name, line] { host.addSublayer(layer) }
        return Divider(name: name, line: line)
    }

    private func show(_ frames: PoseFrames?, in image: CALayer) {
        image.removeAnimation(forKey: "frames")
        image.contents = frames?.frames.first
        guard let frames, frames.frames.count > 1, !reducesMotion() else { return }
        let play = CAKeyframeAnimation(keyPath: "contents")
        play.values = frames.frames
        play.calculationMode = .discrete
        play.duration = frames.loopDuration
        play.repeatCount = .infinity
        play.isRemovedOnCompletion = false
        image.add(play, forKey: "frames")
    }

    func fillStrip(_ strip: CALayer, label: String, window: CGSize) {
        let textWidth = captionTextWidth(label)
        strip.removeAnimation(forKey: "marquee")
        let gap = style.marqueeGap
        guard !reducesMotion(),
              let scroll = marqueeAnimation(textWidth: textWidth, windowWidth: window.width, gap: gap)
        else {
            strip.frame = CGRect(origin: .zero, size: window)
            strip.sublayers = [captionTextLayer(label, frame: strip.bounds)]
            return
        }
        strip.frame = CGRect(x: 0, y: 0, width: 2 * textWidth + gap, height: window.height)
        strip.sublayers = [
            captionTextLayer(label, frame: CGRect(x: 0, y: 0, width: textWidth, height: window.height)),
            captionTextLayer(label, frame: CGRect(x: textWidth + gap, y: 0, width: textWidth, height: window.height)),
        ]
        strip.add(scroll, forKey: "marquee")
    }

    private func captionTextLayer(_ label: String, frame: CGRect) -> CATextLayer {
        let text = textLayer(label, size: captionFontSize, colour: .white.withAlphaComponent(0.85))
        text.frame = frame
        text.alignmentMode = .center
        text.truncationMode = .end
        return text
    }

    func textLayer(_ string: String, size: CGFloat, weight: NSFont.Weight = .regular, colour: NSColor) -> CATextLayer {
        let text = CATextLayer()
        text.string = string
        text.font = NSFont.systemFont(ofSize: size, weight: weight)
        text.fontSize = size
        text.foregroundColor = colour.cgColor
        text.contentsScale = panel.backingScaleFactor
        return text
    }

    func showWantedFrames() {
        for (id, sprite) in sprites where sprite.shown != sprite.pose {
            if let loaded = requestFrames(sprite.pose), sprites[id]?.shown != sprite.pose {
                show(loaded, in: sprite.image)
                sprites[id]?.shown = sprite.pose
            }
        }
        dropUnusedFrames()
    }

    private func requestFrames(_ pose: Pose) -> PoseFrames? {
        if framesScale != panel.backingScaleFactor {
            frames.removeAll()
            loading.removeAll()
            framesScale = panel.backingScaleFactor
        }
        if let held = frames[pose] { return held }
        guard loading.insert(pose).inserted else { return nil }
        let scale = framesScale, poses = style.poses(of: pose.character), art = art
        let framesPerSecond = style.framesPerSecond, boxes = boxes
        frameQueue({
            let box = boxes.box(of: pose.character, poses: poses, art: art)
            return loadPose(pose, art: art, croppedTo: box, scale: scale, framesPerSecond: framesPerSecond)
        }, { [weak self] loaded in
            self?.framesArrived(loaded, for: pose, scale: scale)
        })
        return frames[pose]
    }

    private func framesArrived(_ loaded: PoseFrames?, for pose: Pose, scale: CGFloat) {
        guard scale == framesScale, loading.remove(pose) != nil else { return }
        guard let loaded else {
            guard missing.insert(pose).inserted else { return }
            let folder = art.framesFolder(of: pose.character).appendingPathComponent(pose.stem).path
            logLine("no frames for \(pose.stem) in \(folder)")
            for (id, sprite) in sprites where sprite.pose == pose { sprites[id]?.pose = sprite.standIn }
            showWantedFrames()
            return
        }
        let wanting = sprites.filter { $0.value.pose == pose }
        guard !wanting.isEmpty else { return }
        frames[pose] = loaded
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        for (id, sprite) in wanting {
            show(loaded, in: sprite.image)
            sprites[id]?.shown = pose
        }
        dropUnusedFrames()
    }

    private func dropUnusedFrames() {
        let used = Set(sprites.values.flatMap { [$0.pose] + ($0.shown.map { [$0] } ?? []) })
        frames = frames.filter { used.contains($0.key) }
    }
}
