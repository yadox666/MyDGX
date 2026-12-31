import AppKit
import SwiftUI

@MainActor
final class ProfilesPanelState: ObservableObject {
    @Published var search = ""
    @Published var category: ProfileCategory = .all
    @Published private(set) var reports: [ComfyUIKind: ComfyUIModelsReport] = [:]
    @Published private(set) var loadedReports = false
    @Published var expandedKinds: Set<ComfyUIKind> = []
    /// Switches already flipped by the user while the Spark applies the change.
    @Published var pendingToggles: [String: Bool] = [:]
    @Published private(set) var comfyUIService: MemoryModeService?

    func reloadReports(_ model: AppModel) async {
        comfyUIService = await model.comfyUIService()
        for kind in ComfyUIKind.allCases {
            if let report = await model.comfyUIReport(kind) {
                reports[kind] = report
            }
        }
        loadedReports = true
    }

    var comfyUIStopped: Bool {
        comfyUIService?.stoppedByMemoryMode == true
    }

    var comfyUIReleasable: Bool {
        reports.values.contains { $0.releasable }
    }
}

/// "Perfiles y memoria": start, stop and free memory without knowing what a GGUF is.
struct ProfilesManagerView: View {
    @ObservedObject var model: AppModel
    @StateObject private var state = ProfilesPanelState()

    var body: some View {
        ScrollView {
            panel
        }
        .frame(minWidth: 640, minHeight: 520)
        .task {
            await model.refresh()
            while !Task.isCancelled {
                await state.reloadReports(model)
                try? await Task.sleep(nanoseconds: 15_000_000_000)
            }
        }
    }

