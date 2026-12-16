import Foundation

/// What a profile is for, in words a non-technical user recognises.
enum ProfileCategory: String, CaseIterable, Identifiable {
    case all
    case chat
    case vision
    case image
    case video
    case voice
    case tools

    var id: String { rawValue }

    var title: String {
        switch self {
        case .all: return String(localized: "Todos")
        case .chat: return String(localized: "Chat")
        case .vision: return String(localized: "Visión")
        case .image: return String(localized: "Imagen")
        case .video: return String(localized: "Vídeo")
        case .voice: return String(localized: "Voz")
        case .tools: return String(localized: "Búsqueda y privacidad")
        }
    }

    var symbol: String {
        switch self {
        case .all: return "square.grid.2x2"
        case .chat: return "bubble.left.and.bubble.right"
        case .vision: return "eye"
        case .image: return "photo"
        case .video: return "film"
        case .voice: return "waveform"
        case .tools: return "magnifyingglass"
        }
    }

    static func forTask(_ task: String) -> ProfileCategory {
        switch task {
        case "vision": return .vision
        case "image-generation": return .image
        case "video-generation": return .video
        case "asr", "tts": return .voice
        case "embeddings", "reranking", "redaction": return .tools
        default: return .chat
        }
    }

    /// Every category a profile serves; a chat profile with an image model shows under both.
    static func categories(of profile: InferenceProfile) -> Set<ProfileCategory> {
        let tasks = (profile.models ?? []).filter(\.enabled).map(\.task)
        let found = Set((tasks.isEmpty ? [profile.task ?? "chat"] : tasks).map(forTask))
        return found.isEmpty ? [.chat] : found
    }

    /// The category used for the profile's icon: the most specific thing it does.
    static func primary(of profile: InferenceProfile) -> ProfileCategory {
        let found = categories(of: profile)
        return [.video, .image, .vision, .chat, .voice, .tools].first(where: found.contains) ?? .chat
    }

    func matches(_ profile: InferenceProfile) -> Bool {
        self == .all || Self.categories(of: profile).contains(self)
    }
}

/// Whether a stopped profile can start now, and what to say or offer when it can't.
enum ProfileAvailability: Equatable {
    case ready(needsDownload: Bool)
    case slotsFull(used: Int, limit: Int)
    case needsRoom(UnloadHint, oneClick: Bool)
    case blocked

    static func of(_ profile: InferenceProfile, runtime: ProfileRuntime?) -> ProfileAvailability {
        let needsDownload = profile.downloaded == false
        guard let plan = profile.runtimePlan, !plan.fits else {
            return .ready(needsDownload: needsDownload)
        }
        if plan.exceedsLLMLimit {
            let limit = plan.maxLLMSlots ?? runtime?.maxLLMSlots ?? 2
            return .slotsFull(used: runtime?.llmSlots ?? limit, limit: limit)
        }
        if let hint = plan.unloadHint, plan.aliasConflicts.isEmpty, plan.portConflicts.isEmpty {
            return .needsRoom(hint, oneClick: hint.kind == "profile" || hint.id == "comfyui")
        }
        return .blocked
    }

    /// Startable profiles first, then the ones that need a step from the user.
    var sortRank: Int {
        switch self {
        case .ready(false): return 0
        case .ready(true): return 1
        case .needsRoom(_, true): return 2
        case .needsRoom: return 3
        case .slotsFull: return 4
        case .blocked: return 5
        }
    }

