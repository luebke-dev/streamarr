import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

public enum ClientError: Error, Equatable {
    case address, session, response, unavailable, unsupported
    case http(Int)
}

/// API and playback requests always stay on the explicitly selected server.
public struct Server: Sendable, Equatable {
    public let root: URL

    public init(_ value: String) throws {
        let input = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !input.contains("\\"),
            var url = URLComponents(string: input),
            url.scheme?.lowercased() == "https",
            let host = url.host, !host.isEmpty,
            url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
            !url.percentEncodedPath.contains("%"),
            url.path.split(separator: "/").allSatisfy({ $0 != ".." && $0 != "." }),
            (1...65535).contains(url.port ?? 443)
        else { throw ClientError.address }
        url.scheme = "https"
        url.host = host.lowercased()
        if url.port == 443 { url.port = nil }
        while url.path.hasSuffix("/") { url.path.removeLast() }
        guard let root = url.url else { throw ClientError.address }
        self.root = root
    }

    func endpoint(_ path: String, _ query: [URLQueryItem] = []) throws -> URL {
        guard path.hasPrefix("api/"), !path.contains("\\"),
            !path.split(separator: "/").contains(".."),
            var url = URLComponents(url: root, resolvingAgainstBaseURL: false)
        else {
            throw ClientError.address
        }
        url.path += "/" + path
        if !query.isEmpty {
            url.queryItems = query
            url.percentEncodedQuery = url.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        guard let result = url.url else { throw ClientError.address }
        return result
    }

    /// The API may return a local artwork path, an existing proxy path, a TMDB
    /// image path or a provider URL. Never send a login token to a provider.
    func artwork(_ source: String) throws -> URL {
        if source.hasPrefix("/api/media/"), let path = URLComponents(string: source),
            !path.percentEncodedPath.contains("%"),
            path.path == "/api/media/images/proxy" || path.path.contains("/images/")
        {
            return try endpoint(String(path.path.dropFirst()), path.queryItems ?? [])
        }
        let remote: String
        if source.hasPrefix("//") {
            remote = "https:" + source
        } else if source.hasPrefix("/"), !source.hasPrefix("/api/") {
            remote = "https://image.tmdb.org/t/p/w500" + source
        } else {
            remote = source
        }
        guard let url = URLComponents(string: remote), url.scheme == "https",
            url.host != nil, url.user == nil, url.password == nil
        else { throw ClientError.address }
        return try endpoint("api/media/images/proxy", [URLQueryItem(name: "url", value: remote)])
    }
}

protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, Int)
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(
        _ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

struct HTTPClient: HTTPTransport {
    private let session: URLSession
    init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 30
        session = URLSession(configuration: configuration, delegate: NoRedirect(), delegateQueue: nil)
    }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw ClientError.response }
        return (data, http.statusCode)
    }
}
