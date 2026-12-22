import CoreImage
import CryptoKit
import SwiftUI

/// Same two-minute challenge and six-digit check as the shared Quasar client.
private struct Pairing: Identifiable {
    let id = UUID()
    let verifier: String
    let code: String
    let image: CGImage
    let expiry: Date

    init?() {
        func randomHex() -> String {
            (0..<32).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
        }
        let proof = randomHex()
        let challenge = SHA256.hash(data: Data(proof.utf8)).map { String(format: "%02x", $0) }.joined()
        let deadline = Date().addingTimeInterval(120)
        let expires = Int(deadline.timeIntervalSince1970 * 1000)
        let payload = "streamarr:pair:1:\(randomHex()):\(challenge):\(expires)"
        let slot = SHA256.hash(data: Data(("slot:" + payload).utf8))
        let number = slot.prefix(4).reduce(UInt32(0)) { ($0 << 8) | UInt32($1) }
        guard let filter = CIFilter(name: "CIQRCodeGenerator") else { return nil }
        filter.setValue(Data(payload.utf8), forKey: "inputMessage")
        filter.setValue("M", forKey: "inputCorrectionLevel")
        guard let output = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)),
            let qr = CIContext().createCGImage(output, from: output.extent)
        else { return nil }
        image = qr
        code = String(format: "%06u", number % 1_000_000)
        verifier = proof
        expiry = deadline
    }
}

@MainActor
struct SignIn: View {
    @EnvironmentObject private var session: Session
    @State private var email = ""
    @State private var password = ""
    @State private var pairing: Pairing?

    var body: some View {
        ZStack {
            LinearGradient(
                colors: [Color(red: 0.04, green: 0.13, blue: 0.25), .black],
                startPoint: .topLeading, endPoint: .bottomTrailing
            ).ignoresSafeArea()
            VStack(spacing: 24) {
                Image("StreamarrMark").resizable().scaledToFit().frame(height: 76)
                Text("Streamarr").font(.largeTitle.bold())
                Text("One server. Endless entertainment.").foregroundStyle(.secondary)
                if let pairing {
                    Image(decorative: pairing.image, scale: 1)
                        .interpolation(.none).resizable().aspectRatio(contentMode: .fit)
                        .frame(maxWidth: 325, maxHeight: 325).padding(25)
                        .background(.white, in: RoundedRectangle(cornerRadius: 16))
                    Text(verbatim: pairing.code).font(.title.monospacedDigit().bold())
                    Text("Scan in Streamarr on your phone. Confirm only if both numbers match.")
                        .multilineTextAlignment(.center)
                    Button("Cancel") { self.pairing = nil }
                } else {
                    VStack(spacing: 16) {
                        TextField("Server URL (https://…)", text: $session.address)
                        TextField("Email", text: $email)
                        SecureField("Password", text: $password)
                        Button("Sign in") {
                            Task {
                                let secret = password
                                password = ""
                                await session.authenticate {
                                    try await $0.signIn(email: email, password: secret)
                                }
                            }
                        }
                        .disabled(email.isEmpty || password.isEmpty)
                        Button("Sign in with QR code") {
                            password = ""
                            Task {
                                await session.authenticate { client in
                                    guard try await client.qrLoginEnabled() else {
                                        session.warning = "QR sign-in requires a server registered with Streamarr Link."
                                        return nil
                                    }
                                    pairing = Pairing()
                                    return nil
                                }
                            }
                        }.disabled(session.address.isEmpty)
                    }
                    .disabled(session.busy)
                    #if os(macOS)
                        .textFieldStyle(.roundedBorder)
                        .controlSize(.large)
                    #endif
                    if session.busy { ProgressView() }
                }
                if let warning = session.warning { Text(warning).foregroundStyle(.orange) }
            }
            .frame(maxWidth: 620)
            .padding(32)
        }
        .task(id: pairing?.id) {
            guard let pending = pairing else { return }
            await session.authenticate { client in
                while Date() < pending.expiry {
                    try Task.checkCancellation()
                    if let user = try await client.approvedAccount(verifier: pending.verifier) { return user }
                    try await Task.sleep(nanoseconds: 2_500_000_000)
                }
                session.warning = "Code expired. Request a new code."
                return nil
            }
            if pairing?.id == pending.id { pairing = nil }
        }
    }
}
