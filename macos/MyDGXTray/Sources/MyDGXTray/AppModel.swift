import AppKit
import Combine
import CryptoKit
import Foundation
import ServiceManagement
import SwiftUI

private final class SettingsWindow: NSWindow {
    override func cancelOperation(_ sender: Any?) {
        performClose(sender)
    }
}

/// Lets the settings window ask its SwiftUI form about unsaved edits.
struct SettingsEditor {
    let hasChanges: () -> Bool
    let save: () -> Bool
    let discard: () -> Void
}

@MainActor
private final class SettingsWindowDelegate: NSObject, NSWindowDelegate {
    private weak var model: AppModel?

    init(model: AppModel) {
        self.model = model
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        model?.settingsMayClose() ?? true
    }
}

@MainActor
private final class SetupWindowDelegate: NSObject, NSWindowDelegate {
    private let wizard: SparkSetupWizard
    private let onClose: () -> Void

    init(wizard: SparkSetupWizard, onClose: @escaping () -> Void) {
        self.wizard = wizard
        self.onClose = onClose
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        guard wizard.installing else { return true }
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = String(localized: "¿Detener la instalación?")
        alert.informativeText = String(localized: "El Spark conservará lo que ya esté instalado y podrás continuar más tarde.")
        alert.addButton(withTitle: String(localized: "Seguir instalando"))
        alert.addButton(withTitle: String(localized: "Detener y cerrar"))
        guard alert.runModal() == .alertSecondButtonReturn else { return false }
        wizard.cancelInstall()
        return true
    }

    func windowWillClose(_ notification: Notification) {
        wizard.cancelInstall()
        wizard.forgetSecrets()
        onClose()
    }
}

@MainActor
final class AppModel: ObservableObject {
    private struct SSHEndpoint {
        let host: String
        let port: Int
        let isPublic: Bool

        /// The primary endpoint can itself be an internet address (a VPS, a NAT'd host),
        /// so "LAN" is decided by the address, not by which endpoint answered.
        var isLocalNetwork: Bool { !isPublic && Self.isLocalNetworkHost(host) }

        static func isLocalNetworkHost(_ value: String) -> Bool {
            let host = value.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            let octets = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
            if octets.count == 4, host.split(separator: ".").count == 4 {
                switch (octets[0], octets[1]) {
                case (10, _), (127, _), (192, 168), (169, 254): return true
                case (172, 16...31): return true
                default: return false
                }
            }
            if host.contains(":") {
                return host == "::1" || host.hasPrefix("fc") || host.hasPrefix("fd")
                    || ["fe8", "fe9", "fea", "feb"].contains { host.hasPrefix($0) }
            }
            if host == "localhost" || !host.contains(".") { return true }
            return [".local", ".lan", ".home", ".internal", ".home.arpa"].contains { host.hasSuffix($0) }
        }
    }

    private enum ConnectionState: Equatable {
        case connected
        case disconnected
        case undeployed
        case poweredOff
        /// The API times out while SSH answers and the Spark is stalled on memory.
        case saturated
        /// The API times out while SSH answers, without memory pressure.
        case unresponsive
    }

    private enum ProfileJobPhase: Equatable {
        case queued
        case checking
        case downloading
        case installing
        case loading
        case modelLoaded
        case profileLoaded
        case failed
    }

    @Published private(set) var configuration: MyDGXConfiguration
    @Published private(set) var overview: OverviewResponse?
    @Published private(set) var profiles: [InferenceProfile] = []
    @Published private(set) var runtime: ProfileRuntime?
    @Published private(set) var connectionAvailability: [String: Bool] = [:]
    @Published private(set) var isRefreshing = false
    @Published private(set) var tunnelRunning = false
    @Published private(set) var tunnelStateKnown = false
    @Published private(set) var apiReachable = false
    @Published private(set) var managedTunnelRunning = false
    @Published private(set) var launchAtLoginEnabled = false
    @Published private(set) var operationInProgress = false
    /// Profile currently waiting through reboot/shutdown confirmation. Does not lock "Cambiar equipo".
    @Published private(set) var powerWaitProfileID: String?
    @Published private(set) var profileJobInProgress = false
    @Published private(set) var machineActivity: String? {
        didSet { machineActivityIsError = false }
    }
    private(set) var machineActivityIsError = false
    @Published private(set) var pendingProfileName: String?
    @Published private(set) var deploymentStatus: DeploymentStatus?
    /// Why Claude Code and OpenCode can't open now; nil when a suitable model is loaded.
    @Published private(set) var codingAgentBlockReason: String? = String(localized: "Comprobando modelos del gateway…")
    @Published var statusMessage = String(localized: "No conectado")
    @Published var lastError: String?
    /// A connection problem the user can fix from the menu; cleared once MyDGX answers again.
    @Published private(set) var connectionIssue: ConnectionIssue?
    private var lastLocateAttempt: [String: Date] = [:]

    private var pollingTask: Task<Void, Never>?
    private var manualRefreshTask: Task<Void, Never>?
    private var operationTask: Task<Void, Never>?
    private var wakeReconnectTask: Task<Void, Never>?
    private var workspaceCancellables = Set<AnyCancellable>()
    private var tunnelProcess: Process?
    private var tunnelLog: FileHandle?
    private var settingsWindowController: NSWindowController?
    private var settingsWindowDelegate: SettingsWindowDelegate?
    var settingsEditor: SettingsEditor?
    private var setupWindowController: NSWindowController?
    private var setupWindowDelegate: SetupWindowDelegate?
    private var sessionWindowController: NSWindowController?
    private var profilesWindowController: NSWindowController?
    let launchedWithoutConfiguration = !FileManager.default.fileExists(
        atPath: ConfigurationStore.fileURL.path
    )
    private var lastConnectionState: ConnectionState?
    /// Last state that actually produced a user notification; avoids flap spam under GPU load.
    private var lastNotifiedConnectionState: ConnectionState?
    private var degradedSince: Date?
    private var consecutiveDegradedPolls = 0
    /// Benchmarks / heavy ComfyUI work: give the API longer before calling it unresponsive.
    private var expectSlowAPI = false
    /// Caps “Conexión restaurada/restablecida” while the API flaps under install/GPU load.
    private var lastConnectionRestoreNotificationAt = Date.distantPast
    private let connectionRestoreNotificationCooldown: TimeInterval = 120
    private var lastProfileJobPhase: ProfileJobPhase?
    private var observedProfileJobID: String?
    private var selectedSSHEndpoints: [String: SSHEndpoint] = [:]
    private var activeTunnelEndpoints: [String: SSHEndpoint] = [:]
    private var nextAutomaticReconnectAt = Date.distantPast
    /// Rate-limit ControlMaster rebuilds when forwards stall under WAN saturation (HF downloads).
    private var nextTunnelHealAt = Date.distantPast
    /// A profile the user just picked is not swapped out automatically before this date.
    private var manualSelectionUntil = Date.distantPast
    /// Open menus (the tray menu and its submenus). Any `@Published` write rebuilds the
    /// MenuBarExtra menu and closes an open submenu, so polling holds its writes meanwhile.
    private var openMenus = 0
    private var menuTrackingObservers: [NSObjectProtocol] = []

    init() {
        do {
            configuration = try ConfigurationStore.load()
        } catch {
            configuration = MyDGXConfiguration()
            lastError = error.localizedDescription
        }
        try? SupportLayout.install()
        refreshLaunchAtLoginStatus()
        observeWorkspacePowerEvents()
        observeMenuTracking()
        for profile in configuration.connections where profile.kind == .axforge {
            try? FileManager.default.removeItem(
                at: SupportLayout.sessionKnownHosts(profileID: profile.id)
            )
        }
    }

