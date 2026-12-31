import Foundation
import Security

final class MyDGXClient {
    private let configuration: MyDGXConfiguration
    private let session: URLSession
    private let apiKey: String?

    init(configuration: MyDGXConfiguration) throws {
        self.configuration = configuration
        apiKey = try CredentialStore.read(account: configuration.apiKeyAccount)
        // Plain http (through the SSH tunnel) has no TLS to pin, so a stale CA path must not block it.
        let delegate = try CertificateDelegate(
            certificatePath: configuration.scheme == "https" ? configuration.caCertificatePath : ""
        )
        session = URLSession(configuration: .ephemeral, delegate: delegate, delegateQueue: nil)
    }

    func overview(timeoutInterval: TimeInterval = 15) async throws -> OverviewResponse {
        try await request(path: "/api/overview", timeoutInterval: timeoutInterval)
    }

    func profiles(timeoutInterval: TimeInterval = 15) async throws -> ProfilesResponse {
        try await request(path: "/api/profiles", timeoutInterval: timeoutInterval)
    }

    func health(timeoutInterval: TimeInterval = 15) async throws {
        let _: HealthResponse = try await request(path: "/api/health", timeoutInterval: timeoutInterval)
    }

    func activate(profileID: String) async throws {
        let _: EmptyResponse = try await request(
            path: "/api/profiles/\(try safePathComponent(profileID))/activate",
            method: "POST"
        )
    }

    func start(profileID: String) async throws -> String {
        let response: JobStartResponse = try await request(
            path: "/api/profiles/\(try safePathComponent(profileID))/start",
            method: "POST"
        )
        return response.jobID
    }

    func runtimePlan(profileID: String) async throws -> ProfileRuntimePlan {
        try await request(
            path: "/api/profiles/\(try safePathComponent(profileID))/runtime-plan"
        )
    }

    func job(jobID: String) async throws -> JobStatus {
        try await request(path: "/api/jobs/\(try safePathComponent(jobID))")
    }

    func jobs() async throws -> [JobStatus] {
        try await request(path: "/api/jobs")
    }

    func stopProfile() async throws {
        let _: EmptyResponse = try await request(path: "/api/profiles/stop", method: "POST")
    }

    func stopProfile(profileID: String) async throws {
        let _: EmptyResponse = try await request(
            path: "/api/profiles/\(try safePathComponent(profileID))/stop",
            method: "POST"
        )
    }

    func codingSkills() async throws -> [CodingSkillSummary] {
        let catalog: CodingSkillCatalog = try await request(path: "/api/coding-skills", timeoutInterval: 30)
        return catalog.skills
    }

    func codingSkillBundle(agent: String, ids: [String]) async throws -> CodingSkillBundle {
        let agent = try safePathComponent(agent)
        let selected = ids.map { $0.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "" }.joined(separator: ",")
        return try await request(
            path: "/api/coding-skills/bundle?agent=\(agent)&ids=\(selected)",
            timeoutInterval: 60
        )
    }

    /// Frees inference memory; the chat model, the Default profile and the services keep running.
    func stopAllModels() async throws -> StopAllModelsResponse {
        try await request(path: "/api/models/stop-all", method: "POST", timeoutInterval: 120)
    }

    func releaseComfyUI() async throws {
        let _: EmptyResponse = try await request(path: "/api/models/comfyui/release", method: "POST", timeoutInterval: 60)
    }

    /// Interrupts the active ComfyUI prompt and cancels queued video jobs.
    func cancelComfyUIGeneration() async throws {
        let _: EmptyResponse = try await request(
            path: "/api/comfyui/cancel-generation", method: "POST", timeoutInterval: 90
        )
    }

    func memoryMode() async throws -> MemoryModeStatus {
        try await request(path: "/api/memory-mode", timeoutInterval: 30)
    }

    /// Stops ComfyUI as a whole (memory mode) or starts it again. The backend keeps it stopped across restarts.
    func setComfyUIService(running: Bool) async throws {
        let action = running ? "start" : "stop"
        let body = try JSONSerialization.data(withJSONObject: ["action": action, "confirm": "\(action) comfyui"])
        let _: EmptyResponse = try await request(
            path: "/api/memory-mode/services/comfyui", method: "POST", body: body, timeoutInterval: 180
        )
    }

