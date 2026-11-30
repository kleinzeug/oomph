import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// One resource tile (roadmap 02 §3.4.1, §3.7.8): name and its one flag, the reading, a meter (a tank for
/// Disk, which fills as things get better), the biggest consumer. The focus has the strong highlight, every
/// other shown resource a light one; a flag of rank 1 to 5 colours the border, never the fill.
struct ResourceTile: View {
    enum Role { case focus, shown, plain }
    let resource: Resource
    let tile: Tile
    let role: Role
    let chevron: Bool          // the focus shown alone: a click opens its biggest consumers
    let open: Bool             // and they are open
    let compact: Bool          // level 3 and up: no line 4, the chevron moves to line 1
    var shake = 0
    var help = ""

    var body: some View {
        let c = resource.color
        let border: Color = tile.level >= 2 ? .red : tile.level == 1 ? .orange
            : role == .focus ? c.opacity(0.6) : role == .shown ? c.opacity(0.3) : Color.primary.opacity(0.08)
        // a selected tile's border is thicker (1.15.2): 2 pt the focus, 1.5 the others shown, 1 the rest; a warning's 1.5 at least
        let lineWidth: CGFloat = max(role == .focus ? 2 : role == .shown ? 1.5 : 1, tile.level > 0 ? 1.5 : 1)
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 3) {
                Text(resource.name).font(.system(size: 10.5, weight: .semibold)).lineLimit(1).fixedSize()
                    .foregroundStyle(role == .focus ? Color.primary : Color.secondary)
                Spacer(minLength: 2)
                ViewThatFits(in: .horizontal) { flag(0); flag(1); flag(2); flag(3); flag(4) }
                if chevron && compact { arrow }
            }
            reading
            meter.padding(.vertical, 1)
            if !compact { line4 }
        }
        .padding(.horizontal, 7).padding(.vertical, 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 7, style: .continuous)
            .fill(role == .focus ? c.opacity(0.10) : role == .shown ? c.opacity(0.045) : Color.primary.opacity(0.025)))
        .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(border, lineWidth: lineWidth))
        .modifier(ShakeEffect(animatableData: CGFloat(shake)))
        .help(help)
    }

    var arrow: some View {
        Image(systemName: open ? "chevron.up" : "chevron.down").font(.system(size: 7, weight: .bold)).foregroundStyle(.secondary)
    }

    /// The reading, or its short form where the tile is too narrow for it (five tiles, NET 12.15).
    @ViewBuilder var reading: some View {
        let long = Text(tile.reading).font(.system(size: 13, weight: .semibold)).monospacedDigit().lineLimit(1)
        if let s = tile.short, s != tile.reading {
            ViewThatFits(in: .horizontal) {
                long.fixedSize()
                Text(s).font(.system(size: 13, weight: .semibold)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.75)
            }
        } else {
            long.minimumScaleFactor(0.75)
        }
    }

    /// Line 4: the biggest consumer, or the network's note (the stale hint, "metered?", "line not tested").
    var line4: some View {
        HStack(spacing: 2) {
            if let n = tile.note {
                let style: Color = n.hasPrefix("seen") || n == "metered?" ? Color.orange : Color.secondary
                // "line not tested", else "not tested"; "seen 940 > 500", else "seen 940" (the tooltip has the rest)
                let shorter: String = n == "line not tested" ? "not tested" : n.components(separatedBy: " > ").first ?? n
                ViewThatFits(in: .horizontal) {
                    Text(n).lineLimit(1).fixedSize().foregroundStyle(style)
                    Text(shorter).lineLimit(1).truncationMode(.tail).foregroundStyle(style)
                }
            } else {
                Text(tile.top.map(ResourceTile.friendly) ?? " ").lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 0)
            if chevron { arrow }
        }
        .font(.system(size: 10)).foregroundStyle(.secondary)
    }

    /// The flag slot (§3.4.1), drawn from Tile.flagParts (APP-A-8: the parts the vectors pin).
    @ViewBuilder func flag(_ short: Int) -> some View {
        HStack(spacing: 2) {
            ForEach(Array(tile.flagParts(short).enumerated()), id: \.offset) { _, p in
                switch p.ink {
                case .secondary: Text(p.text).foregroundStyle(.secondary)
                case .primary: Text(p.text).foregroundStyle(Color.primary)
                case .red: Text(p.text).foregroundStyle(Color.red)
                case .orange: Text(p.text).foregroundStyle(Color.orange)
                case .resource: Text(p.text).foregroundStyle(resource.color)
                }
            }
        }
        .font(.system(size: 9.5)).lineLimit(1).fixedSize()
    }

    @ViewBuilder var meter: some View {
        let frac = CGFloat(min(max(tile.meter, 0), 1))
        if resource == .disk {
            GeometryReader { g in
                let w: CGFloat = g.size.width
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2).fill(resource.color.opacity(0.55)).frame(width: max(w * frac, frac > 0 ? 1.5 : 0))
                    RoundedRectangle(cornerRadius: 2).strokeBorder(resource.color.opacity(0.7), lineWidth: 0.75)
                }
            }
            .frame(height: 6)
        } else {
            GeometryReader { g in
                let w: CGFloat = g.size.width
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.primary.opacity(0.1))
                    Capsule().fill(resource.color.opacity(0.85)).frame(width: max(w * frac, frac > 0 ? 2 : 0))
                }
            }
            .frame(height: 3).padding(.vertical, 1.5)
        }
    }

    /// "com.apple.WebKit.WebContent" → "WebKit.WebContent".
    static func friendly(_ n: String) -> String {
        let parts = n.split(separator: ".")
        guard parts.count >= 3, ["com", "org", "net", "io", "de", "app"].contains(parts[0].lowercased()) else { return n }
        return parts.dropFirst(2).joined(separator: ".")
    }
}

/// The standard 0.2 s "no" of a refused ⌘-click: 2 pt left and right, twice.
struct ShakeEffect: GeometryEffect {
    var animatableData: CGFloat
    func effectValue(size: CGSize) -> ProjectionTransform {
        ProjectionTransform(CGAffineTransform(translationX: 2 * sin(animatableData * .pi * 4), y: 0))
    }
}

struct Stat: View {
    let label: String, value: String
    var warn = false
    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(value).font(.system(size: 13, weight: .semibold)).monospacedDigit().foregroundStyle(warn ? .red : .primary)
            Text(label).font(.system(size: 10)).foregroundStyle(.secondary)
        }.frame(width: statColumn, alignment: .leading)  // the 4th column takes the rest (top app)
    }
}

// MARK: - Time axis
