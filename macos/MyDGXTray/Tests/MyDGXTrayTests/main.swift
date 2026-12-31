import Foundation

// Built by scripts/test.sh together with the app sources (without the @main file).

var failures = 0

func expect(_ condition: Bool, _ name: String, line: Int = #line) {
    if condition {
        print("ok    \(name)")
    } else {
        failures += 1
        print("FAIL  \(name) (line \(line))")
    }
}

func profile(host: String, port: Int, hostname: String? = nil) -> ConnectionProfile {
    var profile = ConnectionProfile()
    profile.kind = .lan
    profile.ssh.host = host
    profile.ssh.port = port
    profile.lastKnownHostname = hostname
    return profile
}

expect(SSHFailure.classify("""
@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @
Host key verification failed.
""") == .hostKeyChanged, "changed host key")
expect(SSHFailure.classify("nvidia@192.168.1.200: Permission denied (publickey).") == .keyRejected, "rejected key")
expect(SSHFailure.classify("bind [127.0.0.1]:18088: Address already in use\nCould not request local forwarding.") == .localPortBusy(18088), "busy port from bind")
expect(SSHFailure.classify("channel_setup_fwd_listener_tcpip: cannot listen to port: 13000") == .localPortBusy(13000), "busy port from listener")
expect(SSHFailure.classify("ssh: Could not resolve hostname spark-1a2b.local: nodename nor servname provided") == .hostNotResolved, "unresolved host")
expect(SSHFailure.classify("ssh: connect to host 10.0.0.9 port 22: Connection refused") == .refused, "refused")
expect(SSHFailure.classify("ssh: connect to host 10.0.0.9 port 22: Operation timed out") == .timedOut, "timed out")
expect(SSHFailure.classify("something else") == .unknown, "unknown")

let candidates = ConnectionDoctor.candidates(
    for: profile(host: "192.168.1.200", port: 22, hostname: "spark-2757"),
    bonjour: [.init(host: "192.168.1.77", port: 22)]
)
expect(!candidates.contains(.init(host: "192.168.1.200", port: 22)), "saved address is not a candidate")
expect(candidates.contains(.init(host: "192.168.1.200", port: 65_022)), "tries port 65022")
expect(candidates.contains(.init(host: "192.168.1.200", port: 2222)), "tries port 2222")
expect(candidates.contains(.init(host: "spark-2757.local", port: 22)), "tries the mDNS name")
expect(candidates.last == .init(host: "192.168.1.77", port: 22), "Bonjour hosts come last")
expect(Set(candidates).count == candidates.count, "no duplicates")
expect(!ConnectionDoctor.candidates(for: profile(host: "10.0.0.5", port: 22, hostname: "bad;name"), bonjour: [])
    .contains { $0.host.contains(";") }, "unsafe hostname ignored")

var tunnel = TunnelConfiguration()
expect(tunnel.replaceLocalPort(18088, with: 18089) && tunnel.localAPIPort == 18089, "busy API port moved")
expect(tunnel.localOpenWebUIPort == 13000, "other forwards untouched")
expect(!tunnel.replaceLocalPort(9, with: 10), "unknown port ignored")
expect((try? tunnel.validate()) != nil, "moved tunnel still valid")

let free = ConnectionDoctor.freeLocalPort(after: 40_000, excluding: [40_001, 40_002])
expect(free.map { $0 > 40_002 } == true, "free port skips taken ones")

expect(ConnectionIssue.hostKeyChanged(host: "h", port: 22, trusted: [], offered: "SHA256:x", keys: "").needsUser, "host key waits for the user")
expect(!ConnectionIssue.notFound(host: "h").needsUser, "not found keeps retrying")

