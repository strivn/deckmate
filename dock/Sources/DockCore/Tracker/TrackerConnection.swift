import Darwin
import Foundation

public let missingTrackerSocketMessage =
    "deckmate-dock: launched without --tracker-socket <path>; there is no tracker to follow"

public func dismissLine(id: String, changedAt: Double?) -> String {
    let time = changedAt.map { "\($0)" } ?? "null"
    return "dismiss \(id) \(time)"
}

public let restoreLine = "restore"

@MainActor
public final class TrackerConnection {
    public private(set) var sessions: [BoardSession] = []
    public private(set) var dismissedCount = 0
    public private(set) var isConnected = false
    public var onStale: (@MainActor (Bool) -> Void)?

    private let staleAfter: Duration
    private var staleTimer: Task<Void, Never>?
    private var isStale = false
    private let socketPath: String
    private let clock: any Clock<Duration>
    private let onChange: @MainActor ([BoardSession]) -> Void
    private var link: TrackerLink?

    public init(
        socketPath: String, clock: any Clock<Duration> = ContinuousClock(), staleAfter: Duration = .seconds(15),
        onChange: @escaping @MainActor ([BoardSession]) -> Void
    ) {
        self.socketPath = socketPath
        self.clock = clock
        self.staleAfter = staleAfter
        self.onChange = onChange
    }

    isolated deinit {
        stop()
    }

    public func start() {
        stop()
        let link = TrackerLink(socketPath: socketPath, clock: clock) { [weak self] from, news in
            guard let self, from === self.link else { return }
            switch news {
            case .board(let board): show(board)
            case .lost: awaitBoard()
            }
        }
        self.link = link
        awaitBoard()
        link.start()
    }

    public func stop() {
        link?.stop()
        link = nil
        isConnected = false
        staleTimer?.cancel()
        staleTimer = nil
    }

    private func awaitBoard() {
        isConnected = false
        guard staleTimer == nil else { return }
        staleTimer = Task { [weak self, clock, staleAfter] in
            try? await clock.sleep(for: staleAfter)
            guard !Task.isCancelled else { return }
            self?.setStale(true)
        }
    }

    private func setStale(_ stale: Bool) {
        staleTimer?.cancel()
        staleTimer = nil
        guard stale != isStale else { return }
        isStale = stale
        onStale?(stale)
    }

    public func dismiss(id: String, changedAt: Double?) -> Bool {
        guard isConnected else { return false }
        link?.send(dismissLine(id: id, changedAt: changedAt))
        return true
    }

    public func restoreDismissed() {
        link?.send(restoreLine)
    }

    private func show(_ next: Board) {
        isConnected = true
        setStale(false)
        dismissedCount = next.dismissed
        guard next.sessions != sessions else { return }
        sessions = next.sessions
        onChange(sessions)
    }
}

private enum TrackerNews: Sendable {
    case board(Board)
    case lost
}

// Safe: its mutable state is used on `queue`, and in deinit, which runs alone.
private final class TrackerLink: @unchecked Sendable {
    private static let initialBackoff = Duration.milliseconds(250)
    private static let maxBackoff = Duration.seconds(5)
    private static let readChunkSize = 64 * 1024
    private static let maxLineBytes = 4 * 1024 * 1024

    private let socketPath: String
    private let clock: any Clock<Duration>
    private let deliver: @MainActor @Sendable (TrackerLink, TrackerNews) -> Void
    private let queue = DispatchQueue(label: "strivn.deckmate.dock.tracker")

    private var fd: Int32 = -1
    private var readSource: DispatchSourceRead?
    private var pending = Data()
    private var readBuffer = [UInt8](repeating: 0, count: TrackerLink.readChunkSize)
    private var backoff = TrackerLink.initialBackoff
    private var deliveredBoard = false
    private var reconnectScheduled = false
    private var loggedConnectFailure = false
    private var stopped = false

    init(
        socketPath: String, clock: any Clock<Duration>,
        deliver: @escaping @MainActor @Sendable (TrackerLink, TrackerNews) -> Void
    ) {
        self.socketPath = socketPath
        self.clock = clock
        self.deliver = deliver
    }

    deinit {
        readSource?.cancel()
    }

    func start() {
        queue.async { self.connect() }
    }

    func stop() {
        queue.sync {
            stopped = true
            closeSocket()
        }
    }

    func send(_ line: String) {
        queue.async {
            guard self.fd >= 0 else {
                logLine("not connected to the tracker; dropped \(line)")
                return
            }
            self.write(line)
        }
    }

