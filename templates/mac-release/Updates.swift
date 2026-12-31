import Combine
import Sparkle
import SwiftUI

@MainActor
final class Updates: NSObject, ObservableObject, SPUUpdaterDelegate {
    @Published private(set) var canCheck = false
    @Published private var automatic = false
    @Published private var beta = false
    private var controller: SPUStandardUpdaterController?

    override init() {
        super.init()
        guard let channel = Bundle.main.object(forInfoDictionaryKey: "@CHANNEL_KEY@") as? String,
              Bundle.main.object(forInfoDictionaryKey: "SUFeedURL") != nil else { return }
        let defaults = UserDefaults.standard
        // Only the first installed distribution decides the initial channel.
        if defaults.object(forKey: "updateChannel") == nil {
            defaults.set(channel, forKey: "updateChannel")
        }
        beta = defaults.string(forKey: "updateChannel") == "beta"
        let controller = SPUStandardUpdaterController(startingUpdater: true, updaterDelegate: self, userDriverDelegate: nil)
        self.controller = controller
        controller.updater.publisher(for: \.canCheckForUpdates).assign(to: &$canCheck)
        controller.updater.publisher(for: \.automaticallyChecksForUpdates).assign(to: &$automatic)
    }

    var enabled: Bool { controller != nil }

    func allowedChannels(for updater: SPUUpdater) -> Set<String> {
        beta ? ["beta"] : []
    }

    func check() { controller?.checkForUpdates(nil) }

    var checksAutomatically: Bool {
        get { automatic }
        set { controller?.updater.automaticallyChecksForUpdates = newValue }
    }

    var includesBeta: Bool {
        get { beta }
        set {
            beta = newValue
            UserDefaults.standard.set(newValue ? "beta" : "release", forKey: "updateChannel")
            controller?.updater.resetUpdateCycle()
        }
    }
}

struct UpdateCommands: Commands {
    @ObservedObject var updates: Updates

    var body: some Commands {
        CommandGroup(after: .appInfo) {
            if updates.enabled {
                Button("Check for Updates…", action: updates.check)
                    .disabled(!updates.canCheck)
                Toggle("Check Automatically", isOn: $updates.checksAutomatically)
                Toggle("Include Beta Updates", isOn: $updates.includesBeta)
            }
        }
    }
}
