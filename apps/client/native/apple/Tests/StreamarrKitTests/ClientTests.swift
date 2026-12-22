import Foundation
import XCTest

@testable import StreamarrKit

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

final class TestStore: SessionStore {
    var data: Data?
    func read() throws -> Data? { data }
    func save(_ data: Data) throws { self.data = data }
    func clear() throws { data = nil }
}

private actor ServerStub: HTTPTransport {
    var refreshes = 0
    var calls: [URLRequest] = []

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        calls.append(request)
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Client-Platform"), "native")
        XCTAssertEqual(request.url?.host, "example.org")
        let bearer = request.value(forHTTPHeaderField: "Authorization")
        let content: String
        switch request.url?.path {
        case "/api/auth/status":
            XCTAssertNil(bearer)
            content = #"{"qr_login_enabled":true}"#
        case "/api/auth/local/login", "/api/auth/qr/exchange":
            XCTAssertNil(bearer)
            content = #"{"access_token":"initial","refresh_token":"refresh"}"#
        case "/api/auth/qr/pending":
            XCTAssertNil(bearer)
            content = #"{"grant":"granted"}"#
        case "/api/auth/me":
            content =
                #"{"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4dd","first_name":"Ada","allowed_libraries":["music"]}"#
        case "/api/search/local":
            if bearer != "Bearer renewed" { return (Data(), 401) }
            content =
                #"{"hits":[{"type":"music","music_type":"album","title":"Spring","id":"07e3f2a0-038d-4406-8ca0-cf15579ca4de"}],"total_pages":1}"#
        case "/api/media/07e3f2a0-038d-4406-8ca0-cf15579ca4aa/children":
            let url = try XCTUnwrap(request.url)
            let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
            XCTAssertTrue(query.contains(URLQueryItem(name: "tracks_only", value: "true")))
            XCTAssertTrue(query.contains(URLQueryItem(name: "order_by_sequence", value: "true")))
            content = #"""
                [
                  {"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4a1","title":"First","media_type":"SONGS","availability_status":"available"},
                  {"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4a2","title":"Missing","media_type":"SONGS","availability_status":"downloadable"},
                  {"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4a3","title":"Second","media_type":"SONGS","availability_status":"available"}
                ]
                """#
        case "/api/auth/refresh":
            XCTAssertEqual(bearer, "Bearer refresh")
            refreshes += 1
            try await Task.sleep(nanoseconds: 20_000_000)
            content = #"{"access_token":"renewed","refresh_token":"rotated"}"#
        case "/api/viewing-history/continue-watching":
            content = #"""
                [
                  {"media_item":{"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4de","media_type":"SONGS","title":"Spring"},"progress_seconds":63},
                  {"media_item":{"guid":"ea81ed35-4029-4115-afac-8682783d3d08","media_type":"EPISODES","title":"Winter"},"show_title":"Seasons","progress_seconds":85},
                  {"media_item":null,"progress_seconds":77}
                ]
                """#
        case "/api/viewing-history":
            XCTAssertEqual(bearer, "Bearer initial")
            content = "{}"
        case "/api/stream/abcda500-6c8c-4980-a899-38ecb4ba1e35":
            XCTAssertEqual(bearer, "Bearer play")
            XCTAssertEqual(request.httpMethod, "DELETE")
            content = "{}"
        case "/api/auth/logout":
            content = "{}"
        default:
            return (Data(), 404)
        }
        return (Data(content.utf8), 200)
    }
}

final class ClientTests: XCTestCase {
    func testOneRefreshForSimultaneousRequestsAndLogout() async throws {
        let mock = ServerStub()
        let store = TestStore()
        let client = StreamarrClient(
            server: try Server("https://example.org"), device: UUID(),
            platform: "tvOS", transport: mock, store: store)
        let user = try await client.signIn(email: "music@example.org", password: "example")
        XCTAssertTrue(user.permits(.albums))
        XCTAssertTrue(user.permits(.songs))
        XCTAssertFalse(user.permits(.movies))
        async let search = client.browse(.albums, search: "Spring")
        async let browse = client.browse(.albums)
        let (one, two) = try await (search, browse)
        XCTAssertEqual(one.hits.first?.kind, .album)
        XCTAssertEqual(two.hits.first?.title, "Spring")
        let attempts = await mock.refreshes
        XCTAssertEqual(attempts, 1)
        let restored = try await client.restore()
        XCTAssertEqual(restored?.guid, user.guid)
        let different = StreamarrClient(
            server: try Server("https://other.example.org"), device: UUID(),
            platform: "tvOS", transport: mock, store: store)
        let login = try await different.restore()
        XCTAssertNil(login)
        try await client.signOut()
        XCTAssertNil(store.data)
    }

    func testApprovedDeviceLoginUsesOnlySelectedServer() async throws {
        let stub = ServerStub()
        let client = StreamarrClient(
            server: try Server("https://example.org"), device: UUID(),
            platform: "macOS", transport: stub, store: TestStore())
        let enabled = try await client.qrLoginEnabled()
        XCTAssertTrue(enabled)
        let account = try await client.approvedAccount(verifier: String(repeating: "a", count: 64))
        XCTAssertEqual(account?.firstName, "Ada")
        let calls = await stub.calls
        XCTAssertEqual(
            calls.compactMap { $0.url?.path },
            ["/api/auth/status", "/api/auth/qr/pending", "/api/auth/qr/exchange", "/api/auth/me"])
        let exchange = calls.first { $0.url?.path == "/api/auth/qr/exchange" }
        let body = try JSONSerialization.jsonObject(with: XCTUnwrap(exchange?.httpBody)) as? [String: Any]
        XCTAssertEqual(body?["grant"] as? String, "granted")
        XCTAssertNotNil(body?["device_id"])
    }

    func testContinueWatchingAndSavingPlaybackUseTheSameTimeline() async throws {
        let server = try Server("https://example.org")
        let stub = ServerStub()
        let client = StreamarrClient(
            server: server, device: UUID(), platform: "tvOS", transport: stub, store: TestStore())
        _ = try await client.signIn(email: "music@example.org", password: "example")
        let rows = try await client.resumeItems()
        XCTAssertEqual(rows.map(\.kind), [.song, .episode])
        XCTAssertEqual(rows.first?.position, 63)
        XCTAssertEqual(rows.last?.series, "Seasons")

        let music = try Playback(
            media: try XCTUnwrap(rows.first), server: server,
            data: Data(
                #"{"status":"ready","audio_only":true,"token":"play"}"#.utf8))
        try await client.progress(music, elapsed: 64.7, duration: 183.5)
        try await client.progress(music, elapsed: .nan, duration: 183.5)
        try await client.stop(music)

        let hls = try Playback(
            media: try XCTUnwrap(rows.last), server: server,
            data: Data(
                #"{"status":"ready","session_id":"abcda500-6c8c-4980-a899-38ecb4ba1e35","token":"play","start_position":80}"#
                    .utf8))
        XCTAssertEqual(hls.seekTo, 5)
        try await client.progress(hls, elapsed: 11, duration: 1020)
        try await client.stop(hls)
        let calls = await stub.calls
        XCTAssertEqual(calls.filter { $0.httpMethod == "DELETE" }.count, 1)
        let reports = try calls.filter { $0.url?.path == "/api/viewing-history" }.map { call in
            try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(call.httpBody)) as? [String: Any])
        }
        XCTAssertEqual(reports.compactMap { $0["content_type"] as? String }, ["music", "episode"])
        XCTAssertEqual(reports.compactMap { $0["progress_seconds"] as? Int }, [64, 91])
        XCTAssertEqual(reports.compactMap { $0["duration_seconds"] as? Int }, [183, 1100])
    }

    func testArtistAndResumeKeepAlbumOrderAndSkipMissingTracks() async throws {
        let client = StreamarrClient(
            server: try Server("https://example.org"), device: UUID(),
            platform: "tvOS", transport: ServerStub(), store: TestStore())
        _ = try await client.signIn(email: "music@example.org", password: "example")
        let artist = try StreamarrClient.decode(
            Media.self,
            Data(
                #"{"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4aa","title":"Band","media_type":"ARTISTS"}"#.utf8))
        let songs = try await client.listeningQueue(for: artist)
        XCTAssertEqual(songs.map(\.title), ["First", "Second"])
        var saved = try StreamarrClient.decode(
            Media.self,
            Data(
                #"{"guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4a3","parent_guid":"07e3f2a0-038d-4406-8ca0-cf15579ca4aa","title":"Second","media_type":"SONGS"}"#
                    .utf8))
        saved.position = 87
        let queue = try await client.listeningQueue(for: saved)
        XCTAssertEqual(queue.map(\.position), [0, 87])
    }

    func testDirectAudioAndHLSStartExactlyOnceAtSavedPosition() throws {
        let server = try Server("https://example.org")
        let data = Data(
            #"{"guid":"333da500-6c8c-4980-a899-38ecb4ba1e35","title":"Example","media_type":"EPISODES"}"#.utf8)
        var item = try StreamarrClient.decode(Media.self, data)
        item.position = 85
        let direct = try Playback(
            media: item, server: server,
            data: Data(
                #"{"status":"ready","direct_play":true,"direct_file_url":"https://other.example.org","token":"a+b"}"#
                    .utf8))
        XCTAssertEqual(direct.url.absoluteString, "https://example.org/api/stream/file?token=a%2Bb")
        XCTAssertEqual(direct.seekTo, 85)
        let stream = try Playback(
            media: item, server: server,
            data: Data(
                #"{"status":"ready","session_id":"abcda500-6c8c-4980-a899-38ecb4ba1e35","token":"example","start_position":85}"#
                    .utf8))
        XCTAssertTrue(stream.url.path.hasSuffix("/playlist.m3u8"))
        XCTAssertEqual(stream.timelineOffset, 85)
        XCTAssertEqual(stream.seekTo, 0)
        let audio = try Playback(
            media: item, server: server,
            data: Data(
                #"{"status":"ready","audio_only":true,"token":"example"}"#.utf8))
        XCTAssertEqual(audio.url.path, "/api/stream/audio/file")
        XCTAssertThrowsError(
            try Playback(
                media: item, server: server,
                data: Data(
                    #"{"status":"ready","session_id":"../bad","token":"example"}"#.utf8)))
        XCTAssertThrowsError(
            try Playback(
                media: item, server: server,
                data: Data(
                    #"{"status":"searching"}"#.utf8)))
    }
}
