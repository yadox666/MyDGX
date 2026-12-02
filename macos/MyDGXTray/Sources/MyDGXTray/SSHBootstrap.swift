import AppKit
import Foundation

enum SSHBootstrap {
    struct DetectedDevice {
        let model: String
        let variant: String
    }

    static let officialSetupURL = URL(
        string: "https://docs.nvidia.com/dgx/dgx-spark/first-boot.html"
    )!

    /// True unless the file is a readable private key without passphrase; unknown formats count as encrypted.
    static func privateKeyIsEncrypted(at path: String) -> Bool {
        let expanded = NSString(string: path).expandingTildeInPath
        guard let text = try? String(contentsOfFile: expanded, encoding: .utf8),
              text.contains("PRIVATE KEY-----"), !text.contains("ENCRYPTED") else {
            return true
        }
        let begin = "-----BEGIN OPENSSH PRIVATE KEY-----"
        let end = "-----END OPENSSH PRIVATE KEY-----"
        guard let start = text.range(of: begin), let stop = text.range(of: end, range: start.upperBound..<text.endIndex) else {
            return false
        }
        let body = text[start.upperBound..<stop.lowerBound].filter { !$0.isWhitespace }
        guard let data = Data(base64Encoded: String(body)) else { return true }
        let bytes = [UInt8](data)
        let magic = Array("openssh-key-v1\0".utf8)
        guard bytes.count > magic.count + 4, Array(bytes[0..<magic.count]) == magic else { return true }
        let length = bytes[magic.count..<magic.count + 4].reduce(0) { $0 << 8 | Int($1) }
        let cipherStart = magic.count + 4
        guard length > 0, cipherStart + length <= bytes.count else { return true }
        return String(decoding: bytes[cipherStart..<cipherStart + length], as: UTF8.self) != "none"
    }

    /// -i for the profile's key. A key without passphrase skips the session agent, which may hold
    /// the same key and refuse to sign with it ("agent refused operation"); ssh never falls back to
    /// the file. Encrypted keys need the agent the assistant unlocked them in.
    static func identityArguments(_ path: String) -> [String] {
        let expanded = NSString(string: path).expandingTildeInPath
        var arguments = ["-o", "IdentitiesOnly=yes"]
        if !privateKeyIsEncrypted(at: expanded) {
            arguments += ["-o", "IdentityAgent=none"]
        }
        return arguments + ["-i", expanded]
    }

    static func generateKeyPair(profileID: String, alias: String) throws -> String {
        try SupportLayout.install()
        let privateKey = SupportLayout.keys.appendingPathComponent(profileID)
        let publicKey = URL(fileURLWithPath: "\(privateKey.path).pub")
        if FileManager.default.fileExists(atPath: privateKey.path),
           FileManager.default.fileExists(atPath: publicKey.path) {
            try secureKeyPermissions(privateKey: privateKey, publicKey: publicKey)
            return privateKey.path
        }
        guard !FileManager.default.fileExists(atPath: privateKey.path),
              !FileManager.default.fileExists(atPath: publicKey.path) else {
            throw BootstrapError.incompleteKeyPair
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh-keygen")
        process.arguments = [
            "-q",
            "-t", "ed25519",
            "-a", "64",
            "-N", "",
            "-C", "MyDGX \(alias)",
            "-f", privateKey.path,
        ]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            throw BootstrapError.keyGenerationFailed
        }
        try secureKeyPermissions(privateKey: privateKey, publicKey: publicKey)
        return privateKey.path
    }

