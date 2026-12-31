import Foundation

struct OverviewResponse: Decodable {
    let metrics: Metrics
    let host: HostInformation
    let services: [String: Bool]
    let benchmarkSuite: BenchmarkSuiteStatus?
    let webApps: [WebApp]?
    let dashboardPasswordClaimed: Bool?
    let language: String?
    let memory: MemoryBreakdown?
    /// The Spark answered with its last snapshot because building a new one took too long.
    let degraded: Bool

    enum CodingKeys: String, CodingKey {
        case metrics, host, services, language, memory, degraded
        case benchmarkSuite = "benchmark_suite"
        case webApps = "web_apps"
        case dashboardPasswordClaimed = "dashboard_password_claimed"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        metrics = try values.decode(Metrics.self, forKey: .metrics)
        host = try values.decode(HostInformation.self, forKey: .host)
        services = try values.decode([String: Bool].self, forKey: .services)
        benchmarkSuite = try values.decodeIfPresent(BenchmarkSuiteStatus.self, forKey: .benchmarkSuite)
        webApps = try values.decodeIfPresent([WebApp].self, forKey: .webApps)
        dashboardPasswordClaimed = try values.decodeIfPresent(Bool.self, forKey: .dashboardPasswordClaimed)
        language = try values.decodeIfPresent(String.self, forKey: .language)
        // An empty `{}` (no /proc/meminfo) or an older backend must not break the whole overview.
        memory = try? values.decodeIfPresent(MemoryBreakdown.self, forKey: .memory)
        degraded = (try? values.decodeIfPresent(Bool.self, forKey: .degraded)) ?? false
    }
}

/// Where the unified memory goes, as measured by the Spark (`/api/overview` → `memory`).
struct MemoryBreakdown: Decodable {
    let total: Int64
    let free: Int64
    let available: Int64
    let runtimes: [MemoryRuntime]
    let cacheBytes: Int64
    let systemBytes: Int64
    let driverBytes: Int64

    enum CodingKeys: String, CodingKey {
        case total, free, available, runtimes
        case cacheBytes = "cache_bytes"
        case systemBytes = "system_bytes"
        case driverBytes = "driver_bytes"
    }
}

struct MemoryRuntime: Decodable {
    let kind: String
    let name: String
    let managed: Bool
    let models: [String]
    let bytes: Int64

    enum CodingKeys: String, CodingKey {
        case kind, name, managed, models, bytes
    }

    init(kind: String, name: String, managed: Bool = true, models: [String] = [], bytes: Int64) {
        self.kind = kind
        self.name = name
        self.managed = managed
        self.models = models
        self.bytes = bytes
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        kind = try values.decode(String.self, forKey: .kind)
        name = (try? values.decodeIfPresent(String.self, forKey: .name)) ?? kind
        managed = (try? values.decodeIfPresent(Bool.self, forKey: .managed)) ?? true
        models = (try? values.decodeIfPresent([String].self, forKey: .models)) ?? []
        bytes = try values.decode(Int64.self, forKey: .bytes)
    }
}

struct WebApp: Decodable, Identifiable {
    let name: String
    let alias: String
    let port: Int
    let state: String
    let reachable: Bool?

    var id: String { name }

    var isValidPort: Bool { (1024...65535).contains(port) }

    /// The app listens on 127.0.0.1 of the DGX; the tray forwards the same port number on the Mac.
    var localURL: URL? {
        isValidPort ? URL(string: "http://127.0.0.1:\(port)/") : nil
    }

    var forwardSpecification: String {
        "127.0.0.1:\(port):127.0.0.1:\(port)"
    }
}

struct BenchmarkSuiteStatus: Decodable {
    let id: String
    let status: String
    let totalModels: Int
    let completedModels: Int
    let currentTarget: String
    let progress: Double
    let message: String

    enum CodingKeys: String, CodingKey {
        case id, status, progress, message
        case totalModels = "total_models"
        case completedModels = "completed_models"
        case currentTarget = "current_target"
    }

    var isActive: Bool {
        ["queued", "running", "restoring"].contains(status)
    }
}

