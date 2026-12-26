import AppKit
import DockCore
import Testing

@Test func aFlagFollowedByAnotherFlagNamesNothing() {
    #expect(flagValue("--assets", in: ["--assets", "--style", "/s.json"]) == nil)
    #expect(flagValue("--tracker-socket", in: ["--tracker-socket", "--assets", "/a"]) == nil)
    #expect(flagValue("--style", in: ["--assets", "/a"]) == nil)
    #expect(flagValue("--style", in: ["--style"]) == nil)
    #expect(flagValue("--style", in: ["--style", ""]) == nil)
    #expect(flagValue("--style", in: ["--assets", "--style", "/s.json"]) == "/s.json")
    #expect(styleFilePath(arguments: ["--style", "/s.json", "--assets", "/a"]) == "/s.json")
}

@Test func theDockStaysQuietWhenMacOSOffersTheActiveAppearance() {
    var lines: [String] = []
    warnIfActiveGlassUnavailable(isAvailable: true) { lines.append($0) }

    #expect(lines.isEmpty, "logged \(lines)")
}
