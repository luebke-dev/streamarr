import StreamarrKit
import SwiftUI

@main
struct StreamarrApp: App {
    var body: some Scene {
        #if os(macOS)
            Window("Streamarr", id: "streamarr") {
                Root().frame(minWidth: 830, minHeight: 600)
            }
            .defaultSize(width: 1280, height: 800)
        #else
            WindowGroup { Root() }
        #endif
    }
}

@MainActor
final class Session: ObservableObject {
    @Published private(set) var account: Account?
    @Published private(set) var client: StreamarrClient?
    @Published var warning: LocalizedStringKey?
    @Published var busy = false
    @Published var address = UserDefaults.standard.string(forKey: "server") ?? ""
    private let device: UUID

    init() {
        let defaults = UserDefaults.standard
        device = defaults.string(forKey: "installation").flatMap(UUID.init(uuidString:)) ?? UUID()
        defaults.set(device.uuidString, forKey: "installation")
    }

    private func connect() throws -> StreamarrClient {
        let server = try Server(address)
        if let client, client.server == server { return client }
        #if os(tvOS)
            let platform = "tvOS"
        #else
            let platform = "macOS"
        #endif
        let connection = StreamarrClient(server: server, device: device, platform: platform)
        client = connection
        return connection
    }

    func authenticate(_ action: (StreamarrClient) async throws -> Account?) async {
        guard !busy else { return }
        busy = true
        warning = nil
        defer { busy = false }
        do {
            let client = try connect()
            if let user = try await action(client) {
                try Task.checkCancellation()
                address = client.server.root.absoluteString
                UserDefaults.standard.set(address, forKey: "server")
                account = user
            }
        } catch is CancellationError {
            return
        } catch ClientError.address {
            warning = "Enter the HTTPS address of your Streamarr server."
        } catch ClientError.session {
            warning = "Sign-in failed. Check your account or generate a new code."
        } catch ClientError.http(429) {
            warning = "Too many attempts. Try again in a minute."
        } catch {
            if !Task.isCancelled { warning = "Could not connect. Check the server address and try again." }
        }
    }

    func logout() async {
        let connection = client
        account = nil
        client = nil
        busy = true
        defer { busy = false }
        do { try await connection?.signOut() } catch { warning = "Could not remove the saved session." }
    }
}

@MainActor
struct Root: View {
    @StateObject private var session = Session()
    @State private var restoring = true

    var body: some View {
        Group {
            if restoring {
                ProgressView()
            } else if let account = session.account, let client = session.client {
                LibraryScreen(account: account, client: client)
                    .id(account.guid)
            } else {
                SignIn()
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.black.ignoresSafeArea())
        .preferredColorScheme(.dark)
        .tint(.cyan)
        .environmentObject(session)
        .task {
            guard restoring else { return }
            if !session.address.isEmpty {
                await session.authenticate { try await $0.restore() }
            }
            restoring = false
        }
    }
}