struct Metrics: Decodable {
    let memoryPercent: Double
    let memoryUsed: Int64
    let memoryTotal: Int64
    let memoryAvailable: Int64?
    let gpuUtilization: Double?
    let gpuMemoryUsed: Int64?
    let gpuMemoryTotal: Int64?
    let gpuTemperature: Double?
    let cpuPercent: Double?
    /// Use of the Spark's root disk.
    let diskPercent: Double?
    /// Share of the last 10 s in which every task waited for memory (`/proc/pressure/memory`).
    let memoryPressureFull: Double?

    enum CodingKeys: String, CodingKey {
        case memoryPercent = "memory_percent"
        case memoryUsed = "memory_used"
        case memoryTotal = "memory_total"
        case memoryAvailable = "memory_available"
        case gpuUtilization = "gpu_utilization"
        case gpuMemoryUsed = "gpu_memory_used"
        case gpuMemoryTotal = "gpu_memory_total"
        case gpuTemperature = "gpu_temperature"
        case cpuPercent = "cpu_percent"
        case diskPercent = "disk_percent"
        case memoryPressureFull = "memory_psi_full_avg10"
    }

    /// Same threshold as the Spark's memory watchdog.
    var memorySaturated: Bool { (memoryPressureFull ?? 0) >= 40 }

    var gpuMemoryPercent: Double? {
        guard let used = gpuMemoryUsed, let total = gpuMemoryTotal, total > 0 else { return nil }
        return Double(used) / Double(total) * 100
    }

    var freeMemory: Int64 {
        memoryAvailable ?? max(0, memoryTotal - memoryUsed)
    }
}

struct HostInformation: Decodable {
    let hostname: String
    let deviceModel: String?
    let deviceVariant: String?
    let instance: InstanceIdentity?

    enum CodingKeys: String, CodingKey {
        case hostname, instance
        case deviceModel = "device_model"
        case deviceVariant = "device_variant"
    }
}

struct InstanceIdentity: Decodable {
    let alias: String?
    let displayName: String?
    let avatar: String?
    let glyph: String?
    let accent: String?
    let accentStrong: String?
    let avatarName: String?

    enum CodingKeys: String, CodingKey {
        case alias, avatar, glyph, accent
        case displayName = "display_name"
        case accentStrong = "accent_strong"
        case avatarName = "avatar_name"
    }
}

struct ProfilesResponse: Decodable {
    let profiles: [InferenceProfile]
    let runtime: ProfileRuntime
}

struct InferenceProfile: Decodable, Identifiable {
    let id: String
    let name: String
    let engine: String
    let modelRef: String
    let active: Int
    let memoryPlan: ProfileMemoryPlan?
    let runtimePlan: ProfileRuntimePlan?
    let readOnly: Bool?
    let modelLabels: [String]?
    let models: [ProfileModelSummary]?
    let downloaded: Bool?
    let task: String?

    var isReadOnly: Bool { readOnly ?? managedProfileIDs.contains(id) }

    enum CodingKeys: String, CodingKey {
        case id, name, engine, active, models, downloaded, task
        case modelRef = "model_ref"
        case memoryPlan = "memory_plan"
        case runtimePlan = "runtime_plan"
        case readOnly = "read_only"
        case modelLabels = "model_labels"
    }
}

struct ProfileModelSummary: Decodable, Identifiable {
    let id: String
    let name: String
    let engine: String
    let modelRef: String
    let task: String
    let enabled: Bool

    enum CodingKeys: String, CodingKey {
        case id, name, engine, task, enabled
        case modelRef = "model_ref"
    }

    init(id: String, name: String, engine: String = "llama.cpp", modelRef: String = "", task: String = "chat", enabled: Bool = true) {
        self.id = id
        self.name = name
        self.engine = engine
        self.modelRef = modelRef
        self.task = task
        self.enabled = enabled
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        name = (try? values.decodeIfPresent(String.self, forKey: .name)) ?? ""
        engine = (try? values.decodeIfPresent(String.self, forKey: .engine)) ?? ""
        modelRef = (try? values.decodeIfPresent(String.self, forKey: .modelRef)) ?? ""
        id = (try? values.decodeIfPresent(String.self, forKey: .id)) ?? (modelRef.isEmpty ? name : modelRef)
        task = (try? values.decodeIfPresent(String.self, forKey: .task)) ?? "chat"
        enabled = (try? values.decodeIfPresent(Bool.self, forKey: .enabled)) ?? true
    }

