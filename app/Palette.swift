import AppKit
import SwiftUI

// The colours of the model's things, as the views wear them (APP-B-1: the model types carried SwiftUI colours
// before; the rules themselves need none).

extension Reservation {
    /// Colours avoid the memory chart's grey, blue, orange and red. The same purpose always gets the
    /// same colour (a stable hash, not Swift's per-launch one), in the blocks and in the list.
    static let palette: [Color] = [.teal, .purple, .pink, .indigo, Color(red: 0.84, green: 0.62, blue: 0.0), .brown, .green]
    var color: Color { Reservation.palette[Reservation.colorIndex(purpose)] }
    /// With the resources on, every reservation wears its agent's colour (D11, 02 §3.8.3): three hues kept away
    /// from the resource and state hues, then the same three a step lighter; gray for an agent not known (a
    /// record written before the key existed). Light and dark tones differ, so the scheme is passed in.
    static let agentLight: [Color] = [0x0E9021, 0x8A3D24, 0x986AC5, 0x7BC98A, 0xD08A5E, 0xCDA0EE].map(Reservation.rgb)
    static let agentDark: [Color] = [0x7E9A2E, 0x9C4B36, 0x9580C4, 0xB5CF70, 0xD99A82, 0xCBB0F5].map(Reservation.rgb)
    static func rgb(_ h: Int) -> Color {
        Color(red: Double((h >> 16) & 0xFF) / 255, green: Double((h >> 8) & 0xFF) / 255, blue: Double(h & 0xFF) / 255)
    }
    func agentColor(dark: Bool) -> Color {
        guard agentSlot >= 0 else { return dark ? Reservation.rgb(0x6E6E73) : Reservation.rgb(0xA3A3A8) }
        return (dark ? Reservation.agentDark : Reservation.agentLight)[agentSlot]
    }
    /// The colour a block, a row's swatch and the card wear: the purpose's, or with the resources on the agent's.
    func tint(dark: Bool) -> Color { (agentColor(dark: dark))}
}

extension Pressure {
    var color: Color { switch self { case .warn: .yellow; case .critical: .red; default: .green } }
}

extension Resource {
    /// The resource hues (02 §3.4): blue, teal, violet, magenta, and the network's navy (light) or steel blue (dark),
    /// chosen with the dataviz validator in NET N4 against the four, the six agent colours, red, amber and the memory
    /// chart's grey and orange. Agents never wear them (§3.8.3).
    var color: Color {
        switch self {
        case .memory: Color(red: 0.0, green: 0.53, blue: 1.0)
        case .cpu: Color(red: 0.0, green: 0.66, blue: 0.70)
        case .gpu: Color(red: 0.62, green: 0.36, blue: 0.95)
        case .disk: Color(red: 0.90, green: 0.25, blue: 0.62)
        case .net: Resource.netColor
        }
    }
    static let netColor = Color(nsColor: NSColor(name: nil) { a in
        a.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(srgbRed: 0x2D / 255.0, green: 0x6B / 255.0, blue: 0xAB / 255.0, alpha: 1)
            : NSColor(srgbRed: 0x2B / 255.0, green: 0x48 / 255.0, blue: 0xA9 / 255.0, alpha: 1)
    })
}

extension Verdict {
    static func color(_ level: Int) -> Color { level >= 2 ? .red : level == 1 ? .yellow : .green }
}
