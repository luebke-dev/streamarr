import AVFAudio
import Capacitor
import UIKit

@UIApplicationMain
final class AppDelegate: UIResponder, UIApplicationDelegate {
    var window: UIWindow?

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        // Set the category but leave activation to the player. Opening the
        // library should not interrupt audio that another app is playing.
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        return true
    }

    func application(
        _ app: UIApplication, open url: URL,
        options: [UIApplication.OpenURLOptionsKey: Any] = [:]
    ) -> Bool {
        ApplicationDelegateProxy.shared.application(app, open: url, options: options)
    }

    func application(
        _ application: UIApplication, continue activity: NSUserActivity,
        restorationHandler: @escaping ([UIUserActivityRestoring]?) -> Void
    ) -> Bool {
        ApplicationDelegateProxy.shared.application(
            application, continue: activity,
            restorationHandler: restorationHandler)
    }
}

final class StreamarrViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(StreamarrSession())
    }
}

@objc(StreamarrSession)
final class StreamarrSession: CAPPlugin, CAPBridgedPlugin {
    let identifier = "StreamarrSession"
    let jsName = "StreamarrSession"
    let pluginMethods = [
        CAPPluginMethod(name: "read", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "save", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "clear", returnType: CAPPluginReturnPromise),
    ]

    // Keep Keychain calls off the UI thread and serialize refresh with sign-out.
    private let work = DispatchQueue(label: "streamarr.session")
    private let vault = SessionVault()

    @objc func read(_ call: CAPPluginCall) {
        work.async { [vault] in
            do {
                guard let data = try vault.read(),
                    let payload = try JSONSerialization.jsonObject(with: data) as? [String: String],
                    let server = call.getString("server"),
                    payload["server"] == server
                else { return call.resolve() }
                call.resolve(payload)
            } catch { call.reject("Keychain read failed") }
        }
    }

    @objc func save(_ call: CAPPluginCall) {
        guard let server = call.getString("server"),
            let url = URL(string: server), url.scheme == "https", url.host != nil,
            url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
            let access = call.getString("access"), !access.isEmpty,
            let refresh = call.getString("refresh"), !refresh.isEmpty
        else {
            return call.reject("Invalid session")
        }
        let payload = ["server": server, "access": access, "refresh": refresh]
        work.async { [vault] in
            do {
                try vault.save(JSONSerialization.data(withJSONObject: payload))
                call.resolve()
            } catch { call.reject("Keychain write failed") }
        }
    }

    @objc func clear(_ call: CAPPluginCall) {
        work.async { [vault] in
            do {
                try vault.clear()
                call.resolve()
            } catch { call.reject("Keychain removal failed") }
        }
    }
}
