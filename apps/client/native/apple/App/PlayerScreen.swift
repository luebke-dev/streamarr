import AVFoundation
import AVKit
import Combine
import StreamarrKit
import SwiftUI

@MainActor
private final class Transport: ObservableObject {
    let player = AVPlayer()
    @Published var playback: Playback?
    @Published var failed = false
    @Published var paused = true
    @Published var elapsed: Double = 0
    @Published var duration: Double = 0
    private var generation = 0
    private var lastSave: Double = 0
    private var started = false
    private var pendingSave: Task<Void, Never>?
    private var observation: NSKeyValueObservation?

    func load(_ item: Media, client: StreamarrClient) async {
        end(client: client)
        let request = generation
        failed = false
        started = false
        elapsed = Double(item.position)
        duration = 0
        do {
            let stream = try await client.play(item)
            guard request == generation, !Task.isCancelled else {
                Task { try? await client.stop(stream) }
                return
            }
            playback = stream
            duration = stream.duration
            lastSave = elapsed
            let source = AVPlayerItem(url: stream.url)
            observation = source.observe(\.status, options: [.initial, .new]) { [weak self] item, _ in
                guard item.status == .failed else { return }
                Task { @MainActor in
                    guard let self, self.generation == request else { return }
                    self.failed = true
                }
            }
            player.replaceCurrentItem(with: source)
            if stream.seekTo > 0 {
                _ = await player.seek(
                    to: CMTime(seconds: stream.seekTo, preferredTimescale: 600),
                    toleranceBefore: .zero, toleranceAfter: .zero)
            }
            guard generation == request && !Task.isCancelled && !failed else { return }
            started = true
            player.play()
        } catch {
            if generation == request && !Task.isCancelled { failed = true }
        }
    }

    func tick(client: StreamarrClient) {
        guard started, let stream = playback, let item = player.currentItem, !failed else { return }
        let seconds = item.currentTime().seconds
        guard seconds.isFinite, item.status == .readyToPlay else { return }
        if item.duration.seconds.isFinite && stream.duration == 0 {
            duration = item.duration.seconds + stream.timelineOffset
        }
        let wasPaused = paused
        paused = player.timeControlStatus == .paused
        elapsed = seconds + stream.timelineOffset
        if abs(elapsed - lastSave) >= 20 || (!wasPaused && paused) {
            save(stream, seconds: seconds, client: client)
        }
    }

    private func save(_ stream: Playback, seconds: Double, client: StreamarrClient) {
        let last = pendingSave
        let total = duration - stream.timelineOffset
        lastSave = seconds + stream.timelineOffset
        pendingSave = Task {
            await last?.value
            try? await client.progress(stream, elapsed: seconds, duration: total)
        }
    }

    func end(client: StreamarrClient, completed: Bool = false) {
        generation += 1
        observation = nil
        // An interrupted asset can report an invalid time or jump back to zero.
        // Only a successful end notification may mark the whole item as played.
        let seconds = player.currentTime().seconds
        let valid = player.currentItem?.status == .readyToPlay && !failed && seconds.isFinite
        player.pause()
        player.replaceCurrentItem(with: nil)
        if let stream = playback {
            let total = duration - stream.timelineOffset
            if started {
                let position = valid ? seconds : elapsed - stream.timelineOffset
                save(stream, seconds: completed && total > 0 ? total : position, client: client)
            }
            Task { try? await client.stop(stream) }
        }
        playback = nil
        started = false
        paused = true
    }

    func toggle() {
        if player.timeControlStatus == .paused { player.play() } else { player.pause() }
    }

    func skip(_ delta: Double) {
        guard started, let playback else { return }
        let next = duration > 0 ? min(duration, elapsed + delta) : elapsed + delta
        let target = max(0, next - playback.timelineOffset)
        player.seek(to: CMTime(seconds: target, preferredTimescale: 600))
    }
}

