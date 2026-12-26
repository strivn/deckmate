import AppKit
import DockCore
import IOSurface
import Testing

private func played(_ colours: [[UInt8]]) throws -> (contents: Any?, values: [Any]) {
    let (folder, style) = try brambleCharacter(stem: { _ in "Bramble-working" }, frames: ["Bramble-working": colours])
    defer { try? FileManager.default.removeItem(at: folder) }
    let dock = Dock(style: style, user: folder)
    dock.apply([try desktopSession("a", status: "working")])
    let sprite = try #require(try dock.sprite("a").sublayers?.first)
    let loop = try #require(sprite.animation(forKey: "frames") as? CAKeyframeAnimation)
    return (sprite.contents, try #require(loop.values))
}

@Test func everyPlayedFrameIsASurfaceInSRGB() throws {
    let (contents, values) = try played([[200, 0, 0, 255], [0, 200, 0, 255]])
    #expect(values.count == 2)
    let sRGB = try #require(CGColorSpace(name: CGColorSpace.sRGB)?.copyPropertyList())
    for frame in [contents] + values {
        let surface = try #require(frame as? IOSurface, "Core Animation copies this frame")
        let space = try #require(IOSurfaceCopyValue(surface, kIOSurfaceColorSpace))
        #expect(CFEqual(space, sRGB))
    }
}

@Test func aRepeatedFrameIsHeldOnce() throws {
    let (red, green): ([UInt8], [UInt8]) = ([200, 0, 0, 255], [0, 200, 0, 255])
    let frames = try played([red, red, green, red]).values.map { $0 as AnyObject }
    try #require(frames.count == 4)
    #expect(frames.map { $0 === frames[0] } == [true, true, false, true])
}

@Test func aSurfaceHoldsTheFramesPixels() throws {
    let (contents, _) = try played([[100, 60, 20, 128], [0, 200, 0, 255]])
    let surface = try #require(contents as? IOSurface)
    surface.lock(options: .readOnly, seed: nil)
    defer { surface.unlock(options: .readOnly, seed: nil) }
    #expect(surface.width == 8 && surface.height == 8)
    #expect(surface.pixelFormat == kCVPixelFormatType_32BGRA)
    let bytes = surface.baseAddress.assumingMemoryBound(to: UInt8.self)
    let pixels = (0..<8).flatMap { row in
        (0..<8).map { column in (0..<4).map { bytes[row * surface.bytesPerRow + column * 4 + $0] } }
    }
    #expect(Set(pixels) == [[20, 60, 100, 128]])
}

@Test func eachCharacterIsCutToItsOwnBox() throws {
    let (folder, style) = try brambleCharacter(
        stem: { _ in "Bramble-working" }, frames: ["Bramble-working": [[1, 2, 3, 255]]])
    defer { try? FileManager.default.removeItem(at: folder) }
    let wide = folder.appendingPathComponent("Bramble/frames/Bramble-working/frame_00.png")
    try writePNG(try solidFrame(side: 16, height: 4, rgba: [1, 2, 3, 255]), to: wide)

    let dock = Dock([try desktopSession("a"), try desktopSession("codex-b")], style: style, user: folder)

    for (id, size) in [("a", CGSize(width: 16, height: 4)), ("codex-b", CGSize(width: 8, height: 8))] {
        let sprite = try #require(try dock.sprite(id).sublayers?.first)
        let surface = try #require(sprite.contents as? IOSurface)
        #expect(CGSize(width: surface.width, height: surface.height) == size, "\(id)")
    }
}
