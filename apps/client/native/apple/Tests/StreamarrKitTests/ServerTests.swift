import Foundation
import XCTest

@testable import StreamarrKit

final class ServerTests: XCTestCase {
    func testAddressConfinedToServer() throws {
        for value in [
            "", "http://example.org", "https://user@example.org", "https://example.org?x=a",
            "https://example.org/../v1", "https://example.org/%2F", "https://example.org:0",
        ] {
            XCTAssertThrowsError(try Server(value))
        }
        let server = try Server(" https://EXAMPLE.org:443/media/ ")
        XCTAssertEqual(
            try server.endpoint("api/auth/status").absoluteString, "https://example.org/media/api/auth/status")
        XCTAssertThrowsError(try server.endpoint("https://remote.example"))
        XCTAssertThrowsError(try server.endpoint("api/../admin"))
        let proxy = try server.artwork("https://coverartarchive.org/album/1?width=1&x=3")
        XCTAssertEqual(proxy.host, "example.org")
        XCTAssertEqual(proxy.path, "/media/api/media/images/proxy")
        XCTAssertEqual(
            try server.artwork("/api/media/id/images/poster/content/cover.jpg").path,
            "/media/api/media/id/images/poster/content/cover.jpg")
        XCTAssertThrowsError(try server.artwork("/api/auth/login"))
        XCTAssertThrowsError(try server.artwork("/api/media/../images/internal"))
    }
}
