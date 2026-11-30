import Foundation
import Security

/// Keys and certificates picked from a USB stick or a shared folder are copied into ~/.MyDGX,
/// so the profile keeps working once the stick is gone and ssh accepts the file permissions.
enum LocalCopies {
    enum CopyError: LocalizedError {
        case unreadable(String)
        case privateKeyAsCertificate
        case notCertificate

        var errorDescription: String? {
            switch self {
            case let .unreadable(path):
                return String(localized: "No se puede leer \(path). Conecta el disco donde está o elige otra copia.")
            case .privateKeyAsCertificate:
                return String(localized: "Ese archivo es una clave privada SSH, no un certificado. Elígelo en SSH › Clave privada y deja vacío el certificado CA.")
            case .notCertificate:
                return String(localized: "El certificado CA debe ser un certificado PEM o DER.")
            }
        }
    }

    /// A private key already inside the home folder with 0600 stays where it is; any other is copied.
    static func privateKey(from path: String, profileID: String) throws -> String {
        let source = expanded(path)
        if isInside(source, SupportLayout.keys) || (isInside(source, home) && isPrivate(source)) {
            return path
        }
        guard let data = try? Data(contentsOf: source) else { throw CopyError.unreadable(path) }
        try SupportLayout.install()
        let target = SupportLayout.keys.appendingPathComponent(safeName(profileID))
        try write(data, to: target, permissions: 0o600)
        let publicTarget = target.appendingPathExtension("pub")
        if let publicKey = try? Data(contentsOf: source.appendingPathExtension("pub")) {
            try write(publicKey, to: publicTarget, permissions: 0o644)
        } else {
            try? FileManager.default.removeItem(at: publicTarget)
        }
        return target.path
    }

    /// Rejects private keys and anything that is not a certificate, and keeps a 0600 copy in ~/.MyDGX/certificates.
    static func certificate(from path: String, profileID: String) throws -> String {
        let source = expanded(path)
        guard let data = try? Data(contentsOf: source), data.count < 256 * 1024 else {
            throw CopyError.unreadable(path)
        }
        let text = String(data: data, encoding: .utf8) ?? ""
        if text.contains("PRIVATE KEY") { throw CopyError.privateKeyAsCertificate }
        guard isCertificate(data: data, text: text) else { throw CopyError.notCertificate }
        if isInside(source, SupportLayout.certificates) { return path }
        try SupportLayout.install()
        let target = SupportLayout.certificates.appendingPathComponent("\(safeName(profileID)).pem")
        try write(data, to: target, permissions: 0o600)
        return target.path
    }

    private static let home = FileManager.default.homeDirectoryForCurrentUser

    private static func expanded(_ path: String) -> URL {
        URL(fileURLWithPath: NSString(string: path).expandingTildeInPath).standardizedFileURL.resolvingSymlinksInPath()
    }

    private static func isInside(_ url: URL, _ directory: URL) -> Bool {
        url.path.hasPrefix(directory.standardizedFileURL.resolvingSymlinksInPath().path + "/")
    }

    private static func isPrivate(_ url: URL) -> Bool {
        guard let permissions = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.posixPermissions] as? NSNumber else {
            return false
        }
        return permissions.intValue & 0o077 == 0
    }

    private static func safeName(_ profileID: String) -> String {
        String(profileID.replacingOccurrences(of: #"[^A-Za-z0-9_-]"#, with: "_", options: .regularExpression).prefix(64))
    }

    private static func write(_ data: Data, to url: URL, permissions: Int) throws {
        try data.write(to: url, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: permissions], ofItemAtPath: url.path)
    }

    private static func isCertificate(data: Data, text: String) -> Bool {
        var der = data
        if text.contains("-----BEGIN CERTIFICATE-----") {
            let base64 = text
                .components(separatedBy: "-----END CERTIFICATE-----")[0]
                .components(separatedBy: "-----BEGIN CERTIFICATE-----").last?
                .components(separatedBy: .whitespacesAndNewlines)
                .joined() ?? ""
            guard let decoded = Data(base64Encoded: base64) else { return false }
            der = decoded
        }
        return SecCertificateCreateWithData(nil, der as CFData) != nil
    }
}