    private var panel: some View {
        VStack(alignment: .leading, spacing: 16) {
            header
            if !model.canUseAPI {
                disconnectedCard
            } else {
                if let error = model.lastError {
                    errorBanner(error)
                }
                if model.operationInProgress {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("MyDGX está ocupado; puedes cancelar la generación visual sin esperar.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }
                if let pending = model.pendingProfileName {
                    startingCard(pending)
                }
                memoryCard
                runningCard
                availableCard
                mediaCard
            }
        }
        .padding(20)
    }

    // MARK: Header

    private var header: some View {
        HStack(spacing: 12) {
            Image(nsImage: model.menuBarIcon)
                .resizable()
                .scaledToFit()
                .frame(width: 34, height: 34)
            VStack(alignment: .leading, spacing: 2) {
                Text(model.menuBarIdentity)
                    .font(.title2.weight(.semibold))
                Text(model.statusMessage)
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Button {
                Task {
                    await model.refresh()
                    await state.reloadReports(model)
                }
            } label: {
                Label("Actualizar", systemImage: "arrow.clockwise")
            }
            .disabled(model.isRefreshing)
            Button {
                model.openDashboard()
            } label: {
                Label("Dashboard", systemImage: "safari")
            }
            .disabled(!model.canOpenDashboard)
        }
    }

    private var disconnectedCard: some View {
        Card(title: String(localized: "Sin conexión con el equipo"), symbol: "wifi.exclamationmark") {
            Text("Cuando MyDGX vuelva a responder verás aquí los perfiles y la memoria.")
                .foregroundStyle(.secondary)
            Button("Reintentar") {
                Task { await model.refresh() }
            }
        }
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
            Text(message)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button {
                model.clearLastError()
            } label: {
                Image(systemName: "xmark")
            }
            .buttonStyle(.borderless)
            .help(String(localized: "Ocultar"))
        }
        .padding(12)
        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
    }

    private func startingCard(_ name: String) -> some View {
        HStack(spacing: 12) {
            ProgressView()
                .controlSize(.small)
            VStack(alignment: .leading, spacing: 2) {
                Text("Arrancando \(name)")
                    .font(.headline)
                Text(model.machineActivity ?? String(localized: "Preparando perfil…"))
                    .font(.callout)
                    .foregroundStyle(.secondary)
                Text("Puedes cerrar esta ventana: el arranque sigue y te avisaremos al terminar.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
        }
        .padding(14)
        .background(Color.accentColor.opacity(0.1), in: RoundedRectangle(cornerRadius: 12))
    }

    // MARK: Memory

    private var memoryCard: some View {
        Card(title: String(localized: "Memoria"), symbol: "memorychip") {
            if let memory = model.overview?.memory, memory.total > 0 {
                let segments = MemoryMap.segments(memory)
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("\(formatMemory(bytes: memory.available)) disponibles")
                        .font(.title3.weight(.semibold))
                    Text("de \(formatMemory(bytes: memory.total))")
                        .foregroundStyle(.secondary)
                    Spacer()
                }
                MemoryBar(segments: segments, total: memory.total)
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 200), alignment: .leading)], alignment: .leading, spacing: 6) {
                    ForEach(segments) { segment in
                        HStack(spacing: 6) {
                            Circle()
                                .fill(MemoryBar.color(segment.kind))
                                .overlay(Circle().stroke(Color.secondary.opacity(0.4), lineWidth: segment.kind == .free ? 1 : 0))
                                .frame(width: 9, height: 9)
                            Text(segment.label)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Text(formatMemory(bytes: segment.bytes))
                                .foregroundStyle(.secondary)
                                .monospacedDigit()
                        }
                        .font(.caption)
                        .help(segment.label)
                    }
                }
                Text("«Disponible» incluye la caché: el sistema la devuelve sola cuando un modelo necesita sitio.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else if let metrics = model.overview?.metrics {
                Text("\(Int(metrics.memoryPercent.rounded()))% en uso")
                    .font(.title3.weight(.semibold))
                ProgressView(value: min(max(metrics.memoryPercent / 100, 0), 1))
            }
            Divider()
            HStack(spacing: 10) {
                Button {
                    confirmCancelVisualGeneration()
                } label: {
                    Label("Cancelar generación…", systemImage: "xmark.circle")
                }
                .disabled(!model.canUseAPI)
                .help(String(localized: "Interrumpe el clip o la imagen que ComfyUI está generando ahora."))
                Button {
                    confirmStopAll()
                } label: {
                    Label("Parar todos los modelos…", systemImage: "stop.circle")
                }
                .disabled(!model.canManageProfiles)
                .help(String(localized: "Libera memoria sin tocar el modelo del chat ni el perfil Default."))
                Button {
                    confirmReleaseComfyUI()
                } label: {
                    Label("Vaciar imagen y vídeo…", systemImage: "photo.stack")
                }
                .disabled(!model.canManageProfiles || !state.comfyUIReleasable || state.comfyUIStopped)
                .help(String(localized: "Descarga de la memoria los modelos de imagen y vídeo hasta la próxima generación."))
                if let service = state.comfyUIService, service.installed {
                    if service.stoppedByMemoryMode {
                        Button {
                            Task {
                                await model.setComfyUIRunning(true)
                                await state.reloadReports(model)
                            }
                        } label: {
                            Label("Reanudar ComfyUI", systemImage: "play.circle")
                        }
                        .disabled(!model.canManageProfiles)
                        .help(String(localized: "Vuelve a arrancar ComfyUI: la imagen y el vídeo del chat vuelven a funcionar."))
                    } else if service.active {
                        Button {
                            confirmStopComfyUI(service)
                        } label: {
                            Label("Detener ComfyUI…", systemImage: "power")
                        }
                        .disabled(!model.canManageProfiles)
                        .help(String(localized: "Para ComfyUI del todo y libera toda su memoria hasta que lo reanudes."))
                    }
                }
                Spacer()
            }
        }
    }

    // MARK: Running

    private var quickModels: [ProfileModelSummary] {
        model.runningProfiles.first(where: { $0.id == "mydgx-quick" })?.models ?? []
    }

