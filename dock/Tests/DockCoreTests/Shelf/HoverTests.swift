import AppKit
import DockCore
import Testing

@Test(arguments: [
    (-5, "Done · under 1 min"), (59, "Done · under 1 min"), (60, "Done · 1 min"), (3599, "Done · 59 min"),
    (3600, "Done · 1 h"), (7500, "Done · 2 h 5 min"), (86_399, "Done · 23 h 59 min"), (86_400, "Done · 1 day"),
    (200_000, "Done · 2 days"),
] as [(Double, String)])
func theStatusSaysForHowLong(seconds: Double, line: String) throws {
    #expect(statusLine(for: try boardSession(id: "a", status: "done", changedAt: 1000), now: 1000 + seconds) == line)
}

@Test func aStatusOfUnknownAgeStandsAlone() throws {
    #expect(statusLine(for: try boardSession(id: "a", status: "question", changedAt: nil), now: 9) == "Asks a question")
}

@Test(arguments: [-1e300, -Double.greatestFiniteMagnitude])
func aTimeThatCannotBeShownLeavesTheStatusAlone(since: Double) throws {
    #expect(statusLine(for: try boardSession(id: "a", status: "done", changedAt: since), now: 1000) == "Done")
}

@Test(arguments: DockStyle.statuses)
func theOldRecapHidesWhileANewTurnRunsAndAfterAnError(status: String) throws {
    let recap = ["done", "idle"].contains(status) ? "Fixed the test." : nil
    #expect(hoverLine(for: try boardSession(id: "a", status: status, said: "Fixed the test.")) == recap)
    let asking = try boardSession(id: "a", status: status, said: "Fixed the test.", ask: "Bash: ls")
    #expect(hoverLine(for: asking) == "Bash: ls")
}

@Test func theLabelHasARowForTheStatus() {
    let width = { (text: String) in CGFloat(text.count) * 10 }
    let short = layoutLabel(name: "alpha", status: "Idle · 5 min", line: nil, width: width)
    #expect(short.lines == ["Idle · 5 min"])
    let words = Array(repeating: "word", count: 30).joined(separator: " ")
    let long = layoutLabel(name: "alpha", status: "Idle · 5 min", line: words, width: width)
    #expect(long.lines.count == 3 && long.lines[0] == "Idle · 5 min" && long.lines[2].hasSuffix("…"))
    let tile = CGRect(x: 500, y: 300, width: 64, height: 64)
    #expect(labelFrame(layout: short, tileFrame: tile, width: width).height == CGFloat(26 + 16))
    #expect(labelFrame(layout: long, tileFrame: tile, width: width).height == CGFloat(26 + 3 * 16))
}

@Test func theTimeOnTheLabelMovesOn() throws {
    let dock = Dock(try threeShelfSessions())
    dock.controller.pointerMoved(to: tileCentre(1, count: 3))
    dock.now += 60
    dock.controller.pointerMoved(to: tileCentre(1, count: 3))
    #expect(dock.recorder.labels.map { $0?.status } == ["Idle · 5 min", "Idle · 6 min"])
}

@Test func theLabelSitsLeftOfItsTileAndOpensRightAtTheScreensLeftEdge() {
    let width = { (text: String) in CGFloat(text.count) * 10 }
    let layout = layoutLabel(name: "alpha", status: "Idle", line: nil, width: width)
    let screen = CGRect(x: 0, y: 0, width: 1000, height: 800)
    for (x, opensLeft) in [(500.0, true), (10, false)] {
        let tile = CGRect(x: x, y: 300, width: 64, height: 64)
        let frame = labelFrame(layout: layout, tileFrame: tile, visibleFrame: screen, width: width)
        #expect(frame.midY == tile.midY)
        #expect(opensLeft ? frame.maxX < tile.minX : frame.minX > tile.maxX)
    }
}
