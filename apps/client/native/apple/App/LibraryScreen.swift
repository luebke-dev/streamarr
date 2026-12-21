import StreamarrKit
import SwiftUI

extension Library {
    fileprivate var label: LocalizedStringKey {
        switch self {
        case .movies: return "Movies"
        case .shows: return "TV series"
        case .albums: return "Albums"
        case .artists: return "Artists"
        case .songs: return "Songs"
        }
    }
}

private struct Selection: Identifiable {
    let id = UUID()
    let queue: [Media]
    let start: Int
}

private struct Shelf: View {
    let items: [Media]
    let client: StreamarrClient
    let choose: (Media) -> Void

    #if os(tvOS)
        private let width = CGFloat(267)
    #else
        private let width = CGFloat(166)
    #endif

    var body: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: width), spacing: 26)], spacing: 32) {
            ForEach(items) { item in
                Button {
                    choose(item)
                } label: {
                    VStack(alignment: .leading, spacing: 9) {
                        Cover(item: item, client: client)
                        Text(item.series ?? item.title).font(.headline).lineLimit(1)
                        Text(
                            item.series != nil
                                ? item.title : (item.kind == .song ? item.description ?? " " : item.year ?? " ")
                        )
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    }
                    .contentShape(Rectangle())
                }
                #if os(tvOS)
                    .buttonStyle(.card)
                #else
                    .buttonStyle(.plain)
                #endif
            }
        }
    }
}

struct Cover: View {
    let item: Media
    let client: StreamarrClient
    @State private var artwork: Image?

    var body: some View {
        Color(white: 0.11)
            .aspectRatio(item.kind.music ? 1.0 : 2.0 / 3.0, contentMode: .fit)
            .overlay {
                if let artwork {
                    artwork.resizable().scaledToFill()
                } else {
                    Image(systemName: item.kind.music ? "music.note" : "film").font(.largeTitle)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .task(id: item.artwork) {
                artwork = nil
                guard let source = item.artwork, let data = try? await client.artwork(source),
                    !Task.isCancelled
                else { return }
                #if os(macOS)
                    if let image = NSImage(data: data) { artwork = Image(nsImage: image) }
                #else
                    if let image = UIImage(data: data) { artwork = Image(uiImage: image) }
                #endif
            }
    }
}

@MainActor
struct LibraryScreen: View {
    let account: Account
    let client: StreamarrClient
    @EnvironmentObject private var session: Session
    @State private var library: Library?
    @State private var search = ""
    @State private var items: [Media] = []
    @State private var history: [Media] = []
    @State private var path: [Media] = []
    @State private var page = 1
    @State private var lastPage = 1
    @State private var loading = false
    @State private var failed = false
    @State private var reload = 0
    @State private var playing: Selection?
    @State private var requestedQueue: Media?
    @State private var queueError: LocalizedStringKey?

    private var available: [Library] { Library.allCases.filter { account.permits($0) } }
    private var selected: Library? { library ?? available.first }
    private var query: String { [selected?.rawValue ?? "", String(reload), search].joined(separator: "/") }

    var body: some View {
        ZStack {
            navigation
                .disabled(playing != nil || requestedQueue != nil)
                .accessibilityHidden(playing != nil || requestedQueue != nil)
            if let source = requestedQueue {
                VStack(spacing: 22) {
                    ProgressView()
                    Text(source.title).lineLimit(1)
                    Button("Cancel") { requestedQueue = nil }
                }
                .padding(42)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 20))
                .onExitCommand { requestedQueue = nil }
                .task(id: source.id) { await prepare(source) }
            }
            #if os(macOS)
                if let selection = playing { player(selection) }
            #endif
        }
        #if os(tvOS)
            .fullScreenCover(item: $playing) { player($0) }
        #endif
        .alert(
            queueError ?? "",
            isPresented: Binding(
                get: { queueError != nil }, set: { if !$0 { queueError = nil } }
            )
        ) {
            Button("Close") { queueError = nil }
        }
        .task(id: query) { await loadFirst() }
        .task(id: playing?.id) {
            guard playing == nil else { return }
            if let rows = try? await client.resumeItems(), !Task.isCancelled { history = rows }
        }
    }

    private func player(_ selection: Selection) -> some View {
        PlayerScreen(client: client, items: selection.queue, start: selection.start) { playing = nil }
            .id(selection.id)
    }