    /// Plain-language reason a profile can't start, without MiB or preflight jargon.
    static func blockedReason(_ profile: InferenceProfile) -> String {
        guard let plan = profile.runtimePlan else { return String(localized: "No disponible ahora") }
        if let port = plan.portConflicts.first {
            return String(localized: "Otro perfil en marcha usa su mismo puerto (\(String(port))). Detén ese perfil primero.")
        }
        if !plan.aliasConflicts.isEmpty {
            return String(localized: "Otro perfil en marcha ya publica un modelo con el mismo nombre. Detén ese perfil primero.")
        }
        if let own = profile.memoryPlan?.requiredMB, own > plan.capacityMB {
            return String(localized: "Es demasiado grande para la memoria de este equipo.")
        }
        let shortMB = max(plan.requiredMB - plan.capacityMB, plan.incrementalMB + plan.reserveMB - plan.availableMB)
        if shortMB > 0 {
            return String(localized: "No cabe con lo que está en marcha: faltan ≈ \(formatMemory(megabytes: shortMB)). Detén algún perfil o pulsa «Parar todos los modelos».")
        }
        return String(localized: "No disponible ahora")
    }
}

/// One slice of the unified-memory bar.
struct MemorySegment: Identifiable, Equatable {
    enum Kind: Equatable {
        case model(Int)
        case images
        case services
        case system
        case cache
        case free
    }

    let id: String
    let label: String
    let bytes: Int64
    let kind: Kind
}

enum MemoryMap {
    /// Individual model slices shown before the rest are folded into "Otros modelos".
    static let maxModelSegments = 6
    /// Idle engines (Ollama with nothing loaded, an empty vLLM) count as services, not as models.
    static let minModelBytes: Int64 = 256 * 1_048_576
    private static let modelKinds: Set<String> = ["llama-server", "vllm", "sglang", "trtllm", "cuda", "ollama"]

    static func segments(_ memory: MemoryBreakdown) -> [MemorySegment] {
        var models: [MemorySegment] = []
        var images: Int64 = 0
        var services: Int64 = 0
        for runtime in memory.runtimes where runtime.bytes > 0 {
            if runtime.kind == "comfyui" {
                images += runtime.bytes
            } else if modelKinds.contains(runtime.kind), runtime.bytes >= minModelBytes {
                let label = runtime.kind == "ollama" ? "Ollama" : runtime.name
                models.append(MemorySegment(id: "model-\(models.count)", label: label, bytes: runtime.bytes, kind: .model(0)))
            } else {
                services += runtime.bytes
            }
        }
        models.sort { $0.bytes > $1.bytes }
        if models.count > maxModelSegments {
            let rest = models[(maxModelSegments - 1)...].reduce(Int64(0)) { $0 + $1.bytes }
            models = Array(models.prefix(maxModelSegments - 1))
            models.append(MemorySegment(id: "model-rest", label: String(localized: "Otros modelos"), bytes: rest, kind: .model(0)))
        }
        var result = models.enumerated().map { index, segment in
            MemorySegment(id: segment.id, label: segment.label, bytes: segment.bytes, kind: .model(index))
        }
        if images > 0 {
            result.append(MemorySegment(id: "images", label: String(localized: "Imagen y vídeo (ComfyUI)"), bytes: images, kind: .images))
        }
        if services > 0 {
            result.append(MemorySegment(id: "services", label: String(localized: "Servicios de MyDGX"), bytes: services, kind: .services))
        }
        let system = memory.systemBytes + memory.driverBytes
        if system > 0 {
            result.append(MemorySegment(id: "system", label: String(localized: "Sistema"), bytes: system, kind: .system))
        }
        if memory.cacheBytes > 0 {
            result.append(MemorySegment(id: "cache", label: String(localized: "Caché (se libera sola)"), bytes: memory.cacheBytes, kind: .cache))
        }
        let used = result.reduce(Int64(0)) { $0 + $1.bytes }
        let free = max(0, memory.total - used)
        if free > 0 {
            result.append(MemorySegment(id: "free", label: String(localized: "Libre"), bytes: free, kind: .free))
        }
        return result
    }
}

func formatMemory(bytes: Int64) -> String {
    String(format: "%.1f GB", Double(bytes) / 1_073_741_824)
}

func formatMemory(megabytes: Int) -> String {
    String(format: "%.1f GB", Double(megabytes) / 1024)
}
