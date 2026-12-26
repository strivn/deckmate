import AppKit
import ImageIO
import IOSurface
import Synchronization

public func userCharactersFolder(trackerSocket: String) -> URL {
    URL(fileURLWithPath: trackerSocket).deletingLastPathComponent().appendingPathComponent("characters")
}

public enum Agent: String, Sendable, CaseIterable {
    case claude
    case codex

    public init(sessionID: String) {
        self = sessionID.hasPrefix("codex-") ? .codex : .claude
    }
}

public struct Pose: Hashable, Sendable {
    public let character: String
    public let stem: String

    public init(character: String, stem: String) {
        self.character = character
        self.stem = stem
    }
}

public struct CharacterArt: Sendable {
    public let bundled: URL
    public let user: URL?

    public init(bundled: URL, user: URL? = nil) {
        self.bundled = bundled
        self.user = user
    }

    public func framesFolder(of character: String) -> URL {
        if let own = user?.appendingPathComponent(character).appendingPathComponent("frames"), isFolder(own.path) {
            return own
        }
        return bundled.appendingPathComponent(character).appendingPathComponent("frames")
    }
}

public let defaultFramesPerSecond: Double = 7

public func sharedCropBox(of poses: some Sequence<Pose>, art: CharacterArt) -> CGRect {
    let box = poses.reduce(CGRect.null) { box, pose in
        let own = cropBox(of: loadRawFrames(pose, art: art))
        return own.isEmpty ? box : box.union(own)
    }
    return box.isNull ? .zero : box
}

public func loadPose(
    _ pose: Pose, art: CharacterArt, croppedTo box: CGRect, scale: CGFloat,
    framesPerSecond: Double = defaultFramesPerSecond
) -> PoseFrames? {
    let frames = loadRawFrames(pose, art: art)
    guard !frames.isEmpty else { return nil }
    let maxSide = Int((ShelfMetrics.sprite * scale).rounded())
    var distinct: [IOSurface] = []
    var loop: [IOSurface] = []
    for frame in cropped(frames, to: box) {
        guard let drawn = shrunk(frame, toFit: maxSide) else { return nil }
        let held = distinct.first { samePixels($0, drawn) }
        if held == nil { distinct.append(drawn) }
        loop.append(held ?? drawn)
    }
    return PoseFrames(frames: loop, loopDuration: Double(loop.count) / framesPerSecond)
}

// A surface: Core Animation copies a CGImage that is not in the display's colours.
private func shrunk(_ frame: CGImage, toFit maxSide: Int) -> IOSurface? {
    let factor = min(1, CGFloat(maxSide) / CGFloat(max(frame.width, frame.height)))
    let width = max(1, Int((CGFloat(frame.width) * factor).rounded()))
    let height = max(1, Int((CGFloat(frame.height) * factor).rounded()))
    let layout = CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue
    guard let space = CGColorSpace(name: CGColorSpace.sRGB), let surface = IOSurface(properties: [
        .width: width, .height: height, .bytesPerElement: 4, .pixelFormat: kCVPixelFormatType_32BGRA,
    ]) else { return nil }
    surface.lock(options: [], seed: nil)
    defer { surface.unlock(options: [], seed: nil) }
    guard let context = CGContext(
        data: surface.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: surface.bytesPerRow,
        space: space, bitmapInfo: layout)
    else { return nil }
    context.interpolationQuality = .high
    context.draw(frame, in: CGRect(x: 0, y: 0, width: width, height: height))
    if let colours = space.copyPropertyList() { IOSurfaceSetValue(surface, kIOSurfaceColorSpace, colours) }
    return surface
}

private func samePixels(_ a: IOSurface, _ b: IOSurface) -> Bool {
    a.lock(options: .readOnly, seed: nil)
    b.lock(options: .readOnly, seed: nil)
    defer {
        a.unlock(options: .readOnly, seed: nil)
        b.unlock(options: .readOnly, seed: nil)
    }
    return a.allocationSize == b.allocationSize && memcmp(a.baseAddress, b.baseAddress, a.allocationSize) == 0
}

public struct PoseFrames: Sendable {
    public let frames: [IOSurface]
    public let loopDuration: TimeInterval
}

public func croppedFrames(of pose: Pose, art: CharacterArt) -> [CGImage] {
    let frames = loadRawFrames(pose, art: art)
    return cropped(frames, to: cropBox(of: frames))
}

private func cropped(_ frames: [CGImage], to box: CGRect) -> [CGImage] {
    box.isEmpty ? frames : frames.map { $0.cropping(to: box) ?? $0 }
}

private func loadRawFrames(_ pose: Pose, art: CharacterArt) -> [CGImage] {
    let folder = art.framesFolder(of: pose.character).appendingPathComponent(pose.stem)
    guard let names = try? FileManager.default.contentsOfDirectory(atPath: folder.path) else { return [] }
    let pngs = names.filter { $0.hasPrefix("frame_") && $0.hasSuffix(".png") }.sorted()
    return pngs.compactMap { name in
        guard let source = CGImageSourceCreateWithURL(folder.appendingPathComponent(name) as CFURL, nil) else {
            return nil
        }
        return CGImageSourceCreateImageAtIndex(source, 0, nil)
    }
}

public func cropBox(of frames: [CGImage]) -> CGRect {
    var minX = Int.max, minY = Int.max, maxX = Int.min, maxY = Int.min
    for frame in frames {
        let width = frame.width, height = frame.height
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        let drawn = pixels.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(
                data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
            else { return false }
            context.draw(frame, in: CGRect(x: 0, y: 0, width: width, height: height))
            return true
        }
        guard drawn else { continue }
        for y in 0..<height {
            let row = y * width * 4
            for x in 0..<width where pixels[row + x * 4 + 3] != 0 {
                minX = min(minX, x); maxX = max(maxX, x)
                minY = min(minY, y); maxY = max(maxY, y)
            }
        }
    }
    guard minX <= maxX else { return .zero }
    return CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1)
}

public typealias FrameQueue = @MainActor (
    _ work: @escaping @Sendable () -> PoseFrames?, _ done: @escaping @MainActor @Sendable (PoseFrames?) -> Void
) -> Void

public let immediateFrameQueue: FrameQueue = { work, done in done(work()) }

public func backgroundFrameQueue() -> FrameQueue {
    let queue = DispatchQueue(label: "deckmate-dock.frames", qos: .userInitiated)
    return { work, done in
        queue.async {
            let frames = work()
            Task { @MainActor in done(frames) }
        }
    }
}

final class CropBoxes: Sendable {
    private let boxes = Mutex<[String: CGRect]>([:])

    func box(of character: String, poses: Set<Pose>, art: CharacterArt) -> CGRect {
        boxes.withLock { boxes in
            if let box = boxes[character] { return box }
            let box = sharedCropBox(of: poses, art: art)
            boxes[character] = box
            return box
        }
    }
}