    private var navigation: some View {
        NavigationStack(path: $path) {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 32) {
                    HStack {
                        Image("StreamarrMark").resizable().scaledToFit().frame(height: 52)
                        Text(verbatim: "Streamarr").font(.title.bold())
                        Spacer()
                        Button("Sign out") { Task { await session.logout() } }
                    }
                    HStack {
                        ForEach(available, id: \.self) { kind in
                            Button {
                                library = kind
                                search = ""
                            } label: {
                                Text(kind.label).underline(selected == kind)
                            }
                        }
                        Spacer()
                    }
                    TextField("Search this library", text: $search)
                        #if os(macOS)
                            .textFieldStyle(.roundedBorder)
                            .controlSize(.large)
                        #endif
                    if search.isEmpty && !history.isEmpty {
                        Text("Continue").font(.title2.bold())
                        Shelf(items: Array(history.prefix(5)), client: client) { open($0) }
                    }
                    if let selected {
                        Text(selected.label).font(.title2.bold())
                        Shelf(items: items, client: client) {
                            open($0, siblings: $0.kind == .song ? items : [])
                        }
                        if loading {
                            ProgressView()
                        } else if failed {
                            Button("Retry") { reload += 1 }
                        } else if items.isEmpty {
                            Text("No local titles found.").foregroundStyle(.secondary)
                        } else if page < lastPage {
                            ProgressView().id(page).task { await load(page + 1) }
                        }
                    } else {
                        Text("No available libraries.")
                    }
                }
                .padding(42)
            }
            .navigationDestination(for: Media.self) { item in
                Contents(item: item, client: client, open: open) { requestedQueue = item }
            }
        }
    }

    private func prepare(_ source: Media) async {
        defer { if !Task.isCancelled { requestedQueue = nil } }
        do {
            let songs = try await client.listeningQueue(for: source)
            guard !Task.isCancelled, requestedQueue?.id == source.id else { return }
            if let first = songs.first {
                open(source.kind == .song ? source : first, siblings: songs)
            } else {
                queueError = "No local titles found."
            }
        } catch {
            if !Task.isCancelled { queueError = "Playback interrupted." }
        }
    }

    private func open(_ item: Media, siblings: [Media] = []) {
        if item.kind == .song && siblings.isEmpty && item.parentGuid != nil {
            requestedQueue = item
        } else if item.kind.playable {
            let queue = siblings.filter { $0.kind == item.kind }
            if let index = queue.firstIndex(where: { $0.id == item.id }) {
                playing = Selection(queue: queue, start: index)
            } else {
                playing = Selection(queue: [item], start: 0)
            }
        } else if item.kind != .other {
            path.append(item)
        }
    }

    private func loadFirst() async {
        items = []
        lastPage = 1
        page = 1
        if !search.isEmpty {
            try? await Task.sleep(nanoseconds: 300_000_000)
        }
        if !Task.isCancelled { await load(1) }
    }

    private func load(_ number: Int) async {
        guard let selected else { return }
        let key = query
        if number == 1 { loading = true }
        failed = false
        do {
            let result = try await client.browse(selected, search: search, page: number)
            guard query == key, !Task.isCancelled else { return }
            page = number
            lastPage = result.totalPages
            var seen = Set(items.map(\.id))
            items += result.hits.filter { $0.kind != .other && seen.insert($0.id).inserted }
        } catch {
            if query == key && !Task.isCancelled { failed = true }
        }
        if query == key { loading = false }
    }
}

private struct Contents: View {
    let item: Media
    let client: StreamarrClient
    let open: (Media, [Media]) -> Void
    let playArtist: () -> Void
    @State private var children: [Media] = []
    @State private var loading = true
    @State private var retry = 0
    @State private var failed = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 28) {
                HStack(spacing: 30) {
                    Cover(item: item, client: client).frame(width: 212)
                    VStack(alignment: .leading, spacing: 16) {
                        Text(item.title).font(.largeTitle.bold())
                        if let description = item.description {
                            Text(description).lineLimit(4).foregroundStyle(.secondary)
                        }
                        if item.kind == .artist && !children.isEmpty {
                            Button("Play", action: playArtist)
                        } else if let first = children.first, first.kind.playable {
                            Button("Play") { open(first, children) }
                        }
                    }
                    Spacer()
                }
                if loading {
                    ProgressView()
                } else if failed {
                    Button("Retry") { retry += 1 }
                } else if children.isEmpty {
                    Text("No local titles found.")
                } else if item.kind == .artist || item.kind == .show {
                    Shelf(items: children, client: client) { open($0, []) }
                } else {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        ForEach(children) { child in
                            Button {
                                open(child, children)
                            } label: {
                                HStack {
                                    if let number = child.number {
                                        Text(verbatim: "\(number)").monospacedDigit()
                                    }
                                    Text(child.title)
                                    Spacer()
                                    Image(systemName: "play.fill")
                                }.padding(8)
                            }
                        }
                    }
                }
            }.padding(42)
        }
        .task(id: retry) {
            loading = true
            failed = false
            do { children = try await client.children(of: item) } catch { failed = true }
            loading = false
        }
    }
}