    static func openPublicKeyInstaller(profile: ConnectionProfile) throws {
        try profile.validate()
        let privateKey = URL(
            fileURLWithPath: NSString(string: profile.ssh.identityFile).expandingTildeInPath
        )
        let publicKey = URL(fileURLWithPath: "\(privateKey.path).pub")
        guard FileManager.default.fileExists(atPath: privateKey.path),
              FileManager.default.fileExists(atPath: publicKey.path) else {
            throw BootstrapError.missingKeyPair
        }
        try SupportLayout.install()

        let scriptURL = SupportLayout.bin
            .appendingPathComponent("bootstrap-\(profile.id).command")
        let script = """
        #!/bin/zsh
        set -euo pipefail
        print "Instalando la clave pública de MyDGX en \(shellQuote(profile.alias))."
        print "SSH solicitará una sola vez la contraseña creada durante el primer arranque."
        /usr/bin/cat \(shellQuote(publicKey.path)) | /usr/bin/ssh \
          -o \(shellQuote("UserKnownHostsFile=\(SupportLayout.knownHosts.path)")) \
          -o StrictHostKeyChecking=accept-new \
          -o PubkeyAuthentication=no \
          -o PreferredAuthentications=keyboard-interactive,password \
          -p \(profile.ssh.port) \
          \(shellQuote("\(profile.ssh.user)@\(profile.ssh.host)")) \
          'umask 077; mkdir -p "$HOME/.ssh"; touch "$HOME/.ssh/authorized_keys"; key="$(cat)"; grep -qxF "$key" "$HOME/.ssh/authorized_keys" || printf "%s\\n" "$key" >> "$HOME/.ssh/authorized_keys"; chmod 700 "$HOME/.ssh"; chmod 600 "$HOME/.ssh/authorized_keys"'
        print
        print "Clave pública instalada. Ya puedes volver a MyDGX y pulsar Verificar."
        print -n "Pulsa una tecla para cerrar…"
        read -k 1
        print
        """
        try Data(script.utf8).write(to: scriptURL, options: .atomic)
        try FileManager.default.setAttributes(
            [.posixPermissions: 0o700],
            ofItemAtPath: scriptURL.path
        )
        NSWorkspace.shared.open(scriptURL)
    }