    private var runningCard: some View {
        let running = model.runningProfiles.filter { $0.id != "mydgx-quick" }
        return Card(
            title: String(localized: "En marcha"),
            symbol: "play.circle",
            trailing: AnyView(
                Pill(
                    text: String(localized: "\(model.llmSlotsUsed) de \(model.llmSlotLimit) huecos"),
                    color: model.llmSlotsUsed >= model.llmSlotLimit ? .orange : .secondary
                )
                .help(String(localized: "Perfiles y modelos rápidos que pueden estar cargados a la vez."))
            )
        ) {
            if running.isEmpty && quickModels.isEmpty {
                Text("No hay ningún perfil en marcha. Arranca uno de la lista «Disponibles».")
                    .foregroundStyle(.secondary)
            }
            ForEach(running) { profile in
                ProfileRow(profile: profile) {
                    if profile.active == 1 && !profile.isReadOnly {
                        Pill(text: String(localized: "Arranca con el equipo"), color: .accentColor)
                    }
                    if profile.isReadOnly {
                        Pill(text: String(localized: "Del sistema"), color: .secondary)
                    }
                } status: {
                    StatusLine(text: String(localized: "Funcionando"), color: .green, symbol: "checkmark.circle.fill")
                } action: {
                    Button(role: .destructive) {
                        confirmStop(profile)
                    } label: {
                        Text("Detener")
                    }
                    .disabled(!model.canManageProfiles)
                }
            }
            ForEach(quickModels) { quick in
                HStack(spacing: 12) {
                    CategoryTile(category: .chat)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(quick.label)
                            .font(.headline)
                        Text("Modelo rápido, encendido desde la página Modelos")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(role: .destructive) {
                        confirmStopQuick(quick)
                    } label: {
                        Text("Apagar")
                    }
                    .disabled(!model.canManageProfiles)
                }
            }
        }
    }

    // MARK: Available

    private var stoppedProfiles: [InferenceProfile] {
        model.profiles.filter { $0.id != "mydgx-quick" && !model.isProfileRunning($0) }
    }

    private var visibleCategories: [ProfileCategory] {
        let present = stoppedProfiles.reduce(into: Set<ProfileCategory>()) { $0.formUnion(ProfileCategory.categories(of: $1)) }
        return ProfileCategory.allCases.filter { $0 == .all || present.contains($0) }
    }

    private var filteredProfiles: [InferenceProfile] {
        let query = state.search.trimmingCharacters(in: .whitespaces).lowercased()
        let runtime = model.runtime
        let matching = stoppedProfiles.filter { profile in
            guard state.category.matches(profile) else { return false }
            if query.isEmpty || profile.name.lowercased().contains(query) { return true }
            return (profile.modelLabels ?? []).contains { $0.lowercased().contains(query) }
        }
        let ranks = Dictionary(uniqueKeysWithValues: matching.map { profile in
            (profile.id, ProfileAvailability.of(profile, runtime: runtime).sortRank)
        })
        return matching.sorted { left, right in
            let leftRank = ranks[left.id] ?? 0
            let rightRank = ranks[right.id] ?? 0
            if leftRank != rightRank { return leftRank < rightRank }
            return left.name.localizedStandardCompare(right.name) == .orderedAscending
        }
    }