    /// Main image/video switch: off frees that kind's memory and keeps it free.
    func setComfyUIPower(kind: ComfyUIKind, enabled: Bool) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["enabled": enabled])
        let _: EmptyResponse = try await request(
            path: "/api/comfyui/power/\(kind.rawValue)", method: "PUT", body: body, timeoutInterval: 90
        )
    }

    func comfyUIModels(kind: ComfyUIKind) async throws -> ComfyUIModelsReport {
        try await request(path: "/api/comfyui/\(kind.rawValue)-models", timeoutInterval: 30)
    }

    func setComfyUIModel(kind: ComfyUIKind, id: String, enabled: Bool) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["id": try safeChoiceID(id), "enabled": enabled])
        let _: EmptyResponse = try await request(
            path: "/api/comfyui/\(kind.rawValue)-model", method: "PUT", body: body, timeoutInterval: 60
        )
    }

    func stopQuickModel(_ model: ProfileModelSummary) async throws {
        let body = try JSONSerialization.data(withJSONObject: [
            "source": model.quickSource,
            "model_id": model.modelRef,
        ])
        let _: EmptyResponse = try await request(path: "/api/models/quick/stop", method: "POST", body: body)
    }

    private func request<T: Decodable>(
        path: String,
        method: String = "GET",
        body: Data? = nil,
        timeoutInterval: TimeInterval = 15
    ) async throws -> T {
        guard let baseURL = configuration.baseURL,
              let url = URL(string: path, relativeTo: baseURL)?.absoluteURL else {
            throw ClientError.invalidURL
        }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = timeoutInterval
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("MyDGXTray", forHTTPHeaderField: "User-Agent")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let apiKey, !apiKey.isEmpty {
            request.setValue(apiKey, forHTTPHeaderField: "X-MyDGX-Key")
        }
        let (data, response) = try await session.data(for: request)
        guard let httpResponse = response as? HTTPURLResponse else {
            throw ClientError.invalidResponse
        }
        guard (200...299).contains(httpResponse.statusCode) else {
            let detail = (try? JSONDecoder().decode(APIError.self, from: data).detail)
            throw ClientError.http(httpResponse.statusCode, detail)
        }
        return try JSONDecoder().decode(T.self, from: data)
    }

    private func safePathComponent(_ value: String) throws -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-_"))
        guard !value.isEmpty, value.unicodeScalars.allSatisfy(allowed.contains) else {
            throw ClientError.invalidIdentifier
        }
        return value
    }

    private func safeChoiceID(_ value: String) throws -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-_."))
        guard !value.isEmpty, value.count <= 80, value.unicodeScalars.allSatisfy(allowed.contains) else {
            throw ClientError.invalidIdentifier
        }
        return value
    }
}

enum ComfyUIKind: String, CaseIterable, Identifiable {
    case image
    case video

    var id: String { rawValue }
}

struct CodingSkillCatalog: Decodable {
    let skills: [CodingSkillSummary]
}

struct CodingSkillSummary: Decodable, Identifiable, Hashable {
    let id: String
    let description: String
    let categories: [String]
    let opencode: Bool
    let claude: Bool
    let collectionLabel: String
    let collectionAuthor: String
    let repository: String
    let author: String

    enum CodingKeys: String, CodingKey {
        case id, description, categories, opencode, claude, repository, author
        case collectionLabel = "collection_label"
        case collectionAuthor = "collection_author"
    }

    func enabled(for agent: String) -> Bool {
        agent == "claude" ? claude : opencode
    }
}

struct CodingSkillBundle: Decodable {
    struct File: Decodable {
        let path: String
        let sha256: String
        let contentBase64: String

        enum CodingKeys: String, CodingKey {
            case path, sha256
            case contentBase64 = "content_base64"
        }
    }

    struct Skill: Decodable {
        let id: String
        let files: [File]
    }

    let revision: String
    let skills: [Skill]
}

private final class CertificateDelegate: NSObject, URLSessionDelegate {
    private let certificate: SecCertificate?

    init(certificatePath: String) throws {
        if certificatePath.isEmpty {
            certificate = nil
        } else {
            let expandedPath = NSString(string: certificatePath).expandingTildeInPath
            let fileData = try Data(contentsOf: URL(fileURLWithPath: expandedPath))
            let derData: Data
            if let text = String(data: fileData, encoding: .utf8),
               text.contains("BEGIN CERTIFICATE") {
                let base64 = text
                    .replacingOccurrences(of: "-----BEGIN CERTIFICATE-----", with: "")
                    .replacingOccurrences(of: "-----END CERTIFICATE-----", with: "")
                    .components(separatedBy: .whitespacesAndNewlines)
                    .joined()
                guard let decoded = Data(base64Encoded: base64) else {
                    throw ClientError.invalidCertificate
                }
                derData = decoded
            } else {
                derData = fileData
            }
            guard let parsed = SecCertificateCreateWithData(nil, derData as CFData) else {
                throw ClientError.invalidCertificate
            }
            certificate = parsed
        }
    }

    func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let certificate,
              let trust = challenge.protectionSpace.serverTrust else {
            completionHandler(.performDefaultHandling, nil)
            return
        }
        SecTrustSetAnchorCertificates(trust, [certificate] as CFArray)
        SecTrustSetAnchorCertificatesOnly(trust, true)
        var error: CFError?
        if SecTrustEvaluateWithError(trust, &error) {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.cancelAuthenticationChallenge, nil)
        }
    }
}

private struct EmptyResponse: Decodable {}
private struct HealthResponse: Decodable {
    let status: String
}
private struct APIError: Decodable {
    let detail: String?
}

enum ClientError: LocalizedError {
    case invalidURL
    case invalidResponse
    case invalidIdentifier
    case invalidCertificate
    case http(Int, String?)

    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return String(localized: "La URL de MyDGX no es válida.")
        case .invalidResponse:
            return String(localized: "MyDGX devolvió una respuesta no válida.")
        case .invalidIdentifier:
            return String(localized: "El identificador del perfil no es válido.")
        case .invalidCertificate:
            return String(localized: "El certificado CA configurado no es válido.")
        case let .http(code, detail):
            return detail ?? String(localized: "MyDGX devolvió HTTP \(code).")
        }
    }
}
