// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "StreamarrKit",
    platforms: [.iOS(.v16), .macOS(.v13), .tvOS(.v16)],
    products: [.library(name: "StreamarrKit", targets: ["StreamarrKit"])],
    targets: [
        .target(name: "StreamarrKit"),
        .testTarget(name: "StreamarrKitTests", dependencies: ["StreamarrKit"]),
    ]
)
