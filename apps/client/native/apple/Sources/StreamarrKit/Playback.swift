import Foundation

private struct StartResponse: Decodable {
    let status: String
    let token: String?
    let sessionId: String?
    let duration: Double?
    let startPosition: Double?
    let audioOnly: Bool?
    let directPlay: Bool?
}

public struct Playback: Sendable {
    public let media: Media
    public let url: URL
    public let duration: Double
    /// Direct-file timelines start at zero. Transcoded playlists may start at a requested offset.
    public let seekTo: Double
    public let timelineOffset: Double
    fileprivate let token: String
    fileprivate let session: String?

    init(media: Media, server: Server, data: Data) throws {
        let response = try StreamarrClient.decode(StartResponse.self, data)
        guard response.status == "ready" else { throw ClientError.unavailable }
        guard let token = response.token, !token.isEmpty else { throw ClientError.response }
        let path: String
        if let id = response.sessionId, response.directPlay != true {
            guard UUID(uuidString: id) != nil else { throw ClientError.response }
            path = "\(id)/playlist.m3u8"
            session = id
        } else if response.audioOnly == true {
            path = "audio/file"
            session = nil
        } else if response.directPlay == true {
            path = "file"
            session = nil
        } else {
            throw ClientError.response
        }
        self.token = token
        self.media = media
        url = try server.endpoint("api/stream/" + path, [URLQueryItem(name: "token", value: token)])
        duration = max(0, response.duration ?? 0)
        timelineOffset = session == nil ? 0 : max(0, response.startPosition ?? 0)
        seekTo = max(0, Double(media.position) - timelineOffset)
    }
}

extension StreamarrClient {
    public func play(_ media: Media) async throws -> Playback {
        guard media.kind.playable else { throw ClientError.unsupported }
        guard media.local != false else { throw ClientError.unavailable }
        var query = [
            URLQueryItem(name: "supported_video_codecs", value: "h264,hevc"),
            URLQueryItem(name: "supported_audio_codecs", value: "aac,mp3,alac,flac"),
            URLQueryItem(name: "supported_containers", value: "mp4,m4v,mov,m4a,mp3,flac"),
            URLQueryItem(name: "direct_file_seek", value: "true"),
        ]
        if media.position > 0 {
            query.append(URLQueryItem(name: "start_position", value: String(media.position)))
        }
        let data = try await request(
            "api/play/" + media.id.uuidString.lowercased(), query: query, method: "POST")
        return try Playback(media: media, server: server, data: data)
    }

    public func progress(_ playback: Playback, elapsed: Double, duration: Double) async throws {
        let length = playback.duration > 0 ? playback.duration : duration + playback.timelineOffset
        guard elapsed.isFinite, length.isFinite, (1...Double(Int32.max)).contains(length) else { return }
        let position = min(length, playback.timelineOffset + max(0, elapsed))
        guard position >= 1 else { return }
        let kind = playback.media.kind
        _ = try await request(
            "api/viewing-history",
            json: [
                "content_type": kind == .song ? "music" : kind.rawValue,
                "content_guid": playback.media.id.uuidString.lowercased(),
                "progress_seconds": Int(position),
                "duration_seconds": Int(length),
            ])
    }

    public func stop(_ playback: Playback) async throws {
        guard let id = playback.session else { return }
        _ = try await request("api/stream/" + id, method: "DELETE", signed: false, token: playback.token)
    }
}
