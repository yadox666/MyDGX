import SwiftUI

struct CodingSessionRequest {
    let active: Bool
    let alias: String
    let skillIDs: [String]
}

struct SessionPickerView: View {
    let agentTitle: String
    let agentID: String
    let skills: [CodingSkillSummary]
    let onLaunch: (CodingSessionRequest) -> Void
    let onCancel: () -> Void

    @State private var query = ""
    @State private var category = ""
    @State private var alias = ""
    @State private var selected: Set<String>

    init(
        agentTitle: String,
        agentID: String,
        skills: [CodingSkillSummary],
        onLaunch: @escaping (CodingSessionRequest) -> Void,
        onCancel: @escaping () -> Void
    ) {
        self.agentTitle = agentTitle
        self.agentID = agentID
        self.skills = skills
        self.onLaunch = onLaunch
        self.onCancel = onCancel
        _selected = State(initialValue: Set(skills.filter { $0.enabled(for: agentID) }.map(\.id)))
    }

    private var categories: [String] {
        Array(Set(skills.flatMap(\.categories))).sorted()
    }

    private var visible: [CodingSkillSummary] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return skills.filter { skill in
            if !category.isEmpty && !skill.categories.contains(category) { return false }
            if needle.isEmpty { return true }
            let haystack = [
                skill.id, skill.description, skill.collectionLabel, skill.collectionAuthor,
                skill.repository, skill.author, skill.categories.joined(separator: " "),
            ].joined(separator: " ").lowercased()
            return haystack.contains(needle)
        }
    }

    private var groups: [(label: String, author: String, repository: String, skills: [CodingSkillSummary])] {
        var order: [String] = []
        var map: [String: (author: String, repository: String, skills: [CodingSkillSummary])] = [:]
        for skill in visible {
            let label = skill.collectionLabel.isEmpty ? String(localized: "Importación") : skill.collectionLabel
            if map[label] == nil {
                order.append(label)
                map[label] = (skill.collectionAuthor, skill.repository, [])
            }
            map[label]?.skills.append(skill)
        }
        return order.map { label in
            let group = map[label]!
            return (label, group.author, group.repository, group.skills)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(agentTitle)
                    .font(.title2.weight(.semibold))
                Text("Los skills por defecto se cargan siempre. Marca aquí solo los skills de esta sesión.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .foregroundStyle(.secondary)
                TextField("Buscar por nombre, autor, distribución o categoría", text: $query)
                    .textFieldStyle(.plain)
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(8)
            .background(.quaternary.opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    chip("Todas", active: category.isEmpty) { category = "" }
                    ForEach(categories, id: \.self) { name in
                        chip(categoryTitle(name), active: category == name) { category = name }
                    }
                }
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 16) {
                    if groups.isEmpty {
                        Text("Ningún skill con ese filtro")
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.top, 12)
                    }
                    ForEach(groups, id: \.label) { group in
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text(group.label).font(.headline)
                                Spacer()
                                Text("\(group.skills.filter { selected.contains($0.id) }.count)/\(group.skills.count)")
                                    .font(.caption.monospacedDigit())
                                    .foregroundStyle(.secondary)
                            }
                            if !group.author.isEmpty || !group.repository.isEmpty {
                                Text([group.author, group.repository].filter { !$0.isEmpty }.joined(separator: " · "))
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                            }
                            ForEach(group.skills) { skill in
                                skillRow(skill)
                            }
                        }
                    }
                }
                .padding(.vertical, 4)
            }
            HStack(spacing: 10) {
                Image(systemName: "folder")
                    .foregroundStyle(.secondary)
                TextField("Alias del proyecto", text: $alias)
                    .textFieldStyle(.roundedBorder)
                Text(alias.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                     ? "Workspace habitual"
                     : "projects/\(projectSlug)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            HStack {
                Text(String.localizedStringWithFormat(String(localized: "%lld en esta sesión"), selected.count))
                    .font(.callout)
                    .foregroundStyle(.secondary)
                Spacer()
                Button("Cancelar", action: onCancel)
                    .keyboardShortcut(.cancelAction)
                Button("Plan, solo lectura") { launch(active: false) }
                Button("Edición") { launch(active: true) }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
        }
        .padding(20)
        .frame(minWidth: 640, minHeight: 480)
    }

    private var projectSlug: String {
        let folded = alias.lowercased().unicodeScalars.map { CharacterSet.alphanumerics.contains($0) ? Character($0) : "-" }
        return String(String(folded).split(separator: "-").joined(separator: "-").prefix(48))
    }

    private func chip(_ title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(title, action: action)
            .buttonStyle(.bordered)
            .tint(active ? Color(red: 0.46, green: 0.73, blue: 0) : .secondary)
            .controlSize(.small)
    }

    private func skillRow(_ skill: CodingSkillSummary) -> some View {
        Button {
            if selected.contains(skill.id) { selected.remove(skill.id) } else { selected.insert(skill.id) }
        } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: selected.contains(skill.id) ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(selected.contains(skill.id) ? Color(red: 0.46, green: 0.73, blue: 0) : .secondary)
                    .padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    Text(skill.id).font(.body.weight(.medium))
                    Text(skill.description)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    HStack(spacing: 6) {
                        ForEach(skill.categories, id: \.self) { name in
                            Text(categoryTitle(name))
                                .font(.caption2)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(.quaternary, in: Capsule())
                        }
                        if !skill.author.isEmpty && skill.author != skill.collectionAuthor {
                            Text(skill.author).font(.caption2).foregroundStyle(.secondary)
                        }
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 10)
                    .fill(selected.contains(skill.id) ? Color(red: 0.46, green: 0.73, blue: 0).opacity(0.12) : Color.primary.opacity(0.04))
            )
        }
        .buttonStyle(.plain)
    }

    private func categoryTitle(_ name: String) -> String {
        switch name {
        case "coding": return String(localized: "Código")
        case "cyber": return String(localized: "Ciber")
        case "writing": return String(localized: "Redacción")
        case "video": return String(localized: "Vídeo")
        case "research": return String(localized: "Investigación")
        case "design": return String(localized: "Diseño")
        default: return String(localized: "General")
        }
    }

    private func launch(active: Bool) {
        onLaunch(CodingSessionRequest(
            active: active,
            alias: alias.trimmingCharacters(in: .whitespacesAndNewlines),
            skillIDs: skills.map(\.id).filter { selected.contains($0) }
        ))
    }
}