    private func observeWorkspacePowerEvents() {
        let center = NSWorkspace.shared.notificationCenter
        center.publisher(for: NSWorkspace.willSleepNotification)
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in
                Task { @MainActor in self?.prepareForSystemSleep() }
            }
            .store(in: &workspaceCancellables)
        center.publisher(for: NSWorkspace.didWakeNotification)
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in
                Task { @MainActor in self?.reconnectAfterSystemWake() }
            }
            .store(in: &workspaceCancellables)
    }

    /// Observed synchronously: Combine's `receive(on: RunLoop.main)` would not deliver while
    /// the menu keeps the run loop in event-tracking mode.
    private func observeMenuTracking() {
        let center = NotificationCenter.default
        menuTrackingObservers = [
            center.addObserver(forName: NSMenu.didBeginTrackingNotification, object: nil, queue: nil) { [weak self] _ in
                MainActor.assumeIsolated { self?.openMenus += 1 }
            },
            center.addObserver(forName: NSMenu.didEndTrackingNotification, object: nil, queue: nil) { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self else { return }
                    self.openMenus = max(0, self.openMenus - 1)
                }
            },
        ]
    }

    private func waitWhileMenuIsOpen() async {
        while openMenus > 0, !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 200_000_000)
        }
    }

    private func prepareForSystemSleep() {
        wakeReconnectTask?.cancel()
        tunnelStateKnown = false
        statusMessage = String(localized: "Mac en reposo")
    }

    private func reconnectAfterSystemWake() {
        wakeReconnectTask?.cancel()
        wakeReconnectTask = Task {
            let profile = configuration.activeConnection
            guard profile.isEnabled,
                  profile.tunnel.enabled,
                  !profile.ssh.host.isEmpty,
                  !profile.ssh.user.isEmpty else {
                await refresh()
                return
            }

            tunnelStateKnown = false
            tunnelRunning = false
            managedTunnelRunning = false
            statusMessage = String(localized: "Reconectando tras reactivar el Mac…")
            lastError = nil
            await discardStaleTunnel(profile)

            let delays: [UInt64] = [1, 2, 4, 8, 15]
            for (attempt, delay) in delays.enumerated() {
                guard !Task.isCancelled,
                      configuration.activeConnectionID == profile.id else {
                    return
                }
                try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
                guard !Task.isCancelled else { return }
                if operationInProgress {
                    statusMessage = String(localized: "Esperando para reconectar…")
                    continue
                }
                guard await selectSSHEndpoint(profile) else {
                    statusMessage = String(localized: "Esperando red · intento \(attempt + 1)/\(delays.count)")
                    continue
                }
                do {
                    try await startTunnel(profile)
                    tunnelStateKnown = true
                    await refresh()
                    announceConnectionRestored(
                        title: String(localized: "Conexión restaurada"),
                        body: String(localized: "El túnel de \(profile.alias) se recuperó tras reactivar el Mac.")
                    )
                    return
                } catch {
                    lastError = error.localizedDescription
                    await discardStaleTunnel(profile)
                }
            }
            tunnelStateKnown = true
            statusMessage = String(localized: "No conectado")
            AppNotifications.send(
                title: String(localized: "No se pudo restaurar la conexión"),
                body: String(localized: "Abre MyDGX para volver a intentarlo.")
            )
        }
    }

    private func discardStaleTunnel(_ profile: ConnectionProfile) async {
        _ = await runSSHControl(profile, command: "exit")
        if tunnelProcess?.isRunning == true {
            tunnelProcess?.terminate()
        }
        tunnelProcess = nil
        tunnelLog?.closeFile()
        tunnelLog = nil
        try? FileManager.default.removeItem(at: tunnelControlSocket(profile))
        activeTunnelEndpoints.removeValue(forKey: profile.id)
        tunnelRunning = false
        managedTunnelRunning = false
    }

    var activeProfile: InferenceProfile? {
        profiles.first(where: { $0.active == 1 })
    }

    var runningProfiles: [InferenceProfile] {
        let runningIDs = Set(runtime?.profileIDs ?? [])
        return profiles.filter { runningIDs.contains($0.id) }
    }

    var runningUserProfileCount: Int {
        userProfileCount(runningProfiles.map(\.id))
    }

    /// Profiles and Quick models that may run at once (backends without slots allowed two).
    var llmSlotLimit: Int {
        runtime?.maxLLMSlots ?? 2
    }

    var llmSlotsUsed: Int {
        runtime?.llmSlots ?? runningUserProfileCount
    }

    var benchmarkSuite: BenchmarkSuiteStatus? {
        guard let suite = overview?.benchmarkSuite, suite.isActive else { return nil }
        return suite
    }

    func isProfileRunning(_ profile: InferenceProfile) -> Bool {
        runtime?.profileIDs.contains(profile.id) == true
    }

    var menuBarLabel: String {
        if let suite = benchmarkSuite {
            return String(localized: "Benchmarks \(Int(suite.progress.rounded()))%")
        }
        guard let metrics = overview?.metrics else { return "MyDGX" }
        return TrayMetric.columns(metrics).map { "\($0.label) \($0.text)" }.joined(separator: " · ")
    }

    /// Icon plus coloured figures; nil while there is only text to show (benchmarks, no connection).
    var menuBarMetricsImage: NSImage? {
        guard benchmarkSuite == nil, let metrics = overview?.metrics else { return nil }
        return TrayMetricsImage.render(icon: menuBarIcon, metrics: TrayMetric.columns(metrics))
    }

    var menuBarIdentity: String {
        overview?.host.instance?.displayName
            ?? overview?.host.instance?.alias
            ?? overview?.host.hostname
            ?? "MyDGX"
    }

    var menuBarIcon: NSImage {
        if let instance = overview?.host.instance,
           let avatar = TrayAvatar.image(id: instance.avatar, accentHex: instance.accent) {
            return avatar
        }
        return TrayImages.nvidia
    }

    var canStopManagedTunnel: Bool {
        managedTunnelRunning
    }

    func setLaunchAtLogin(_ enabled: Bool) {
        do {
            if enabled {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
            refreshLaunchAtLoginStatus()
            statusMessage = enabled
                ? String(localized: "Inicio automático activado")
                : String(localized: "Inicio automático desactivado")
        } catch {
            refreshLaunchAtLoginStatus()
            lastError = String(localized: "No se pudo cambiar el inicio automático: \(error.localizedDescription)")
        }
    }

    private func refreshLaunchAtLoginStatus() {
        switch SMAppService.mainApp.status {
        case .enabled, .requiresApproval:
            launchAtLoginEnabled = true
        case .notRegistered, .notFound:
            launchAtLoginEnabled = false
        @unknown default:
            launchAtLoginEnabled = false
        }
    }

    var canToggleConnection: Bool {
        guard !operationInProgress, tunnelStateKnown else { return false }
        if tunnelRunning {
            return canStopManagedTunnel
        }
        return statusMessage != String(localized: "Apagado") && overview == nil
    }

    var canUseAPI: Bool {
        overview != nil
    }

    /// No Spark has been configured yet: the menu only offers the setup assistant.
    var needsSetup: Bool {
        !apiReachable && configuration.connections.allSatisfy(Self.isUnconfigured)
    }

    private static func isUnconfigured(_ profile: ConnectionProfile) -> Bool {
        profile.kind != .axforge && profile.ssh.host.isEmpty
    }

    var canOpenDashboard: Bool {
        apiReachable
    }

    var canManageProfiles: Bool {
        canUseAPI && !operationInProgress && !profileJobInProgress && benchmarkSuite == nil
    }

    var canUseSSH: Bool {
        let ssh = configuration.activeConnection.ssh
        return !ssh.host.isEmpty
            && !ssh.user.isEmpty
            && (canUseAPI || statusMessage == String(localized: "Undeployed"))
    }

    var canShutdown: Bool {
        canUseSSH && !operationInProgress && powerWaitProfileID == nil
    }

    /// Device picker stays usable while a remote reboot/shutdown wait is in progress.
    var blocksDeviceSwitch: Bool {
        operationInProgress && powerWaitProfileID == nil
    }

    func startPolling(autoConnect: Bool = true) {
        guard pollingTask == nil else { return }
        pollingTask = Task {
            await SparkSetup.loadKeychainKeys(for: configuration.connections.filter { $0.kind != .axforge })
            if autoConnect {
                await connectOnLaunch()
            }
            while !Task.isCancelled {
                await waitWhileMenuIsOpen()
                await refresh()
                await refreshConnectionAvailability()
                await followSelectedRoute()
                await recoverConnectionIfNeeded()
                let seconds = UInt64(max(1, configuration.refreshIntervalSeconds))
                try? await Task.sleep(nanoseconds: seconds * 1_000_000_000)
            }
        }
    }

    private func recoverConnectionIfNeeded() async {
        let profile = configuration.activeConnection
        // Unresponsive/saturated usually means MyDGX is busy — but a ControlMaster can keep
        // listening locally while its forwards are dead (common when HF fills a rented WAN).
        // A dead LAN route is different: the same device may already be answering on WAN.
        if lastConnectionState == .unresponsive || lastConnectionState == .saturated {
            if !selectedRouteShouldReplaceTunnel(profile) {
                if await healStalledTunnelIfNeeded(profile) {
                    await refresh()
                }
                return
            }
        }
        // A reboot/shutdown wait owns this profile; do not steal it with reconnect loops.
        if let waiting = powerWaitProfileID, waiting == profile.id {
            return
        }
        guard !apiReachable,
              overview == nil,
              !operationInProgress,
              powerWaitProfileID == nil,
              Date() >= nextAutomaticReconnectAt else {
            return
        }
        // The device the user selected stays selected. Reconnect tries its LAN, then its WAN.
        guard !(connectionIssue?.needsUser ?? false) else { return }
        guard profile.isEnabled,
              profile.tunnel.enabled,
              !profile.ssh.host.isEmpty,
              !profile.ssh.user.isEmpty else {
            return
        }
        nextAutomaticReconnectAt = Date().addingTimeInterval(15)
        guard selectedSSHEndpoints[profile.id] != nil || connectionAvailability[profile.id] == true else {
            statusMessage = String(localized: "Esperando red para reconectar…")
            return
        }
        operationInProgress = true
        statusMessage = String(localized: "Red disponible · reconectando…")
        defer { operationInProgress = false }
        do {
            await discardStaleTunnel(profile)
            try await startTunnel(profile)
            nextAutomaticReconnectAt = .distantPast
            await refresh()
            announceConnectionRestored(
                title: String(localized: "Conexión restaurada"),
                body: String(localized: "MyDGXTray se reconectó automáticamente a \(profile.alias).")
            )
        } catch {
            lastError = error.localizedDescription
            statusMessage = String(localized: "Reintentando conexión…")
        }
    }

    /// The probe prefers LAN and falls back to WAN. Move the open tunnel when that choice changes.
    private func followSelectedRoute() async {
        let profile = configuration.activeConnection
        guard profile.tunnel.enabled,
              !operationInProgress,
              managedTunnelRunning || tunnelRunning,
              let selected = selectedSSHEndpoints[profile.id],
              let active = activeTunnelEndpoints[profile.id],
              selected.host != active.host || selected.port != active.port else {
            return
        }
        operationInProgress = true
        statusMessage = selected.isPublic
            ? String(localized: "LAN no disponible · cambiando a internet…")
            : String(localized: "LAN disponible · cambiando ruta…")
        defer { operationInProgress = false }
        do {
            await discardStaleTunnel(profile)
            try await startTunnel(profile)
            await refresh()
        } catch {
            lastError = error.localizedDescription
            statusMessage = selected.isPublic
                ? String(localized: "No se pudo cambiar a internet")
                : String(localized: "No se pudo cambiar a LAN")
        }
    }

    /// SSH for this device answers on a route the open tunnel is not using.
    private func selectedRouteShouldReplaceTunnel(_ profile: ConnectionProfile) -> Bool {
        guard let selected = selectedSSHEndpoints[profile.id] else { return false }
        guard let active = activeTunnelEndpoints[profile.id] else { return true }
        return selected.host != active.host || selected.port != active.port
    }

    private func connectOnLaunch() async {
        statusMessage = String(localized: "Conectando…")
        await refreshConnectionAvailability()
        let profile = configuration.activeConnection
        guard profile.isEnabled,
              profile.tunnel.enabled,
              !profile.ssh.host.isEmpty,
              !profile.ssh.user.isEmpty else {
            return
        }
        operationInProgress = true
        statusMessage = String(localized: "Conectando…")
        defer { operationInProgress = false }
        do {
            try await startTunnel(profile)
        } catch {
            lastError = error.localizedDescription
            statusMessage = String(localized: "No conectado")
        }
    }

    func requestRefresh() {
        guard !isRefreshing else { return }
        statusMessage = String(localized: "Actualizando…")
        manualRefreshTask?.cancel()
        manualRefreshTask = Task {
            await refresh()
            await refreshConnectionAvailability()
            nextAutomaticReconnectAt = .distantPast
            await followSelectedRoute()
            await recoverConnectionIfNeeded()
        }
    }

    func refresh() async {
        guard !isRefreshing else { return }
        await waitWhileMenuIsOpen()
        isRefreshing = true
        defer { isRefreshing = false }
        let tunnelState = await detectTunnel()
        await waitWhileMenuIsOpen()
        tunnelRunning = tunnelState.available || tunnelState.managed
        managedTunnelRunning = tunnelState.managed
        tunnelStateKnown = true
        do {
            let client = try MyDGXClient(configuration: configuration)
            let apiTimeout: TimeInterval = expectSlowAPI ? 30 : 15
            async let overviewRequest = client.overview(timeoutInterval: apiTimeout)
            async let profilesRequest = client.profiles(timeoutInterval: apiTimeout)
            let (newOverview, profileResponse) = try await (overviewRequest, profilesRequest)
            await waitWhileMenuIsOpen()
            apiReachable = true
            overview = newOverview
            AppLanguage.rememberSparkLanguage(newOverview.language)
            cacheDetectedDevice(newOverview.host)
            profiles = profileResponse.profiles
            runtime = profileResponse.runtime
            var heavyJob = false
            if !operationInProgress {
                let recentJobs = (try? await client.jobs()) ?? []
                updateObservedProfileJob(recentJobs, profiles: profileResponse.profiles)
                heavyJob = recentJobs.contains {
                    ["queued", "running", "cancelling"].contains($0.status)
                        && (
                            [
                                "component.install", "comfyui.download", "profile.download",
                                "system.update", "system.repair", "system.llama_update", "system.reboot",
                            ].contains($0.kind)
                                || $0.kind.hasPrefix("huggingface.")
                        )
                }
            }
            if pendingProfileName == nil,
               profileResponse.runtime.running,
               machineActivityIsError,
               let loadedProfile = profileResponse.profiles.first(where: { $0.active == 1 }) {
                machineActivity = String(localized: "Perfil cargado: \(loadedProfile.name)")
                lastProfileJobPhase = nil
                notifyProfilePhase(.profileLoaded, profile: loadedProfile)
            }
            if let suite = newOverview.benchmarkSuite, suite.isActive {
                expectSlowAPI = true
                statusMessage = suite.status == "restoring"
                    ? String(localized: "Restaurando estado · Benchmarks")
                    : String(localized: "Ejecutando benchmarks · \(Int(suite.progress.rounded()))%")
                machineActivity = "\(String(localized: "Suite de benchmarks")) · \(suite.message)"
            } else if heavyJob {
                expectSlowAPI = true
                let route = activeTunnelEndpoints[configuration.activeConnectionID]?.isPublic == true
                    ? String(localized: "Internet")
                    : String(localized: "LAN")
                statusMessage = String(localized: "Conectado a \(menuBarIdentity) · \(route)")
                if machineActivity?.hasPrefix(String(localized: "Suite de benchmarks")) == true {
                    machineActivity = nil
                }
            } else {
                expectSlowAPI = false
                let route = activeTunnelEndpoints[configuration.activeConnectionID]?.isPublic == true
                    ? String(localized: "Internet")
                    : String(localized: "LAN")
                statusMessage = String(localized: "Conectado a \(menuBarIdentity) · \(route)")
                if machineActivity?.hasPrefix(String(localized: "Suite de benchmarks")) == true {
                    machineActivity = nil
                }
            }
            lastError = nil
            connectionIssue = nil
            if newOverview.metrics.memorySaturated {
                // Still connected: the Spark answers, with its last snapshot if needed, while memory runs out.
                expectSlowAPI = true
                statusMessage = String(localized: "Spark saturado (memoria)")
                lastError = String(localized: "El Spark se está quedando sin memoria y MyDGX contesta con retraso. Para un modelo o cancela el trabajo de ComfyUI.")
                notifyConnectionState(.saturated)
            } else {
                notifyConnectionState(.connected)
            }
            await ensureWebAppForwards(newOverview.webApps ?? [])
            await updateCodingAgentReadiness()
        } catch {
            await waitWhileMenuIsOpen()
            func forgetSnapshot() {
                overview = nil
                profiles = []
                runtime = nil
                setCodingAgentBlockReason(String(localized: "MyDGX no está conectado."))
            }
            if Self.isCertificateFailure(error, profile: configuration.activeConnection) {
                forgetSnapshot()
                apiReachable = false
                connectionIssue = .certificateMismatch
                statusMessage = String(localized: "Certificado no válido")
                lastError = ConnectionIssue.certificateMismatch.detail
                notifyConnectionState(.disconnected)
                return
            }
            // GPU-heavy work often drops or stalls the API while SSH still answers; treat that as busy, not offline.
            // First try healing a ControlMaster whose local ports still listen but no longer forward.
            if Self.isTransientAPIFailure(error), !(await sshIsUnavailable()) {
                if await healStalledTunnelIfNeeded(configuration.activeConnection) {
                    do {
                        let client = try MyDGXClient(configuration: configuration)
                        let apiTimeout: TimeInterval = 20
                        async let overviewRequest = client.overview(timeoutInterval: apiTimeout)
                        async let profilesRequest = client.profiles(timeoutInterval: apiTimeout)
                        let (newOverview, profileResponse) = try await (overviewRequest, profilesRequest)
                        apiReachable = true
                        overview = newOverview
                        AppLanguage.rememberSparkLanguage(newOverview.language)
                        cacheDetectedDevice(newOverview.host)
                        profiles = profileResponse.profiles
                        runtime = profileResponse.runtime
                        expectSlowAPI = true
                        let route = activeTunnelEndpoints[configuration.activeConnectionID]?.isPublic == true
                            ? String(localized: "Internet")
                            : String(localized: "LAN")
                        statusMessage = String(localized: "Conectado a \(menuBarIdentity) · \(route)")
                        lastError = nil
                        connectionIssue = nil
                        notifyConnectionState(.connected)
                        return
                    } catch {
                        // Fall through to the busy/offline messaging below.
                    }
                }
                // Keep the last overview: the menu still shows the latest GPU and RAM instead of "—".
                apiReachable = false
                expectSlowAPI = true
                setCodingAgentBlockReason(String(localized: "MyDGX no está conectado."))
                if await remoteMemoryIsSaturated() {
                    statusMessage = String(localized: "Spark saturado (memoria)")
                    lastError = String(localized: "El Spark responde por SSH, pero se está quedando sin memoria y MyDGX tarda demasiado en contestar. Para un modelo o cancela el trabajo de ComfyUI.")
                    notifyConnectionState(.saturated)
                } else {
                    statusMessage = String(localized: "MyDGX tarda en responder")
                    lastError = String(localized: "El Spark responde por SSH, pero la API de MyDGX no contestó a tiempo.")
                    notifyConnectionState(.unresponsive)
                }
                return
            }
            forgetSnapshot()
            let healthAvailable: Bool
            if let client = try? MyDGXClient(configuration: configuration),
               (try? await client.health()) != nil {
                healthAvailable = true
            } else {
                healthAvailable = false
            }
            apiReachable = healthAvailable
            if healthAvailable {
                let profile = configuration.activeConnection
                if let importedKey = try? await SSHBootstrap.fetchDashboardAPIKey(
                    profile: profileUsingSelectedSSH(profile),
                    remoteDirectory: profile.deployment.remoteDirectory
                ) {
                    try? CredentialStore.write(importedKey, account: profile.apiKeyAccount)
                    statusMessage = String(localized: "Clave API importada · conectando…")
                    lastError = nil
                    return
                }
                statusMessage = String(localized: "Autenticación requerida")
                lastError = String(localized: "MyDGX está disponible, pero MyDGXTray necesita una clave API en ~/.MyDGX/credentials.")
                notifyConnectionState(.connected)
                return
            }
            let hasSSHConfiguration = !configuration.activeConnection.ssh.host.isEmpty
                && !configuration.activeConnection.ssh.user.isEmpty
            let poweredOff: Bool
            if hasSSHConfiguration
                && (
                    lastConnectionState == .connected
                        || lastConnectionState == .poweredOff
                        || lastConnectionState == .saturated
                        || lastConnectionState == .unresponsive
                        || lastConnectionState == nil
                ) {
                poweredOff = await sshIsUnavailable()
            } else {
                poweredOff = false
            }
            let undeployed = !poweredOff
                && configuration.activeConnection.tunnel.enabled && tunnelState.managed
            statusMessage = poweredOff
                ? String(localized: "Apagado")
                : (undeployed ? String(localized: "Undeployed") : String(localized: "No conectado"))
            lastError = error.localizedDescription
            notifyConnectionState(
                poweredOff
                    ? .poweredOff
                    : (undeployed ? .undeployed : .disconnected)
            )
        }
    }

    /// TLS rejected with the profile's CA, or the CA file itself is unusable.
    private static func isCertificateFailure(_ error: Error, profile: ConnectionProfile) -> Bool {
        guard profile.scheme == "https", !profile.tunnel.enabled else { return false }
        if case ClientError.invalidCertificate = error { return true }
        if let cocoa = error as? CocoaError, cocoa.isFileError { return !profile.caCertificatePath.isEmpty }
        guard let code = (error as? URLError)?.code else { return false }
        return [
            .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateHasUnknownRoot,
            .serverCertificateNotYetValid, .secureConnectionFailed, .cancelled,
        ].contains(code)
    }

    /// Timeouts and brief tunnel/API drops while the machine is still up (common under heavy GPU load).
    private static func isTransientAPIFailure(_ error: Error) -> Bool {
        guard let code = (error as? URLError)?.code else { return false }
        return [
            .timedOut,
            .networkConnectionLost,
            .cannotConnectToHost,
            .notConnectedToInternet,
            .dnsLookupFailed,
            .cannotFindHost,
            .resourceUnavailable,
        ].contains(code)
    }

    private func clearConnectionStateTracking() {
        lastConnectionState = nil
        lastNotifiedConnectionState = nil
        degradedSince = nil
        consecutiveDegradedPolls = 0
        expectSlowAPI = false
    }

    private func refreshConnectionAvailability() async {
        let targets = configuration.connections.filter(\.isEnabled).map {
            (
                id: $0.id,
                host: $0.ssh.host,
                port: $0.ssh.port,
                publicHost: $0.ssh.publicHost,
                publicPort: $0.ssh.publicPort
            )
        }
        var latest: [String: Bool] = [:]
        var endpoints: [String: SSHEndpoint] = [:]
        await withTaskGroup(of: (String, SSHEndpoint?).self) { group in
            for target in targets {
                group.addTask {
                    if await ProfileReachability.sshAvailable(
                        host: target.host,
                        port: target.port
                    ) {
                        return (
                            target.id,
                            SSHEndpoint(
                                host: target.host,
                                port: target.port,
                                isPublic: !SSHEndpoint.isLocalNetworkHost(target.host)
                            )
                        )
                    }
                    if !target.publicHost.isEmpty,
                       await ProfileReachability.sshAvailable(
                           host: target.publicHost,
                           port: target.publicPort
                       ) {
                        return (
                            target.id,
                            SSHEndpoint(
                                host: target.publicHost,
                                port: target.publicPort,
                                isPublic: true
                            )
                        )
                    }
                    return (target.id, nil)
                }
            }
            for await (id, endpoint) in group {
                latest[id] = endpoint != nil
                endpoints[id] = endpoint
            }
        }
        await waitWhileMenuIsOpen()
        selectedSSHEndpoints = endpoints
        if overview != nil {
            latest[configuration.activeConnectionID] = true
        } else if statusMessage == String(localized: "Apagado") {
            latest[configuration.activeConnectionID] = false
        }
        connectionAvailability = latest
    }

    private func cacheDetectedDevice(_ host: HostInformation) {
        rememberHostname(host.hostname)
        guard let model = host.deviceModel?.trimmingCharacters(in: .whitespacesAndNewlines),
              !model.isEmpty,
              let index = configuration.connections.firstIndex(
                  where: { $0.id == configuration.activeConnectionID }
              ) else {
            return
        }
        let variant = host.deviceVariant?.trimmingCharacters(in: .whitespacesAndNewlines)
        guard configuration.connections[index].detectedDeviceModel != model
                || configuration.connections[index].detectedDeviceVariant != variant else {
            return
        }
        var updated = configuration
        updated.connections[index].detectedDeviceModel = model
        updated.connections[index].detectedDeviceVariant = variant
        guard (try? ConfigurationStore.save(updated)) != nil else { return }
        configuration = updated
    }

    /// Keeps the Spark's own name so a profile saved with an IP can still find it as <name>.local.
    private func rememberHostname(_ value: String) {
        let label = value.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(separator: ".").first.map(String.init) ?? ""
        guard label.range(of: #"^[A-Za-z][A-Za-z0-9-]{0,62}$"#, options: .regularExpression) != nil,
              let index = configuration.connections.firstIndex(where: { $0.id == configuration.activeConnectionID }),
              configuration.connections[index].kind != .axforge,
              configuration.connections[index].lastKnownHostname != label else {
            return
        }
        var updated = configuration
        updated.connections[index].lastKnownHostname = label
        guard (try? ConfigurationStore.save(updated)) != nil else { return }
        configuration = updated
    }

    func save(
        configuration: MyDGXConfiguration,
        apiKey: String?,
        apiKeyAccount: String? = nil
    ) throws {
        try ConfigurationStore.save(configuration)
        if let apiKey {
            try CredentialStore.write(
                apiKey,
                account: apiKeyAccount ?? configuration.apiKeyAccount
            )
        }
        let previous = self.configuration.activeConnection
        if configuration.activeConnectionID != previous.id {
            manualSelectionUntil = Date().addingTimeInterval(120)
        }
        self.configuration = configuration
        connectionIssue = nil
        tunnelStateKnown = false
        guard configuration.connections.first(where: { $0.id == previous.id })?.isEnabled == false else {
            requestRefresh()
            return
        }
        overview = nil
        profiles = []
        runtime = nil
        apiReachable = false
        clearConnectionStateTracking()
        Task {
            await discardStaleTunnel(previous)
            requestRefresh()
        }
    }

    func activateConnection(id: String) {
        // Switching devices abandons reboot/shutdown confirmation on the previous one.
        if let waiting = powerWaitProfileID, waiting != id {
            powerWaitProfileID = nil
            statusMessage = String(localized: "Espera de reinicio cancelada")
        }
        do {
            var updated = configuration
            try updated.setActiveConnection(id: id)
            stopManagedTunnel()
            try ConfigurationStore.save(updated)
            configuration = updated
            manualSelectionUntil = Date().addingTimeInterval(120)
            overview = nil
            profiles = []
            runtime = nil
            clearConnectionStateTracking()
            connectionIssue = nil
            tunnelStateKnown = false
            requestRefresh()
        } catch {
            lastError = error.localizedDescription
        }
    }

    /// Removes a profile and writes the config at once, so a restart or a later save cannot bring it back.
    func deleteConnection(id: String) throws {
        var updated = configuration
        guard updated.connections.contains(where: { $0.id == id }) else {
            throw ConfigurationError.profileNotFound
        }
        let wasActive = updated.activeConnectionID == id
        updated.connections.removeAll { $0.id == id }
        if updated.connections.isEmpty {
            updated.connections = [ConnectionProfile()]
        }
        if wasActive {
            stopManagedTunnel()
            updated.activeConnectionID = (
                updated.connections.first { selectedSSHEndpoints[$0.id]?.isLocalNetwork == true }
                    ?? updated.connections.first { selectedSSHEndpoints[$0.id] != nil }
                    ?? updated.connections[0]
            ).id
        }
        try ConfigurationStore.save(updated)
        configuration = updated
        if wasActive {
            overview = nil
            profiles = []
            runtime = nil
            apiReachable = false
            clearConnectionStateTracking()
            tunnelStateKnown = false
            nextAutomaticReconnectAt = .distantPast
            requestRefresh()
        }
    }

    func startConnection() {
        guard !operationInProgress else { return }
        operationInProgress = true
        operationTask = Task {
            defer { operationInProgress = false }
            let profile = configuration.activeConnection
            // After a remote reboot MyDGX/sshd can take a few seconds; retry like wake.
            let delays: [UInt64] = profile.tunnel.enabled ? [0, 2, 5, 10] : [0]
            var lastFailure: Error?
            for (attempt, delay) in delays.enumerated() {
                if delay > 0 {
                    statusMessage = String(localized: "Esperando servicios · intento \(attempt + 1)/\(delays.count)")
                    try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
                }
                guard !Task.isCancelled, configuration.activeConnectionID == profile.id else { return }
                do {
                    if profile.tunnel.enabled {
                        try await startTunnel(profile)
                    }
                    if let device = try? await SSHBootstrap.detectDevice(profile: profile) {
                        cacheDetectedDevice(
                            HostInformation(
                                hostname: profile.ssh.host,
                                deviceModel: device.model,
                                deviceVariant: device.variant,
                                instance: nil
                            )
                        )
                    }
                    await refresh()
                    if apiReachable || overview != nil || (profile.tunnel.enabled && tunnelRunning) {
                        return
                    }
                } catch {
                    lastFailure = error
                    lastError = error.localizedDescription
                    await discardStaleTunnel(profile)
                }
            }
            if let lastFailure {
                lastError = lastFailure.localizedDescription
            }
            statusMessage = String(localized: "Conexión fallida")
        }
    }

    func stopManagedTunnel() {
        guard !operationInProgress, managedTunnelRunning else { return }
        let profile = configuration.activeConnection
        operationInProgress = true
        operationTask = Task {
            defer { operationInProgress = false }
            let status = await runSSHControl(profile, command: "exit")
            if status != 0, tunnelProcess?.isRunning == true {
                tunnelProcess?.terminate()
            }
            tunnelProcess = nil
            tunnelLog?.closeFile()
            tunnelLog = nil
            try? FileManager.default.removeItem(at: tunnelControlSocket(profile))
            managedTunnelRunning = false
            tunnelRunning = false
            tunnelStateKnown = true
            statusMessage = status == 0
                ? String(localized: "Túnel detenido · \(profile.alias)")
                : String(localized: "Túnel detenido")
            notifyConnectionState(.disconnected)
        }
    }

    func deployActiveConnection() {
        deployConnection(id: configuration.activeConnectionID)
    }

    func backupConnection(id: String) {
        guard !operationInProgress else { return }
        guard let profile = configuration.connections.first(where: { $0.id == id }) else {
            lastError = ConfigurationError.profileNotFound.localizedDescription
            return
        }
        operationInProgress = true
        operationTask = Task {
            defer { operationInProgress = false }
            do {
                let destination = try await backup(profile)
                statusMessage = String(localized: "Copia guardada · \(destination.lastPathComponent)")
                lastError = nil
            } catch {
                lastError = error.localizedDescription
                statusMessage = String(localized: "Falló la copia de seguridad")
            }
        }
    }

    /// Profiles without a custom Proyecto local can one-click update MyDGX from GitHub Releases.
    func canUpdateSpark(for profile: ConnectionProfile) -> Bool {
        guard !profile.ssh.host.isEmpty, Self.configuredSourcePath(profile).isEmpty else { return false }
        return canDeploy(profile) || SupportLayout.isDeploySource(SupportLayout.source.path)
    }

    /// True when the Spark should receive a newer MyDGX (local bundle, staged release, or GitHub).
    func sparkUpdatePending(for profile: ConnectionProfile, githubVersion: String? = nil) -> Bool {
        guard canUpdateSpark(for: profile) else { return false }
        let deployed = profile.deployment.lastDeployedBundleStamp ?? ""
        let deployedVersion = SupportLayout.versionFromStamp(deployed)
        if let githubVersion, !githubVersion.isEmpty {
            if deployedVersion.isEmpty
                || AppUpdater.compare(githubVersion, deployedVersion) == .orderedDescending {
                return true
            }
        }
        let staged = SupportLayout.stagedSourceStamp
        if !staged.isEmpty, staged != deployed { return true }
        let stamp = SupportLayout.bundledSourceStamp
        return !stamp.isEmpty && stamp != deployed
    }

    var sparkUpdatePending: Bool {
        let github = AppUpdater.shared.availableRelease?.version
        return sparkUpdatePending(for: configuration.activeConnection, githubVersion: github)
    }

    /// One-click: GitHub tray-v* → SHA-256 → stage → silent deploy to Spark (no Terminal).
    func updateSpark(id: String? = nil) {
        let profileID = id ?? configuration.activeConnectionID
        guard !operationInProgress else { return }
        guard let profile = configuration.connections.first(where: { $0.id == profileID }) else {
            lastError = ConfigurationError.profileNotFound.localizedDescription
            return
        }
        guard canUpdateSpark(for: profile) else {
            lastError = ConfigurationError.profileNotFound.localizedDescription
            return
        }
        operationInProgress = true
        deploymentStatus = DeploymentStatus(
            progress: 0.02,
            phase: String(localized: "Consultando GitHub"),
            detail: String(localized: "Buscando la última release tray-v* publicada."),
            error: nil,
            completed: false
        )
        statusMessage = String(localized: "Actualizando MyDGX · \(profile.alias)")
        lastError = nil
        operationTask = Task {
            defer { operationInProgress = false }
            var deploymentCompleted = false
            do {
                let release = try await AppUpdater.fetchNewestRelease()
                guard let release else {
                    throw UpdateError.githubUnavailable
                }
                let deployedVersion = SupportLayout.versionFromStamp(
                    profile.deployment.lastDeployedBundleStamp ?? ""
                )
                if !deployedVersion.isEmpty,
                   AppUpdater.compare(release.version, deployedVersion) != .orderedDescending,
                   !sparkUpdatePending(for: profile, githubVersion: nil) {
                    statusMessage = String(localized: "MyDGX ya está en \(release.version)")
                    deploymentStatus = DeploymentStatus(
                        progress: 1,
                        phase: String(localized: "MyDGX al día"),
                        detail: String(localized: "El Spark ya tiene MyDGX \(release.version) (última release publicada)."),
                        error: nil,
                        completed: true
                    )
                    return
                }
                updateDeployment(
                    progress: 0.08,
                    phase: String(localized: "Descargando MyDGX"),
                    detail: String(localized: "Descargando y verificando \(release.tag)…")
                )
                let staged = try await AppUpdater.shared.stageMyDGX(release) { [weak self] fraction in
                    self?.updateDeployment(
                        progress: 0.08 + fraction * 0.25,
                        phase: String(localized: "Descargando MyDGX"),
                        detail: String(localized: "Verificando SHA-256…")
                    )
                }
                updateDeployment(
                    progress: 0.36,
                    phase: String(localized: "Preparando despliegue"),
                    detail: String(localized: "Desplegando MyDGX \(staged.version) en el Spark.")
                )
                try await deploy(profile, preferStaged: true, bundleStamp: staged.stamp)
                deploymentCompleted = true
                recordBundledDeploy(for: profile, stamp: staged.stamp)
                if profile.id == configuration.activeConnectionID, profile.tunnel.enabled {
                    updateDeployment(
                        progress: 0.99,
                        phase: String(localized: "Conectando"),
                        detail: String(localized: "Iniciando la conexión y los túneles seguros.")
                    )
                    try await startTunnel(profile)
                }
                statusMessage = String(localized: "Despliegue completado · \(profile.alias)")
                deploymentStatus = DeploymentStatus(
                    progress: 1,
                    phase: String(localized: "Despliegue completado"),
                    detail: String(localized: "MyDGX \(staged.version) se sincronizó, preparó y reinició correctamente."),
                    error: nil,
                    completed: true
                )
                lastError = nil
                AppNotifications.send(
                    title: String(localized: "MyDGX actualizado"),
                    body: String(localized: "MyDGX \(staged.version) está preparado en \(profile.alias).")
                )
                if profile.id == configuration.activeConnectionID {
                    await refresh()
                }
            } catch {
                let diagnostic = deploymentDiagnostic(profile: profile)
                lastError = diagnostic ?? error.localizedDescription
                await offerDeploymentFix(profile: profile)
                statusMessage = deploymentCompleted
                    ? String(localized: "Desplegado · Falló la conexión")
                    : String(localized: "No se pudo actualizar MyDGX")
                deploymentStatus = DeploymentStatus(
                    progress: deploymentStatus?.progress ?? 0,
                    phase: deploymentCompleted
                        ? String(localized: "Error de conexión")
                        : String(localized: "Error de actualización"),
                    detail: deploymentStatus?.detail ?? String(localized: "La operación no se completó."),
                    error: lastError,
                    completed: false
                )
                AppNotifications.send(
                    title: String(localized: "No se pudo actualizar MyDGX"),
                    body: String(localized: "Revisa Preferencias para ver el diagnóstico de \(profile.alias).")
                )
            }
        }
    }

    func deployConnection(id: String) {
        guard !operationInProgress else { return }
        guard let profile = configuration.connections.first(where: { $0.id == id }) else {
            lastError = ConfigurationError.profileNotFound.localizedDescription
            return
        }
        operationInProgress = true
        deploymentStatus = DeploymentStatus(
            progress: 0.02,
            phase: String(localized: "Preparando despliegue"),
            detail: String(localized: "Validando el perfil y el proyecto local."),
            error: nil,
            completed: false
        )
        statusMessage = String(localized: "Desplegando MyDGX · \(profile.alias)")
        lastError = nil
        operationTask = Task {
            defer { operationInProgress = false }
            var deploymentCompleted = false
            do {
                try await deploy(profile)
                deploymentCompleted = true
                recordBundledDeploy(for: profile)
                if profile.id == configuration.activeConnectionID, profile.tunnel.enabled {
                    updateDeployment(
                        progress: 0.99,
                        phase: String(localized: "Conectando"),
                        detail: String(localized: "Iniciando la conexión y los túneles seguros.")
                    )
                    try await startTunnel(profile)
                }
                statusMessage = String(localized: "Despliegue completado · \(profile.alias)")
                deploymentStatus = DeploymentStatus(
                    progress: 1,
                    phase: String(localized: "Despliegue completado"),
                    detail: profile.id == configuration.activeConnectionID && profile.tunnel.enabled
                        ? String(localized: "MyDGX se desplegó y la conexión quedó iniciada.")
                        : String(localized: "MyDGX se sincronizó, preparó y reinició correctamente."),
                    error: nil,
                    completed: true
                )
                lastError = nil
                AppNotifications.send(
                    title: String(localized: "Despliegue completado"),
                    body: String(localized: "MyDGX está preparado en \(profile.alias).")
                )
                if profile.id == configuration.activeConnectionID {
                    await refresh()
                }
            } catch {
                let diagnostic = deploymentDiagnostic(profile: profile)
                lastError = diagnostic ?? error.localizedDescription
                await offerDeploymentFix(profile: profile)
                statusMessage = deploymentCompleted
                    ? String(localized: "Desplegado · Falló la conexión")
                    : String(localized: "Falló el despliegue")
                deploymentStatus = DeploymentStatus(
                    progress: deploymentStatus?.progress ?? 0,
                    phase: deploymentCompleted
                        ? String(localized: "Error de conexión")
                        : String(localized: "Error de despliegue"),
                    detail: deploymentStatus?.detail ?? String(localized: "La operación no se completó."),
                    error: lastError,
                    completed: false
                )
                AppNotifications.send(
                    title: deploymentCompleted
                        ? String(localized: "Error de conexión")
                        : String(localized: "Error de despliegue"),
                    body: String(localized: "Revisa Preferencias para ver el diagnóstico de \(profile.alias).")
                )
            }
        }
    }

    func openSettings() {
        if let window = settingsWindowController?.window {
            presentSettingsWindow(window)
            return
        }

        let controller = NSHostingController(rootView: SettingsView(model: self))
        let window = SettingsWindow(contentViewController: controller)
        window.title = String(localized: "Preferencias de MyDGX")
        window.styleMask = [.titled, .closable, .miniaturizable]
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.hidesOnDeactivate = false
        window.center()
        let delegate = SettingsWindowDelegate(model: self)
        window.delegate = delegate
        settingsWindowDelegate = delegate
        settingsWindowController = NSWindowController(window: window)
        presentSettingsWindow(window)
    }

    func settingsChanged(_ hasChanges: Bool) {
        settingsWindowController?.window?.isDocumentEdited = hasChanges
    }

    /// Asks before unsaved preferences are lost; false keeps the window (and the app) open.
    func settingsMayClose() -> Bool {
        guard let editor = settingsEditor, editor.hasChanges() else { return true }
        if let window = settingsWindowController?.window {
            presentSettingsWindow(window)
        }
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = String(localized: "¿Guardar los cambios de Preferencias?")
        alert.informativeText = String(localized: "Si no los guardas, se perderán y MyDGX seguirá usando la configuración anterior.")
        alert.addButton(withTitle: String(localized: "Guardar"))
        let discardButton = alert.addButton(withTitle: String(localized: "Descartar cambios"))
        discardButton.hasDestructiveAction = true
        alert.addButton(withTitle: String(localized: "Cancelar"))
        switch alert.runModal() {
        case .alertFirstButtonReturn:
            return editor.save()
        case .alertSecondButtonReturn:
            editor.discard()
            return true
        default:
            return false
        }
    }

    func openSetupWizard() {
        if let window = setupWindowController?.window {
            presentSettingsWindow(window)
            return
        }
        let wizard = SparkSetupWizard(model: self)
        let controller = NSHostingController(rootView: SparkSetupWizardView(wizard: wizard))
        let window = SettingsWindow(contentViewController: controller)
        window.title = String(localized: "Asistente de instalación Spark")
        window.styleMask = [.titled, .closable, .miniaturizable, .fullSizeContentView]
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.hidesOnDeactivate = false
        let delegate = SetupWindowDelegate(wizard: wizard) { [weak self] in
            self?.setupWindowController = nil
            self?.setupWindowDelegate = nil
        }
        window.delegate = delegate
        window.center()
        setupWindowDelegate = delegate
        setupWindowController = NSWindowController(window: window)
        presentSettingsWindow(window)
    }

    func closeSetupWizard() {
        setupWindowController?.window?.close()
    }

    /// Saves the profile created by the assistant, replacing the empty first-run placeholder.
    func completeSetup(with profile: ConnectionProfile) throws {
        try stageSetupProfile(profile, makeActive: true)
        if managedTunnelRunning {
            stopManagedTunnel()
        }
        overview = nil
        profiles = []
        runtime = nil
        apiReachable = false
        clearConnectionStateTracking()
    }

    /// Writes the assistant profile into Preferences before installation, without dropping the tunnel
    /// of another Spark that is already in use.
    func stageSetupProfile(_ profile: ConnectionProfile, makeActive: Bool) throws {
        var updated = configuration
        updated.connections.removeAll { Self.isUnconfigured($0) && $0.id != profile.id }
        if let index = updated.connections.firstIndex(where: { $0.id == profile.id }) {
            updated.connections[index] = profile
        } else {
            updated.connections.append(profile)
        }
        if makeActive {
            updated.activeConnectionID = profile.id
        }
        try save(configuration: updated, apiKey: nil)
    }

    func setupDeploymentSource(for profile: ConnectionProfile) throws -> String {
        if SupportLayout.bundledSource != nil {
            return try deploymentSource(profile)
        }
        return try deploymentSource(configuration.activeConnection)
    }

    private func presentSettingsWindow(_ window: NSWindow) {
        NSApp.activate(ignoringOtherApps: true)
        if window.isMiniaturized {
            window.deminiaturize(nil)
        }
        window.orderFrontRegardless()
        window.makeKey()
        DispatchQueue.main.async {
            NSApp.activate(ignoringOtherApps: true)
            window.orderFrontRegardless()
            window.makeKey()
        }
    }

    func openDashboard() {
        guard let url = configuration.dashboardURL else {
            lastError = String(localized: "La URL del dashboard no es válida.")
            return
        }
        NSWorkspace.shared.open(url)
    }

    /// The password can be copied only until the first dashboard login.
    var canCopyDashboardPassword: Bool {
        canOpenDashboard && overview?.dashboardPasswordClaimed != true
    }

    func copyDashboardPassword() {
        guard canCopyDashboardPassword else { return }
        let profile = configuration.activeConnection
        Task {
            let password = try? await SSHBootstrap.fetchDashboardPassword(
                profile: profileUsingSelectedSSH(profile),
                remoteDirectory: profile.deployment.remoteDirectory
            )
            guard let password else {
                lastError = String(localized: "No se puede copiar la contraseña del dashboard: solo está disponible hasta el primer inicio de sesión, o no se pudo leer por SSH.")
                return
            }
            let pasteboard = NSPasteboard.general
            pasteboard.clearContents()
            pasteboard.setString(password, forType: .string)
            let copiedChange = pasteboard.changeCount
            lastError = nil
            statusMessage = String(localized: "Contraseña del dashboard copiada · se borra en 60 s")
            try? await Task.sleep(for: .seconds(60))
            if pasteboard.changeCount == copiedChange {
                pasteboard.clearContents()
            }
        }
    }

    func openOpenWebUI() {
        guard let url = configuration.resolvedOpenWebUIURL else {
            lastError = String(localized: "La URL de Open WebUI no es válida.")
            return
        }
        let profile = configuration.activeConnection
        guard profile.tunnel.enabled else {
            NSWorkspace.shared.open(url)
            return
        }
        guard !operationInProgress else { return }
        operationInProgress = true
        operationTask = Task {
            defer { operationInProgress = false }
            do {
                try await startTunnel(profile)
                for _ in 0..<20 {
                    if await endpointReachable(url) {
                        NSWorkspace.shared.open(url)
                        lastError = nil
                        return
                    }
                    try await Task.sleep(nanoseconds: 250_000_000)
                }
                throw RemoteActionError.tunnelFailed
            } catch {
                lastError = error.localizedDescription
                statusMessage = String(localized: "Open WebUI no disponible")
            }
        }
    }

    func openComfyUI() {
        let profile = configuration.activeConnection
        guard let url = profile.resolvedComfyUIURL else {
            lastError = String(localized: "La URL de ComfyUI no es válida.")
            return
        }
        guard profile.tunnel.enabled else {
            NSWorkspace.shared.open(url)
            return
        }
        guard !operationInProgress else { return }
        operationInProgress = true
        operationTask = Task {
            defer { operationInProgress = false }
            do {
                try await startTunnel(profile)
                let healthURL = url.appending(path: "system_stats")
                for _ in 0..<20 {
                    if await endpointReachable(healthURL) {
                        NSWorkspace.shared.open(url)
                        lastError = nil
                        return
                    }
                    try await Task.sleep(nanoseconds: 250_000_000)
                }
                throw RemoteActionError.tunnelFailed
            } catch {
                lastError = error.localizedDescription
                statusMessage = String(localized: "ComfyUI no disponible")
            }
        }
    }

    var webApps: [WebApp] {
        overview?.webApps ?? []
    }

    func openWebApp(_ app: WebApp) {
        if app.reachable == false {
            reportWebAppProblem(app, String(localized: "\(app.alias) no responde en el puerto \(String(app.port)) del DGX. Revisa en Perfiles que el puerto web coincida con el que usa la app."))
            return
        }
        let profile = configuration.activeConnection
        guard profile.tunnel.enabled else {
            var components = URLComponents()
            components.scheme = "http"
            components.host = profile.apiHost
            components.port = app.port
            components.path = "/"
            if let url = components.url {
                NSWorkspace.shared.open(url)
            }
            return
        }
        guard let url = app.localURL else {
            reportWebAppProblem(app, String(localized: "\(app.alias) no tiene un puerto web válido"))
            return
        }
        Task {
            if await endpointReachable(url) {
                NSWorkspace.shared.open(url)
                lastError = nil
                return
            }
            guard !operationInProgress else {
                reportWebAppProblem(app, String(localized: "Espera a que termine la operación en curso para abrir \(app.alias)"))
                return
            }
            startWebAppTunnel(app, url: url, profile: profile)
        }
    }

    private func startWebAppTunnel(_ app: WebApp, url: URL, profile: ConnectionProfile) {
        operationInProgress = true
        operationTask = Task {
            defer { operationInProgress = false }
            do {
                try await startTunnel(profile, extraForwards: [(url, app.forwardSpecification)])
                for _ in 0..<20 {
                    if await endpointReachable(url) {
                        NSWorkspace.shared.open(url)
                        lastError = nil
                        return
                    }
                    try await Task.sleep(nanoseconds: 250_000_000)
                }
                throw RemoteActionError.webAppUnavailable(app.alias, app.port)
            } catch {
                if let owner = await localPortListener(app.port), owner != "ssh" {
                    reportWebAppProblem(app, String(localized: "El puerto \(String(app.port)) de este Mac lo usa \(owner), así que el túnel no puede abrir \(app.alias). Cierra \(owner) o cambia el puerto web de la app en Perfiles."))
                } else {
                    reportWebAppProblem(app, error.localizedDescription)
                }
            }
        }
    }

    /// The menu has no room for error text, so a failed open is also reported as a notification.
    private func reportWebAppProblem(_ app: WebApp, _ message: String) {
        lastError = message
        statusMessage = String(localized: "\(app.alias) no disponible")
        AppNotifications.send(title: statusMessage, body: message)
    }

    /// Keeps a forward open for each running web app so the Summary links in the browser also work over the tunnel.
    private func ensureWebAppForwards(_ apps: [WebApp]) async {
        let profile = configuration.activeConnection
        guard profile.tunnel.enabled, managedTunnelRunning else { return }
        for app in apps where app.state == "running" {
            guard let url = app.localURL, !(await endpointReachable(url)) else { continue }
            let status = await addSSHForward(profile, specification: app.forwardSpecification)
            if status != 0 {
                appendTunnelLog(profile, "web app \(app.name): redirección del puerto \(app.port) falló (ssh \(status))")
            }
        }
    }

    private func appendTunnelLog(_ profile: ConnectionProfile, _ message: String) {
        let url = SupportLayout.logs.appendingPathComponent("tunnel-\(profile.id).log")
        guard let handle = try? FileHandle(forWritingTo: url) else { return }
        defer { try? handle.close() }
        _ = try? handle.seekToEnd()
        try? handle.write(contentsOf: Data("\(Date()) \(message)\n".utf8))
    }

    enum CodingAgent: String, CaseIterable, Identifiable {
        case claude
        case opencode

        var id: String { rawValue }

        var title: String {
            switch self {
            case .claude: return "Claude Code"
            case .opencode: return "OpenCode"
            }
        }

        /// Workspace the agent's script switches to when launched from the MyDGX directory.
        var workspace: String {
            switch self {
            case .claude: return "~/claude-code"
            case .opencode: return "~/opencode"
            }
        }
    }

    /// Mirrors the launchers' minimum (MYDGX_AGENT_MIN_CONTEXT): system prompt plus tools take
    /// about 16k tokens before the first message.
    static let codingAgentMinContext = 32_768

    private struct GatewayModelList: Decodable {
        struct Item: Decodable {
            struct Capabilities: Decodable {
                let tools: Bool?
            }

            let id: String
            let task: String?
            let contextLength: Int?
            let capabilities: Capabilities?

            enum CodingKeys: String, CodingKey {
                case id, task, capabilities
                case contextLength = "context_length"
            }
        }

        let data: [Item]
    }

    private func setCodingAgentBlockReason(_ reason: String?) {
        if codingAgentBlockReason != reason {
            codingAgentBlockReason = reason
        }
    }

    /// Returns an empty string when the gateway publishes a chat or vision model with tool
    /// calling and enough context for the agents; otherwise an explanation for the user.
    private func codingAgentReadinessProblem() async -> String {
        let port = configuration.activeConnection.tunnel.localGatewayPort
        guard let url = URL(string: "http://127.0.0.1:\(port)/v1/models") else {
            return String(localized: "El puerto local del gateway no es válido.")
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.timeoutInterval = 4
        let list: GatewayModelList
        do {
            let (data, response) = try await Self.probeSession.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
                return String(localized: "El gateway no publica modelos: no hay ningún perfil cargado.")
            }
            list = try JSONDecoder().decode(GatewayModelList.self, from: data)
        } catch {
            return String(localized: "El gateway de MyDGX no responde por el túnel.")
        }
        let minimum = Self.codingAgentMinContext
        let text = list.data.filter { ["chat", "vision"].contains($0.task ?? "chat") }
        if text.isEmpty {
            return String(localized: "No hay ningún modelo de texto cargado. Carga un perfil con un modelo de chat.")
        }
        let roomy = text.filter { ($0.contextLength ?? 0) >= minimum }
        if roomy.isEmpty {
            let loaded = text
                .map { "\($0.id) (\(($0.contextLength ?? 0) / 1024)k)" }
                .joined(separator: ", ")
            return String(localized: "Ningún modelo de texto llega a \(minimum / 1024)k de contexto (cargados: \(loaded)). Sube el contexto del perfil o carga otro modelo.")
        }
        if !roomy.contains(where: { $0.capabilities?.tools ?? true }) {
            return String(localized: "Los modelos con contexto suficiente no admiten tool calling (llama.cpp sin --jinja).")
        }
        return ""
    }

    private func updateCodingAgentReadiness() async {
        let problem = await codingAgentReadinessProblem()
        await waitWhileMenuIsOpen()
        setCodingAgentBlockReason(problem.isEmpty ? nil : problem)
    }

    /// Opens Terminal on this Mac and runs `start.sh claude|opencode` from the local MyDGX project.
    /// The script switches to its workspace (~/claude-code, ~/opencode) and reaches the Spark's
    /// gateway through this tray's tunnel (`localGatewayPort` of the active profile).
    func openCodingAgent(_ agent: CodingAgent) {
        Task {
            let problem = await codingAgentReadinessProblem()
            setCodingAgentBlockReason(problem.isEmpty ? nil : problem)
            guard problem.isEmpty else {
                lastError = String(localized: "\(agent.title) no se puede abrir: \(problem)")
                return
            }
            let catalog: [CodingSkillSummary]
            do {
                catalog = try await MyDGXClient(configuration: configuration).codingSkills()
            } catch {
                catalog = []
                statusMessage = String(localized: "No se pudo leer el catálogo de skills. La sesión llevará solo los skills por defecto.")
            }
            await MainActor.run {
                presentCodingSession(agent, skills: catalog)
            }
        }
    }

    private func presentCodingSession(_ agent: CodingAgent, skills: [CodingSkillSummary]) {
        let view = SessionPickerView(agentTitle: agent.title, agentID: agent.rawValue, skills: skills) { [weak self] request in
            self?.sessionWindowController?.close()
            self?.startCodingSession(agent, request)
        } onCancel: { [weak self] in
            self?.sessionWindowController?.close()
        }
        let controller = NSHostingController(rootView: view)
        let window = SettingsWindow(contentViewController: controller)
        window.title = agent.title
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
        window.setContentSize(NSSize(width: 760, height: 640))
        window.minSize = NSSize(width: 640, height: 480)
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.center()
        sessionWindowController = NSWindowController(window: window)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func startCodingSession(_ agent: CodingAgent, _ request: CodingSessionRequest) {
        Task {
            let skills = await codingSkillsDirectory(agent, ids: request.skillIDs)
            if let notice = skills.notice {
                statusMessage = notice
            }
            let project = projectDirectory(agent, alias: request.alias)
            launchCodingAgent(agent, active: request.active, skillsDirectory: skills.path, projectDirectory: project)
        }
    }

    private func projectDirectory(_ agent: CodingAgent, alias: String) -> String? {
        let slug = alias.lowercased().unicodeScalars.map { scalar -> Character in
            CharacterSet.alphanumerics.contains(scalar) ? Character(scalar) : "-"
        }
        let cleaned = String(slug).split(separator: "-").joined(separator: "-")
        let trimmed = String(cleaned.prefix(48))
        guard !trimmed.isEmpty else { return nil }
        let folder = agent == .claude ? "claude-code" : "opencode"
        let directory = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(folder, isDirectory: true)
            .appendingPathComponent("projects", isDirectory: true)
            .appendingPathComponent(trimmed, isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        } catch {
            lastError = String(localized: "No se pudo crear el directorio del proyecto.")
            return nil
        }
        return directory.path
    }

    /// Downloads the enabled skills from the dashboard API into ~/.MyDGX/skills.
    /// A failed download keeps the last complete copy.
    private func codingSkillsDirectory(_ agent: CodingAgent, ids: [String]) async -> (path: String?, notice: String?) {
        let root = SupportLayout.root
            .appendingPathComponent("skills", isDirectory: true)
            .appendingPathComponent(agent.rawValue, isDirectory: true)
        let cached = cachedCodingSkills(in: root)
        do {
            let bundle = try await MyDGXClient(configuration: configuration).codingSkillBundle(agent: agent.rawValue, ids: ids)
            guard bundle.revision.range(of: #"^[0-9a-f]{64}$"#, options: .regularExpression) != nil else {
                throw URLError(.cannotDecodeContentData)
            }
            let destination = root.appendingPathComponent(bundle.revision, isDirectory: true)
            if !FileManager.default.fileExists(atPath: destination.path) {
                try writeCodingSkills(bundle, to: destination)
            }
            try bundle.revision.write(to: root.appendingPathComponent("current"), atomically: true, encoding: .utf8)
            return (destination.path, nil)
        } catch {
            if let cached {
                return (cached, String(localized: "Skills del panel no disponibles; se usa la última copia descargada."))
            }
            return (nil, String(localized: "Skills del panel no disponibles; esta sesión usa los del proyecto local."))
        }
    }

    private func cachedCodingSkills(in root: URL) -> String? {
        let pointer = root.appendingPathComponent("current")
        guard let revision = try? String(contentsOf: pointer, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines),
              revision.range(of: #"^[0-9a-f]{64}$"#, options: .regularExpression) != nil else {
            return nil
        }
        let cached = root.appendingPathComponent(revision, isDirectory: true)
        return FileManager.default.fileExists(atPath: cached.path) ? cached.path : nil
    }

    private func writeCodingSkills(_ bundle: CodingSkillBundle, to destination: URL) throws {
        let staging = destination.deletingLastPathComponent()
            .appendingPathComponent(".\(destination.lastPathComponent).partial", isDirectory: true)
        if FileManager.default.fileExists(atPath: staging.path) {
            try FileManager.default.removeItem(at: staging)
        }
        try FileManager.default.createDirectory(at: staging, withIntermediateDirectories: true)
        for skill in bundle.skills {
            guard skill.id.range(of: #"^[a-z0-9][a-z0-9-]{0,62}$"#, options: .regularExpression) != nil else {
                throw URLError(.cannotDecodeContentData)
            }
            let skillDirectory = staging.appendingPathComponent(skill.id, isDirectory: true)
            try FileManager.default.createDirectory(at: skillDirectory, withIntermediateDirectories: true)
            for file in skill.files {
                let parts = file.path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
                guard !parts.isEmpty, parts.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }) else {
                    throw URLError(.cannotDecodeContentData)
                }
                guard let data = Data(base64Encoded: file.contentBase64) else {
                    throw URLError(.cannotDecodeContentData)
                }
                let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
                guard digest == file.sha256 else { throw URLError(.cannotDecodeContentData) }
                var url = skillDirectory
                for part in parts { url.appendPathComponent(part) }
                try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                try data.write(to: url, options: .atomic)
            }
        }
        if FileManager.default.fileExists(atPath: destination.path) {
            try FileManager.default.removeItem(at: destination)
        }
        try FileManager.default.moveItem(at: staging, to: destination)
    }

    private func launchCodingAgent(_ agent: CodingAgent, active: Bool, skillsDirectory: String?, projectDirectory: String?) {
        do {
            let profile = configuration.activeConnection
            let source = try deploymentSource(profile)
            try SupportLayout.install()
            let mode = active ? " --active" : ""
            let scriptURL = SupportLayout.bin.appendingPathComponent("\(agent.rawValue).command")
            let skillsLine = skillsDirectory.map { "export MYDGX_SKILLS_DIR=\(shellQuote($0))\n" } ?? ""
            let homeName = agent == .claude ? "MYDGX_CLAUDE_HOME" : "MYDGX_OPENCODE_HOME"
            let projectLine = projectDirectory.map { "export \(homeName)=\(shellQuote($0))\n" } ?? ""
            // Without COLORTERM the agents' TUIs fall back to a reduced palette.
            let script = """
            #!/bin/zsh
            export COLORTERM=truecolor
            \(projectLine)\(skillsLine)cd \(shellQuote(source)) && exec ./start.sh \(agent.rawValue)\(mode)

            """
            try Data(script.utf8).write(to: scriptURL, options: .atomic)
            try FileManager.default.setAttributes(
                [.posixPermissions: 0o700],
                ofItemAtPath: scriptURL.path
            )
            if let iTerm = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.googlecode.iterm2") {
                NSWorkspace.shared.open(
                    [scriptURL],
                    withApplicationAt: iTerm,
                    configuration: NSWorkspace.OpenConfiguration()
                )
            } else {
                NSWorkspace.shared.open(scriptURL)
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    func openSSH() {
        do {
            let profile = configuration.activeConnection
            guard !profile.ssh.host.isEmpty, !profile.ssh.user.isEmpty else {
                throw RemoteActionError.incompleteSSH
            }
            try validateSSHCredentials(profile)
            try SupportLayout.install()
            let command = (["/usr/bin/ssh"] + sshBaseArguments(profile) + [remoteTarget(profile)])
                .map(shellQuote)
                .joined(separator: " ")
            let scriptURL = SupportLayout.bin.appendingPathComponent("ssh-\(profile.id).command")
            let script = "#!/bin/zsh\nexec \(command)\n"
            try Data(script.utf8).write(to: scriptURL, options: .atomic)
            try FileManager.default.setAttributes(
                [.posixPermissions: 0o700],
                ofItemAtPath: scriptURL.path
            )
            NSWorkspace.shared.open(scriptURL)
        } catch {
            lastError = error.localizedDescription
        }
    }

    /// A configured "Proyecto local" wins; otherwise the project bundled with the app is used.
    func canDeploy(_ profile: ConnectionProfile) -> Bool {
        !Self.configuredSourcePath(profile).isEmpty || SupportLayout.bundledSource != nil
    }

    func deploymentSourceDescription(_ profile: ConnectionProfile) -> String {
        let configured = Self.configuredSourcePath(profile)
        if !configured.isEmpty { return configured }
        return String(localized: "la versión \(SupportLayout.bundledSourceVersion) incluida en MyDGXTray")
    }

    /// Remembers that this Spark already has the staged / bundled MyDGX stamp.
    private func recordBundledDeploy(for profile: ConnectionProfile, stamp: String? = nil) {
        guard Self.configuredSourcePath(profile).isEmpty else { return }
        let resolved = (stamp?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap { $0.isEmpty ? nil : $0 }
            ?? SupportLayout.stagedSourceStamp
        let finalStamp = resolved.isEmpty ? SupportLayout.bundledSourceStamp : resolved
        guard !finalStamp.isEmpty else { return }
        var updated = configuration
        guard let index = updated.connections.firstIndex(where: { $0.id == profile.id }) else { return }
        guard updated.connections[index].deployment.lastDeployedBundleStamp != finalStamp else { return }
        updated.connections[index].deployment.lastDeployedBundleStamp = finalStamp
        guard (try? ConfigurationStore.save(updated)) != nil else { return }
        configuration = updated
    }

    private static func configuredSourcePath(_ profile: ConnectionProfile) -> String {
        let path = NSString(string: profile.deployment.sourcePath).expandingTildeInPath
        // Older builds stored the launch directory, which is "/" when opened from Finder.
        return path == "/" ? "" : path
    }

    private func deploymentSource(_ profile: ConnectionProfile, preferStaged: Bool = false) throws -> String {
        let configured = Self.configuredSourcePath(profile)
        if !configured.isEmpty {
            guard SupportLayout.isDeploySource(configured) else {
                throw RemoteActionError.invalidDeploySource
            }
            return configured
        }
        let staged = SupportLayout.stagedSourceStamp
        if (preferStaged || !staged.isEmpty), SupportLayout.isDeploySource(SupportLayout.source.path) {
            return SupportLayout.source.path
        }
        guard SupportLayout.bundledSource != nil else {
            throw RemoteActionError.invalidDeploySource
        }
        return try SupportLayout.stageBundledSource().path
    }

    func openFirstDeployment(for profileID: String) {
        do {
            guard let profile = configuration.connections.first(where: { $0.id == profileID }) else {
                throw ConfigurationError.profileNotFound
            }
            try openTerminalDeployment(
                profile,
                source: try deploymentSource(profile),
                arguments: ["--repair", "--interactive"],
                launcherName: "mydgx-first-deploy-\(profile.id).command",
                completion: "Primer despliegue terminado. MyDGXTray importará la clave API y conectará automáticamente."
            )
            statusMessage = String(localized: "Primer despliegue abierto en Terminal")
            lastError = nil
        } catch {
            lastError = error.localizedDescription
        }
    }

    /// Git checkout used for "Actualizar desde GitHub"; nil for the bundled source.
    func gitHubUpdateSource(_ profile: ConnectionProfile) -> String? {
        let path = Self.configuredSourcePath(profile)
        guard !path.isEmpty, SupportLayout.isDeploySource(path),
              FileManager.default.fileExists(atPath: "\(path)/.git") else { return nil }
        return path
    }

    func openGitHubDeployment(for profileID: String, ref: String = "main") {
        do {
            guard let profile = configuration.connections.first(where: { $0.id == profileID }) else {
                throw ConfigurationError.profileNotFound
            }
            guard let source = gitHubUpdateSource(profile) else {
                throw RemoteActionError.gitHubSourceUnavailable
            }
            try openTerminalDeployment(
                profile,
                source: source,
                arguments: ["--github", ref, "--interactive"],
                launcherName: "mydgx-github-deploy-\(profile.id).command",
                completion: "Actualización desde GitHub terminada."
            )
            statusMessage = String(localized: "Actualización desde GitHub abierta en Terminal")
            lastError = nil
        } catch {
            lastError = error.localizedDescription
        }
    }

    private func openTerminalDeployment(
        _ profile: ConnectionProfile,
        source: String,
        arguments: [String],
        launcherName: String,
        completion: String
    ) throws {
        try profile.validate()
        try validateSSHCredentials(profile)
        try SupportLayout.install()
        let launcher = SupportLayout.bin.appendingPathComponent(launcherName)
        let command = ([
            "\(source)/start.sh", "deploy",
            remoteTarget(profile),
            "-p", String(selectedSSHEndpoints[profile.id]?.port ?? profile.ssh.port),
            "-i", NSString(string: profile.ssh.identityFile).expandingTildeInPath,
        ] + arguments).map(shellQuote).joined(separator: " ")
        let script = """
        #!/bin/zsh
        set -euo pipefail
        export MYDGX_LANGUAGE=\(AppLanguage.active.rawValue)
        cd \(shellQuote(source))
        \(command)
        print
        print \(shellQuote(completion))
        print -n "Pulsa una tecla para cerrar…"
        read -k 1
        print
        """
        try Data(script.utf8).write(to: launcher, options: .atomic)
        try FileManager.default.setAttributes(
            [.posixPermissions: 0o700],
            ofItemAtPath: launcher.path
        )
        NSWorkspace.shared.open(launcher)
    }

    func activateAndStart(_ profile: InferenceProfile) async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        lastProfileJobPhase = nil
        pendingProfileName = profile.name
        do {
            let client = try MyDGXClient(configuration: self.configuration)
            let plan = try await client.runtimePlan(profileID: profile.id)
            guard plan.fits else {
                throw RemoteActionError.profilePreflightFailed(profilePlanFailure(plan))
            }
            let jobID = try await client.start(profileID: profile.id)
            let deadline = Date().addingTimeInterval(30 * 60)
            var consecutivePollingFailures = 0
            while Date() < deadline {
                let job: JobStatus
                do {
                    job = try await client.job(jobID: jobID)
                    consecutivePollingFailures = 0
                } catch {
                    consecutivePollingFailures += 1
                    machineActivity = String(localized: "Recuperando seguimiento · intento \(consecutivePollingFailures)/10")
                    if consecutivePollingFailures >= 10 {
                        throw error
                    }
                    try await Task.sleep(nanoseconds: 2_000_000_000)
                    continue
                }
                await waitWhileMenuIsOpen()
                updateProfileJob(job, profile: profile)
                if job.status == "completed" {
                    lastError = nil
                    await refresh()
                    pendingProfileName = nil
                    return
                }
                if ["failed", "cancelled"].contains(job.status) {
                    throw RemoteActionError.profileJobFailed(job.message)
                }
                try await Task.sleep(nanoseconds: 1_000_000_000)
            }
            if let state = try? await client.profiles(),
               state.runtime.running,
               state.runtime.profileIDs.contains(profile.id) {
                profiles = state.profiles
                runtime = state.runtime
                machineActivity = String(localized: "Perfil cargado: \(profile.name)")
                pendingProfileName = nil
                lastError = nil
                notifyProfilePhase(.profileLoaded, profile: profile)
                return
            }
            throw RemoteActionError.profileJobTimedOut
        } catch {
            machineActivity = String(localized: "Error al cargar \(profile.name)")
            machineActivityIsError = true
            pendingProfileName = nil
            lastError = error.localizedDescription
            notifyProfilePhase(.failed, profile: profile)
        }
    }

    func profilePlanFailure(_ plan: ProfileRuntimePlan) -> String {
        if plan.exceedsLLMLimit {
            return String(localized: "Ya hay \(plan.maxLLMSlots ?? llmSlotLimit) perfiles o modelos Quick cargados; detén uno antes.")
        }
        if !plan.aliasConflicts.isEmpty, !plan.portConflicts.isEmpty {
            return String(localized: "Alias incompatibles: \(plan.aliasConflicts.joined(separator: ", ")); puertos ocupados: \(plan.portConflicts.map(String.init).joined(separator: ", ")).")
        }
        if !plan.aliasConflicts.isEmpty {
            return String(localized: "Alias incompatibles: \(plan.aliasConflicts.joined(separator: ", ")).")
        }
        if !plan.portConflicts.isEmpty {
            return String(localized: "Puertos ocupados: \(plan.portConflicts.map(String.init).joined(separator: ", ")).")
        }
        if plan.requiredMB > plan.capacityMB {
            return String(
                format: String(localized: "Los perfiles requieren %.1f GB en total y la capacidad segura es %.1f GB."),
                Double(plan.requiredMB) / 1024,
                Double(plan.capacityMB) / 1024
            )
        }
        if plan.incrementalMB + plan.reserveMB > plan.availableMB {
            return String(
                format: String(localized: "Se necesitan %.1f GB adicionales más %.1f GB de reserva; hay %.1f GB libres."),
                Double(plan.incrementalMB) / 1024,
                Double(plan.reserveMB) / 1024,
                Double(plan.availableMB) / 1024
            )
        }
        return String(localized: "La combinación no supera el preflight de memoria y compatibilidad.")
    }

    func stopQuickModel(_ quickModel: ProfileModelSummary) async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        await perform {
            try await MyDGXClient(configuration: self.configuration).stopQuickModel(quickModel)
            self.machineActivity = String(localized: "Modelo apagado: \(quickModel.label)")
        }
    }

    func stopProfile(_ profile: InferenceProfile) async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        await perform {
            try await MyDGXClient(configuration: self.configuration).stopProfile(profileID: profile.id)
            self.machineActivity = String(localized: "Perfil detenido: \(profile.name)")
            AppNotifications.send(
                title: String(localized: "Perfil detenido"),
                body: String(localized: "\(profile.name) se detuvo en \(self.configuration.activeConnection.alias).")
            )
        }
    }

    /// Stops what the backend named in the hint (a profile or ComfyUI), then starts the profile.
    func makeRoomAndStart(_ profile: InferenceProfile, freeing hint: UnloadHint) async {
        guard !operationInProgress else { return }
        operationInProgress = true
        pendingProfileName = profile.name
        machineActivity = String(localized: "Haciendo sitio: deteniendo \(hint.name)…")
        do {
            let client = try MyDGXClient(configuration: configuration)
            if hint.kind == "profile" {
                try await client.stopProfile(profileID: hint.id)
            } else if hint.id == "comfyui" {
                try await client.releaseComfyUI()
            } else {
                throw RemoteActionError.profilePreflightFailed(
                    String(localized: "No se puede liberar \(hint.name) desde aquí.")
                )
            }
            // The kernel reports the freed pages a moment after the process exits.
            try await Task.sleep(nanoseconds: 2_000_000_000)
        } catch {
            operationInProgress = false
            pendingProfileName = nil
            machineActivity = String(localized: "Error al cargar \(profile.name)")
            machineActivityIsError = true
            lastError = error.localizedDescription
            return
        }
        operationInProgress = false
        await refresh()
        await activateAndStart(profile)
    }

    func stopAllModels() async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        await perform {
            let result = try await MyDGXClient(configuration: self.configuration).stopAllModels()
            let stopped = result.stoppedProfiles.count + result.releasedOllama.count
            self.machineActivity = stopped == 0
                ? String(localized: "No había modelos que parar")
                : String(localized: "Memoria liberada: \(stopped) modelo(s) parados")
        }
    }

    func releaseComfyUI() async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        await perform {
            try await MyDGXClient(configuration: self.configuration).releaseComfyUI()
            self.machineActivity = String(localized: "Memoria de imagen y vídeo liberada")
        }
    }

    func cancelVisualGeneration() async {
        guard canUseAPI else { return }
        let wasBusy = operationInProgress
        if !wasBusy {
            operationInProgress = true
        }
        defer {
            if !wasBusy {
                operationInProgress = false
            }
        }
        await perform {
            try await MyDGXClient(configuration: self.configuration).cancelComfyUIGeneration()
            self.machineActivity = String(localized: "Generación de imagen o vídeo cancelada")
        }
    }

    /// Works while another operation runs: it is also how a render gets stopped.
    func setComfyUIPower(_ kind: ComfyUIKind, enabled: Bool) async {
        guard canUseAPI else { return }
        await perform {
            try await MyDGXClient(configuration: self.configuration).setComfyUIPower(kind: kind, enabled: enabled)
            switch (kind, enabled) {
            case (.image, true): self.machineActivity = String(localized: "Imagen encendida")
            case (.image, false): self.machineActivity = String(localized: "Imagen apagada: su memoria se está liberando")
            case (.video, true): self.machineActivity = String(localized: "Vídeo encendido")
            case (.video, false): self.machineActivity = String(localized: "Vídeo apagado: su memoria se está liberando")
            }
        }
    }

    func comfyUIService() async -> MemoryModeService? {
        guard canUseAPI else { return nil }
        return try? await MyDGXClient(configuration: configuration).memoryMode().services.first { $0.id == "comfyui" }
    }

    func setComfyUIRunning(_ running: Bool) async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        machineActivity = running ? String(localized: "Reanudando ComfyUI…") : String(localized: "Deteniendo ComfyUI…")
        await perform {
            try await MyDGXClient(configuration: self.configuration).setComfyUIService(running: running)
            self.machineActivity = running
                ? String(localized: "ComfyUI reanudado")
                : String(localized: "ComfyUI detenido: su memoria está libre")
        }
    }

    func comfyUIReport(_ kind: ComfyUIKind) async -> ComfyUIModelsReport? {
        guard canUseAPI else { return nil }
        return try? await MyDGXClient(configuration: configuration).comfyUIModels(kind: kind)
    }

    func setComfyUIModel(_ kind: ComfyUIKind, choice: ComfyUIModelChoice, enabled: Bool) async {
        guard !operationInProgress else { return }
        operationInProgress = true
        defer { operationInProgress = false }
        await perform {
            try await MyDGXClient(configuration: self.configuration).setComfyUIModel(
                kind: kind, id: choice.id, enabled: enabled
            )
            self.machineActivity = enabled
                ? String(localized: "\(choice.name) disponible en el chat")
                : String(localized: "\(choice.name) retirado del chat")
        }
    }

    func clearLastError() {
        lastError = nil
    }

    func openProfilesManager() {
        if let window = profilesWindowController?.window {
            presentSettingsWindow(window)
            return
        }
        let controller = NSHostingController(rootView: ProfilesManagerView(model: self))
        let window = SettingsWindow(contentViewController: controller)
        window.title = String(localized: "Perfiles y memoria")
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.hidesOnDeactivate = false
        window.setContentSize(NSSize(width: 780, height: 720))
        window.contentMinSize = NSSize(width: 640, height: 520)
        if !window.setFrameUsingName("MyDGXProfilesManager") {
            window.center()
        }
        window.setFrameAutosaveName("MyDGXProfilesManager")
        profilesWindowController = NSWindowController(window: window)
        presentSettingsWindow(window)
    }

    func shutdown() async {
        guard !operationInProgress, powerWaitProfileID == nil else { return }
        let profile = configuration.activeConnection
        let profileID = profile.id
        let alias = profile.alias
        // Keep "Cambiar equipo" usable: other online devices must stay selectable.
        powerWaitProfileID = profileID
        defer {
            if powerWaitProfileID == profileID {
                powerWaitProfileID = nil
            }
        }
        do {
            let result = try await self.runSSH(
                profile: profile,
                arguments: ["sudo", "-n", "/usr/sbin/shutdown", "-h", "now"]
            )
            guard powerWaitProfileID == profileID else { return }
            guard result == 0 else {
                throw RemoteActionError.commandFailed(result)
            }
            statusMessage = String(localized: "Apagando…")
            AppNotifications.send(
                title: String(localized: "Apagado solicitado"),
                body: String(localized: "Esperando confirmación de \(alias).")
            )
            for _ in 0..<40 {
                guard powerWaitProfileID == profileID else { return }
                try await Task.sleep(nanoseconds: 3_000_000_000)
                guard powerWaitProfileID == profileID else { return }
                let sshStatus = (try? await runSSH(profile: profile, arguments: ["true"])) ?? -1
                if sshStatus != 0 {
                    if configuration.activeConnectionID == profileID {
                        overview = nil
                        profiles = []
                        runtime = nil
                        statusMessage = String(localized: "Apagado")
                        lastError = nil
                        notifyConnectionState(.disconnected)
                    }
                    AppNotifications.send(
                        title: String(localized: "Equipo apagado"),
                        body: String(localized: "\(alias) dejó de responder por SSH.")
                    )
                    return
                }
            }
            guard powerWaitProfileID == profileID else { return }
            statusMessage = String(localized: "Apagado no confirmado")
            AppNotifications.send(
                title: String(localized: "Apagado no confirmado"),
                body: String(localized: "\(alias) continúa respondiendo por SSH.")
            )
        } catch {
            guard powerWaitProfileID == profileID else { return }
            lastError = error.localizedDescription
            statusMessage = String(localized: "Error al apagar")
            AppNotifications.send(
                title: String(localized: "Error al apagar"),
                body: String(localized: "No se pudo confirmar la orden para \(alias).")
            )
        }
    }

    /// Returns true once SSH answers again, so the caller can rebuild the tunnel.
    func reboot() async -> Bool {
        guard !operationInProgress, powerWaitProfileID == nil else { return false }
        let profile = configuration.activeConnection
        let profileID = profile.id
        let alias = profile.alias
        // Do not hold operationInProgress across cool-down + wait: that greys out every
        // other device in "Cambiar equipo", including a local DGX that is already online.
        powerWaitProfileID = profileID
        defer {
            if powerWaitProfileID == profileID {
                powerWaitProfileID = nil
            }
        }
        do {
            statusMessage = String(localized: "Enfriando GPU antes de reiniciar…")
            AppNotifications.send(
                title: String(localized: "Reinicio solicitado"),
                body: String(localized: "Si la GPU está caliente, \(alias) espera el enfriamiento y luego reinicia.")
            )
            let result = try await self.runSSH(
                profile: profile,
                arguments: [Self.gb10SafeRebootRemoteCommand],
                timeout: Self.sshPowerCommandTimeout
            )
            guard powerWaitProfileID == profileID else { return false }
            guard result == 0 else {
                throw RemoteActionError.commandFailed(result)
            }
            statusMessage = String(localized: "Reiniciando…")
            AppNotifications.send(
                title: String(localized: "Reinicio en curso"),
                body: String(localized: "Esperando a que \(alias) vuelva a responder.")
            )
            var wentDown = false
            for _ in 0..<40 {
                guard powerWaitProfileID == profileID else { return false }
                try await Task.sleep(nanoseconds: 3_000_000_000)
                guard powerWaitProfileID == profileID else { return false }
                if ((try? await runSSH(profile: profile, arguments: ["true"])) ?? -1) != 0 {
                    wentDown = true
                    break
                }
            }
            guard powerWaitProfileID == profileID else { return false }
            guard wentDown else {
                statusMessage = String(localized: "Reinicio no confirmado")
                AppNotifications.send(
                    title: String(localized: "Reinicio no confirmado"),
                    body: String(localized: "\(alias) continúa respondiendo por SSH.")
                )
                return false
            }
            if configuration.activeConnectionID == profileID {
                overview = nil
                profiles = []
                runtime = nil
                notifyConnectionState(.disconnected)
            }
            for _ in 0..<60 {
                guard powerWaitProfileID == profileID else { return false }
                try await Task.sleep(nanoseconds: 5_000_000_000)
                guard powerWaitProfileID == profileID else { return false }
                if ((try? await runSSH(profile: profile, arguments: ["true"])) ?? -1) == 0 {
                    statusMessage = String(localized: "Reiniciado")
                    lastError = nil
                    // Clear degraded API states so recoverConnectionIfNeeded can rebuild
                    // the tunnel if startConnection() below races with a slow MyDGX boot.
                    if configuration.activeConnectionID == profileID {
                        lastConnectionState = .disconnected
                        apiReachable = false
                        overview = nil
                        tunnelRunning = false
                        managedTunnelRunning = false
                        tunnelStateKnown = false
                        nextAutomaticReconnectAt = .distantPast
                    }
                    AppNotifications.send(
                        title: String(localized: "Equipo reiniciado"),
                        body: String(localized: "\(alias) vuelve a responder por SSH.")
                    )
                    return configuration.activeConnectionID == profileID
                }
            }
            guard powerWaitProfileID == profileID else { return false }
            statusMessage = String(localized: "Sin respuesta tras reiniciar")
            AppNotifications.send(
                title: String(localized: "Sin respuesta tras reiniciar"),
                body: String(localized: "\(alias) no ha vuelto a responder por SSH en 5 minutos.")
            )
        } catch {
            guard powerWaitProfileID == profileID else { return false }
            lastError = error.localizedDescription
            statusMessage = String(localized: "Error al reiniciar")
            AppNotifications.send(
                title: String(localized: "Error al reiniciar"),
                body: String(localized: "No se pudo confirmar la orden para \(alias).")
            )
        }
        return false
    }

    private func updateObservedProfileJob(
        _ jobs: [JobStatus],
        profiles: [InferenceProfile]
    ) {
        let activeStatuses = Set(["queued", "running", "cancelling"])
        if let job = jobs.first(where: {
            $0.kind == "profile.prepare-start" && activeStatuses.contains($0.status)
        }) {
            if observedProfileJobID != job.id {
                lastProfileJobPhase = nil
            }
            observedProfileJobID = job.id
            profileJobInProgress = true
            if let profile = profiles.first(where: { $0.id == job.target }) {
                pendingProfileName = profile.name
                updateProfileJob(job, profile: profile)
            } else {
                pendingProfileName = job.target
                machineActivity = String(localized: "Preparando perfil · \(Int(job.progress.rounded()))%")
            }
            return
        }

        profileJobInProgress = false
        guard let observedProfileJobID else { return }
        if let job = jobs.first(where: { $0.id == observedProfileJobID }),
           let profile = profiles.first(where: { $0.id == job.target }) {
            updateProfileJob(job, profile: profile)
            if ["failed", "cancelled"].contains(job.status) {
                lastError = String(localized: "No se pudo cargar el perfil: \(job.message)")
            }
        }
        pendingProfileName = nil
        self.observedProfileJobID = nil
    }

    private func updateProfileJob(_ job: JobStatus, profile: InferenceProfile) {
        let message = job.message.lowercased()
        let phase: ProfileJobPhase
        let label: String
        if job.status == "completed" {
            phase = .profileLoaded
            label = String(localized: "Perfil cargado")
        } else if ["failed", "cancelled"].contains(job.status) {
            phase = .failed
            label = String(localized: "Error al cargar el perfil")
        } else if job.status == "queued" {
            phase = .queued
            label = String(localized: "Perfil en cola")
        } else if job.progress >= 96 || message.contains("modelos cargados") {
            phase = .modelLoaded
            label = String(localized: "Modelo cargado")
        } else if job.progress >= 82 || message.contains("arrancando") {
            phase = .loading
            label = String(localized: "Cargando modelo")
        } else if job.progress >= 76 || message.contains("comprobando archivos") {
            phase = .installing
            label = String(localized: "Instalando modelo")
        } else if message.contains("descargando") || message.contains("preparando") {
            phase = .downloading
            label = String(localized: "Descargando modelo")
        } else {
            phase = .checking
            label = String(localized: "Comprobando modelos")
        }
        let progress = Int(job.progress.rounded())
        machineActivity = phase == .profileLoaded
            ? "\(label): \(profile.name)"
            : "\(label) · \(progress)%"
        machineActivityIsError = phase == .failed
        notifyProfilePhase(phase, profile: profile)
    }

    private func notifyProfilePhase(
        _ phase: ProfileJobPhase,
        profile: InferenceProfile
    ) {
        guard lastProfileJobPhase != phase else { return }
        lastProfileJobPhase = phase
        let title: String
        switch phase {
        case .queued: title = String(localized: "Perfil en cola")
        case .checking: title = String(localized: "Comprobando modelos")
        case .downloading: title = String(localized: "Descargando modelo")
        case .installing: title = String(localized: "Instalando modelo")
        case .loading: title = String(localized: "Cargando modelo")
        case .modelLoaded: title = String(localized: "Modelo cargado")
        case .profileLoaded: title = String(localized: "Perfil cargado")
        case .failed: title = String(localized: "Error al cargar perfil")
        }
        let body = phase == .profileLoaded
            ? String(localized: "\(profile.name) está listo en \(configuration.activeConnection.alias).")
            : String(localized: "\(profile.name) en \(configuration.activeConnection.alias).")
        AppNotifications.send(title: title, body: body)
    }

    private func notifyConnectionState(_ state: ConnectionState) {
        let previous = lastConnectionState
        let alias = configuration.activeConnection.alias
        if previous == state {
            // Still degraded: the grace window may have elapsed since the first failure.
            if state != .connected {
                consecutiveDegradedPolls += 1
                announceDegradedConnectionIfSustained(state, alias: alias)
            }
            return
        }
        lastConnectionState = state
        if state == .poweredOff, configuration.activeConnection.kind == .axforge {
            try? FileManager.default.removeItem(
                at: SupportLayout.sessionKnownHosts(
                    profileID: configuration.activeConnection.id
                )
            )
        }

        if previous == nil {
            degradedSince = nil
            consecutiveDegradedPolls = 0
            if state == .undeployed {
                lastNotifiedConnectionState = state
                AppNotifications.send(
                    title: String(localized: "MyDGX no desplegado"),
                    body: String(localized: "El túnel con \(alias) funciona, pero la API MyDGX no responde.")
                )
            } else if state == .poweredOff {
                lastNotifiedConnectionState = state
                AppNotifications.send(
                    title: String(localized: "Equipo apagado"),
                    body: String(localized: "\(alias) no responde por API ni SSH.")
                )
            }
            return
        }

        if state == .connected {
            let shouldAnnounceRestore = lastNotifiedConnectionState != nil
                && lastNotifiedConnectionState != .connected
            degradedSince = nil
            consecutiveDegradedPolls = 0
            guard shouldAnnounceRestore else { return }
            lastNotifiedConnectionState = .connected
            announceConnectionRestored(
                title: String(localized: "Conexión restablecida"),
                body: String(localized: "MyDGX vuelve a responder en \(alias).")
            )
            return
        }

        // Status text already shows the problem; wait out brief GPU/API stalls before notifying.
        degradedSince = Date()
        consecutiveDegradedPolls = 1
        announceDegradedConnectionIfSustained(state, alias: alias)
    }

    private func announceConnectionRestored(title: String, body: String) {
        let now = Date()
        guard now.timeIntervalSince(lastConnectionRestoreNotificationAt) >= connectionRestoreNotificationCooldown else {
            return
        }
        lastConnectionRestoreNotificationAt = now
        AppNotifications.send(title: title, body: body)
    }

    private func announceDegradedConnectionIfSustained(_ state: ConnectionState, alias: String) {
        guard lastNotifiedConnectionState != state else { return }
        let minPolls = expectSlowAPI ? 8 : 3
        let minSeconds: TimeInterval = expectSlowAPI ? 120 : 45
        let sustained = consecutiveDegradedPolls >= minPolls
            || Date().timeIntervalSince(degradedSince ?? .distantPast) >= minSeconds
        guard sustained else { return }
        lastNotifiedConnectionState = state
        switch state {
        case .connected:
            break
        case .disconnected:
            AppNotifications.send(
                title: String(localized: "Equipo desconectado"),
                body: String(localized: "Se perdió o detuvo la conexión con \(alias).")
            )
        case .undeployed:
            AppNotifications.send(
                title: String(localized: "MyDGX no desplegado"),
                body: String(localized: "El túnel con \(alias) funciona, pero la API MyDGX no responde.")
            )
        case .poweredOff:
            AppNotifications.send(
                title: String(localized: "Equipo apagado"),
                body: String(localized: "\(alias) ha dejado de responder por API y SSH.")
            )
        case .saturated:
            AppNotifications.send(
                title: String(localized: "Spark saturado"),
                body: String(localized: "\(alias) se está quedando sin memoria; para un modelo o cancela el trabajo de ComfyUI.")
            )
        case .unresponsive:
            AppNotifications.send(
                title: String(localized: "MyDGX tarda en responder"),
                body: String(localized: "\(alias) responde por SSH, pero la API de MyDGX no contesta a tiempo.")
            )
        }
    }

    /// Exit status 0 means "full avg10" in /proc/pressure/memory reached 40 %, the backend's alert threshold.
    private func remoteMemoryIsSaturated() async -> Bool {
        let script = "awk '/^full/ { split($2, value, \"=\"); pressure = value[2] + 0 } END { exit !(pressure >= 40) }' /proc/pressure/memory"
        return ((try? await runSSH(arguments: [script])) ?? -1) == 0
    }

    private func sshIsUnavailable() async -> Bool {
        for attempt in 0..<2 {
            let status = (try? await runSSH(arguments: ["true"])) ?? -1
            if status == 0 {
                return false
            }
            // The port answers but login fails (new host key, rejected key): on, not powered off.
            if selectedSSHEndpoints[configuration.activeConnectionID] != nil {
                return false
            }
            if attempt == 0 {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
            }
        }
        return true
    }

    private func perform(_ operation: @escaping () async throws -> Void) async {
        do {
            try await operation()
            lastError = nil
            await refresh()
        } catch {
            lastError = error.localizedDescription
        }
    }

    @discardableResult
    private func selectSSHEndpoint(_ profile: ConnectionProfile) async -> Bool {
        if await ProfileReachability.sshAvailable(
            host: profile.ssh.host,
            port: profile.ssh.port
        ) {
            selectedSSHEndpoints[profile.id] = SSHEndpoint(
                host: profile.ssh.host,
                port: profile.ssh.port,
                isPublic: !SSHEndpoint.isLocalNetworkHost(profile.ssh.host)
            )
            return true
        }
        if !profile.ssh.publicHost.isEmpty,
           await ProfileReachability.sshAvailable(
               host: profile.ssh.publicHost,
               port: profile.ssh.publicPort
           ) {
            selectedSSHEndpoints[profile.id] = SSHEndpoint(
                host: profile.ssh.publicHost,
                port: profile.ssh.publicPort,
                isPublic: true
            )
            return true
        }
        selectedSSHEndpoints.removeValue(forKey: profile.id)
        return false
    }

    private func profileUsingSelectedSSH(_ profile: ConnectionProfile) -> ConnectionProfile {
        guard let endpoint = selectedSSHEndpoints[profile.id] else { return profile }
        var selected = profile
        selected.ssh.host = endpoint.host
        selected.ssh.port = endpoint.port
        return selected
    }

    private func startTunnel(
        _ requested: ConnectionProfile,
        extraForwards: [(URL, String)] = [],
        healing: Bool = true
    ) async throws {
        var profile = requested
        guard !profile.ssh.host.isEmpty, !profile.ssh.user.isEmpty else {
            throw RemoteActionError.incompleteSSH
        }
        if !(await selectSSHEndpoint(profile)) {
            guard healing, let moved = await relocate(profile), await selectSSHEndpoint(moved) else {
                if profile.kind != .axforge {
                    connectionIssue = .notFound(host: profile.ssh.host)
                }
                throw RemoteActionError.sparkNotFound(profile.ssh.host)
            }
            profile = moved
        }
        do {
            try validateSSHCredentials(profile)
        } catch {
            connectionIssue = .identityMissing(path: profile.ssh.identityFile)
            throw error
        }
        try SupportLayout.install()
        if await controlMasterRunning(profile) {
            let forwards = [
                (
                    URL(string: "http://127.0.0.1:\(profile.tunnel.localAPIPort)/api/health")!,
                    "\(profile.tunnel.localAPIPort):\(profile.tunnel.remoteAPIHost):\(profile.tunnel.remoteAPIPort)"
                ),
                (
                    URL(string: "http://127.0.0.1:\(profile.tunnel.localOpenWebUIPort)/")!,
                    "\(profile.tunnel.localOpenWebUIPort):\(profile.tunnel.remoteOpenWebUIHost):\(profile.tunnel.remoteOpenWebUIPort)"
                ),
                (
                    URL(string: "http://127.0.0.1:\(profile.tunnel.localComfyUIPort)/system_stats")!,
                    "\(profile.tunnel.localComfyUIPort):\(profile.tunnel.remoteComfyUIHost):\(profile.tunnel.remoteComfyUIPort)"
                ),
                (
                    URL(string: "http://127.0.0.1:\(profile.tunnel.localGatewayPort)/health")!,
                    "\(profile.tunnel.localGatewayPort):\(profile.tunnel.remoteGatewayHost):\(profile.tunnel.remoteGatewayPort)"
                ),
                (
                    URL(string: "http://127.0.0.1:\(profile.tunnel.localDGXDashboardPort)/")!,
                    "\(profile.tunnel.localDGXDashboardPort):\(profile.tunnel.remoteDGXDashboardHost):\(profile.tunnel.remoteDGXDashboardPort)"
                ),
            ] + extraForwards
            for (url, specification) in forwards {
                if !(await endpointReachable(url)) {
                    guard await addSSHForward(profile, specification: specification) == 0 else {
                        if healing,
                           let port = specification.split(separator: ":").first.flatMap({ Int($0) }),
                           !ConnectionDoctor.loopbackPortIsFree(port),
                           let moved = await moveBusyLocalPort(port, in: profile) {
                            try await startTunnel(moved, extraForwards: extraForwards, healing: false)
                            return
                        }
                        throw RemoteActionError.tunnelFailed
                    }
                }
            }
            managedTunnelRunning = true
            tunnelRunning = true
            activeTunnelEndpoints[profile.id] = selectedSSHEndpoints[profile.id]
            statusMessage = String(localized: "Túnel activo · \(profile.alias)")
            return
        }
        // ssh only warns when 127.0.0.1:port is taken (it still binds ::1), so the tunnel would look up
        // while the tray talks to the other app: move such ports before starting.
        for port in profile.tunnel.localPorts where !ConnectionDoctor.loopbackPortIsFree(port) {
            guard let owner = await localPortListener(port), owner != "ssh",
                  let moved = await moveBusyLocalPort(port, in: profile) else { continue }
            profile = moved
        }
        if tunnelProcess?.isRunning == true {
            tunnelProcess?.terminate()
            tunnelProcess = nil
            tunnelLog?.closeFile()
            tunnelLog = nil
        }
        let controlSocket = tunnelControlSocket(profile)
        try? FileManager.default.removeItem(at: controlSocket)
        let logURL = SupportLayout.logs.appendingPathComponent("tunnel-\(profile.id).log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let log = try FileHandle(forWritingTo: logURL)
        let logStart = try log.seekToEnd()

        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        var arguments = sshBaseArguments(profile) + [
            "-M",
            "-S", controlSocket.path,
            "-N",
            "-o", "ControlPersist=yes",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
        ]
        if !(await endpointReachable(
            URL(string: "http://127.0.0.1:\(profile.tunnel.localAPIPort)/api/health")!
        )) {
            arguments += [
                "-L", "\(profile.tunnel.localAPIPort):\(profile.tunnel.remoteAPIHost):\(profile.tunnel.remoteAPIPort)",
            ]
        }
        if !(await endpointReachable(
            URL(string: "http://127.0.0.1:\(profile.tunnel.localOpenWebUIPort)/")!
        )) {
            arguments += [
                "-L", "\(profile.tunnel.localOpenWebUIPort):\(profile.tunnel.remoteOpenWebUIHost):\(profile.tunnel.remoteOpenWebUIPort)",
            ]
        }
        if !(await endpointReachable(
            URL(string: "http://127.0.0.1:\(profile.tunnel.localComfyUIPort)/system_stats")!
        )) {
            arguments += [
                "-L", "\(profile.tunnel.localComfyUIPort):\(profile.tunnel.remoteComfyUIHost):\(profile.tunnel.remoteComfyUIPort)",
            ]
        }
        if !(await endpointReachable(
            URL(string: "http://127.0.0.1:\(profile.tunnel.localGatewayPort)/health")!
        )) {
            arguments += [
                "-L", "\(profile.tunnel.localGatewayPort):\(profile.tunnel.remoteGatewayHost):\(profile.tunnel.remoteGatewayPort)",
            ]
        }
        if !(await endpointReachable(
            URL(string: "http://127.0.0.1:\(profile.tunnel.localDGXDashboardPort)/")!
        )) {
            arguments += [
                "-L", "\(profile.tunnel.localDGXDashboardPort):\(profile.tunnel.remoteDGXDashboardHost):\(profile.tunnel.remoteDGXDashboardPort)",
            ]
        }
        for (url, specification) in extraForwards where !(await endpointReachable(url)) {
            arguments += ["-L", specification]
        }
        if !arguments.contains("-L") {
            managedTunnelRunning = false
            tunnelRunning = true
            statusMessage = String(localized: "Túneles externos disponibles · \(profile.alias)")
            log.closeFile()
            return
        }
        arguments.append(remoteTarget(profile))
        process.arguments = arguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = log
        process.standardError = log
        process.terminationHandler = { [weak self] completed in
            guard completed.terminationStatus != 0 else { return }
            Task { @MainActor in
                self?.tunnelRunning = false
                self?.managedTunnelRunning = false
                self?.activeTunnelEndpoints.removeValue(forKey: profile.id)
            }
        }
        try process.run()
        tunnelProcess = process
        tunnelLog = log
        // With ControlPersist the client hands the connection to a background master and exits 0,
        // so an exited process is only a failure when its status says so.
        for _ in 0..<20 where process.isRunning {
            try await Task.sleep(nanoseconds: 500_000_000)
            if FileManager.default.fileExists(atPath: controlSocket.path) { break }
        }
        var succeeded = process.isRunning || process.terminationStatus == 0
        if !succeeded {
            succeeded = await controlMasterRunning(profile)
        }
        guard succeeded else {
            tunnelProcess = nil
            log.closeFile()
            tunnelLog = nil
            let written = (try? Data(contentsOf: logURL)).map { $0.count > logStart ? $0.suffix(from: Int(logStart)) : Data() }
            let output = String(decoding: written ?? Data(), as: UTF8.self)
            try await recoverFromTunnelFailure(output, profile: profile, extraForwards: extraForwards, healing: healing)
            return
        }
        managedTunnelRunning = true
        tunnelRunning = true
        activeTunnelEndpoints[profile.id] = selectedSSHEndpoints[profile.id]
        statusMessage = String(localized: "Túnel activo · \(profile.alias)")
    }

    /// Turns a failed ssh tunnel into an automatic fix (moved Spark, busy local port) or a menu action.
    private func recoverFromTunnelFailure(
        _ output: String,
        profile: ConnectionProfile,
        extraForwards: [(URL, String)],
        healing: Bool
    ) async throws {
        let failure = SSHFailure.classify(output)
        let endpoint = selectedSSHEndpoints[profile.id]
        let host = endpoint?.host ?? profile.ssh.host
        let port = endpoint?.port ?? profile.ssh.port
        switch failure {
        case let .localPortBusy(busy):
            if healing, let moved = await moveBusyLocalPort(busy, in: profile) {
                try await startTunnel(moved, extraForwards: extraForwards, healing: false)
                return
            }
            throw RemoteActionError.localPortBusy(busy)
        case .hostKeyChanged:
            guard profile.kind != .axforge else { throw RemoteActionError.tunnelFailed }
            // Another machine may have taken the Spark's address: look for the trusted key elsewhere first.
            if healing, let moved = await relocate(profile, force: true) {
                try await startTunnel(moved, extraForwards: extraForwards, healing: false)
                return
            }
            let trusted = await SparkSetup.knownFingerprints(host: host, port: port)
            if let scan = try? await SparkSetup.scanHostKeys(host: host, port: port) {
                connectionIssue = .hostKeyChanged(
                    host: host, port: port, trusted: trusted.sorted(),
                    offered: scan.fingerprint, keys: scan.keys
                )
            }
            throw RemoteActionError.hostKeyChanged(host)
        case .keyRejected:
            connectionIssue = .keyRejected(host: host)
            throw RemoteActionError.keyRejected(host)
        case .identityMissing:
            connectionIssue = .identityMissing(path: profile.ssh.identityFile)
            throw RemoteActionError.unsafeIdentity
        case .hostNotResolved, .refused, .timedOut:
            if healing, let moved = await relocate(profile, force: true) {
                try await startTunnel(moved, extraForwards: extraForwards, healing: false)
                return
            }
            if profile.kind != .axforge { connectionIssue = .notFound(host: host) }
            throw RemoteActionError.sparkNotFound(host)
        case .unknown:
            let detail = output.split(whereSeparator: \.isNewline).last.map(String.init) ?? ""
            throw detail.isEmpty ? RemoteActionError.tunnelFailed : RemoteActionError.tunnelDiagnosed(detail)
        }
    }

    /// Finds the Spark at a new address by its trusted host key and saves that address in the profile.
    private func relocate(_ profile: ConnectionProfile, force: Bool = false) async -> ConnectionProfile? {
        guard profile.kind != .axforge else { return nil }
        if !force, let last = lastLocateAttempt[profile.id], Date().timeIntervalSince(last) < 90 { return nil }
        lastLocateAttempt[profile.id] = Date()
        statusMessage = String(localized: "Buscando \(profile.alias) en la red…")
        guard let located = await ConnectionDoctor.locate(profile),
              let index = configuration.connections.firstIndex(where: { $0.id == profile.id }) else {
            return nil
        }
        do {
            // The keys match a fingerprint already trusted for this profile, so they are safe to store
            // under the new address, replacing whatever an earlier machine left there.
            try await SparkSetup.replaceHostKeys(located.keys, host: located.host, port: located.port)
            var updated = configuration
            let previous = "\(profile.ssh.host):\(profile.ssh.port)"
            updated.connections[index].ssh.host = located.host
            updated.connections[index].ssh.port = located.port
            try ConfigurationStore.save(updated)
            configuration = updated
            connectionIssue = nil
            AppNotifications.send(
                title: String(localized: "\(profile.alias) encontrado en otra dirección"),
                body: String(localized: "Su identidad SSH coincide. MyDGXTray usa ahora \(located.host):\(String(located.port)) en lugar de \(previous).")
            )
            return updated.connections[index]
        } catch {
            lastError = error.localizedDescription
            return nil
        }
    }

    /// Moves a local forward off a port another app took and saves the new port in the profile.
    private func moveBusyLocalPort(_ busy: Int, in profile: ConnectionProfile) async -> ConnectionProfile? {
        guard let index = configuration.connections.firstIndex(where: { $0.id == profile.id }) else { return nil }
        var tunnel = configuration.connections[index].tunnel
        let taken = Set(configuration.connections.flatMap(\.tunnel.localPorts))
        guard tunnel.localPorts.contains(busy),
              let replacement = ConnectionDoctor.freeLocalPort(after: busy, excluding: taken),
              tunnel.replaceLocalPort(busy, with: replacement) else {
            return nil
        }
        let owner = await localPortListener(busy) ?? String(localized: "otra aplicación")
        var updated = configuration
        updated.connections[index].tunnel = tunnel
        guard (try? ConfigurationStore.save(updated)) != nil else { return nil }
        configuration = updated
        AppNotifications.send(
            title: String(localized: "Puerto local cambiado"),
            body: String(localized: "\(owner) usa el puerto \(String(busy)) de este Mac; el túnel usa ahora el \(String(replacement)).")
        )
        return updated.connections[index]
    }

    /// Runs the fix offered in the menu for the current connection issue.
    func resolveConnectionIssue() {
        guard let issue = connectionIssue, !operationInProgress else { return }
        let profile = configuration.activeConnection
        switch issue {
        case let .hostKeyChanged(host, port, trusted, offered, keys):
            let alert = NSAlert()
            alert.alertStyle = .critical
            alert.messageText = issue.title
            let saved = trusted.isEmpty ? "—" : trusted.joined(separator: "\n")
            alert.informativeText = String(localized: """
            \(issue.detail)

            Huella guardada:
            \(saved)

            Huella nueva:
            \(offered)

            Para comprobarla, ejecuta en el propio Spark (pantalla o consola):
            ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
            """)
            alert.addButton(withTitle: String(localized: "Confiar en la nueva identidad"))
            alert.addButton(withTitle: String(localized: "Cancelar"))
            NSApp.activate(ignoringOtherApps: true)
            guard alert.runModal() == .alertFirstButtonReturn else { return }
            Task {
                do {
                    try await SparkSetup.replaceHostKeys(keys, host: host, port: port)
                    connectionIssue = nil
                    startConnection()
                } catch {
                    lastError = error.localizedDescription
                }
            }
        case let .keyRejected(host):
            let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
            let alert = NSAlert()
            alert.messageText = issue.title
            alert.informativeText = String(localized: "\(issue.detail)\n\nContraseña de \(profile.ssh.user) en \(host):")
            alert.accessoryView = field
            alert.addButton(withTitle: String(localized: "Autorizar"))
            alert.addButton(withTitle: String(localized: "Cancelar"))
            alert.window.initialFirstResponder = field
            NSApp.activate(ignoringOtherApps: true)
            guard alert.runModal() == .alertFirstButtonReturn, !field.stringValue.isEmpty else { return }
            let password = field.stringValue
            field.stringValue = ""
            operationInProgress = true
            statusMessage = String(localized: "Autorizando la clave de este Mac…")
            Task {
                defer { operationInProgress = false }
                do {
                    let target = profileUsingSelectedSSH(profile)
                    let identity = SparkSetup.expandedIdentity(target)
                    let info = try await SparkSetup.inspectPrivateKey(at: identity)
                    let publicKey = try await SparkSetup.publicKey(forPrivateKey: identity, info: info)
                    try await SparkSetup.installPublicKey(profile: target, password: password, publicKey: publicKey)
                    connectionIssue = nil
                    operationInProgress = false
                    startConnection()
                } catch {
                    lastError = error.localizedDescription
                    statusMessage = String(localized: "No se pudo autorizar la clave")
                    showConnectionError(error.localizedDescription)
                }
            }
        case .identityMissing:
            openSetupWizard()
        case .notFound:
            operationInProgress = true
            Task {
                defer { operationInProgress = false }
                if await relocate(profile, force: true) != nil {
                    operationInProgress = false
                    startConnection()
                } else {
                    statusMessage = String(localized: "No se encontró \(profile.alias)")
                    openSetupWizard()
                }
            }
        case .certificateMismatch:
            guard !profile.ssh.host.isEmpty, !profile.ssh.user.isEmpty,
                  let index = configuration.connections.firstIndex(where: { $0.id == profile.id }) else {
                openSettings()
                return
            }
            var updated = configuration
            updated.connections[index].tunnel.enabled = true
            updated.connections[index].scheme = "http"
            do {
                try ConfigurationStore.save(updated)
                configuration = updated
                connectionIssue = nil
                startConnection()
            } catch {
                lastError = error.localizedDescription
            }
        }
    }

    func showConnectionError(_ message: String) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = String(localized: "Problema de conexión")
        alert.informativeText = message
        alert.addButton(withTitle: String(localized: "Aceptar"))
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    /// A cached response would report a port as reachable after its forward is gone.
    private static let probeSession: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        return URLSession(configuration: configuration)
    }()

    private func endpointReachable(_ url: URL) async -> Bool {
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.timeoutInterval = 1
        do {
            let (_, response) = try await Self.probeSession.data(for: request)
            return response is HTTPURLResponse
        } catch {
            return false
        }
    }

    /// ControlPersist masters often keep accepting on 127.0.0.1 while multiplexed
    /// forwards are wedged (HF downloads saturating a rented WAN). Rebuild once.
    @discardableResult
    private func healStalledTunnelIfNeeded(_ profile: ConnectionProfile) async -> Bool {
        guard profile.tunnel.enabled,
              !operationInProgress,
              Date() >= nextTunnelHealAt,
              let healthURL = URL(
                string: "http://127.0.0.1:\(profile.tunnel.localAPIPort)/api/health"
              ) else {
            return false
        }
        var masterAlive = tunnelRunning || managedTunnelRunning
        if !masterAlive {
            masterAlive = await controlMasterRunning(profile)
        }
        guard masterAlive else { return false }
        if await endpointReachable(healthURL) {
            return false
        }
        nextTunnelHealAt = Date().addingTimeInterval(20)
        statusMessage = String(localized: "Túnel estancado · reconstruyendo…")
        await discardStaleTunnel(profile)
        do {
            try await startTunnel(profile)
            return await endpointReachable(healthURL)
        } catch {
            lastError = error.localizedDescription
            return false
        }
    }

    private func detectTunnel() async -> (available: Bool, managed: Bool) {
        let profile = configuration.activeConnection
        guard profile.tunnel.enabled else { return (false, false) }
        guard let apiURL = URL(
            string: "http://127.0.0.1:\(profile.tunnel.localAPIPort)/api/health"
        ), let openWebUIURL = URL(
            string: "http://127.0.0.1:\(profile.tunnel.localOpenWebUIPort)/"
        ), let comfyUIURL = URL(
            string: "http://127.0.0.1:\(profile.tunnel.localComfyUIPort)/system_stats"
        ), let gatewayURL = URL(
            string: "http://127.0.0.1:\(profile.tunnel.localGatewayPort)/health"
        ) else {
            return (false, false)
        }
        try? SupportLayout.install()
        async let apiReachable = endpointReachable(apiURL)
        async let openWebUIReachable = endpointReachable(openWebUIURL)
        async let comfyUIReachable = endpointReachable(comfyUIURL)
        async let gatewayReachable = endpointReachable(gatewayURL)
        async let managed = controlMasterRunning(profile)
        let (
            apiAvailable, openWebUIAvailable, comfyUIAvailable,
            gatewayAvailable, managedAvailable
        ) = await (
            apiReachable,
            openWebUIReachable,
            comfyUIReachable,
            gatewayReachable,
            managed
        )
        return (
            apiAvailable && openWebUIAvailable && comfyUIAvailable && gatewayAvailable,
            managedAvailable
        )
    }

    private func tunnelControlSocket(_ profile: ConnectionProfile) -> URL {
        let safeID = profile.id.replacingOccurrences(
            of: #"[^A-Za-z0-9_-]"#,
            with: "_",
            options: .regularExpression
        )
        return SupportLayout.run.appendingPathComponent("tunnel-\(safeID.prefix(48)).sock")
    }

    private func controlMasterRunning(_ profile: ConnectionProfile) async -> Bool {
        await runSSHControl(profile, command: "check") == 0
    }

    private func runSSHControl(_ profile: ConnectionProfile, command: String) async -> Int32 {
        await withCheckedContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = sshBaseArguments(profile) + [
                "-S", tunnelControlSocket(profile).path,
                "-O", command,
                remoteTarget(profile),
            ]
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { completed in
                continuation.resume(returning: completed.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(returning: -1)
            }
        }
    }

    /// Name of the process listening on a local TCP port, or nil when the port is free.
    private func localPortListener(_ port: Int) async -> String? {
        await withCheckedContinuation { continuation in
            let process = Process()
            let pipe = Pipe()
            process.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
            process.arguments = ["-nP", "-iTCP:\(port)", "-sTCP:LISTEN", "-Fc"]
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = pipe
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { _ in
                let output = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                let name = output.split(separator: "\n").first { $0.hasPrefix("c") }.map { String($0.dropFirst()) }
                continuation.resume(returning: name)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(returning: nil)
            }
        }
    }

    private func addSSHForward(_ profile: ConnectionProfile, specification: String) async -> Int32 {
        await withCheckedContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = sshBaseArguments(profile) + [
                "-S", tunnelControlSocket(profile).path,
                "-O", "forward",
                "-L", specification,
                remoteTarget(profile),
            ]
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { completed in
                continuation.resume(returning: completed.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(returning: -1)
            }
        }
    }

    private func backup(_ profile: ConnectionProfile) async throws -> URL {
        guard !profile.ssh.host.isEmpty, !profile.ssh.user.isEmpty else {
            throw RemoteActionError.incompleteSSH
        }
        guard await selectSSHEndpoint(profile) else {
            throw RemoteActionError.tunnelFailed
        }
        try validateSSHCredentials(profile)
        try SupportLayout.install()

        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyyMMdd-HHmmss-SSS"
        let timestamp = formatter.string(from: Date())
        let safeAlias = profile.alias
            .components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }
            .joined(separator: "-")
        let profileDirectory = SupportLayout.backups.appendingPathComponent(
            safeAlias.isEmpty ? profile.id : safeAlias,
            isDirectory: true
        )
        try FileManager.default.createDirectory(
            at: profileDirectory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        let destination = profileDirectory.appendingPathComponent(timestamp, isDirectory: true)
        let staging = profileDirectory.appendingPathComponent(".\(timestamp)-\(UUID().uuidString)", isDirectory: true)
        let archive = SupportLayout.backups.appendingPathComponent(".backup-\(UUID().uuidString).tar.gz")
        try FileManager.default.createDirectory(
            at: staging,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        defer {
            try? FileManager.default.removeItem(at: archive)
            try? FileManager.default.removeItem(at: staging)
        }

        let remoteScript = """
        set -euo pipefail
        remote_dir="$1"
        [[ "$remote_dir" =~ ^[A-Za-z0-9._/-]+$ && "$remote_dir" != /* && "$remote_dir" != *".."* ]] || exit 2
        app_root="$HOME/$remote_dir"
        python="$app_root/.venv/bin/python"
        [[ -x "$python" && -f "$app_root/backend/main.py" ]] || {
          echo "MyDGX no está instalado en el directorio configurado." >&2
          exit 1
        }
        snapshot="$(mktemp -d)"
        trap 'rm -rf -- "$snapshot"' EXIT
        mkdir -p "$snapshot/open-webui"
        cd "$app_root"
        "$python" - "$snapshot/mydgx.db" "$snapshot/manifest.json" <<'PY'
        import datetime
        import json
        import pathlib
        import socket
        import sqlite3
        import sys

        from backend.main import settings

        source = pathlib.Path(settings.database_path).expanduser()
        if not source.is_absolute():
            source = pathlib.Path.cwd() / source
        if not source.is_file():
            raise SystemExit(f"No existe la base de datos MyDGX: {source}")
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src:
            with sqlite3.connect(sys.argv[1]) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise SystemExit("La copia de MyDGX no superó PRAGMA quick_check.")
        pathlib.Path(sys.argv[2]).write_text(json.dumps({
            "format": 1,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "host": socket.gethostname(),
            "contents": ["mydgx.db", "open-webui/"],
            "excluded": [".env", "SSH keys", "model files", "caches"],
        }, indent=2) + "\\n", encoding="utf-8")
        PY
        webui_data="$HOME/.local/share/mydgx/open-webui/data"
        if [[ -d "$webui_data" ]]; then
          cp -a "$webui_data/." "$snapshot/open-webui/"
          find "$snapshot/open-webui" -type l -delete
          if [[ -f "$webui_data/webui.db" ]]; then
            rm -f "$snapshot/open-webui/webui.db" \
              "$snapshot/open-webui/webui.db-wal" "$snapshot/open-webui/webui.db-shm"
            "$python" - "$webui_data/webui.db" "$snapshot/open-webui/webui.db" <<'PY'
        import pathlib
        import sqlite3
        import sys

        source = pathlib.Path(sys.argv[1])
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src:
            with sqlite3.connect(sys.argv[2]) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise SystemExit("La copia de Open WebUI no superó PRAGMA quick_check.")
        PY
          fi
        fi
        chmod 0600 "$snapshot/mydgx.db" "$snapshot/manifest.json"
        tar -C "$snapshot" -czf - .
        """

        let archiveStatus = try await runBackupArchive(
            profile: profile,
            remoteCommand: "bash -s -- \(shellQuote(profile.deployment.remoteDirectory))",
            script: remoteScript,
            archive: archive
        )
        guard archiveStatus == 0 else {
            throw RemoteActionError.backupFailed(archiveStatus)
        }
        let extractStatus = try await runProcess(
            executable: "/usr/bin/tar",
            arguments: ["-xzf", archive.path, "-C", staging.path],
            logName: "backup-\(profile.id).log"
        )
        guard extractStatus == 0,
              FileManager.default.fileExists(
                atPath: staging.appendingPathComponent("mydgx.db").path
              ) else {
            throw RemoteActionError.invalidBackup
        }
        try secureBackupTree(staging)
        try FileManager.default.moveItem(at: staging, to: destination)
        return destination
    }

    private func runBackupArchive(
        profile: ConnectionProfile,
        remoteCommand: String,
        script: String,
        archive: URL
    ) async throws -> Int32 {
        let logURL = SupportLayout.logs.appendingPathComponent("backup-\(profile.id).log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        FileManager.default.createFile(atPath: archive.path, contents: nil)
        try FileManager.default.setAttributes(
            [.posixPermissions: 0o600],
            ofItemAtPath: archive.path
        )
        let log = try FileHandle(forWritingTo: logURL)
        let output = try FileHandle(forWritingTo: archive)
        try log.seekToEnd()
        return try await withCheckedThrowingContinuation { continuation in
            let input = Pipe()
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = sshBaseArguments(profile) + [
                remoteTarget(profile),
                remoteCommand,
            ]
            process.standardInput = input
            process.standardOutput = output
            process.standardError = log
            process.terminationHandler = { completed in
                output.closeFile()
                log.closeFile()
                continuation.resume(returning: completed.terminationStatus)
            }
            do {
                try process.run()
                input.fileHandleForWriting.write(Data(script.utf8))
                input.fileHandleForWriting.closeFile()
            } catch {
                input.fileHandleForWriting.closeFile()
                output.closeFile()
                log.closeFile()
                continuation.resume(throwing: error)
            }
        }
    }

    private func secureBackupTree(_ root: URL) throws {
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: root.path)
        guard let enumerator = FileManager.default.enumerator(
            at: root,
            includingPropertiesForKeys: [.isDirectoryKey],
            options: []
        ) else {
            return
        }
        for case let item as URL in enumerator {
            let values = try item.resourceValues(forKeys: [.isDirectoryKey])
            try FileManager.default.setAttributes(
                [.posixPermissions: values.isDirectory == true ? 0o700 : 0o600],
                ofItemAtPath: item.path
            )
        }
    }

    private func deploy(
        _ profile: ConnectionProfile,
        preferStaged: Bool = false,
        bundleStamp: String? = nil
    ) async throws {
        guard !profile.ssh.host.isEmpty, !profile.ssh.user.isEmpty else {
            throw RemoteActionError.incompleteSSH
        }
        guard await selectSSHEndpoint(profile) else {
            throw RemoteActionError.tunnelFailed
        }
        try validateSSHCredentials(profile)
        let source = try deploymentSource(profile, preferStaged: preferStaged)
        try SupportLayout.install()
        let sshCommand = (["/usr/bin/ssh"] + sshBaseArguments(profile))
            .map(shellQuote)
            .joined(separator: " ")
        let destination = "\(remoteTarget(profile)):\(profile.deployment.remoteDirectory)/"
        updateDeployment(
            progress: 0.06,
            phase: String(localized: "Sincronizando proyecto"),
            detail: String(localized: "Calculando los archivos que deben copiarse.")
        )
        let rsyncStatus = try await runProcess(
            executable: "/usr/bin/rsync",
            arguments: [
                "-az", "--delete", "--progress",
                "--exclude=.env",
                "--exclude=.venv/",
                "--exclude=frontend/node_modules/",
                "--exclude=.tmp-pycache/",
                "--exclude=__pycache__/",
                "--exclude=*.pyc",
                "--exclude=data/",
                "--exclude=logs/",
                "--exclude=macos/MyDGXTray/.build/",
                "--exclude=macos/MyDGXTray/dist/",
                "-e", sshCommand,
                source.hasSuffix("/") ? source : "\(source)/",
                destination,
            ],
            logName: "deploy-\(profile.id).log",
            onOutput: { [weak self] output in
                self?.handleRsyncOutput(output)
            }
        )
        guard rsyncStatus == 0 else {
            throw RemoteActionError.deployFailed(rsyncStatus)
        }
        updateDeployment(
            progress: 0.38,
            phase: String(localized: "Proyecto sincronizado"),
            detail: String(localized: "Iniciando la preparación remota de MyDGX.")
        )
        let remoteDirectory = profile.deployment.remoteDirectory
        let openWebUIPublicURL = "http://127.0.0.1:\(profile.tunnel.localOpenWebUIPort)"
        let comfyUIPublicURL = "http://127.0.0.1:\(profile.tunnel.localComfyUIPort)"
        let bundleEnv: String = {
            guard Self.configuredSourcePath(profile).isEmpty else { return "" }
            let stamp = (bundleStamp?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap { $0.isEmpty ? nil : $0 }
                ?? SupportLayout.stagedSourceStamp
            let resolvedStamp = stamp.isEmpty ? SupportLayout.bundledSourceStamp : stamp
            let version = SupportLayout.versionFromStamp(resolvedStamp)
            guard !version.isEmpty else { return "" }
            return " MYDGX_BUNDLE_VERSION=\(shellQuote(version)) MYDGX_BUNDLE_STAMP=\(shellQuote(resolvedStamp))"
        }()
        let remoteCommand = "cd \(shellQuote(remoteDirectory)) && chmod +x scripts/deploy-from-tray.sh && MYDGX_LANGUAGE=\(AppLanguage.active.rawValue) MYDGX_OPENWEBUI_PUBLIC_URL=\(shellQuote(openWebUIPublicURL)) MYDGX_COMFYUI_PUBLIC_URL=\(shellQuote(comfyUIPublicURL))\(bundleEnv) ./scripts/deploy-from-tray.sh"
        let sshStatus = try await runProcess(
            executable: "/usr/bin/ssh",
            arguments: sshBaseArguments(profile) + [remoteTarget(profile), remoteCommand],
            logName: "deploy-\(profile.id).log",
            onOutput: { [weak self] output in
                self?.handleRemoteDeploymentOutput(output)
            }
        )
        guard sshStatus == 0 else {
            throw RemoteActionError.deployFailed(sshStatus)
        }
    }

    func openDeploymentLog() {
        let profile = configuration.activeConnection
        let url = SupportLayout.logs.appendingPathComponent("deploy-\(profile.id).log")
        guard FileManager.default.fileExists(atPath: url.path) else {
            lastError = String(localized: "Todavía no existe un log de despliegue para este equipo.")
            return
        }
        NSWorkspace.shared.open(url)
    }

    private func updateDeployment(progress: Double, phase: String, detail: String) {
        deploymentStatus = DeploymentStatus(
            progress: max(0, min(1, progress)),
            phase: phase,
            detail: String(detail.prefix(300)),
            error: nil,
            completed: false
        )
    }

    private func handleRsyncOutput(_ output: String) {
        let lines = output.split(whereSeparator: \.isNewline)
        guard let line = lines.last else { return }
        let text = String(line).trimmingCharacters(in: .whitespacesAndNewlines)
        let percentage = text.range(
            of: #"([0-9]{1,3})%"#,
            options: .regularExpression
        ).flatMap { range -> Double? in
            Double(text[range].dropLast())
        }
        let progress = 0.06 + min(100, percentage ?? 0) / 100 * 0.30
        updateDeployment(
            progress: progress,
            phase: String(localized: "Sincronizando proyecto"),
            detail: percentage.map { String(localized: "Transferencia: \(Int($0))%") } ?? text
        )
    }

    private func handleRemoteDeploymentOutput(_ output: String) {
        let lines = output.split(whereSeparator: \.isNewline)
        guard let line = lines.last else { return }
        let text = String(line).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        let lower = text.lowercased()
        let progress: Double
        let phase: String
        // deploy.sh prints these markers in MYDGX_LANGUAGE (es or en).
        if lower.contains("instalando mydgx") || lower.contains("mydgx preparado")
            || lower.contains("installing mydgx") || lower.contains("mydgx ready") {
            progress = 0.55
            phase = String(localized: "Preparando MyDGX")
        } else if lower.contains("open webui preparado") || lower.contains("open webui ready") {
            progress = 0.74
            phase = String(localized: "Preparando Open WebUI")
        } else if lower.contains("systemd") || lower.contains("supervisor local") || lower.contains("local supervisor") {
            progress = 0.84
            phase = String(localized: "Reiniciando servicios")
        } else if lower.contains("comprobando preparación") || lower.contains("checking mydgx readiness") {
            progress = 0.93
            phase = String(localized: "Comprobando el sistema")
        } else if lower.contains("versiones desplegadas") || lower.contains("deployed versions") {
            progress = 0.98
            phase = String(localized: "Verificando versiones")
        } else {
            progress = max(0.40, deploymentStatus?.progress ?? 0.40)
            phase = deploymentStatus?.phase ?? String(localized: "Preparando equipo remoto")
        }
        updateDeployment(progress: progress, phase: phase, detail: text)
    }

    /// A deploy that failed on SSH identity or access gets the same one-click fix as the tunnel.
    private func offerDeploymentFix(profile: ConnectionProfile) async {
        guard profile.kind != .axforge, profile.id == configuration.activeConnectionID else { return }
        let url = SupportLayout.logs.appendingPathComponent("deploy-\(profile.id).log")
        let host = selectedSSHEndpoints[profile.id]?.host ?? profile.ssh.host
        let port = selectedSSHEndpoints[profile.id]?.port ?? profile.ssh.port
        let text = ConnectionDoctor.logTail(url, bytes: 8_192)
        switch SSHFailure.classify(text) {
        case .keyRejected where !text.lowercased().contains("permission denied (publickey"):
            break
        case .hostKeyChanged:
            let trusted = await SparkSetup.knownFingerprints(host: host, port: port)
            if let scan = try? await SparkSetup.scanHostKeys(host: host, port: port), !trusted.contains(scan.fingerprint) {
                connectionIssue = .hostKeyChanged(
                    host: host, port: port, trusted: trusted.sorted(), offered: scan.fingerprint, keys: scan.keys
                )
            }
        case .keyRejected:
            connectionIssue = .keyRejected(host: host)
        default:
            break
        }
    }

    private func deploymentDiagnostic(profile: ConnectionProfile) -> String? {
        let url = SupportLayout.logs.appendingPathComponent("deploy-\(profile.id).log")
        guard let data = try? Data(contentsOf: url),
              let text = String(data: data.suffix(65_536), encoding: .utf8) else {
            return nil
        }
        if text.contains("REMOTE HOST IDENTIFICATION HAS CHANGED") {
            return profile.kind == .axforge
                ? String(localized: "AxForge cambió la clave SSH de esta instancia. Reinicia MyDGXTray para fijar la clave de la sesión actual y vuelve a desplegar.")
                : String(localized: "La identidad SSH del equipo cambió. Usa «Revisar la nueva identidad…» en el menú para comparar la huella y confiar en ella.")
        }
        if text.localizedCaseInsensitiveContains("permission denied") {
            return String(localized: "SSH rechazó la autenticación. Comprueba el usuario, la clave privada y sus permisos.")
        }
        if text.contains("sudo:") {
            return String(localized: "El equipo remoto necesita permisos sudo no interactivos para los comandos de instalación autorizados.")
        }
        if text.localizedCaseInsensitiveContains("no space left") {
            return String(localized: "El equipo remoto no tiene espacio suficiente para completar el despliegue.")
        }
        if text.localizedCaseInsensitiveContains("connection refused") {
            return String(localized: "El puerto SSH remoto rechazó la conexión.")
        }
        return nil
    }

    private func sshBaseArguments(_ profile: ConnectionProfile) -> [String] {
        let endpoint = selectedSSHEndpoints[profile.id]
        let knownHosts = profile.kind == .axforge
            ? SupportLayout.sessionKnownHosts(profileID: profile.id)
            : SupportLayout.knownHosts
        var arguments = [
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=15",
            "-o", "UserKnownHostsFile=\(knownHosts.path)",
            "-o", "StrictHostKeyChecking=accept-new",
            "-p", String(endpoint?.port ?? profile.ssh.port),
        ]
        if !profile.ssh.identityFile.isEmpty {
            arguments += SSHBootstrap.identityArguments(profile.ssh.identityFile)
        }
        return arguments
    }

    private func remoteTarget(_ profile: ConnectionProfile) -> String {
        "\(profile.ssh.user)@\(selectedSSHEndpoints[profile.id]?.host ?? profile.ssh.host)"
    }

    private func validateSSHCredentials(_ profile: ConnectionProfile) throws {
        guard !profile.ssh.identityFile.isEmpty else { return }
        let path = NSString(string: profile.ssh.identityFile).expandingTildeInPath
        guard let attributes = try? FileManager.default.attributesOfItem(atPath: path),
              let permissions = attributes[.posixPermissions] as? NSNumber else {
            throw RemoteActionError.unsafeIdentity
        }
        guard permissions.intValue & 0o077 != 0 else { return }
        // Restricting the user's own key (a copy, an unzip) is what ssh asks for anyway.
        guard (attributes[.ownerAccountID] as? NSNumber)?.uint32Value == getuid(),
              (try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path)) != nil else {
            throw RemoteActionError.unsafeIdentity
        }
    }

    private func shellQuote(_ value: String) -> String {
        "'\(value.replacingOccurrences(of: "'", with: "'\\''"))'"
    }

    private func runProcess(
        executable: String,
        arguments: [String],
        logName: String,
        onOutput: (@MainActor (String) -> Void)? = nil
    ) async throws -> Int32 {
        let logURL = SupportLayout.logs.appendingPathComponent(logName)
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let log = try FileHandle(forWritingTo: logURL)
        try log.seekToEnd()
        return try await withCheckedThrowingContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: executable)
            process.arguments = arguments
            var environment = ProcessInfo.processInfo.environment
            environment["MYDGX_LANGUAGE"] = AppLanguage.active.rawValue
            process.environment = environment
            process.standardInput = FileHandle.nullDevice
            let pipe = onOutput == nil ? nil : Pipe()
            process.standardOutput = pipe ?? log
            process.standardError = pipe ?? log
            pipe?.fileHandleForReading.readabilityHandler = { handle in
                let data = handle.availableData
                guard !data.isEmpty else { return }
                log.write(data)
                if let text = String(data: data, encoding: .utf8), let onOutput {
                    Task { @MainActor in onOutput(text) }
                }
            }
            process.terminationHandler = { completed in
                pipe?.fileHandleForReading.readabilityHandler = nil
                log.closeFile()
                continuation.resume(returning: completed.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                log.closeFile()
                continuation.resume(throwing: error)
            }
        }
    }

    private func runSSH(
        arguments remoteArguments: [String],
        timeout: TimeInterval = 30
    ) async throws -> Int32 {
        try await runSSH(
            profile: configuration.activeConnection,
            arguments: remoteArguments,
            timeout: timeout
        )
    }

    private func runSSH(
        profile: ConnectionProfile,
        arguments remoteArguments: [String],
        timeout: TimeInterval = 30
    ) async throws -> Int32 {
        guard !profile.ssh.host.isEmpty, !profile.ssh.user.isEmpty else {
            throw RemoteActionError.incompleteSSH
        }
        guard await selectSSHEndpoint(profile) else { return -1 }
        try validateSSHCredentials(profile)
        var arguments = sshBaseArguments(profile)
        arguments += ["-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]
        arguments.append(remoteTarget(profile))
        arguments += remoteArguments

        return try await withCheckedThrowingContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = arguments
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { completed in
                continuation.resume(returning: completed.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(throwing: error)
                return
            }
            // ConnectTimeout only covers the TCP connect; a session stalled after it (for example through
            // the router's NAT loopback) would otherwise block refresh() forever via sshIsUnavailable().
            // Power reboot may wait several minutes for GB10 GPU cool-down before shutdown -r.
            DispatchQueue.global().asyncAfter(deadline: .now() + timeout) {
                if process.isRunning {
                    process.terminate()
                }
            }
        }
    }

    /// Idle wait (≤300 s) + settle (90 s) + shutdown slack.
    private nonisolated static let sshPowerCommandTimeout: TimeInterval = 480

    /// Keep in sync with scripts/gb10-safe-reboot.sh (base64 so argv needs no quoting).
    private nonisolated static var gb10SafeRebootRemoteCommand: String {
        let script = #"""
        #!/usr/bin/env bash
        set -euo pipefail
        export PATH="/usr/sbin:/usr/bin:/sbin:/bin"
        IDLE_UTIL=5
        IDLE_POWER=35
        BUSY_UTIL=10
        BUSY_POWER=40
        WARM_TEMP=48
        MAX_WAIT_IDLE=300
        POST_IDLE_COOLDOWN=90
        sample() {
          if ! command -v nvidia-smi >/dev/null 2>&1; then
            printf '0 0 0\n'
            return 0
          fi
          nvidia-smi \
            --query-gpu=utilization.gpu,temperature.gpu,power.draw \
            --format=csv,noheader,nounits 2>/dev/null \
            | head -n1 \
            | tr -d ' ' \
            | awk -F, '{ printf "%d %d %.1f\n", ($1+0), ($2+0), ($3+0) }'
        }
        read -r util temp power <<<"$(sample)"
        need_cooldown=0
        if (( util >= BUSY_UTIL )) || awk -v p="$power" -v lim="$BUSY_POWER" 'BEGIN { exit !(p >= lim) }'; then
          need_cooldown=1
        elif (( temp >= WARM_TEMP )); then
          need_cooldown=1
        fi
        if (( need_cooldown == 1 )); then
          printf 'MYDGX_COOLDOWN wait_idle util=%s temp=%s power=%s\n' "$util" "$temp" "$power"
          deadline=$((SECONDS + MAX_WAIT_IDLE))
          while (( SECONDS < deadline )); do
            read -r util temp power <<<"$(sample)"
            if (( util <= IDLE_UTIL )) && awk -v p="$power" -v lim="$IDLE_POWER" 'BEGIN { exit !(p <= lim) }'; then
              break
            fi
            sleep 5
          done
          printf 'MYDGX_COOLDOWN settle %ss (util=%s temp=%s power=%s)\n' \
            "$POST_IDLE_COOLDOWN" "$util" "$temp" "$power"
          sleep "$POST_IDLE_COOLDOWN"
        else
          printf 'MYDGX_COOLDOWN skip util=%s temp=%s power=%s\n' "$util" "$temp" "$power"
        fi
        exec sudo -n /usr/sbin/shutdown -r now
        """#
        let encoded = Data(script.utf8).base64EncodedString()
        return "echo \(encoded) | base64 -d | bash"
    }
}

enum RemoteActionError: LocalizedError {
    case backupFailed(Int32)
    case commandFailed(Int32)
    case incompleteSSH
    case invalidBackup
    case tunnelFailed
    case invalidDeploySource
    case gitHubSourceUnavailable
    case deployFailed(Int32)
    case profilePreflightFailed(String)
    case profileJobFailed(String)
    case profileJobTimedOut
    case unsafeIdentity
    case webAppUnavailable(String, Int)
    case sparkNotFound(String)
    case hostKeyChanged(String)
    case keyRejected(String)
    case localPortBusy(Int)
    case tunnelDiagnosed(String)

    var errorDescription: String? {
        switch self {
        case let .sparkNotFound(host):
            return String(localized: "\(host) no responde por SSH y no se ha encontrado el Spark en otra dirección. Comprueba que esté encendido y en la misma red.")
        case let .hostKeyChanged(host):
            return String(localized: "\(host) presenta otra identidad SSH. Revísala desde el menú antes de volver a conectar.")
        case let .keyRejected(host):
            return String(localized: "\(host) rechaza la clave SSH de este Mac. Vuelve a autorizarla desde el menú.")
        case let .localPortBusy(port):
            return String(localized: "Otra aplicación usa el puerto \(String(port)) de este Mac y no hay un puerto libre cercano para el túnel.")
        case let .tunnelDiagnosed(detail):
            return String(localized: "El túnel SSH no pudo iniciarse: \(detail)")
        case let .backupFailed(code):
            return String(localized: "La copia de seguridad falló (código \(code)). Revisa ~/.MyDGX/logs.")
        case let .commandFailed(code):
            return String(localized: "La operación SSH falló (código \(code)). Comprueba la clave y la regla sudoers limitada.")
        case .incompleteSSH:
            return String(localized: "Completa host, usuario y puerto SSH del perfil.")
        case .invalidBackup:
            return String(localized: "La copia recibida está incompleta o no contiene mydgx.db.")
        case .tunnelFailed:
            return String(localized: "El túnel SSH no pudo iniciarse. Revisa el log del perfil en ~/.MyDGX/logs.")
        case .invalidDeploySource:
            return String(localized: "Esta MyDGXTray no incluye el proyecto MyDGX. Recompílala con ./scripts/build-app.sh (embebe start.sh por defecto) o indica Proyecto local en Ajustes.")
        case .gitHubSourceUnavailable:
            return String(localized: "Para actualizar desde GitHub, indica en Proyecto local un clon git de MyDGX.")
        case let .deployFailed(code):
            return String(localized: "El despliegue falló (código \(code)). Revisa ~/.MyDGX/logs.")
        case let .profilePreflightFailed(message):
            return String(localized: "No se puede arrancar el perfil: \(message)")
        case let .profileJobFailed(message):
            return String(localized: "No se pudo cargar el perfil: \(message)")
        case .profileJobTimedOut:
            return String(localized: "La carga del perfil no terminó en 30 minutos.")
        case .unsafeIdentity:
            return String(localized: "La clave SSH no existe o sus permisos permiten acceso a otros usuarios; usa chmod 600.")
        case let .webAppUnavailable(alias, port):
            return String(localized: "\(alias) no responde en el puerto \(String(port)). Comprueba que su start.sh use MYDGX_APP_PORT y que el puerto local esté libre en el Mac.")
        }
    }
}
