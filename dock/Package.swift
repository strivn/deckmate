// swift-tools-version:6.2
import Foundation
import PackageDescription

let developerDir = ProcessInfo.processInfo.environment["DEVELOPER_DIR"]
    ?? (try? FileManager.default.destinationOfSymbolicLink(atPath: "/var/db/xcode_select_link"))
    ?? ""
// The Command Line Tools have not always passed the Swift Testing macro plugin, so name it.
// Not under Xcode, where the plugin named here is built for another compiler.
let testingPluginFlags: [SwiftSetting] = developerDir.hasSuffix("CommandLineTools")
    ? [.unsafeFlags(["-plugin-path", developerDir + "/usr/lib/swift/host/plugins/testing"])]
    : []

let package = Package(
    name: "DeckmateDock",
    platforms: [.macOS(.v26)],
    products: [.executable(name: "deckmate-dock", targets: ["DeckmateDock"])],
    targets: [
        .target(name: "DockCore"),
        .executableTarget(name: "DeckmateDock", dependencies: ["DockCore"]),
        .testTarget(
            name: "DockCoreTests",
            dependencies: ["DockCore"],
            swiftSettings: testingPluginFlags + [.defaultIsolation(MainActor.self)]
        ),
    ]
)