    private func connect() {
        reconnectScheduled = false
        guard !stopped, fd < 0 else { return }
        var address = sockaddr_un()
        let pathBytes = Array(socketPath.utf8)
        let capacity = MemoryLayout.size(ofValue: address.sun_path)
        guard pathBytes.count < capacity else {
            logLine("tracker socket path is \(pathBytes.count) bytes, the limit is \(capacity - 1): \(socketPath)")
            return
        }
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: pathBytes) }

        let socketFD = socket(AF_UNIX, SOCK_STREAM, 0)
        guard socketFD >= 0 else {
            connectFailed("cannot create a socket: \(String(cString: strerror(errno)))")
            return
        }
        var on: Int32 = 1
        setsockopt(socketFD, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))

        let result = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(socketFD, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard result == 0 else {
            let reason = String(cString: strerror(errno))
            close(socketFD)
            connectFailed("cannot connect to the tracker at \(socketPath): \(reason)")
            return
        }

        _ = fcntl(socketFD, F_SETFL, fcntl(socketFD, F_GETFL) | O_NONBLOCK)
        fd = socketFD
        loggedConnectFailure = false
        logLine("connected to the tracker at \(socketPath)")
        let source = DispatchSource.makeReadSource(fileDescriptor: socketFD, queue: queue)
        source.setEventHandler { [weak self] in self?.readAvailable() }
        // Close only here, or the number can be reused while the source still reads it.
        source.setCancelHandler { close(socketFD) }
        readSource = source
        source.resume()
        write("lease")
    }

    private func connectFailed(_ reason: String) {
        if !loggedConnectFailure {
            logLine("\(reason); retrying")
            loggedConnectFailure = true
        }
        scheduleReconnect()
    }

    private func scheduleReconnect() {
        guard !stopped, !reconnectScheduled else { return }
        reconnectScheduled = true
        let delay = backoff
        backoff = min(backoff * 2, Self.maxBackoff)
        let clock = clock
        Task { [weak self] in
            try? await clock.sleep(for: delay)
            guard let self else { return }
            self.queue.async { self.connect() }
        }
    }

    private func readAvailable() {
        while fd >= 0 {
            let count = read(fd, &readBuffer, Self.readChunkSize)
            if count > 0 {
                pending.append(contentsOf: readBuffer[0..<count])
                if pending.count > Self.maxLineBytes {
                    handleLines()
                    if pending.count > Self.maxLineBytes {
                        connectionLost("board line too long")
                        return
                    }
                }
                continue
            }
            if count < 0, errno == EINTR { continue }
            if count < 0, errno == EAGAIN { break }
            let reason = count == 0 ? "the tracker closed the connection" : String(cString: strerror(errno))
            handleLines()
            connectionLost(reason)
            return
        }
        handleLines()
    }

    private func handleLines() {
        while let newline = pending.firstIndex(of: UInt8(ascii: "\n")) {
            var line = pending[pending.startIndex..<newline]
            pending.removeSubrange(pending.startIndex...newline)
            if line.last == UInt8(ascii: "\r") { line = line.dropLast() }
            guard !line.isEmpty else { continue }
            handleLine(Data(line))
        }
    }

    private func handleLine(_ line: Data) {
        let board: Board
        do {
            board = try decodeBoard(line)
        } catch {
            logLine("kept the last board; a tracker line is not a board: \(error)")
            return
        }
        guard board.version == supportedBoardVersion else {
            logLine("kept the last board; the tracker sent version \(board.version), expected \(supportedBoardVersion)")
            return
        }
        deliveredBoard = true
        report(.board(board))
    }

    private func report(_ news: TrackerNews) {
        let deliver = deliver
        DispatchQueue.main.async {
            MainActor.assumeIsolated { deliver(self, news) }
        }
    }

    private func write(_ line: String) {
        let bytes = Array("\(line)\n".utf8)
        var written = 0
        while written < bytes.count, fd >= 0 {
            let count = bytes[written...].withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
            if count >= 0 {
                written += count
            } else if errno == EINTR {
                continue
            } else if errno == EAGAIN, written > 0 {
                // Half a line was sent and the next would be glued onto it, so reconnect.
                connectionLost("the tracker stopped reading in the middle of \(line)")
                return
            } else if errno == EAGAIN {
                logLine("the tracker is not reading; dropped \(line)")
                return
            } else {
                connectionLost("cannot write to the tracker: \(String(cString: strerror(errno)))")
                return
            }
        }
    }

    private func connectionLost(_ reason: String) {
        logLine("\(reason); reconnecting")
        if deliveredBoard { backoff = Self.initialBackoff }
        closeSocket()
        report(.lost)
        scheduleReconnect()
    }

    private func closeSocket() {
        if let readSource {
            readSource.cancel()
        } else if fd >= 0 {
            close(fd)
        }
        readSource = nil
        fd = -1
        pending.removeAll()
        deliveredBoard = false
    }
}
