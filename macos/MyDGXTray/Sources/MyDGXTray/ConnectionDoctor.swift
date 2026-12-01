import Darwin
import Foundation

/// Why a saved Spark stopped answering, and what the user can do about it.
enum ConnectionIssue: Equatable {
    /// The Spark presents a different SSH host key (reinstalled, or another machine took its address).
    case hostKeyChanged(host: String, port: Int, trusted: [String], offered: String, keys: String)
    /// SSH works, but the Spark no longer accepts this Mac's key.
    case keyRejected(host: String)
    /// The private key in the profile is gone.
    case identityMissing(path: String)
    /// Nothing answers at the saved address and the Spark was not found elsewhere.
    case notFound(host: String)
    /// The HTTPS certificate no longer matches the CA saved in the profile.
    case certificateMismatch

    /// Retrying cannot fix it: automatic reconnects wait until the user acts.
    var needsUser: Bool {
        switch self {
        case .hostKeyChanged, .keyRejected, .identityMissing: return true
        case .notFound, .certificateMismatch: return false
        }
    }

    var title: String {
        switch self {
        case .hostKeyChanged:
            return String(localized: "La identidad SSH del Spark cambió")
        case .keyRejected:
            return String(localized: "El Spark ya no acepta la clave de este Mac")
        case .identityMissing:
            return String(localized: "Falta la clave SSH de este perfil")
        case .notFound:
            return String(localized: "No se encuentra el Spark")
        case .certificateMismatch:
            return String(localized: "El certificado HTTPS de MyDGX cambió")
        }
    }

    var detail: String {
        switch self {
        case let .hostKeyChanged(host, _, _, _, _):
            return String(localized: "\(host) responde con otra clave de host. Es normal tras reinstalar el sistema; si no lo has hecho, comprueba la huella antes de confiar.")
        case let .keyRejected(host):
            return String(localized: "\(host) rechaza la clave SSH (¿sistema reinstalado o authorized_keys modificado?). Puedes volver a autorizarla con la contraseña del Spark.")
        case let .identityMissing(path):
            return String(localized: "No existe \(path). El asistente puede crear una clave nueva y autorizarla.")
        case let .notFound(host):
            return String(localized: "\(host) no responde y no se ha encontrado el Spark con su misma identidad en la red. Comprueba que esté encendido y en la misma red, o búscalo con el asistente.")
        case .certificateMismatch:
            return String(localized: "MyDGX presenta un certificado que no firma la CA guardada en el perfil, o ese archivo de CA ya no existe. El túnel SSH no necesita certificado.")
        }
    }

    var actionLabel: String {
        switch self {
        case .hostKeyChanged:
            return String(localized: "Revisar la nueva identidad…")
        case .keyRejected:
            return String(localized: "Volver a autorizar este Mac…")
        case .identityMissing, .notFound:
            return String(localized: "Asistente de instalación Spark…")
        case .certificateMismatch:
            return String(localized: "Usar túnel SSH")
        }
    }
}

/// Reasons an `ssh` client failed, read from its stderr or log.
enum SSHFailure: Equatable {
    case hostKeyChanged
    case keyRejected
    case identityMissing
    case localPortBusy(Int)
    case hostNotResolved
    case refused
    case timedOut
    case unknown

    static func classify(_ text: String) -> SSHFailure {
        let value = text.lowercased()
        if value.contains("identification has changed") || value.contains("host key verification failed")
            || value.contains("host key for") && value.contains("has changed") {
            return .hostKeyChanged
        }
        if let port = busyLocalPort(value) { return .localPortBusy(port) }
        if value.contains("permission denied") || value.contains("too many authentication failures") {
            return .keyRejected
        }
        if value.contains("no such identity") || value.contains("identity file") && value.contains("not accessible") {
            return .identityMissing
        }
        if value.contains("could not resolve hostname") || value.contains("nodename nor servname") {
            return .hostNotResolved
        }
        if value.contains("connection refused") { return .refused }
        if value.contains("timed out") || value.contains("no route to host") || value.contains("network is unreachable") {
            return .timedOut
        }
        return .unknown
    }

    /// "bind [127.0.0.1]:18088: Address already in use" or "cannot listen to port: 18088".
    private static func busyLocalPort(_ value: String) -> Int? {
        for pattern in [#"bind \[?[0-9a-f.:]*\]?:(\d+): address already in use"#, #"cannot listen to port: (\d+)"#] {
            guard let match = value.range(of: pattern, options: .regularExpression) else { continue }
            let digits = value[match].split(whereSeparator: { !$0.isNumber }).last
            if let digits, let port = Int(digits) { return port }
        }
        return nil
    }
}

enum ConnectionDoctor {
    struct Candidate: Hashable {
        let host: String
        let port: Int
    }

    struct Located: Equatable {
        let host: String
        let port: Int
        let keys: String
    }

    /// Fingerprints ~/.MyDGX/known_hosts trusts for any address saved in the profile.
    static func trustedFingerprints(_ profile: ConnectionProfile) async -> Set<String> {
        var trusted = await SparkSetup.knownFingerprints(host: profile.ssh.host, port: profile.ssh.port)
        if !profile.ssh.publicHost.isEmpty {
            trusted.formUnion(await SparkSetup.knownFingerprints(host: profile.ssh.publicHost, port: profile.ssh.publicPort))
        }
        if let name = profile.lastKnownHostname, !name.isEmpty {
            trusted.formUnion(await SparkSetup.knownFingerprints(host: "\(name).local", port: profile.ssh.port))
        }
        return trusted
    }