    private var availableCard: some View {
        Card(title: String(localized: "Disponibles"), symbol: "square.stack.3d.up") {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .foregroundStyle(.secondary)
                TextField(String(localized: "Buscar por nombre o modelo"), text: $state.search)
                    .textFieldStyle(.roundedBorder)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(visibleCategories) { category in
                        CategoryChip(category: category, selected: state.category == category) {
                            state.category = category
                        }
                    }
                }
            }
            if stoppedProfiles.isEmpty {
                Text("Todos tus perfiles están en marcha.")
                    .foregroundStyle(.secondary)
            } else if filteredProfiles.isEmpty {
                Text("Ningún perfil coincide con la búsqueda.")
                    .foregroundStyle(.secondary)
            }
            ForEach(filteredProfiles) { profile in
                let availability = ProfileAvailability.of(profile, runtime: model.runtime)
                ProfileRow(profile: profile) {
                    if profile.active == 1 && !profile.isReadOnly {
                        Pill(text: String(localized: "Arranca con el equipo"), color: .accentColor)
                    }
                } status: {
                    availabilityLine(profile, availability)
                } action: {
                    availabilityButton(profile, availability)
                }
            }
        }
    }

    @ViewBuilder
    private func availabilityLine(_ profile: InferenceProfile, _ availability: ProfileAvailability) -> some View {
        switch availability {
        case .ready(let needsDownload):
            if needsDownload {
                StatusLine(text: String(localized: "Se descargará al arrancar (puede tardar)"), color: .blue, symbol: "arrow.down.circle")
            } else {
                StatusLine(text: String(localized: "Listo para arrancar"), color: .green, symbol: "circle.fill")
            }
        case .slotsFull(let used, let limit):
            StatusLine(text: String(localized: "Ya hay \(used) de \(limit) en marcha: detén uno primero"), color: .orange, symbol: "exclamationmark.circle")
        case .needsRoom(let hint, _):
            StatusLine(
                text: String(localized: "Falta memoria: cabe si detienes \(hint.name) (≈ \(formatMemory(megabytes: hint.freedMB)))"),
                color: .orange,
                symbol: "memorychip"
            )
        case .blocked:
            StatusLine(text: ProfileAvailability.blockedReason(profile), color: .red, symbol: "xmark.octagon")
        }
    }

    @ViewBuilder
    private func availabilityButton(_ profile: InferenceProfile, _ availability: ProfileAvailability) -> some View {
        switch availability {
        case .ready(let needsDownload):
            Button {
                confirmStart(profile, needsDownload: needsDownload)
            } label: {
                Text("Arrancar")
            }
            .buttonStyle(.borderedProminent)
            .disabled(!model.canManageProfiles)
        case .needsRoom(let hint, true):
            Button {
                confirmMakeRoom(profile, hint: hint)
            } label: {
                Text("Hacer sitio y arrancar…")
            }
            .buttonStyle(.borderedProminent)
            .tint(.orange)
            .disabled(!model.canManageProfiles)
        default:
            Button("Arrancar") {}
                .disabled(true)
        }
    }

    // MARK: Image and video

    private var mediaCard: some View {
        Card(title: String(localized: "Imagen y vídeo"), symbol: "wand.and.stars") {
            Text("Modelos que el chat (Open WebUI) usa para crear imágenes y vídeos. Se cargan en memoria al generar y puedes vaciarlos cuando necesites sitio.")
                .font(.callout)
                .foregroundStyle(.secondary)
            if state.comfyUIStopped {
                Label("ComfyUI está detenido para liberar memoria. Pulsa «Reanudar ComfyUI» en Memoria para volver a generar.", systemImage: "pause.circle")
                    .font(.callout)
                    .foregroundStyle(.orange)
            }
            ForEach(ComfyUIKind.allCases) { kind in
                mediaSection(kind)
            }
            Text("Cambiar la selección vacía la memoria de imagen y vídeo; el modelo nuevo se carga solo.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private func mediaSection(_ kind: ComfyUIKind) -> some View {
        let title = kind == .image ? String(localized: "Imagen") : String(localized: "Vídeo")
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label(title, systemImage: kind == .image ? "photo" : "film")
                    .font(.headline)
                if state.reports[kind]?.preloading == true {
                    Pill(text: String(localized: "Cargando…"), color: .blue)
                }
                Spacer()
                if let report = state.reports[kind], report.enabled {
                    powerSwitch(kind, title: title, report: report)
                }
            }
            if let report = state.reports[kind], report.paused {
                Text("Apagado: no ocupa memoria y el chat no puede generar hasta que lo enciendas.")
                    .font(.callout)
                    .foregroundStyle(.orange)
            } else if let report = state.reports[kind] {
                let installed = report.models.filter(\.installed)
                let selected = installed.filter { report.selectedIDs.contains($0.id) || $0.inUse }
                if !report.enabled {
                    Text("ComfyUI no está instalado. Puedes instalarlo desde el Dashboard.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                } else if installed.isEmpty {
                    Text("Todavía no hay modelos descargados. Descárgalos desde el Dashboard.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                let expanded = state.expandedKinds.contains(kind)
                let shown = expanded ? installed : installed.filter { selected.map(\.id).contains($0.id) || $0.loaded }
                ForEach(shown) { choice in
                    let isSelected = report.selectedIDs.contains(choice.id) || choice.inUse
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(choice.name)
                                if choice.loaded {
                                    Pill(text: String(localized: "En memoria"), color: .green)
                                }
                            }
                            if let size = choice.sizeGB, size > 0 {
                                Text(String(format: "≈ %.1f GB", size))
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            if isSelected && selected.count <= 1 {
                                Text("Es el único en el chat: activa otro antes de quitarlo.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        Spacer()
                        if state.pendingToggles[choice.id] != nil {
                            ProgressView().controlSize(.small)
                        }
                        Toggle(isOn: Binding(
                            get: { state.pendingToggles[choice.id] ?? isSelected },
                            set: { enabled in
                                guard state.pendingToggles.isEmpty else { return }
                                state.pendingToggles[choice.id] = enabled
                                Task {
                                    await model.setComfyUIModel(kind, choice: choice, enabled: enabled)
                                    await state.reloadReports(model)
                                    state.pendingToggles[choice.id] = nil
                                }
                            }
                        )) {
                            Text("En el chat")
                        }
                        .toggleStyle(.switch)
                        .controlSize(.small)
                        .disabled(!model.canManageProfiles || !state.pendingToggles.isEmpty || (isSelected && selected.count <= 1))
                        .help(isSelected && selected.count <= 1
                            ? String(localized: "Debe quedar al menos un modelo en el chat.")
                            : String(localized: "Muestra u oculta este modelo en el selector de Open WebUI."))
                    }
                    .padding(.vertical, 2)
                }
                if installed.count > shown.count || expanded {
                    Button {
                        if expanded {
                            state.expandedKinds.remove(kind)
                        } else {
                            state.expandedKinds.insert(kind)
                        }
                    } label: {
                        Label(
                            expanded
                                ? String(localized: "Mostrar solo los que están en el chat")
                                : String(localized: "Mostrar los \(installed.count) modelos descargados"),
                            systemImage: expanded ? "chevron.up" : "chevron.down"
                        )
                        .font(.callout)
                    }
                    .buttonStyle(.borderless)
                }
                let pendingDownloads = report.models.count - installed.count
                if report.enabled && pendingDownloads > 0 {
                    Button {
                        model.openDashboard()
                    } label: {
                        Text("\(pendingDownloads) modelo(s) más para descargar en el Dashboard")
                            .font(.caption)
                    }
                    .buttonStyle(.link)
                }
            } else {
                Text(state.loadedReports ? String(localized: "No disponible") : String(localized: "Cargando…"))
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(10)
        .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
    }

    @ViewBuilder
    private func powerSwitch(_ kind: ComfyUIKind, title: String, report: ComfyUIModelsReport) -> some View {
        let key = "power.\(kind.rawValue)"
        if let target = state.pendingToggles[key] {
            ProgressView().controlSize(.small)
            Text(target ? String(localized: "Encendiendo…") : String(localized: "Liberando memoria…"))
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        Toggle(title, isOn: Binding(
            get: { state.pendingToggles[key] ?? !report.paused },
            set: { enabled in
                guard state.pendingToggles.isEmpty else { return }
                state.pendingToggles[key] = enabled
                Task {
                    await model.setComfyUIPower(kind, enabled: enabled)
                    await state.reloadReports(model)
                    state.pendingToggles[key] = nil
                    await model.refresh()
                }
            }
        ))
        .labelsHidden()
        .toggleStyle(.switch)
        .disabled(!model.canUseAPI || !state.pendingToggles.isEmpty)
        .help(String(localized: "Al apagarlo se detiene lo que esté generando, se libera su memoria y no se vuelve a cargar hasta que lo enciendas."))
    }

    // MARK: Confirmations

    private func confirm(_ title: String, _ message: String, button: String, destructive: Bool = false) -> Bool {
        let alert = NSAlert()
        alert.alertStyle = destructive ? .warning : .informational
        alert.messageText = title
        alert.informativeText = message
        let primary = alert.addButton(withTitle: button)
        primary.hasDestructiveAction = destructive
        alert.addButton(withTitle: String(localized: "Cancelar"))
        return alert.runModal() == .alertFirstButtonReturn
    }

    private func confirmStart(_ profile: InferenceProfile, needsDownload: Bool) {
        let extra = profile.runtimePlan?.incrementalMB ?? profile.memoryPlan?.requiredMB
        var parts = [
            extra.map { String(localized: "Usará unos \(formatMemory(megabytes: $0)) más de memoria. Lo que ya está en marcha seguirá funcionando.") }
                ?? String(localized: "Lo que ya está en marcha seguirá funcionando.")
        ]
        if needsDownload {
            parts.append(String(localized: "Antes hay que descargar sus modelos; puede tardar bastante según tu conexión."))
        }
        if !profile.isReadOnly {
            parts.append(String(localized: "También arrancará solo la próxima vez que se encienda el equipo."))
        }
        guard confirm(
            String(localized: "¿Arrancar \(profile.name)?"),
            parts.joined(separator: "\n\n"),
            button: String(localized: "Arrancar")
        ) else { return }
        Task { await model.activateAndStart(profile) }
    }

    private func confirmMakeRoom(_ profile: InferenceProfile, hint: UnloadHint) {
        guard confirm(
            String(localized: "¿Detener \(hint.name) para arrancar \(profile.name)?"),
            String(localized: "\(hint.name) dejará de estar disponible y se liberarán unos \(formatMemory(megabytes: hint.freedMB)). Después arrancará \(profile.name)."),
            button: String(localized: "Detener y arrancar"),
            destructive: true
        ) else { return }
        Task { await model.makeRoomAndStart(profile, freeing: hint) }
    }

    private func confirmStop(_ profile: InferenceProfile) {
        guard confirm(
            String(localized: "¿Detener \(profile.name)?"),
            String(localized: "Dejará de estar disponible en el chat y liberará su memoria. Podrás volver a arrancarlo cuando quieras."),
            button: String(localized: "Detener"),
            destructive: true
        ) else { return }
        Task { await model.stopProfile(profile) }
    }

    private func confirmStopQuick(_ quick: ProfileModelSummary) {
        guard confirm(
            String(localized: "¿Apagar \(quick.label)?"),
            String(localized: "Se quitará del perfil Quick y liberará su memoria."),
            button: String(localized: "Apagar"),
            destructive: true
        ) else { return }
        Task { await model.stopQuickModel(quick) }
    }

    private func confirmStopAll() {
        guard confirm(
            String(localized: "¿Parar todos los modelos?"),
            String(localized: "Se detendrán los perfiles y modelos en marcha para liberar memoria. El modelo del chat y el perfil Default se mantienen, y los servicios (Open WebUI, ComfyUI…) siguen funcionando."),
            button: String(localized: "Parar modelos"),
            destructive: true
        ) else { return }
        Task { await model.stopAllModels() }
    }

    private func confirmCancelVisualGeneration() {
        guard confirm(
            String(localized: "¿Cancelar la generación en curso?"),
            String(localized: "ComfyUI dejará el clip o la imagen actual. Si no responde, prueba de nuevo o vacía la memoria de imagen y vídeo."),
            button: String(localized: "Cancelar generación"),
            destructive: true
        ) else { return }
        Task {
            await model.cancelVisualGeneration()
            await state.reloadReports(model)
        }
    }

    private func confirmReleaseComfyUI() {
        guard confirm(
            String(localized: "¿Vaciar la memoria de imagen y vídeo?"),
            String(localized: "ComfyUI sacará sus modelos de la memoria. La próxima imagen o vídeo tardará un poco más en empezar."),
            button: String(localized: "Vaciar")
        ) else { return }
            Task {
            await model.releaseComfyUI()
            await state.reloadReports(model)
        }
    }

    private func confirmStopComfyUI(_ service: MemoryModeService) {
        guard confirm(
            String(localized: "¿Detener ComfyUI?"),
            String(localized: "Se liberarán unos \(formatMemory(bytes: service.bytes)). La imagen y el vídeo del chat no funcionarán hasta que pulses «Reanudar ComfyUI». Sigue detenido aunque MyDGX se reinicie."),
            button: String(localized: "Detener"),
            destructive: true
        ) else { return }
        Task {
            await model.setComfyUIRunning(false)
            await state.reloadReports(model)
        }
    }
}

// MARK: - Building blocks

private struct Card<Content: View>: View {
    let title: String
    let symbol: String
    var trailing: AnyView?
    @ViewBuilder let content: Content

    init(title: String, symbol: String, trailing: AnyView? = nil, @ViewBuilder content: () -> Content) {
        self.title = title
        self.symbol = symbol
        self.trailing = trailing
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(title, systemImage: symbol)
                    .font(.title3.weight(.semibold))
                Spacer()
                trailing
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color(nsColor: .separatorColor), lineWidth: 0.5))
    }
}

private struct Pill: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.caption.weight(.medium))
            .padding(.horizontal, 8)
            .padding(.vertical, 2)
            .foregroundStyle(color)
            .background(color.opacity(0.14), in: Capsule())
    }
}

private struct StatusLine: View {
    let text: String
    let color: Color
    let symbol: String

    var body: some View {
        Label {
            Text(text)
                .fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: symbol)
                .foregroundStyle(color)
        }
        .font(.caption)
    }
}