    static func verify(profile: ConnectionProfile) async throws {
        try profile.validate()
        let privateKey = NSString(string: profile.ssh.identityFile).expandingTildeInPath
        guard FileManager.default.fileExists(atPath: privateKey) else {
            throw BootstrapError.missingKeyPair
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        process.arguments = identityArguments(privateKey) + [
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10",
            "-o", "UserKnownHostsFile=\(SupportLayout.knownHosts.path)",
            "-o", "StrictHostKeyChecking=accept-new",
            "-p", String(profile.ssh.port),
            "\(profile.ssh.user)@\(profile.ssh.host)",
            "true",
        ]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        let status: Int32 = try await withCheckedThrowingContinuation { continuation in
            process.terminationHandler = {
                continuation.resume(returning: $0.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(throwing: error)
            }
        }
        guard status == 0 else {
            throw BootstrapError.verificationFailed
        }
    }

    static func detectDevice(profile: ConnectionProfile) async throws -> DetectedDevice? {
        try profile.validate()
        let privateKey = NSString(string: profile.ssh.identityFile).expandingTildeInPath
        guard FileManager.default.fileExists(atPath: privateKey) else {
            throw BootstrapError.missingKeyPair
        }
        let output = Pipe()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        process.arguments = identityArguments(privateKey) + [
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10",
            "-o", "UserKnownHostsFile=\(SupportLayout.knownHosts.path)",
            "-o", "StrictHostKeyChecking=accept-new",
            "-p", String(profile.ssh.port),
            "\(profile.ssh.user)@\(profile.ssh.host)",
            "cat /sys/devices/virtual/dmi/id/sys_vendor 2>/dev/null || true; "
                + "printf '\\n'; "
                + "cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null || true",
        ]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        let status: Int32 = try await withCheckedThrowingContinuation { continuation in
            process.terminationHandler = {
                continuation.resume(returning: $0.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(throwing: error)
            }
        }
        guard status == 0 else { return nil }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        let lines = String(decoding: data, as: UTF8.self)
            .split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        guard let model = lines.last, !model.isEmpty else { return nil }
        let evidence = lines.joined(separator: " ").lowercased()
        let variant: String
        if evidence.contains("asus") || evidence.contains("gx10") {
            variant = "asus"
        } else if evidence.contains("lenovo") || evidence.contains("pgx") {
            variant = "lenovo"
        } else if evidence.contains("dell") || evidence.contains("pro max") || evidence.contains("fcm1253") {
            variant = "dell"
        } else if evidence.contains("hp") || evidence.contains("zgx") {
            variant = "hp"
        } else if evidence.contains("nvidia") || evidence.contains("dgx spark") {
            variant = "nvidia"
        } else {
            variant = "other"
        }
        return DetectedDevice(model: String(model.prefix(160)), variant: variant)
    }

    static func fetchDashboardAPIKey(
        profile: ConnectionProfile,
        remoteDirectory: String
    ) async throws -> String? {
        try await fetchRemoteEnvValue(
            "MYDGX_API_KEY",
            pattern: #"^[A-Za-z0-9_-]{32,256}$"#,
            profile: profile,
            remoteDirectory: remoteDirectory
        )
    }

    static func fetchDashboardPassword(
        profile: ConnectionProfile,
        remoteDirectory: String
    ) async throws -> String? {
        try await fetchRemoteEnvValue(
            "MYDGX_DASHBOARD_PASSWORD",
            pattern: #"^[\x21-\x7E]{1,256}$"#,
            profile: profile,
            remoteDirectory: remoteDirectory,
            unlessExists: "data/.dashboard-password-claimed"
        )
    }

    private static func fetchRemoteEnvValue(
        _ name: String,
        pattern: String,
        profile: ConnectionProfile,
        remoteDirectory: String,
        unlessExists marker: String = ""
    ) async throws -> String? {
        try profile.validate()
        let privateKey = NSString(string: profile.ssh.identityFile).expandingTildeInPath
        guard FileManager.default.fileExists(atPath: privateKey) else {
            throw BootstrapError.missingKeyPair
        }
        let output = Pipe()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        let envPath = "\(remoteDirectory)/.env"
        let remoteCommand = """
        python3 - \(shellQuote(envPath)) \(shellQuote(name)) \(shellQuote(marker)) <<'PY'
        import pathlib
        import sys
        path = pathlib.Path(sys.argv[1]).expanduser()
        if sys.argv[3] and (path.parent / sys.argv[3]).exists():
            sys.exit(3)
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith(sys.argv[2] + "="):
                print(line.split("=", 1)[1].strip().strip("'\\\""), end="")
                break
        PY
        """
        process.arguments = identityArguments(privateKey) + [
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10",
            "-o", "UserKnownHostsFile=\(SupportLayout.knownHosts.path)",
            "-o", "StrictHostKeyChecking=yes",
            "-p", String(profile.ssh.port),
            "\(profile.ssh.user)@\(profile.ssh.host)",
            remoteCommand,
        ]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        let status: Int32 = try await withCheckedThrowingContinuation { continuation in
            process.terminationHandler = {
                continuation.resume(returning: $0.terminationStatus)
            }
            do {
                try process.run()
            } catch {
                continuation.resume(throwing: error)
            }
        }
        guard status == 0 else { return nil }
        let value = String(
            decoding: output.fileHandleForReading.readDataToEndOfFile(),
            as: UTF8.self
        ).trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.range(of: pattern, options: .regularExpression) != nil else {
            return nil
        }
        return value
    }

    private static func secureKeyPermissions(privateKey: URL, publicKey: URL) throws {
        try FileManager.default.setAttributes(
            [.posixPermissions: 0o600],
            ofItemAtPath: privateKey.path
        )
        try FileManager.default.setAttributes(
            [.posixPermissions: 0o644],
            ofItemAtPath: publicKey.path
        )
    }

    private static func shellQuote(_ value: String) -> String {
        "'\(value.replacingOccurrences(of: "'", with: "'\\''"))'"
    }
}

enum BootstrapError: LocalizedError {
    case incompleteKeyPair
    case keyGenerationFailed
    case missingKeyPair
    case verificationFailed

    var errorDescription: String? {
        switch self {
        case .incompleteKeyPair:
            return String(localized: "Existe solo una parte del par de claves. Retírala o completa el par antes de continuar.")
        case .keyGenerationFailed:
            return String(localized: "No se pudo generar el par de claves Ed25519.")
        case .missingKeyPair:
            return String(localized: "Genera primero el par de claves SSH.")
        case .verificationFailed:
            return String(localized: "No se pudo entrar mediante clave pública. Revisa host, usuario, red e instalación de la clave.")
        }
    }
}