var devices = MyDGXConfiguration()
var rented = ConnectionProfile()
rented.alias = "AxForge"
devices.connections.append(rented)
devices.activeConnectionID = rented.id
try? devices.setConnectionEnabled(id: rented.id, enabled: false)
expect(devices.connections.count == 2, "disabling keeps the profile")
expect(!devices.connections[1].isEnabled, "profile marked disabled")
expect(devices.activeConnectionID == devices.connections[0].id, "an enabled profile takes over as active")
expect((try? devices.setActiveConnection(id: rented.id)) == nil, "a disabled profile cannot become active")
let saved = try! JSONEncoder().encode(devices)
let reread = try! JSONDecoder().decode(MyDGXConfiguration.self, from: saved)
expect(!reread.connections[1].isEnabled && reread.connections[0].isEnabled, "disabled flag survives a save")
try? devices.setConnectionEnabled(id: rented.id, enabled: true)
expect(devices.connections[1].disabled == nil, "re-enabling removes the key")
let legacy = #"{"id":"a","alias":"Old","kind":"lan","scheme":"http","apiHost":"127.0.0.1","apiPort":8088,"dashboardPath":"/","apiKeyAccount":"a","caCertificatePath":"","refreshIntervalSeconds":5,"ssh":{},"tunnel":{},"deployment":{"sourcePath":"","remoteDirectory":"MyDGX-Dashboard"}}"#
expect((try? JSONDecoder().decode(ConnectionProfile.self, from: Data(legacy.utf8)))?.isEnabled == true, "profiles saved before the option stay enabled")

expect(SparkSetupWizard.isValidDashboardPassword("Ok!#%&()*+,./:;<=>?@[]^_{|}~-"), "dashboard password accepts visible ASCII")
for rejected in ["short1234", "has space 12345", "quote\"aaaaaaaaaa", "dollar$aaaaaaaaa", "tick`aaaaaaaaaaa", "back\\aaaaaaaaaaa", "ñandú-12345678"] {
    expect(!SparkSetupWizard.isValidDashboardPassword(rejected), "dashboard password rejects \(rejected)")
}
expect(SparkSetupWizard.isValidAPIKey(String(repeating: "aZ0_-", count: 8)), "API key accepts URL-safe characters")
expect(!SparkSetupWizard.isValidAPIKey(String(repeating: "a", count: 31)), "API key needs 32 characters")
expect(!SparkSetupWizard.isValidAPIKey(String(repeating: "ñ", count: 40)), "API key rejects non-ASCII letters")

func decodeProfile(_ json: String) -> InferenceProfile {
    try! JSONDecoder().decode(InferenceProfile.self, from: Data(json.utf8))
}

