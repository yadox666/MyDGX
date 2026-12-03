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

print(failures == 0 ? "\nall passed" : "\n\(failures) failed")
exit(failures == 0 ? 0 : 1)
