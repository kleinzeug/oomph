// The popup panel's frame (AppDelegate.position, frameStep): pure maths, no AppKit state, so it can be tested on its
// own (tools/popupframetest.swift, compiled with this file alone).
import CoreGraphics
import Foundation

enum PopupFrame {
    /// Below the menu bar, and above the screen's bottom and beside its edges.
    static let gap: CGFloat = 4
    static let margin: CGFloat = 6
    /// A size change the content animates (a click on a tile) is followed in this long, on .easeInOut's curve.
    static let duration = 0.2

    /// The top edge of the panel: just below the status item, never above the visible frame (the menu bar).
    static func top(icon: CGRect, visible: CGRect) -> CGFloat { min(icon.minY, visible.maxY) - gap }

    /// The height the popup may take: from its top edge down to the bottom of the visible frame.
    static func room(icon: CGRect, visible: CGRect) -> CGFloat { top(icon: icon, visible: visible) - visible.minY - margin }

    /// The panel's frame for content of `content`'s size: its top edge under the status item (`icon`, in screen
    /// coordinates), centred under it and kept inside the visible frame, as tall as the content in whole points (the
    /// top edge stays on its pixel) and at most the room; `clamped` when the content is taller than the room.
    static func target(icon: CGRect, visible: CGRect, content: CGSize) -> (frame: CGRect, clamped: Bool) {
        let top = top(icon: icon, visible: visible)
        let room = top - visible.minY - margin
        var x = icon.midX - content.width / 2
        x = max(visible.minX + margin, min(x, visible.maxX - content.width - margin))
        let height = min(content.height, room).rounded(.up)
        return (CGRect(x: x, y: top - height, width: content.width, height: height), content.height > room)
    }

    /// SwiftUI's .easeInOut (the cubic Bézier (0.42, 0) (0.58, 1)) at time `p` in 0…1: its x solved for p, then its y.
    static func ease(_ p: Double) -> Double {
        let p = min(max(p, 0), 1)
        func bez(_ t: Double, _ a: Double, _ b: Double) -> Double { 3 * (1 - t) * (1 - t) * t * a + 3 * (1 - t) * t * t * b + t * t * t }
        var lo = 0.0, hi = 1.0
        for _ in 0..<24 { let m = (lo + hi) / 2; if bez(m, 0.42, 0.58) < p { lo = m } else { hi = m } }
        return bez((lo + hi) / 2, 0, 1)
    }

    /// One display frame of the panel's animation from `from` to `to`, `p` of the way in time: only the height moves,
    /// in whole points; the top edge, the left edge and the width are the target's from the first frame on, so the
    /// top stays pinned under the icon whatever frame the animation started from. At p ≥ 1 it is `to` exactly.
    static func step(from: CGRect, to: CGRect, progress p: Double) -> CGRect {
        guard p < 1 else { return to }
        let e = CGFloat(ease(p))
        let height = (from.height + (to.height - from.height) * e).rounded()
        return CGRect(x: to.minX, y: to.maxY - height, width: to.width, height: height)
    }
}
