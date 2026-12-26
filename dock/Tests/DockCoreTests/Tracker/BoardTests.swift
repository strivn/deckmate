import DockCore
import Foundation
import Testing

@Test func groupAndParentDecodeFromTheBoard() throws {
    let line = """
        {"version": 4, "sessions": [
          {"id": "a", "label": "a", "surface": "app", "group": "deckmate", "parent": "coordinator"},
          {"id": "b", "label": "b", "surface": "app", "group": null, "parent": 7},
          {"id": "c", "label": "c", "surface": "app"}
        ]}
        """
    let sessions = try decodeBoard(Data(line.utf8)).sessions
    #expect(sessions.map(\.group) == ["deckmate", nil, nil])
    #expect(sessions.map(\.parent) == ["coordinator", nil, nil])
}

@Test func dismissedCountDecodesFromTheBoard() throws {
    let counts = try [#""dismissed": 2, "#, "", #""dismissed": "two", "#].map { field in
        try decodeBoard(Data(#"{"version": 4, \#(field)"sessions": []}"#.utf8)).dismissed
    }
    #expect(counts == [2, 0, 0])
}

private func board(open: String?, place: String? = nil) -> Data {
    let openField = (open.map { #""open": \#($0), "# } ?? "") + (place.map { #""place": \#($0), "# } ?? "")
    return Data("""
        {"version": 4, "sessions": [
          {"id": "s1", "label": "s1", "surface": "app", "status": "idle",
           \(openField)"started_at": null, "changed_at": null, "active_at": null}
        ]}
        """.utf8)
}

@Test(arguments: [
    #"{"telnet": "host"}"#,
    #"{"url": "claude://code/continue?session=local_x", "app": "com.apple.Terminal"}"#,
    #"{"url": ""}"#,
    #"{"url": "http://[::1"}"#,
    #"{"app": ""}"#,
    #"{}"#,
    nil,
])
func anOpenTargetNotUnderstoodOpensNothing(open: String?) throws {
    let board = try decodeBoard(board(open: open))
    try #require(board.sessions.map(\.id) == ["s1"], "sessions \(board.sessions.map(\.id))")
    #expect(board.sessions[0].open == nil, "open is \(String(describing: board.sessions[0].open))")
}

@Test(arguments: [
    (#"{"folder": "/tmp/a b"}"#, AppPlace.folder("/tmp/a b")),
    (#"{"tty": "/dev/ttys003"}"#, AppPlace.tty("/dev/ttys003")),
    (#"{"folder": "-a"}"#, nil),
    (#"{"tty": "/dev/ttys003; x"}"#, nil),
    (#"{"tab": 3}"#, nil),
    ("null", nil),
])
func anAppOpensAtTheSessionsPlace(place: String, expected: AppPlace?) throws {
    let app = try decodeBoard(board(open: #"{"app": "com.apple.Terminal"}"#, place: place)).sessions[0]
    #expect(app.open == .app(bundleID: "com.apple.Terminal", place: expected))
    let link = try decodeBoard(board(open: #"{"url": "claude://x"}"#, place: place)).sessions[0]
    #expect(link.open == .url(try #require(URL(string: "claude://x"))))
}
