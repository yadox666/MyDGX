import AppKit
import SwiftUI

struct MenuContentView: View {
    @ObservedObject var model: AppModel
    @ObservedObject private var updater = AppUpdater.shared

    var body: some View {
        if model.needsSetup {
            setupMenu
        } else {
            fullMenu
        }
    }

    @ViewBuilder
    private var setupMenu: some View {
        Text("MyDGX · ningún Spark configurado")
        Button {
            model.openSetupWizard()
        } label: {
            Label("Asistente de instalación Spark…", systemImage: "wand.and.stars")
        }
        Divider()
        Button {
            if model.settingsMayClose() { NSApp.terminate(nil) }
        } label: {
            Label("Salir de MyDGX", systemImage: "xmark.circle")
        }
        .keyboardShortcut("q")
    }

    @ViewBuilder
    private var fullMenu: some View {
        Text(
            "\(model.configuration.activeConnection.alias) · "
                + (
                    model.overview == nil
                        ? "(\(model.statusMessage))"
                        : model.statusMessage
                )
        )

        if let issue = model.connectionIssue {
            Label(issue.title, systemImage: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
            Button {
                model.resolveConnectionIssue()
            } label: {
                Label(issue.actionLabel, systemImage: "wrench.and.screwdriver")
            }
            .disabled(model.operationInProgress)
        } else if model.overview == nil, let error = model.lastError, !error.isEmpty {
            Button {
                model.showConnectionError(error)
            } label: {
                Label("Ver detalle del error…", systemImage: "exclamationmark.bubble")
            }
        }

        Text(
            model.overview.map {
                String(
                    localized: "RAM libre: \(formatBytes($0.metrics.freeMemory)) / \(formatBytes($0.metrics.memoryTotal))"
                )
            } ?? String(localized: "RAM libre: —")
        )

        if let suite = model.benchmarkSuite {
            Divider()
            Label(
                suite.status == "restoring"
                    ? String(localized: "Restaurando estado anterior")
                    : String(localized: "Ejecutando benchmarks"),
                systemImage: suite.status == "restoring"
                    ? "arrow.counterclockwise.circle.fill"
                    : "gauge.with.dots.needle.67percent"
            )
            .foregroundStyle(.green)

            ProgressView(value: max(0, min(100, suite.progress)), total: 100)

            Text(
                String(localized: "\(suite.completedModels)/\(suite.totalModels) modelos")
                    + " · \(Int(suite.progress.rounded()))%"
            )
            if !suite.message.isEmpty {
                Text(suite.message)
            }
            Text("Los modelos y perfiles anteriores se restaurarán al terminar.")
                .foregroundStyle(.secondary)
            Divider()
        }

        if model.configuration.connections.count > 1 {
            Menu {
                ForEach(model.configuration.connections) { connection in
                    let availability = model.connectionAvailability[connection.id]
                    let active = connection.id == model.configuration.activeConnectionID
                    let state = !connection.isEnabled
                        ? String(localized: "Desactivado")
                        : availability == nil
                        ? String(localized: "Comprobando")
                        : (availability == true ? String(localized: "Online") : String(localized: "Offline"))
                    Button {
                        model.activateConnection(id: connection.id)
                    } label: {
                        Label(
                            "\(active ? "✓ " : "")\(connection.alias) · \(state)",
                            systemImage: !connection.isEnabled
                                ? "pause.circle"
                                : availability == nil
                                ? "clock"
                                : (availability == true
                                    ? "checkmark.circle.fill"
                                    : "xmark.circle")
                        )
                    }
                    .disabled(!connection.isEnabled)
                }
            } label: {
                Label("Cambiar equipo", systemImage: "server.rack")
            }
            .disabled(model.blocksDeviceSwitch)
        }

        if !model.tunnelRunning {
            Button {
                model.startConnection()
            } label: {
                Label(
                    model.configuration.activeConnection.tunnel.enabled
                        ? String(localized: "Iniciar conexión y túnel")
                        : String(localized: "Conectar"),
                    systemImage: "network"
                )
            }
            .disabled(!model.canToggleConnection)
        }

        Menu {
            if model.tunnelRunning {
                Button {
                    model.stopManagedTunnel()
                } label: {
                    Label("Detener conexión y túnel", systemImage: "network.slash")
                }
                .disabled(!model.canToggleConnection)
                Divider()
            }
            Button {
                confirmShutdown()
            } label: {
                Label("Apagar…", systemImage: "power")
            }
            .disabled(!model.canShutdown)
            Button {
                confirmReboot()
            } label: {
                Label("Reiniciar…", systemImage: "arrow.clockwise")
            }
            .disabled(!model.canShutdown)
        } label: {
            Label("Apagar equipo", systemImage: "power")
        }
        .disabled(!model.canShutdown && !(model.tunnelRunning && model.canToggleConnection))

        Divider()

        Text(
            String(localized: "Perfiles cargados: \(model.runningUserProfileCount)/2")
                + " · "
                + String(localized: "\(model.runtime?.runningModels ?? 0) modelo(s)")
        )

        ForEach(model.runningProfiles.filter { $0.id == "mydgx-quick" }) { profile in
            ForEach(profile.models ?? []) { quickModel in
                Text("\(quickModel.label) · encendido desde Modelos")
                Button {
                    confirmStopQuickModel(quickModel)
                } label: {
                    Label("Apagar \(quickModel.label)", systemImage: "power")
                }
                .disabled(!model.canManageProfiles)
            }
        }

        ForEach(model.runningProfiles.filter { $0.id != "mydgx-quick" }) { profile in
            Text(
                "\(profile.name)"
                    + (profile.active == 1 ? " · " + String(localized: "predeterminado") : "")
                    + " · \(profileSize(profile))"
            )
            if profile.isReadOnly, let labels = profile.modelLabels, !labels.isEmpty {
                Text("   " + labels.joined(separator: " · "))
                    .font(.caption)
            }
            Button {
                confirmStopProfile(profile)
            } label: {
                Label("Detener \(profile.name)", systemImage: "stop.circle")
            }
            .disabled(!model.canManageProfiles)
        }

        if let pending = model.pendingProfileName {
            Text(
                "\(pending) · "
                    + (model.machineActivity ?? String(localized: "Preparando perfil…"))
            )
        } else if let activity = model.machineActivity,
                  model.machineActivityIsError {
            Text(activity)
        } else if model.runningProfiles.isEmpty {
            Text(model.machineActivity ?? String(localized: "Ningún perfil cargado"))
        }

        Menu {
            ForEach(model.profiles.filter { $0.id != "mydgx-quick" }) { profile in
                Button {
                    Task { await preflightAndConfirmProfile(profile) }
                } label: {
                    if model.isProfileRunning(profile) {
                        Label(
                            String(localized: "\(profile.name) · cargado · \(profileSize(profile))")
                                + profileAvailabilitySuffix(profile),
                            systemImage: profile.active == 1
                                ? "checkmark.circle.fill"
                                : "circle.fill"
                        )
                    } else if profile.active == 1 {
                        Label(
                            String(localized: "\(profile.name) · predeterminado · \(profileSize(profile))")
                                + profileAvailabilitySuffix(profile),
                            systemImage: "checkmark"
                        )
                    } else {
                        Text(
                            "\(profile.name) · \(profileSize(profile))"
                                + profileAvailabilitySuffix(profile)
                        )
                    }
                }
                .disabled(
                    !model.canManageProfiles
                        || model.isProfileRunning(profile)
                        || (!profile.isReadOnly && model.runningUserProfileCount >= 2)
                        || profile.runtimePlan?.fits == false
                )
            }
        } label: {
            Label("Arrancar otro perfil", systemImage: "slider.horizontal.3")
        }
        .disabled(model.profiles.isEmpty || !model.canManageProfiles)

        Divider()

        Button {
            model.openDashboard()
        } label: {
            Label("Abrir Dashboard", systemImage: "safari")
        }
        .disabled(!model.canOpenDashboard)

        if model.overview?.dashboardPasswordClaimed != true {
            Button {
                model.copyDashboardPassword()
            } label: {
                Label("Copiar contraseña del dashboard", systemImage: "key")
            }
            .disabled(!model.canCopyDashboardPassword)
        }

        Button {
            model.openOpenWebUI()
        } label: {
            Label("Abrir Open WebUI", systemImage: "message")
        }
        .disabled(!model.canUseAPI)

        Button {
            model.openComfyUI()
        } label: {
            Label("Abrir ComfyUI", systemImage: "wand.and.stars")
        }
        .disabled(!model.canUseAPI)

        ForEach(model.webApps) { app in
            Button {
                model.openWebApp(app)
            } label: {
                Label("Abrir \(app.alias)", systemImage: "globe")
            }
            .disabled(!model.canUseAPI || app.state != "running" || !app.isValidPort)
        }

        Button {
            model.openSSH()
        } label: {
            Label("Abrir Terminal SSH", systemImage: "terminal")
        }
        .disabled(!model.canUseSSH)

        Menu {
            if let reason = model.codingAgentBlockReason {
                Text(reason)
                Divider()
            }
            ForEach(AppModel.CodingAgent.allCases) { agent in
                Button {
                    model.openCodingAgent(agent)
                } label: {
                    Text(agent.title)
                }
                .disabled(model.codingAgentBlockReason != nil)
            }
        } label: {
            Label(
                model.codingAgentBlockReason == nil
                    ? String(localized: "Agentes de código")
                    : String(localized: "Agentes de código · sin modelo adecuado"),
                systemImage: "chevron.left.forwardslash.chevron.right"
            )
        }
        .disabled(!model.canUseAPI || !model.canDeploy(model.configuration.activeConnection))

        Divider()

        Button {
            model.openSettings()
        } label: {
            Label("Preferencias…", systemImage: "gearshape")
        }

        if let release = updater.availableRelease {
            Button {
                model.openSettings()
            } label: {
                Label("Actualización disponible: \(release.version)…", systemImage: "arrow.down.circle")
            }
        }

        if model.canUpdateSpark(for: model.configuration.activeConnection) {
            let staged = SupportLayout.versionFromStamp(SupportLayout.stagedSourceStamp)
            let version = updater.availableRelease?.version
                ?? (staged.isEmpty ? SupportLayout.bundledSourceVersion : staged)
            let label = version.isEmpty
                ? String(localized: "Actualizar MyDGX…")
                : String(localized: "Actualizar MyDGX a \(version)…")
            Button {
                confirmUpdateSpark()
            } label: {
                Label(label, systemImage: "shippingbox.and.arrow.backward")
            }
            .disabled(model.operationInProgress)
        }

        Button {
            if model.settingsMayClose() { NSApp.terminate(nil) }
        } label: {
            Label("Salir de MyDGX", systemImage: "xmark.circle")
        }
        .keyboardShortcut("q")
    }

    private func confirmUpdateSpark() {
        let profile = model.configuration.activeConnection
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = String(localized: "¿Actualizar MyDGX en \(profile.alias)?")
        alert.informativeText = String(localized: """
        Se descargará la última release tray-v* de GitHub, se verificará el SHA-256 \
        y se desplegará en el Spark sin abrir Terminal. \
        Se conservan .env, datos, modelos y credenciales.
        """)
        alert.addButton(withTitle: String(localized: "Actualizar MyDGX"))
        alert.addButton(withTitle: String(localized: "Cancelar"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        model.updateSpark(id: profile.id)
    }

    // The menu is rebuilt on every poll, so an item can move under the pointer while profiles reload.
    private func confirmStopProfile(_ profile: InferenceProfile) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = String(localized: "¿Detener \(profile.name)?")
        alert.informativeText = String(localized: """
        Se descargarán sus modelos y se parará su app si tiene una. \
        No volverá a arrancar en el próximo inicio.
        """)
        alert.addButton(withTitle: String(localized: "Detener perfil"))
        alert.addButton(withTitle: String(localized: "Cancelar"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        Task { await model.stopProfile(profile) }
    }

    private func confirmStopQuickModel(_ quickModel: ProfileModelSummary) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = String(localized: "¿Apagar \(quickModel.label)?")
        alert.informativeText = String(localized: "Se quitará del perfil Quick y liberará su memoria.")
        alert.addButton(withTitle: String(localized: "Apagar modelo"))
        alert.addButton(withTitle: String(localized: "Cancelar"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        Task { await model.stopQuickModel(quickModel) }
    }

    private func confirmShutdown() {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = String(localized: "¿Apagar \(model.configuration.activeConnection.alias)?")
        alert.informativeText = String(localized: """
        Se detendrán los modelos y servicios del equipo. La aplicación comprobará \
        después que el apagado se haya completado. ¿Está seguro de que desea continuar?
        """)
        alert.addButton(withTitle: String(localized: "Apagar equipo"))
        alert.addButton(withTitle: String(localized: "Cancelar"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        Task { await model.shutdown() }
    }

    private func confirmReboot() {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = String(localized: "¿Reiniciar \(model.configuration.activeConnection.alias)?")
        alert.informativeText = String(localized: """
        Se detendrán los modelos y servicios del equipo y se reiniciará. Si la GPU \
        está caliente o bajo carga, primero espera el enfriamiento (hasta unos minutos) \
        para reducir el riesgo de latch en GB10. Luego la aplicación esperará a que \
        vuelva a responder y reconectará el túnel. ¿Está seguro de que desea continuar?
        """)
        alert.addButton(withTitle: String(localized: "Reiniciar equipo"))
        alert.addButton(withTitle: String(localized: "Cancelar"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        Task {
            if await model.reboot() {
                model.startConnection()
            } else {
                // Timed out waiting for SSH, or wait was cancelled — still try when the
                // host is reachable again instead of staying "No conectado" forever.
                model.requestRefresh()
            }
        }
    }

    private func preflightAndConfirmProfile(_ profile: InferenceProfile) async {
        let plan: ProfileRuntimePlan
        do {
            plan = try await model.profileRuntimePlan(profile)
        } catch {
            showProfileError(error.localizedDescription)
            return
        }
        guard plan.fits else {
            showProfileError(model.profilePlanFailure(plan))
            return
        }

        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = String(localized: "¿Arrancar \(profile.name)?")
        let current = model.runningProfiles.count
        let currentMessage = current == 0
            ? String(localized: "No hay perfiles cargados.")
            : String(localized: "Los \(current) perfil(es) cargados seguirán funcionando.")
        let defaultMessage = profile.isReadOnly
            ? ""
            : String(localized: "Este perfil será el predeterminado para el próximo arranque. ")
        alert.informativeText = String(localized: """
        \(currentMessage)

        Memoria adicional: \(formatGB(plan.incrementalMB))
        Memoria total prevista: \(formatGB(plan.requiredMB)) de \(formatGB(plan.capacityMB))
        Reserva del sistema: \(formatGB(plan.reserveMB))
        Modelos compartidos: \(plan.sharedModels)

        \(defaultMessage)La aplicación \
        mostrará y supervisará la descarga y la carga, que pueden tardar más de 15 minutos. \
        ¿Está seguro de que desea continuar?
        """)
        alert.addButton(withTitle: String(localized: "Arrancar perfil"))
        alert.addButton(withTitle: String(localized: "Cancelar"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        await model.activateAndStart(profile)
    }

    private func showProfileError(_ message: String) {
        model.lastError = message
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = String(localized: "No se puede arrancar el perfil")
        alert.informativeText = message
        alert.addButton(withTitle: String(localized: "Aceptar"))
        alert.runModal()
    }

    private func formatGB(_ megabytes: Int) -> String {
        String(format: "%.1f GB", Double(megabytes) / 1024)
    }

    private func profileSize(_ profile: InferenceProfile) -> String {
        guard let megabytes = profile.memoryPlan?.requiredMB else { return "—" }
        return formatGB(megabytes)
    }

    private func profileAvailabilitySuffix(_ profile: InferenceProfile) -> String {
        guard let plan = profile.runtimePlan, !plan.fits else { return "" }
        if plan.exceedsLLMLimit {
            return " · " + String(localized: "límite de 2 perfiles o Quick")
        }
        if !plan.aliasConflicts.isEmpty, !plan.portConflicts.isEmpty {
            return " · " + String(localized: "alias y puerto en uso")
        }
        if !plan.aliasConflicts.isEmpty {
            return " · " + String(localized: "alias en uso")
        }
        if let port = plan.portConflicts.first {
            return " · " + String(localized: "puerto \(String(port)) ocupado")
        }
        if plan.requiredMB > plan.capacityMB {
            return " · " + String(localized: "total \(formatGB(plan.requiredMB)) > \(formatGB(plan.capacityMB))")
        }
        if plan.incrementalMB + plan.reserveMB > plan.availableMB {
            return " · "
                + String(localized: "necesita \(formatGB(plan.incrementalMB)) + \(formatGB(plan.reserveMB)) reserva")
        }
        return " · " + String(localized: "no disponible")
    }

    private func formatBytes(_ bytes: Int64) -> String {
        String(format: "%.1f GB", Double(bytes) / 1_073_741_824)
    }

}