let plan = #""runtime_plan":{"profile_ids":[],"unique_models":1,"shared_models":0,"required_mb":1,"incremental_mb":20000,"reserve_mb":4000,"available_mb":10000,"capacity_mb":110000,"alias_conflicts":[],"port_conflicts":[],"llm_slots":%d,"max_llm_slots":4,"fits":%@%@}"#
func profileJSON(models: String, slots: Int = 2, fits: Bool = true, hint: String = "", downloaded: Bool = true) -> String {
    let runtime = String(format: plan, slots, fits ? "true" : "false", hint.isEmpty ? "" : ",\"unload_hint\":\(hint)")
    return #"{"id":"p","name":"P","engine":"llama.cpp","active":0,"model_ref":"","downloaded":\#(downloaded),"models":\#(models),\#(runtime)}"#
}
let chatAndImage = decodeProfile(profileJSON(models: #"[{"name":"a","task":"chat"},{"name":"b","task":"image-generation"}]"#))
expect(ProfileCategory.primary(of: chatAndImage) == .image, "image generation wins the icon over chat")
expect(ProfileCategory.chat.matches(chatAndImage) && ProfileCategory.image.matches(chatAndImage), "profile listed under every task it serves")
let disabledVideo = decodeProfile(profileJSON(models: #"[{"name":"a","task":"asr"},{"name":"v","task":"video-generation","enabled":false}]"#))
expect(ProfileCategory.primary(of: disabledVideo) == .voice && !ProfileCategory.video.matches(disabledVideo), "disabled models don't categorise")
expect(ProfileAvailability.of(decodeProfile(profileJSON(models: "[]", downloaded: false)), runtime: nil) == .ready(needsDownload: true), "not downloaded still startable")
expect(ProfileAvailability.of(decodeProfile(profileJSON(models: "[]", slots: 5, fits: false)), runtime: nil) == .slotsFull(used: 4, limit: 4), "slot limit reported")
let profileHint = #"{"kind":"profile","id":"x","name":"X","freed_mb":30000}"#
if case .needsRoom(let hint, let oneClick) = ProfileAvailability.of(decodeProfile(profileJSON(models: "[]", fits: false, hint: profileHint)), runtime: nil) {
    expect(hint.id == "x" && oneClick, "stopping a profile makes room in one click")
} else {
    expect(false, "stopping a profile makes room in one click")
}
let ollamaHint = #"{"kind":"runtime","id":"ollama","name":"Ollama","freed_mb":30000}"#
expect(ProfileAvailability.of(decodeProfile(profileJSON(models: "[]", fits: false, hint: ollamaHint)), runtime: nil)
    == .needsRoom(UnloadHint(kind: "runtime", id: "ollama", name: "Ollama", freedMB: 30000), oneClick: false), "only profiles and ComfyUI are freed from the window")
expect(ProfileAvailability.of(decodeProfile(profileJSON(models: "[]", fits: false)), runtime: nil) == .blocked, "no hint means blocked")

let gib: Int64 = 1_073_741_824
let memory = MemoryBreakdown(
    total: 100 * gib, free: 10 * gib, available: 30 * gib,
    runtimes: (1...8).map { MemoryRuntime(kind: "llama-server", name: "m\($0)", bytes: Int64($0) * gib) }
        + [MemoryRuntime(kind: "comfyui", name: "comfyui", bytes: 5 * gib),
           MemoryRuntime(kind: "open-webui", name: "open-webui", bytes: gib),
           MemoryRuntime(kind: "gateway", name: "gateway", bytes: gib - 1_048_576),
           MemoryRuntime(kind: "ollama", name: "Ollama", bytes: 1_048_576)],
    cacheBytes: 10 * gib, systemBytes: 4 * gib, driverBytes: gib
)
let segments = MemoryMap.segments(memory)
expect(segments.filter { if case .model = $0.kind { return true } else { return false } }.count == MemoryMap.maxModelSegments, "small models folded into one slice")
expect(segments.first?.label == "m8", "largest model first")
expect(segments.first { $0.kind == .services }?.bytes == 2 * gib, "services grouped, idle engines included")
expect(!segments.contains { $0.label == "Ollama" }, "an idle engine gets no model slice")
let portBlocked = decodeProfile(profileJSON(models: "[]", fits: false).replacingOccurrences(of: #""port_conflicts":[]"#, with: #""port_conflicts":[18080]"#))
expect(ProfileAvailability.blockedReason(portBlocked).contains("18080"), "port conflict explained with the port")
expect(ProfileAvailability.ready(needsDownload: false).sortRank < ProfileAvailability.blocked.sortRank, "startable profiles listed first")
expect(segments.first { $0.kind == .system }?.bytes == 5 * gib, "system includes the driver")
expect(segments.reduce(Int64(0)) { $0 + $1.bytes } == memory.total, "slices add up to the total")

let trayMetrics = try! JSONDecoder().decode(Metrics.self, from: Data("""
{"memory_percent":74.4,"memory_used":1,"memory_total":2,"gpu_utilization":null,"cpu_percent":23,"disk_percent":91}
""".utf8))
let trayColumns = TrayMetric.columns(trayMetrics)
expect(trayColumns.map(\.label) == ["GPU", "CPU", "RAM", "DISK"], "menu bar column order")
expect(trayColumns.map(\.text) == ["—", "23%", "74%", "91%"], "menu bar figures, dash when unknown")
expect(trayColumns.map(\.level) == [.unknown, .normal, .high, .critical], "menu bar colour levels")

print(failures == 0 ? "\nall passed" : "\n\(failures) failed")
exit(failures == 0 ? 0 : 1)
