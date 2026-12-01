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
expect(tunnel.localPorts.contains(18380) && tunnel.remotePhasynPort == 8380, "Phasyn forward defaults")
var clash = tunnel
clash.localPhasynPort = clash.localComfyUIPort
expect((try? clash.validate()) == nil, "Phasyn local port must not clash")
let legacy = try! JSONDecoder().decode(TunnelConfiguration.self, from: Data(#"{"enabled":true}"#.utf8))
expect(legacy.localPhasynPort == 18380 && legacy.remotePhasynHost == "127.0.0.1", "old configs get the Phasyn forward")

let free = ConnectionDoctor.freeLocalPort(after: 40_000, excluding: [40_001, 40_002])
expect(free.map { $0 > 40_002 } == true, "free port skips taken ones")

expect(ConnectionIssue.hostKeyChanged(host: "h", port: 22, trusted: [], offered: "SHA256:x", keys: "").needsUser, "host key waits for the user")
expect(!ConnectionIssue.notFound(host: "h").needsUser, "not found keeps retrying")

print(failures == 0 ? "\nall passed" : "\n\(failures) failed")
exit(failures == 0 ? 0 : 1)
