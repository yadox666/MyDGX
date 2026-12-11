import AppKit
import Foundation

/// Compact geometric avatars for the menu bar: readable next to the GPU label at ~18 pt.
enum TrayAvatar {
    private static var cache: [String: NSImage] = [:]

    static func image(id: String?, accentHex: String?) -> NSImage? {
        guard let id, !id.isEmpty else { return nil }
        let accent = color(hex: accentHex) ?? .systemGreen
        let key = "\(id)|\(accentHex ?? "")"
        if let cached = cache[key] { return cached }
        let image = render(id: id, accent: accent)
        cache[key] = image
        return image
    }

    private static func render(id: String, accent: NSColor) -> NSImage {
        let size = NSSize(width: 18, height: 18)
        let image = NSImage(size: size, flipped: false) { rect in
            let bounds = NSBezierPath(ovalIn: rect.insetBy(dx: 0.5, dy: 0.5))
            accent.setFill()
            bounds.fill()
            NSColor.white.withAlphaComponent(0.95).setFill()
            NSColor.white.withAlphaComponent(0.95).setStroke()
            drawGlyph(id, in: rect)
            return true
        }
        image.isTemplate = false
        return image
    }

    private static func drawGlyph(_ id: String, in rect: NSRect) {
        let cx = rect.midX
        let cy = rect.midY
        switch id {
        case "ember": // skull
            let skull = NSBezierPath(ovalIn: NSRect(x: cx - 4.2, y: cy - 5.2, width: 8.4, height: 7.2))
            skull.appendRoundedRect(
                NSRect(x: cx - 3.2, y: cy + 1.2, width: 6.4, height: 3.2),
                xRadius: 1.2,
                yRadius: 1.2
            )
            skull.fill()
            NSColor(calibratedRed: 0.91, green: 0.36, blue: 0.30, alpha: 1).setFill()
            NSBezierPath(ovalIn: NSRect(x: cx - 2.6, y: cy - 2.4, width: 1.8, height: 1.8)).fill()
            NSBezierPath(ovalIn: NSRect(x: cx + 0.8, y: cy - 2.4, width: 1.8, height: 1.8)).fill()
            NSColor.white.withAlphaComponent(0.95).setFill()
        case "tide":
            let wave = NSBezierPath()
            wave.lineWidth = 1.6
            wave.lineCapStyle = .round
            for offset: CGFloat in [ -2.2, 1.6 ] {
                wave.move(to: NSPoint(x: rect.minX + 3.5, y: cy + offset))
                wave.curve(
                    to: NSPoint(x: cx, y: cy + offset),
                    controlPoint1: NSPoint(x: cx - 3, y: cy + offset - 2.2),
                    controlPoint2: NSPoint(x: cx - 1.5, y: cy + offset + 2.2)
                )
                wave.curve(
                    to: NSPoint(x: rect.maxX - 3.5, y: cy + offset),
                    controlPoint1: NSPoint(x: cx + 1.5, y: cy + offset - 2.2),
                    controlPoint2: NSPoint(x: cx + 3, y: cy + offset + 2.2)
                )
            }
            wave.stroke()
        case "orchid":
            let path = NSBezierPath()
            path.move(to: NSPoint(x: cx, y: rect.minY + 3.5))
            path.line(to: NSPoint(x: rect.maxX - 4, y: cy - 2))
            path.line(to: NSPoint(x: cx, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: rect.minX + 4, y: cy - 2))
            path.close()
            path.fill()
        case "citrus":
            NSBezierPath(ovalIn: NSRect(x: cx - 3, y: cy - 3, width: 6, height: 6)).fill()
            let rays = NSBezierPath()
            rays.lineWidth = 1.4
            rays.lineCapStyle = .round
            for angle in stride(from: 0.0, to: .pi * 2, by: .pi / 4) {
                let inner = NSPoint(x: cx + 4.2 * cos(angle), y: cy + 4.2 * sin(angle))
                let outer = NSPoint(x: cx + 6.8 * cos(angle), y: cy + 6.8 * sin(angle))
                rays.move(to: inner)
                rays.line(to: outer)
            }
            rays.stroke()
        case "arctic":
            let path = NSBezierPath()
            path.move(to: NSPoint(x: cx, y: rect.minY + 3.5))
            path.line(to: NSPoint(x: rect.maxX - 3.5, y: cy))
            path.line(to: NSPoint(x: cx, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: rect.minX + 3.5, y: cy))
            path.close()
            path.fill()
        case "meadow": // house
            let path = NSBezierPath()
            path.move(to: NSPoint(x: cx, y: rect.minY + 3.5))
            path.line(to: NSPoint(x: rect.maxX - 3.5, y: cy - 0.5))
            path.line(to: NSPoint(x: rect.maxX - 5, y: cy - 0.5))
            path.line(to: NSPoint(x: rect.maxX - 5, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: cx + 1.4, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: cx + 1.4, y: cy + 1.5))
            path.line(to: NSPoint(x: cx - 1.4, y: cy + 1.5))
            path.line(to: NSPoint(x: cx - 1.4, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: rect.minX + 5, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: rect.minX + 5, y: cy - 0.5))
            path.line(to: NSPoint(x: rect.minX + 3.5, y: cy - 0.5))
            path.close()
            path.fill()
        case "magma":
            let path = NSBezierPath()
            path.move(to: NSPoint(x: rect.minX + 3.5, y: rect.maxY - 4))
            path.line(to: NSPoint(x: cx - 2, y: cy - 1))
            path.line(to: NSPoint(x: cx + 1, y: cy + 2))
            path.line(to: NSPoint(x: cx + 3.5, y: rect.minY + 4))
            path.line(to: NSPoint(x: rect.maxX - 3.5, y: rect.maxY - 4))
            path.close()
            path.fill()
        case "ink":
            let path = NSBezierPath()
            path.move(to: NSPoint(x: cx + 2, y: rect.minY + 3))
            path.line(to: NSPoint(x: cx - 3.5, y: cy + 0.5))
            path.line(to: NSPoint(x: cx - 0.5, y: cy + 0.5))
            path.line(to: NSPoint(x: cx - 2, y: rect.maxY - 3))
            path.line(to: NSPoint(x: cx + 3.5, y: cy - 0.5))
            path.line(to: NSPoint(x: cx + 0.5, y: cy - 0.5))
            path.close()
            path.fill()
        case "rose":
            let path = NSBezierPath()
            path.move(to: NSPoint(x: cx, y: rect.minY + 3.5))
            path.line(to: NSPoint(x: cx + 1.6, y: cy - 1.2))
            path.line(to: NSPoint(x: rect.maxX - 3.5, y: cy - 1.2))
            path.line(to: NSPoint(x: cx + 2.2, y: cy + 1.2))
            path.line(to: NSPoint(x: cx + 3.2, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: cx, y: cy + 2.2))
            path.line(to: NSPoint(x: cx - 3.2, y: rect.maxY - 3.5))
            path.line(to: NSPoint(x: cx - 2.2, y: cy + 1.2))
            path.line(to: NSPoint(x: rect.minX + 3.5, y: cy - 1.2))
            path.line(to: NSPoint(x: cx - 1.6, y: cy - 1.2))
            path.close()
            path.fill()
        case "slate": // office building
            let building = NSBezierPath(roundedRect: NSRect(x: cx - 4.5, y: cy - 5, width: 9, height: 10.5), xRadius: 0.8, yRadius: 0.8)
            building.fill()
            NSColor(calibratedRed: 0.38, green: 0.49, blue: 0.55, alpha: 1).setFill()
            for row in 0..<3 {
                for col in 0..<2 {
                    let x = cx - 2.6 + CGFloat(col) * 2.8
                    let y = cy - 3.4 + CGFloat(row) * 2.6
                    NSBezierPath(rect: NSRect(x: x, y: y, width: 1.6, height: 1.5)).fill()
                }
            }
            NSColor.white.withAlphaComponent(0.95).setFill()
        default: // shield fallback
            let path = NSBezierPath()
            path.move(to: NSPoint(x: cx, y: rect.minY + 3))
            path.line(to: NSPoint(x: rect.maxX - 4, y: rect.minY + 5.5))
            path.line(to: NSPoint(x: rect.maxX - 4, y: cy + 1))
            path.curve(
                to: NSPoint(x: cx, y: rect.maxY - 3),
                controlPoint1: NSPoint(x: rect.maxX - 4, y: cy + 4),
                controlPoint2: NSPoint(x: cx + 3, y: rect.maxY - 5)
            )
            path.curve(
                to: NSPoint(x: rect.minX + 4, y: cy + 1),
                controlPoint1: NSPoint(x: cx - 3, y: rect.maxY - 5),
                controlPoint2: NSPoint(x: rect.minX + 4, y: cy + 4)
            )
            path.line(to: NSPoint(x: rect.minX + 4, y: rect.minY + 5.5))
            path.close()
            path.fill()
        }
    }

    private static func color(hex: String?) -> NSColor? {
        guard var value = hex?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else { return nil }
        if value.hasPrefix("#") { value.removeFirst() }
        guard value.count == 6, let int = UInt32(value, radix: 16) else { return nil }
        let r = CGFloat((int >> 16) & 0xff) / 255
        let g = CGFloat((int >> 8) & 0xff) / 255
        let b = CGFloat(int & 0xff) / 255
        return NSColor(srgbRed: r, green: g, blue: b, alpha: 1)
    }
}
