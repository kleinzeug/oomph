// The popup panel's frame maths (app/PopupFrame.swift) on its own: compiled with that one file, no app, no screen.
//   xcrun swiftc -parse-as-library -o "$TMPDIR/popupframetest" app/PopupFrame.swift tools/popupframetest.swift && "$TMPDIR/popupframetest"
// What it holds: the top edge stays under the status item whatever the content's height and whatever frame an
// animation starts from; an animation moves only the bottom edge, in whole points, never past either end, and ends
// on its target exactly; a switch of tabs (one step) is one frame.
import CoreGraphics
import Foundation

@main
struct PopupFrameTest {
    static var failures = 0
    static func check(_ ok: Bool, _ what: String) {
        if !ok { failures += 1; print("FAIL  " + what) }
    }

    static func main() {
        // a 1512 x 982 screen with a 37 pt menu bar (a 14" MacBook Pro), a 1920 x 1080 one with 24 pt, the icon near the
        // right edge and in the middle
        let screens: [(visible: CGRect, icon: CGRect)] = [
            (CGRect(x: 0, y: 0, width: 1512, height: 945), CGRect(x: 1300, y: 945, width: 36, height: 37)),
            (CGRect(x: 0, y: 0, width: 1920, height: 1056), CGRect(x: 1880, y: 1056, width: 36, height: 24)),
            (CGRect(x: -1920, y: 200, width: 1920, height: 1056), CGRect(x: -1000, y: 1256, width: 36, height: 24)),
        ]
        let heights: [CGFloat] = [180, 412.5, 640, 733.3, 900, 1200]
        var steps = 0
        for s in screens {
            let top = PopupFrame.top(icon: s.icon, visible: s.visible)
            let room = PopupFrame.room(icon: s.icon, visible: s.visible)
            check(top == s.visible.maxY - PopupFrame.gap, "the top is \(PopupFrame.gap) pt under the menu bar")
            for h in heights {
                let (f, clamped) = PopupFrame.target(icon: s.icon, visible: s.visible, content: CGSize(width: 576, height: h))
                check(f.maxY == top, "target \(h): its top \(f.maxY) is \(top)")
                check(f.height == min(h, room).rounded(.up), "target \(h): whole points, at most the room")
                check(clamped == (h > room), "target \(h): clamped only when taller than the room")
                check(f.minX >= s.visible.minX + PopupFrame.margin && f.maxX <= s.visible.maxX - PopupFrame.margin,
                      "target \(h): inside the screen")
                check(f.minY >= s.visible.minY + PopupFrame.margin - 1, "target \(h): above the screen's bottom")
            }
            // every pair of heights, animated: the top never moves, the height moves one way only and in whole points
            for a in heights {
                for b in heights where a != b {
                    let from = PopupFrame.target(icon: s.icon, visible: s.visible, content: CGSize(width: 576, height: a)).frame
                    let to = PopupFrame.target(icon: s.icon, visible: s.visible, content: CGSize(width: 576, height: b)).frame
                    var last = from.height
                    for i in 0...14 {
                        let p = Double(i) / 12   // past 1 too: a late display frame
                        let f = PopupFrame.step(from: from, to: to, progress: p)
                        steps += 1
                        check(f.maxY == top, "\(a)→\(b) at \(p): the top \(f.maxY) stays \(top)")
                        check(f.minX == to.minX && f.width == to.width, "\(a)→\(b) at \(p): only the height moves")
                        check(f.height == f.height.rounded(), "\(a)→\(b) at \(p): whole points")
                        check(to.height > from.height ? f.height >= last : f.height <= last, "\(a)→\(b) at \(p): one way only")
                        check(f.height >= min(from.height, to.height) && f.height <= max(from.height, to.height),
                              "\(a)→\(b) at \(p): between the two")
                        if p >= 1 { check(f == to, "\(a)→\(b): ends on the target") }
                        last = f.height
                    }
                }
            }
            // an animation that starts from a frame whose top is elsewhere (the menu bar moved, or a frame set by
            // something else) does not slide back: its first step is already at the target's top
            let to = PopupFrame.target(icon: s.icon, visible: s.visible, content: CGSize(width: 576, height: 400)).frame
            let off = CGRect(x: to.minX - 30, y: to.minY + 25, width: 576, height: 600)
            check(PopupFrame.step(from: off, to: to, progress: 0).maxY == top, "a moved top is re-pinned at once")
            check(PopupFrame.step(from: off, to: to, progress: 0).minX == to.minX, "a moved left edge is re-pinned at once")
        }
        check(abs(PopupFrame.ease(0)) < 1e-6 && abs(PopupFrame.ease(1) - 1) < 1e-6 && abs(PopupFrame.ease(0.5) - 0.5) < 1e-6,
              "easeInOut: 0, ½ and 1")
        check(PopupFrame.ease(0.25) < 0.25 && PopupFrame.ease(0.75) > 0.75, "easeInOut: slow at both ends")
        print(failures == 0 ? "popupframetest: ok (\(steps) animation steps)" : "popupframetest: \(failures) FAILED")
        exit(failures == 0 ? 0 : 1)
    }
}