extension ProfileCategory {
    var tint: Color {
        switch self {
        case .all: return .secondary
        case .chat: return .blue
        case .vision: return .teal
        case .image: return .pink
        case .video: return .purple
        case .voice: return .orange
        case .tools: return .gray
        }
    }
}

private struct CategoryTile: View {
    let category: ProfileCategory

    var body: some View {
        Image(systemName: category.symbol)
            .font(.system(size: 16, weight: .semibold))
            .foregroundStyle(.white)
            .frame(width: 36, height: 36)
            .background(category.tint.gradient, in: RoundedRectangle(cornerRadius: 9))
    }
}

private struct CategoryChip: View {
    let category: ProfileCategory
    let selected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Label(category.title, systemImage: category.symbol)
                .font(.callout)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .foregroundStyle(selected ? Color.white : Color.primary)
                .background(selected ? category.tint : Color.secondary.opacity(0.12), in: Capsule())
        }
        .buttonStyle(.plain)
    }
}

private struct ProfileRow<Badges: View, Status: View, Action: View>: View {
    let profile: InferenceProfile
    @ViewBuilder let badges: Badges
    @ViewBuilder let status: Status
    @ViewBuilder let action: Action

    init(
        profile: InferenceProfile,
        @ViewBuilder badges: () -> Badges,
        @ViewBuilder status: () -> Status,
        @ViewBuilder action: () -> Action
    ) {
        self.profile = profile
        self.badges = badges()
        self.status = status()
        self.action = action()
    }