    var quickSource: String { engine == "ollama" ? "ollama" : "huggingface" }

    /// Same short form as the dashboard: repository name without owner or GGUF suffix.
    var label: String {
        let last = modelRef.split(separator: "/").last.map(String.init) ?? modelRef
        let trimmed = last.replacingOccurrences(
            of: #"[-_.]gguf$"#, with: "", options: [.regularExpression, .caseInsensitive]
        )
        return trimmed.isEmpty ? name : trimmed
    }
}

/// Default and Quick are managed from the Models view and do not count towards the two-profile limit.
let managedProfileIDs: Set<String> = ["mydgx-default", "mydgx-quick"]

func userProfileCount(_ profileIDs: [String]) -> Int {
    profileIDs.filter { !managedProfileIDs.contains($0) }.count
}

struct ProfileMemoryPlan: Decodable {
    let requiredMB: Int

    enum CodingKeys: String, CodingKey {
        case requiredMB = "required_mb"
    }
}

struct ProfileRuntime: Decodable {
    let running: Bool
    let profileID: String?
    let profileIDs: [String]
    let runningModels: Int
    let llmSlots: Int?
    let maxLLMSlots: Int?

    enum CodingKeys: String, CodingKey {
        case running
        case profileID = "profile_id"
        case profileIDs = "profile_ids"
        case runningModels = "running_models"
        case llmSlots = "llm_slots"
        case maxLLMSlots = "max_llm_slots"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        running = try values.decode(Bool.self, forKey: .running)
        profileID = try values.decodeIfPresent(String.self, forKey: .profileID)
        profileIDs = try values.decodeIfPresent([String].self, forKey: .profileIDs)
            ?? profileID.map { [$0] }
            ?? []
        runningModels = try values.decodeIfPresent(Int.self, forKey: .runningModels)
            ?? (running ? 1 : 0)
        llmSlots = try values.decodeIfPresent(Int.self, forKey: .llmSlots)
        maxLLMSlots = try values.decodeIfPresent(Int.self, forKey: .maxLLMSlots)
    }
}

struct ProfileRuntimePlan: Decodable {
    let profileIDs: [String]
    let uniqueModels: Int
    let sharedModels: Int
    let requiredMB: Int
    let incrementalMB: Int
    let reserveMB: Int
    let capacityMB: Int
    let availableMB: Int
    let aliasConflicts: [String]
    let portConflicts: [Int]
    let llmSlots: Int?
    let maxLLMSlots: Int?
    let fits: Bool
    let unloadHint: UnloadHint?

    /// Older backends do not report slots and only counted user profiles.
    var exceedsLLMLimit: Bool {
        if let llmSlots, let maxLLMSlots {
            return llmSlots > maxLLMSlots
        }
        return userProfileCount(profileIDs) > 2
    }

    enum CodingKeys: String, CodingKey {
        case profileIDs = "profile_ids"
        case uniqueModels = "unique_models"
        case sharedModels = "shared_models"
        case requiredMB = "required_mb"
        case incrementalMB = "incremental_mb"
        case reserveMB = "reserve_mb"
        case capacityMB = "capacity_mb"
        case availableMB = "available_mb"
        case aliasConflicts = "alias_conflicts"
        case portConflicts = "port_conflicts"
        case llmSlots = "llm_slots"
        case maxLLMSlots = "max_llm_slots"
        case fits
        case unloadHint = "unload_hint"
    }
}

/// The smallest running thing whose release makes room for a profile that doesn't fit now.
struct UnloadHint: Decodable, Equatable {
    /// "profile" (id is a profile id) or "runtime" (id is a runtime kind such as "comfyui").
    let kind: String
    let id: String
    let name: String
    let freedMB: Int