    /// Addresses where a moved Spark may answer now: other usual SSH ports, its mDNS name and Bonjour.
    static func candidates(for profile: ConnectionProfile, bonjour: [Candidate]) -> [Candidate] {
        var hosts = [profile.ssh.host]
        if let name = profile.lastKnownHostname?.trimmingCharacters(in: .whitespacesAndNewlines),
           !name.isEmpty, name.range(of: #"^[A-Za-z0-9-]{1,63}$"#, options: .regularExpression) != nil {
            hosts.append("\(name).local")
        }
        var result: [Candidate] = []
        for host in hosts where !host.isEmpty {
            for port in [profile.ssh.port] + SparkSetup.defaultSSHPorts {
                result.append(Candidate(host: host, port: port))
            }
        }
        result += bonjour
        var seen = Set<Candidate>()
        return result.filter {
            !($0.host == profile.ssh.host && $0.port == profile.ssh.port) && seen.insert($0).inserted
        }
    }

    /// Finds the Spark by its SSH host key. Nothing is returned unless a candidate presents a key
    /// that known_hosts already trusts for this profile, so another machine on the address never matches.
    static func locate(_ profile: ConnectionProfile, includeBonjour: Bool = true) async -> Located? {
        guard profile.kind != .axforge, !profile.ssh.host.isEmpty else { return nil }
        let trusted = await trustedFingerprints(profile)
        guard !trusted.isEmpty else { return nil }
        let bonjour = includeBonjour ? await bonjourSSHHosts() : []
        let list = candidates(for: profile, bonjour: bonjour)
        return await withTaskGroup(of: (Int, Located?).self) { group in
            for (order, candidate) in list.enumerated() {
                group.addTask {
                    guard await ProfileReachability.sshAvailable(host: candidate.host, port: candidate.port),
                          let scan = try? await SparkSetup.scanHostKeys(host: candidate.host, port: candidate.port),
                          !scan.allFingerprints.isDisjoint(with: trusted) else {
                        return (order, nil)
                    }
                    return (order, Located(host: candidate.host, port: candidate.port, keys: scan.keys))
                }
            }
            var found: [(Int, Located)] = []
            for await (order, located) in group {
                if let located { found.append((order, located)) }
            }
            return found.min(by: { $0.0 < $1.0 })?.1
        }
    }

    /// Every SSH service advertised on the LAN, without the DGX name filter: a renamed Spark still shows up.
    @MainActor
    static func bonjourSSHHosts(seconds: Double = 4) async -> [Candidate] {
        let discovery = DGXDiscovery(acceptsAnyHost: true)
        discovery.start()
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        discovery.stop()
        return discovery.devices.flatMap { device -> [Candidate] in
            var list = [Candidate(host: device.connectionHost, port: device.port)]
            if device.connectionHost != device.host {
                list.append(Candidate(host: device.host, port: device.port))
            }
            return list
        }
    }

    /// The first free loopback port after `port` that is not in `taken`.
    static func freeLocalPort(after port: Int, excluding taken: Set<Int>) -> Int? {
        var candidate = port + 1
        while candidate <= 65_535, candidate < port + 2_000 {
            if !taken.contains(candidate), loopbackPortIsFree(candidate) { return candidate }
            candidate += 1
        }
        return nil
    }

    static func loopbackPortIsFree(_ port: Int) -> Bool {
        let descriptor = socket(AF_INET, SOCK_STREAM, 0)
        guard descriptor >= 0 else { return false }
        defer { close(descriptor) }
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = in_port_t(UInt16(clamping: port)).bigEndian
        address.sin_addr.s_addr = inet_addr("127.0.0.1")
        let result = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(descriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return result == 0
    }

    /// The last lines of a log, enough to classify the latest ssh failure.
    static func logTail(_ url: URL, bytes: Int = 4_096) -> String {
        guard let data = try? Data(contentsOf: url) else { return "" }
        return String(decoding: data.suffix(bytes), as: UTF8.self)
    }
}

extension TunnelConfiguration {
    var localPorts: [Int] {
        [localAPIPort, localOpenWebUIPort, localComfyUIPort, localGatewayPort, localDGXDashboardPort, localPhasynPort]
    }

    /// Moves whichever local forward uses `busy` to `replacement`; false when no forward uses it.
    mutating func replaceLocalPort(_ busy: Int, with replacement: Int) -> Bool {
        if localAPIPort == busy { localAPIPort = replacement; return true }
        if localOpenWebUIPort == busy { localOpenWebUIPort = replacement; return true }
        if localComfyUIPort == busy { localComfyUIPort = replacement; return true }
        if localGatewayPort == busy { localGatewayPort = replacement; return true }
        if localDGXDashboardPort == busy { localDGXDashboardPort = replacement; return true }
        if localPhasynPort == busy { localPhasynPort = replacement; return true }
        return false
    }
}
