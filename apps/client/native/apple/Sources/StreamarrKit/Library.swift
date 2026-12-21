import Foundation

public enum Library: String, CaseIterable, Sendable {
    case movies = "MOVIES"
    case shows = "SHOWS"
    case albums = "ALBUMS"
    case artists = "ARTISTS"
    case songs = "SONGS"

    var permission: String {
        switch self {
        case .albums, .artists, .songs: return "MUSIC"
        case .movies, .shows: return rawValue
        }
    }
}

public enum Kind: String, Sendable {
    case movie, show, season, episode, artist, album, song, other

    init(_ raw: String) {
        let type = raw.lowercased()
        let key = type.hasSuffix("s") ? String(type.dropLast()) : type
        self = type == "track" ? .song : Kind(rawValue: key) ?? .other
    }

    public var playable: Bool { self == .movie || self == .episode || self == .song }
    public var music: Bool { self == .artist || self == .album || self == .song }
}

public struct Media: Identifiable, Hashable, Sendable, Decodable {
    public let id: UUID
    public let kind: Kind
    public let title: String
    public let artwork: String?
    public let description: String?
    public let parentGuid: UUID?
    public let number: Int?
    public let year: String?
    public let local: Bool?
    public var position = 0
    public var series: String?

    private enum CodingKeys: String, CodingKey {
        case id, guid, title, type, mediaType, musicType, posterPath, backdropPath, description
        case sequenceNumber, releaseDate, availabilityStatus, parentGuid
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        id = try values.decodeIfPresent(UUID.self, forKey: .guid) ?? values.decode(UUID.self, forKey: .id)
        title = try values.decode(String.self, forKey: .title)
        let type =
            try values.decodeIfPresent(String.self, forKey: .mediaType)
            ?? values.decodeIfPresent(String.self, forKey: .musicType)
            ?? values.decodeIfPresent(String.self, forKey: .type)
        kind = Kind(type ?? "")
        artwork =
            try values.decodeIfPresent(String.self, forKey: .posterPath)
            ?? values.decodeIfPresent(String.self, forKey: .backdropPath)
        description = try values.decodeIfPresent(String.self, forKey: .description)
        parentGuid = try values.decodeIfPresent(UUID.self, forKey: .parentGuid)
        number = try values.decodeIfPresent(Int.self, forKey: .sequenceNumber)
        year = try values.decodeIfPresent(String.self, forKey: .releaseDate).map { String($0.prefix(4)) }
        local = try values.decodeIfPresent(String.self, forKey: .availabilityStatus).map { $0 == "available" }
    }
}

public struct Results: Decodable, Sendable {
    public let hits: [Media]
    public let totalPages: Int
}

private struct HistoryRow: Decodable {
    let mediaItem: Media?
    let progressSeconds: Int
    let showTitle: String?
}

extension StreamarrClient {
    public func browse(_ library: Library, search: String = "", page: Int = 1) async throws -> Results {
        let term = search.trimmingCharacters(in: .whitespacesAndNewlines)
        var body: [String: Any] = [
            "media_type": library.rawValue, "availability": "local", "page": max(page, 1),
            "per_page": 40, "sort_by": "title.keyword", "sort_order": "asc",
        ]
        if !term.isEmpty { body["query"] = term }
        return try await Self.decode(Results.self, request("api/search/local", json: body))
    }

    public func children(of item: Media) async throws -> [Media] {
        try await children(id: item.id, tracksOnly: false)
    }

    private func children(id: UUID, tracksOnly: Bool) async throws -> [Media] {
        var query = [URLQueryItem(name: "order_by_sequence", value: "true")]
        if tracksOnly { query.append(URLQueryItem(name: "tracks_only", value: "true")) }
        let data = try await request("api/media/\(id.uuidString.lowercased())/children", query: query)
        return try Self.decode([Media].self, data).filter {
            $0.kind != .other && (!$0.kind.playable || $0.local != false)
        }
    }

    /// The server owns album and disc order. Never acquire a missing album by
    /// pressing Play on an artist, or substitute another song for a saved one.
    public func listeningQueue(for item: Media) async throws -> [Media] {
        guard item.kind.music else { throw ClientError.unsupported }
        let parent: UUID
        if item.kind == .song {
            guard item.local != false else { throw ClientError.unavailable }
            guard let album = item.parentGuid else { return [item] }
            parent = album
        } else {
            parent = item.id
        }
        let tracks = try await children(id: parent, tracksOnly: true)
            .filter { $0.kind == .song && $0.local == true }
        if item.kind != .song { return tracks }
        guard let index = tracks.firstIndex(where: { $0.id == item.id }) else { return [item] }
        var result = tracks
        result[index].position = item.position
        return result
    }

    public func resumeItems() async throws -> [Media] {
        let data = try await request(
            "api/viewing-history/continue-watching",
            query: [URLQueryItem(name: "limit", value: "24")])
        return try Self.decode([HistoryRow].self, data).compactMap { row in
            guard var item = row.mediaItem, item.kind.playable else { return nil }
            item.position = max(0, row.progressSeconds)
            item.series = row.showTitle
            return item
        }
    }
}
