import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

protocol SessionStore {
    func read() throws -> Data?
    func save(_ data: Data) throws
    func clear() throws
}

#if canImport(Security)
    extension SessionVault: SessionStore {}
#endif

public struct Account: Decodable, Sendable {
    public let guid: UUID
    public let firstName: String?
    public let allowedLibraries: [String]?

    public func permits(_ library: Library) -> Bool {
        guard let allowedLibraries else { return true }
        return allowedLibraries.contains { $0.uppercased() == library.permission }
    }
}

struct Credentials: Codable, Sendable {
    let accessToken: String
    let refreshToken: String
}

private struct SavedSession: Codable {
    let server: String
    let credentials: Credentials
}

public actor StreamarrClient {
    public nonisolated let server: Server
    private let device: UUID
    private let platform: String
    private let transport: HTTPTransport
    private let store: SessionStore
    private var credentials: Credentials?
    private var revision = 0
    private var refreshing: Task<Credentials, Error>?

    #if canImport(Security)
        public init(server: Server, device: UUID, platform: String) {
            self.init(
                server: server, device: device, platform: platform,
                transport: HTTPClient(), store: SessionVault())
        }
    #endif

    init(server: Server, device: UUID, platform: String, transport: HTTPTransport, store: SessionStore) {
        self.server = server
        self.device = device
        self.platform = platform
        self.transport = transport
        self.store = store
    }

    /// The UI never needs either token. A different host or base path needs its own login.
    public func restore() async throws -> Account? {
        guard let data = try store.read() else { return nil }
        let saved = try JSONDecoder().decode(SavedSession.self, from: data)
        guard saved.server == server.root.absoluteString else { return nil }
        credentials = saved.credentials
        do {
            return try await account()
        } catch ClientError.session {
            try forget()
            return nil
        }
    }

    public func signIn(email: String, password: String) async throws -> Account {
        try await login("local/login", ["email": email, "password": password])
    }

    public func qrLoginEnabled() async throws -> Bool {
        struct Status: Decodable { let qrLoginEnabled: Bool? }
        let data = try await request("api/auth/status", signed: false)
        return try Self.decode(Status.self, data).qrLoginEnabled == true
    }

    /// Use the same short-lived approval as the web client. The proof and grant
    /// are only exchanged directly with the server that displayed the QR code.
    public func approvedAccount(verifier: String) async throws -> Account? {
        struct Pending: Decodable { let grant: String? }
        let data = try await request("api/auth/qr/pending", json: ["verifier": verifier], signed: false)
        guard let grant = try Self.decode(Pending.self, data).grant else { return nil }
        try Task.checkCancellation()
        return try await login("qr/exchange", ["grant": grant, "verifier": verifier])
    }

    private func login(_ action: String, _ fields: [String: String]) async throws -> Account {
        let start = revision
        var body: [String: Any] = fields
        body["device_id"] = device.uuidString.lowercased()
        body["device_info"] = ["platform": platform, "browser": "Streamarr"]
        let data = try await request("api/auth/" + action, json: body, signed: false)
        let tokens = try Self.decode(Credentials.self, data)
        try Task.checkCancellation()
        guard revision == start else { throw CancellationError() }
        try remember(tokens)
        return try await account()
    }

    private func account() async throws -> Account {
        try await Self.decode(Account.self, request("api/auth/me"))
    }

    private func remember(_ tokens: Credentials) throws {
        guard !tokens.accessToken.isEmpty, !tokens.refreshToken.isEmpty else { throw ClientError.session }
        let saved = SavedSession(server: server.root.absoluteString, credentials: tokens)
        try store.save(JSONEncoder().encode(saved))
        credentials = tokens
        revision += 1
    }

    private func forget() throws {
        revision += 1
        refreshing?.cancel()
        refreshing = nil
        credentials = nil
        try store.clear()
    }

    public func signOut() async throws {
        let access = credentials?.accessToken
        try forget()
        guard let access else { return }
        _ = try? await request("api/auth/logout", json: [:], signed: false, token: access)
    }

    static func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: data)
    }

    private func refresh(_ rejected: String) async throws -> Credentials {
        guard let previous = credentials else { throw ClientError.session }
        if previous.accessToken != rejected { return previous }
        let start = revision
        if let refreshing { return try await refreshing.value }
        let update = Task { () throws -> Credentials in
            defer { refreshing = nil }
            let response = try await request(
                "api/auth/refresh", json: [:], signed: false,
                token: previous.refreshToken)
            try Task.checkCancellation()
            guard revision == start else { throw CancellationError() }
            let next = try Self.decode(Credentials.self, response)
            try remember(next)
            return next
        }
        refreshing = update
        return try await update.value
    }

    func request(
        _ path: String, query: [URLQueryItem] = [], json: [String: Any]? = nil,
        method: String? = nil, signed: Bool = true, token: String? = nil
    ) async throws -> Data {
        try await send(server.endpoint(path, query), json: json, method: method, signed: signed, token: token)
    }

    public func artwork(_ source: String) async throws -> Data {
        let data = try await send(server.artwork(source), json: nil, method: nil, signed: true, token: nil)
        guard data.count <= 12 * 1024 * 1024 else { throw ClientError.response }
        return data
    }

    private func send(_ url: URL, json: [String: Any]?, method: String?, signed: Bool, token: String?)
        async throws -> Data
    {
        try Task.checkCancellation()
        var request = URLRequest(url: url)
        request.httpMethod = method ?? (json == nil ? "GET" : "POST")
        request.setValue("native", forHTTPHeaderField: "X-Client-Platform")
        if let json {
            request.httpBody = try JSONSerialization.data(withJSONObject: json)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        var bearer = signed ? credentials?.accessToken : token
        if signed && bearer == nil { throw ClientError.session }
        for attempt in 0...1 {
            if let bearer { request.setValue("Bearer " + bearer, forHTTPHeaderField: "Authorization") }
            let (data, status) = try await transport.send(request)
            try Task.checkCancellation()
            if status == 401, signed, attempt == 0, let expired = bearer {
                bearer = try await refresh(expired).accessToken
                guard credentials?.accessToken == bearer else { throw ClientError.session }
                continue
            }
            if status == 401 { throw ClientError.session }
            guard (200...299).contains(status) else { throw ClientError.http(status) }
            return data
        }
        throw ClientError.session
    }
}