@MainActor
struct PlayerScreen: View {
    let client: StreamarrClient
    let items: [Media]
    let start: Int
    let close: () -> Void
    @StateObject private var transport = Transport()
    @State private var offset = 0
    @State private var attempt = 0
    private var index: Int { start + offset }
    private var item: Media { items[index] }

    var body: some View {
        VStack {
            HStack {
                Button("Close") { close() }
                Spacer()
                Text(item.series ?? item.title).lineLimit(1)
                Spacer()
                if items.count > 1 {
                    Button("Previous") { move(-1) }.disabled(index == 0)
                    Button("Next") { move(1) }.disabled(index + 1 == items.count)
                }
            }
            .padding(20)
            Group {
                if transport.failed {
                    VStack(spacing: 20) {
                        Text("Playback interrupted.")
                        Button("Retry") { attempt += 1 }
                    }
                } else if transport.playback == nil {
                    ProgressView()
                } else if item.kind == .song {
                    audio
                } else {
                    VideoPlayer(player: transport.player)
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Color.black.ignoresSafeArea())
        .onExitCommand { close() }
        .onDisappear { transport.end(client: client) }
        .onReceive(NotificationCenter.default.publisher(for: .AVPlayerItemDidPlayToEndTime)) { notice in
            guard let source = notice.object as? AVPlayerItem,
                source === transport.player.currentItem
            else { return }
            transport.end(client: client, completed: true)
            if item.kind == .song && index + 1 < items.count { move(1) } else { close() }
        }
        .onReceive(NotificationCenter.default.publisher(for: .AVPlayerItemFailedToPlayToEndTime)) { notice in
            guard let source = notice.object as? AVPlayerItem,
                source === transport.player.currentItem
            else { return }
            transport.failed = true
        }
        .task(id: "\(index)/\(attempt)") {
            var selected = item
            if attempt > 0 && transport.failed && (1...Double(Int32.max)).contains(transport.elapsed) {
                selected.position = Int(transport.elapsed)
            }
            await transport.load(selected, client: client)
            while !Task.isCancelled {
                do { try await Task.sleep(nanoseconds: 500_000_000) } catch { return }
                transport.tick(client: client)
            }
        }
    }

    private func move(_ step: Int) {
        guard items.indices.contains(index + step) else { return }
        attempt = 0
        offset += step
    }

    private var audio: some View {
        HStack(spacing: 52) {
            Cover(item: item, client: client).frame(maxWidth: 560, maxHeight: 560)
            VStack(alignment: .leading, spacing: 20) {
                Text(item.title).font(.largeTitle.bold()).lineLimit(2)
                if let artist = item.description {
                    Text(artist).font(.title2).foregroundStyle(.secondary).lineLimit(2)
                }
                if transport.duration > 0 {
                    ProgressView(
                        value: min(transport.duration, max(0, transport.elapsed)), total: transport.duration)
                    HStack {
                        Text(clock(transport.elapsed))
                        Spacer()
                        Text(clock(transport.duration))
                    }.monospacedDigit()
                }
                HStack {
                    Button {
                        transport.skip(-15)
                    } label: {
                        Image(systemName: "gobackward.15")
                    }
                    .accessibilityLabel("15 seconds back")
                    Button {
                        transport.toggle()
                    } label: {
                        Image(systemName: transport.paused ? "play.fill" : "pause.fill")
                    }.accessibilityLabel(transport.paused ? Text("Play") : Text("Pause"))
                    Button {
                        transport.skip(15)
                    } label: {
                        Image(systemName: "goforward.15")
                    }
                    .accessibilityLabel("15 seconds forward")
                }
            }.frame(maxWidth: 620)
        }
        .padding(40)
        #if os(tvOS)
            .onPlayPauseCommand { transport.toggle() }
        #endif
    }

    private func clock(_ value: Double) -> String {
        let total = value.isFinite ? Int(max(0, min(value, 99_999_999))) : 0
        return String(format: "%d:%02d", total / 60, total % 60)
    }
}
