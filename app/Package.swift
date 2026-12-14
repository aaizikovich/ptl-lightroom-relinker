// swift-tools-version: 5.9
import PackageDescription

// The Mac window of PTL Lightroom Relinker: it starts the Python engine that comes with the app
// and shows its page. app/package.sh builds the app around it.
let package = Package(
    name: "PTLLightroomRelinker",
    platforms: [.macOS(.v12)],
    targets: [
        .executableTarget(name: "PTLLightroomRelinker", path: "Sources/PTLLightroomRelinker"),
    ]
)
