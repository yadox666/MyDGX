import AppKit

/// One "LABEL over 42%" column of the menu bar.
struct TrayMetric: Equatable {
    enum Level { case normal, high, critical, unknown }

    let label: String
    let percent: Double?

    var level: Level {
        guard let percent else { return .unknown }
        return percent >= 90 ? .critical : percent >= 60 ? .high : .normal
    }

    var text: String {
        percent.map { "\(Int(min(max($0, 0), 100).rounded()))%" } ?? "—"
    }

    static func columns(_ metrics: Metrics) -> [TrayMetric] {
        [
            TrayMetric(label: "GPU", percent: metrics.gpuUtilization),
            TrayMetric(label: "CPU", percent: metrics.cpuPercent),
            TrayMetric(label: "RAM", percent: metrics.memoryPercent),
            TrayMetric(label: "DISK", percent: metrics.diskPercent),
        ]
    }
}

/// Draws the icon and its metric columns as a single image: a MenuBarExtra label only accepts plain images and text.
enum TrayMetricsImage {
    private static let height: CGFloat = 22
    private static let title = "MyDGX"
    private static let titleWidth: CGFloat = 29
    private static let titleGap: CGFloat = 2
    private static let iconSize: CGFloat = 11.5
    // Fixed, so the menu bar does not shift when the figures change. Fits "99%"; "100%" is drawn slightly smaller.
    private static let columnWidth: CGFloat = 28
    private static let columnGap: CGFloat = 4
    private static let labelFont = NSFont.systemFont(ofSize: 7.5, weight: .medium)
    private static let valueFont = NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold)

    static func render(icon: NSImage, metrics: [TrayMetric]) -> NSImage {
        let columns = CGFloat(metrics.count)
        let width = titleWidth + titleGap + columns * columnWidth + max(0, columns - 1) * columnGap
        let image = NSImage(size: NSSize(width: width, height: height), flipped: false) { _ in
            // The menu bar follows the wallpaper, not the system theme, so colours are picked while drawing.
            let dark = NSAppearance.currentDrawing().bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            draw(title, font: labelFont, color: dark ? .white : .black, x: 0, width: titleWidth, baseline: 14.5)
            icon.draw(in: NSRect(x: (titleWidth - iconSize) / 2, y: 1, width: iconSize, height: iconSize))
            for (index, metric) in metrics.enumerated() {
                let x = titleWidth + titleGap + CGFloat(index) * (columnWidth + columnGap)
                draw(metric.label, font: labelFont, color: dark ? .white : .black, x: x, baseline: 14.5)
                draw(metric.text, font: valueFont, color: color(metric.level, dark: dark), x: x, baseline: 3)
            }
            return true
        }
        image.cacheMode = .never
        image.isTemplate = false
        return image
    }

    private static func draw(
        _ text: String, font: NSFont, color: NSColor, x: CGFloat, width: CGFloat = columnWidth, baseline: CGFloat
    ) {
        var font = font
        var string = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: color])
        let limit = width + columnGap / 2
        if string.size().width > limit {
            font = NSFont(descriptor: font.fontDescriptor, size: font.pointSize * limit / string.size().width) ?? font
            string = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: color])
        }
        let left = x + (width - string.size().width) / 2
        string.draw(at: NSPoint(x: left, y: baseline + font.descender))
    }

    private static func color(_ level: TrayMetric.Level, dark: Bool) -> NSColor {
        func rgb(_ hex: Int) -> NSColor {
            NSColor(
                srgbRed: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255, alpha: 1
            )
        }
        switch level {
        case .normal: return rgb(dark ? 0x6ED3A2 : 0x137A43)
        case .high: return rgb(dark ? 0xF7C172 : 0x9A5B00)
        case .critical: return rgb(dark ? 0xFF7B72 : 0xC4261D)
        case .unknown: return dark ? .white : .black
        }
    }
}