    enum CodingKeys: String, CodingKey {
        case kind, id, name
        case freedMB = "freed_mb"
    }
}

struct StopAllModelsResponse: Decodable {
    let stoppedProfiles: [String]
    let releasedOllama: [String]
    let keptProfiles: [String]

    enum CodingKeys: String, CodingKey {
        case stoppedProfiles = "stopped_profiles"
        case releasedOllama = "released_ollama"
        case keptProfiles = "kept_profiles"
    }
}

/// One optional service of `/api/memory-mode` (ComfyUI, Whisper, TTS…).
struct MemoryModeService: Decodable, Equatable {
    let id: String
    let installed: Bool
    let active: Bool
    let bytes: Int64
    let stoppedByMemoryMode: Bool

    enum CodingKeys: String, CodingKey {
        case id, installed, active, bytes
        case stoppedByMemoryMode = "stopped_by_memory_mode"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        id = try values.decode(String.self, forKey: .id)
        installed = (try? values.decodeIfPresent(Bool.self, forKey: .installed)) ?? false
        active = (try? values.decodeIfPresent(Bool.self, forKey: .active)) ?? false
        bytes = (try? values.decodeIfPresent(Int64.self, forKey: .bytes)) ?? 0
        stoppedByMemoryMode = (try? values.decodeIfPresent(Bool.self, forKey: .stoppedByMemoryMode)) ?? false
    }
}

struct MemoryModeStatus: Decodable {
    let services: [MemoryModeService]
}

/// The image or video models ComfyUI can serve (`/api/comfyui/{image,video}-models`).
struct ComfyUIModelsReport: Decodable {
    let enabled: Bool
    let selectedIDs: [String]
    let preloading: Bool
    let releasable: Bool
    /// Main switch off: the kind stays out of memory and refuses renders.
    let paused: Bool
    let models: [ComfyUIModelChoice]

    enum CodingKeys: String, CodingKey {
        case enabled, preloading, releasable, paused, models
        case selectedIDs = "selected_ids"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        enabled = (try? values.decodeIfPresent(Bool.self, forKey: .enabled)) ?? false
        selectedIDs = (try? values.decodeIfPresent([String].self, forKey: .selectedIDs)) ?? []
        preloading = (try? values.decodeIfPresent(Bool.self, forKey: .preloading)) ?? false
        releasable = (try? values.decodeIfPresent(Bool.self, forKey: .releasable)) ?? false
        paused = (try? values.decodeIfPresent(Bool.self, forKey: .paused)) ?? false
        models = (try? values.decodeIfPresent([ComfyUIModelChoice].self, forKey: .models)) ?? []
    }
}

struct ComfyUIModelChoice: Decodable, Identifiable {
    let id: String
    let name: String
    let installed: Bool
    let inUse: Bool
    let loaded: Bool
    let sizeGB: Double?
    let uncensored: Bool

    enum CodingKeys: String, CodingKey {
        case id, name, installed, loaded, uncensored
        case inUse = "in_use"
        case sizeGB = "size_gb"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        id = try values.decode(String.self, forKey: .id)
        name = (try? values.decodeIfPresent(String.self, forKey: .name)) ?? id
        installed = (try? values.decodeIfPresent(Bool.self, forKey: .installed)) ?? false
        inUse = (try? values.decodeIfPresent(Bool.self, forKey: .inUse)) ?? false
        loaded = (try? values.decodeIfPresent(Bool.self, forKey: .loaded)) ?? false
        sizeGB = try? values.decodeIfPresent(Double.self, forKey: .sizeGB)
        uncensored = (try? values.decodeIfPresent(Bool.self, forKey: .uncensored)) ?? false
    }
}

struct JobStartResponse: Decodable {
    let jobID: String

    enum CodingKeys: String, CodingKey {
        case jobID = "job_id"
    }
}

struct JobStatus: Decodable {
    let id: String
    let kind: String
    let target: String
    let status: String
    let progress: Double
    let message: String
}

struct DeploymentStatus {
    let progress: Double
    let phase: String
    let detail: String
    let error: String?
    let completed: Bool
}