    private var subtitle: String {
        let labels = profile.modelLabels ?? (profile.models ?? []).filter(\.enabled).map(\.label)
        return labels.joined(separator: " · ")
    }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            CategoryTile(category: ProfileCategory.primary(of: profile))
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(profile.name)
                        .font(.headline)
                        .lineLimit(1)
                    badges
                }
                if !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .help(subtitle)
                }
                status
            }
            Spacer(minLength: 8)
            if let megabytes = profile.memoryPlan?.requiredMB, megabytes > 0 {
                Text("≈ \(formatMemory(megabytes: megabytes))")
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .help(String(localized: "Memoria aproximada que usa este perfil."))
            }
            action
                .frame(minWidth: 90)
        }
        .padding(.vertical, 4)
    }
}

private struct MemoryBar: View {
    let segments: [MemorySegment]
    let total: Int64

    private static let palette: [Color] = [.blue, .purple, .teal, .indigo, .pink, .mint]

    static func color(_ kind: MemorySegment.Kind) -> Color {
        switch kind {
        case .model(let index): return palette[index % palette.count]
        case .images: return .orange
        case .services: return Color(nsColor: .systemBrown)
        case .system: return Color.gray.opacity(0.75)
        case .cache: return Color.gray.opacity(0.35)
        case .free: return Color.secondary.opacity(0.08)
        }
    }

    var body: some View {
        GeometryReader { proxy in
            HStack(spacing: 1) {
                ForEach(segments) { segment in
                    Rectangle()
                        .fill(Self.color(segment.kind))
                        .frame(width: max(2, proxy.size.width * CGFloat(segment.bytes) / CGFloat(max(total, 1)) - 1))
                        .help("\(segment.label): \(formatMemory(bytes: segment.bytes))")
                }
            }
        }
        .frame(height: 22)
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color(nsColor: .separatorColor), lineWidth: 0.5))
    }
}
