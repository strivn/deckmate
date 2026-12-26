import AppKit
import Darwin
import DockCore
import Foundation
import Testing

private final class FakeTracker {
    let path = "/tmp/dm-\(UUID().uuidString.prefix(8)).sock"
    private var listener: Int32 = -1
    private var connection: Int32 = -1

    func listen() throws {
        unlink(path)
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: Array(path.utf8)) }
        listener = socket(AF_UNIX, SOCK_STREAM, 0)
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(listener, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        try #require(bound == 0 && Darwin.listen(listener, 1) == 0, "cannot listen at \(path)")
        _ = fcntl(listener, F_SETFL, O_NONBLOCK)
    }

    func accept() async throws {
        try await eventually("the dock connected") {
            self.connection = Darwin.accept(self.listener, nil, nil)
            return self.connection >= 0
        }
    }

    func send(version: Int = 4) {
        let line = Array("{\"version\": \(version), \"sessions\": []}\n".utf8)
        _ = write(connection, line, line.count)
    }

    func die() {
        for descriptor in [connection, listener] where descriptor >= 0 { close(descriptor) }
        (connection, listener) = (-1, -1)
        unlink(path)
    }
}

private func eventually(_ what: String, _ condition: @MainActor () -> Bool) async throws {
    for _ in 0..<1000 {
        if condition() { return }
        try await Task.sleep(for: .milliseconds(5))
    }
    Issue.record("never happened: \(what)")
}

private final class Followed {
    let tracker = FakeTracker()
    let connection: TrackerConnection
    var stale: [Bool] = []

    init() {
        connection = TrackerConnection(socketPath: tracker.path, staleAfter: .milliseconds(100)) { _ in }
        connection.onStale = { [weak self] in self?.stale.append($0) }
    }

    func connected() async throws {
        try await eventually("connected") { self.connection.isConnected }
        stale = []
    }
}

@Test func aDockThatNeverConnectsGoesStale() async throws {
    let dock = Followed()
    defer { dock.connection.stop() }
    dock.connection.start()

    try await eventually("stale") { dock.stale == [true] }
    try await Task.sleep(for: .milliseconds(250))
    #expect(dock.stale == [true])
}

@Test func aSilentTrackerNeverGoesStale() async throws {
    let dock = Followed()
    defer { dock.connection.stop(); dock.tracker.die() }
    try dock.tracker.listen()
    dock.connection.start()
    try await dock.tracker.accept()
    dock.tracker.send()
    try await dock.connected()

    try await Task.sleep(for: .milliseconds(300))
    #expect(dock.stale.isEmpty)
}

@Test func aTrackerThatComesBackEndsTheStaleTime() async throws {
    let dock = Followed()
    defer { dock.connection.stop(); dock.tracker.die() }
    try dock.tracker.listen()
    dock.connection.start()
    try await dock.tracker.accept()
    dock.tracker.send()
    try await dock.connected()

    dock.tracker.die()
    try await eventually("disconnected") { !dock.connection.isConnected }
    try await eventually("stale") { dock.stale == [true] }

    try dock.tracker.listen()
    try await dock.tracker.accept()
    dock.tracker.send()
    try await eventually("fresh again") { dock.stale == [true, false] }
    #expect(dock.connection.isConnected)
}

@Test func aTrackerOfAnotherVersionGoesStale() async throws {
    let dock = Followed()
    defer { dock.connection.stop(); dock.tracker.die() }
    try dock.tracker.listen()
    dock.connection.start()
    try await dock.tracker.accept()
    dock.tracker.send(version: 99)

    try await eventually("stale") { dock.stale == [true] }
    #expect(!dock.connection.isConnected)
}

@Test func aStaleShelfDimsAndTheMenuSaysWhy() throws {
    let dock = Dock(try threeShelfSessions())
    let host = try dock.host
    let dockMenu = DockMenu(dock: dock.controller, dismissedCount: { 0 }, restore: {}, quit: {})
    #expect(host.opacity == 1)

    dock.controller.isStale = true
    dock.apply(dock.sessions)
    dockMenu.menuNeedsUpdate(dockMenu.menu)
    #expect(host.opacity == DockController.staleOpacity)
    #expect(dockMenu.menu.items[0].title == "No connection to the tracker")
    #expect(!dockMenu.menu.items[0].isEnabled)
    #expect(dockMenu.menu.items[1].title == "alpha: Working")

    dock.controller.isStale = false
    dockMenu.menuNeedsUpdate(dockMenu.menu)
    #expect(host.opacity == 1)
    #expect(dockMenu.menu.items[0].title == "alpha: Working")
}
