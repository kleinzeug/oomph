import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// The time axis every chart row shares (roadmap 02 §8): where a moment lies across the plot and back
/// (the hover's inversion), the clock-aligned grid and its labels, a row's history bucketed into screen
/// columns with its away spans, the no-data hatch and the not-received dots behind the series, and the
/// incident rules. x is a blend of a linear axis (the last 10^lgRange seconds) and a log axis over all
/// history (blend 0 → 1), both animatable: a row draws only its own series on the axis it is handed, so
/// every row morphs alike when the range changes. The numbers are `oomph top`'s too (tools/vectors/chart.json).
struct TimeAxis {
    var now: Double
    var first: Double            // where the ∞ axis begins (`start`)
    var lgRange: Double          // log10 of the linear range, seconds
    var blend: Double            // 0 = linear, 1 = log

    var animatableData: AnimatablePair<Double, Double> {
        get { AnimatablePair(lgRange, blend) }
        set { lgRange = newValue.first; blend = newValue.second }
    }

    /// Where the ∞ axis begins: the oldest point loaded, or another machine's oldest sample as it reported
    /// it, so the axis does not rescale while history arrives (roadmap 01 §3.5).
    static func start(oldest: Double?, firstPoint: Double?, now: Double) -> Double {
        guard let o = oldest else { return firstPoint ?? now }
        return min(o, firstPoint ?? o)
    }

    static let minAge: Double = 300          // ages below this share the right edge of the log axis
    static let buckets = 360                 // screen columns a row's history is bucketed into
    // grid levels, coarse first: a week, a day, 6 h, 1 h, 15 min, 5 min, 1 min (local time)
    static let levels: [Double] = [604800, 86400, 21600, 3600, 900, 300, 60]

    struct Band: Identifiable { let id: Int; let from: Double; let to: Double }
    struct GridLine: Identifiable { let id: Double; let x: Double; let alpha: Double }
    struct Label { let x: Double; let text: String }
    /// One screen column of a row's history: its point, and whether a gap parts it from the older
    /// (gapBefore) or the newer (gapAfter) neighbour, where the row's area drops to zero.
    struct Column<P> { let x: Double; let p: P; let gapBefore: Bool; let gapAfter: Bool }

    /// Time → x in 0…1 (1 = now) for the current blend.
    func mapper() -> (Double) -> Double {
        TimeAxis.mapper(now: now, first: first, lgRange: lgRange, blend: blend)
    }

    /// Linear: the last 10^lgRange s. Log: all history, ages under minAge at the right edge.
    /// Shared with `oomph top` (tools/vectors/chart.json).
    static func mapper(now: Double, first: Double, lgRange: Double, blend b: Double) -> (Double) -> Double {
        let r = pow(10, lgRange), m = TimeAxis.minAge
        let span = log10(max(now - first, 3600) / m)
        return { t in
            let a = max(now - t, 0)
            return (1 - b) * (1 - a / r) + b * (1 - log10(max(a, m) / m) / span)
        }
    }

    /// Time for x (the mapper is monotonic, so bisection inverts it). Shared with `oomph top`.
    func time(at u: Double, _ f: (Double) -> Double) -> Double {
        var lo = first - 1, hi = now
        if u >= f(hi) { return hi }
        if u <= f(lo) { return lo }
        for _ in 0..<50 {
            let mid = (lo + hi) / 2
            if f(mid) < u { lo = mid } else { hi = mid }
        }
        return (lo + hi) / 2
    }

    // MARK: columns and away spans

    /// A row's history (oldest first) bucketed into screen columns, each reduced to one point (the
    /// worst, so spikes survive), breaking at every gap instead of bridging it; one point past the left
    /// edge is kept. Oldest first, x clamped into the plot.
    func columns<P>(_ points: [P], time: (P) -> Double, gaps: [Gap], _ f: (Double) -> Double,
                    reduce: (ArraySlice<P>) -> P) -> [Column<P>] {
        var cols: [(x: Double, p: P)] = []
        var gi = gaps.count - 1
        var bucket: [P] = [], bucketCol = Int.min, bucketX = 0.0
        var segBreaks: Set<Int> = []                  // indices in cols that start a new segment (older side)
        func flush() {
            if !bucket.isEmpty { cols.append((bucketX, reduce(ArraySlice(bucket)))) }
            bucket = []
        }
        var prevT = Double.infinity
        for p in points.reversed() {
            let t = time(p)
            let x = f(t)
            // a gap between this point and the newer one?
            var broke = false
            while gi >= 0 && gaps[gi].from >= t {
                if gaps[gi].to <= prevT { broke = true }
                gi -= 1
            }
            let col = Int((x * Double(TimeAxis.buckets)).rounded(.down))
            if broke || col != bucketCol {
                flush()
                if broke { segBreaks.insert(cols.count) }
                bucketCol = col; bucketX = x
            }
            bucket.append(p)
            prevT = t
            if x < 0 { break }                        // one point past the left edge, clamped below
        }
        flush()
        let n = cols.count
        return stride(from: n - 1, through: 0, by: -1).map { (i: Int) -> Column<P> in
            Column(x: min(max(cols[i].x, 0), 1), p: cols[i].p,
                   gapBefore: i != n - 1 && segBreaks.contains(i + 1), gapAfter: i != 0 && segBreaks.contains(i))
        }
    }

    /// The away spans of a row's columns: a run of columns whose point was away, ended by one that was
    /// not, by a gap, or by now.
    static func awayBands<P>(_ cols: [Column<P>], away: (P) -> Bool) -> [Band] {
        var out: [Band] = []
        var start: Double?
        for (k, c) in cols.enumerated() {
            let isAway = away(c.p)
            if isAway { if start == nil { start = c.x } }
            if (!isAway || c.gapAfter || k == cols.count - 1), let s = start {
                out.append(Band(id: out.count, from: s, to: c.x)); start = nil   // the last column closes any band
            }
        }
        return out
    }

    /// The no-data stretches on screen, or with `missing` the ones not received from another machine.
    static func gapBands(_ gaps: [Gap], _ f: (Double) -> Double, missing: Bool = false) -> [Band] {
        var out: [Band] = []
        for g in gaps where (g.kind != .noData) == missing {
            let a = max(f(g.from), 0), b = min(f(g.to), 1)
            if b > a { out.append(Band(id: out.count, from: a, to: b)) }
        }
        return out
    }

    // MARK: grid, labels and incident rules

    /// Clock-aligned lines at every level, faded by their on-screen spacing: lines closer than a
    /// few pixels vanish, so the log axis shows its decades of grids without turning solid.
    func gridLines(_ f: (Double) -> Double, plotW: Double) -> [GridLine] {
        let tz = Double(TimeZone.current.secondsFromGMT())
        var alpha: [Double: (x: Double, a: Double)] = [:]
        for unit in TimeAxis.levels {
            let offset = unit == 604800 ? 4 * 86400.0 : 0   // weeks start on Monday (1970-01-01 was a Thursday)
            var t = ((now + tz - offset) / unit).rounded(.down) * unit - tz + offset
            var guardN = 0
            while guardN < 400 {
                guardN += 1
                let x = f(t)
                if x < 0 { break }
                let spacing = (x - f(t - unit)) * plotW
                if spacing < 3 { break }                     // only gets denser further left
                let s = min(max((spacing - 3) / 37, 0), 1)   // 3 px → invisible, 40 px → full
                let a = 0.2 * s * s * (3 - 2 * s)
                if a > (alpha[t]?.a ?? 0) { alpha[t] = (x, a) }
                t -= unit
            }
        }
        return alpha.map { GridLine(id: $0.key, x: $0.value.x, alpha: $0.value.a) }.filter { $0.x <= 0.995 }
    }

    /// Labels on grid lines, coarsest first, skipping any that would crowd an earlier one.
    func axisLabels(_ f: (Double) -> Double, plotW: Double) -> [Label] {
        let tz = Double(TimeZone.current.secondsFromGMT())
        let minGap = 46 / plotW
        var out: [Label] = []
        for unit in TimeAxis.levels {
            let offset = unit == 604800 ? 4 * 86400.0 : 0
            var t = ((now + tz - offset) / unit).rounded(.down) * unit - tz + offset
            var guardN = 0
            while guardN < 400 {
                guardN += 1
                let x = f(t)
                if x < 0 { break }
                if (x - f(t - unit)) * plotW < 20 { break }
                if x >= 0.03 && x <= 0.95 && !out.contains(where: { abs($0.x - x) < minGap }) {
                    out.append(Label(x: x, text: TimeAxis.label(t, unit: unit)))
                }
                t -= unit
            }
        }
        return out.sorted { $0.x < $1.x }
    }

    static let dayFmt: DateFormatter = { let f = DateFormatter(); f.dateFormat = "EEE d"; return f }()
    static let timeFmt: DateFormatter = { let f = DateFormatter(); f.dateFormat = "HH:mm"; return f }()
    static func label(_ t: Double, unit: Double) -> String {
        let d = Date(timeIntervalSince1970: t)
        return unit >= 86400 ? dayFmt.string(from: d) : timeFmt.string(from: d)
    }

    /// Where incidents start, on screen.
    static func incidentXs(_ incidents: [Incident], _ f: (Double) -> Double) -> [Double] {
        incidents.map { f($0.start) }.filter { $0 >= 0 && $0 <= 1 }
    }

    @ChartContentBuilder static func gridMarks(_ lines: [GridLine], color: Color, scale: Double) -> some ChartContent {
        ForEach(lines) { (l: GridLine) in
            RuleMark(x: .value("grid", l.x))
                .lineStyle(StrokeStyle(lineWidth: 0.5))
                .foregroundStyle(color.opacity(l.alpha * scale))
        }
    }

    @ChartContentBuilder static func incidentMarks(_ xs: [Double]) -> some ChartContent {
        ForEach(xs, id: \.self) { (x: Double) in
            RuleMark(x: .value("incident", x)).foregroundStyle(Color.red)
        }
    }

    // MARK: away bands and no-data hatching

    /// Away bands and no-data stretches, drawn behind the series in one Canvas: stretches closer
    /// than 2 px merge (a Mac that keeps dozing off reads as one calm band, not a grey comb), and
    /// one hatch pattern, anchored to the plot, shows through all no-data stretches.
    static func bandLayer(_ proxy: ChartProxy, away: [Band], gaps: [Band], missing: [Band]) -> some View {
        GeometryReader { g in
            let plot = proxy.plotFrame.map { g[$0] } ?? CGRect(origin: .zero, size: g.size)
            Canvas { ctx, size in
                let W = Double(size.width)
                let (grey, hatched) = TimeAxis.calmBands(away: away.map { ($0.from * W, $0.to * W) },
                                                         gaps: gaps.map { ($0.from * W, $0.to * W) }, tolerance: 2)
                var greyPath = Path(), hatchPath = Path()
                for (a, b) in grey { greyPath.addRect(CGRect(x: a, y: 0, width: max(b - a, 1), height: size.height)) }
                for (a, b) in hatched { hatchPath.addRect(CGRect(x: a, y: 0, width: max(b - a, 1), height: size.height)) }
                ctx.fill(greyPath, with: .color(.gray.opacity(0.15)))
                ctx.fill(hatchPath, with: .color(.gray.opacity(0.06)))
                var c = ctx
                c.clip(to: hatchPath)
                c.stroke(TimeAxis.hatchLines(in: CGRect(origin: .zero, size: size)), with: .color(.gray.opacity(0.45)), lineWidth: 1)
                if !missing.isEmpty { TimeAxis.drawMissing(ctx, missing.map { ($0.from * W, $0.to * W) }, height: size.height) }
            }
            .frame(width: plot.width, height: plot.height)
            .offset(x: plot.minX, y: plot.minY)
        }
        .allowsHitTesting(false)
    }

    /// Merges spans (in px) closer than `tolerance`. Grey: away spans, bridged by no-data stretches
    /// that touch them (asleep while away); a no-data stretch with nobody away near it stays white.
    /// Shared with `oomph top` (tools/vectors/chart.json).
    static func calmBands(away: [(Double, Double)], gaps: [(Double, Double)], tolerance: Double)
        -> (grey: [(Double, Double)], hatched: [(Double, Double)]) {
        func merge(_ spans: [(Double, Double, Bool)]) -> [(Double, Double, Bool)] {
            var out: [(Double, Double, Bool)] = []
            for s in spans.sorted(by: { $0.0 < $1.0 }) {
                if let l = out.last, s.0 - l.1 <= tolerance {
                    out[out.count - 1] = (l.0, max(l.1, s.1), l.2 || s.2)
                } else {
                    out.append(s)
                }
            }
            return out
        }
        let grey = merge(away.map { ($0.0, $0.1, true) } + gaps.map { ($0.0, $0.1, false) }).filter(\.2).map { ($0.0, $0.1) }
        return (grey, merge(gaps.map { ($0.0, $0.1, true) }).map { ($0.0, $0.1) })
    }

    /// Stretches this dashboard has not received from another machine: a dotted field between
    /// dashed edges, distinct from the hatch of *no data* (roadmap 01 §3.5).
    static func drawMissing(_ ctx: GraphicsContext, _ spans: [(Double, Double)], height: CGFloat) {
        var field = Path(), edges = Path()
        for (a, b) in spans where b > a {
            let x0 = CGFloat(a), x1 = CGFloat(b)
            field.addRect(CGRect(x: x0, y: 0, width: max(x1 - x0, 1), height: height))
            for x in [x0, x1] { edges.move(to: CGPoint(x: x, y: 0)); edges.addLine(to: CGPoint(x: x, y: height)) }
        }
        ctx.fill(field, with: .color(.gray.opacity(0.05)))
        var c = ctx
        c.clip(to: field)
        c.fill(TimeAxis.dots(in: field.boundingRect, spacing: 4), with: .color(.gray.opacity(0.55)))
        ctx.stroke(edges, with: .color(.gray.opacity(0.5)), style: StrokeStyle(lineWidth: 0.75, dash: [2, 2]))
    }

    /// Small dots on a grid anchored at the origin, over `r`.
    static func dots(in r: CGRect, spacing: CGFloat) -> Path {
        var p = Path()
        let d: CGFloat = spacing > 3.5 ? 1.2 : 1.0
        var y: CGFloat = (r.minY / spacing).rounded(.down) * spacing + spacing / 2
        while y < r.maxY {
            var x: CGFloat = (r.minX / spacing).rounded(.down) * spacing + spacing / 2
            while x < r.maxX {
                p.addEllipse(in: CGRect(x: x - d / 2, y: y - d / 2, width: d, height: d))
                x += spacing
            }
            y += spacing
        }
        return p
    }

    /// Diagonal hatch lines over `r`, on a grid anchored at the origin: clipped to several shapes,
    /// they form one continuous pattern.
    static func hatchLines(in r: CGRect, spacing: CGFloat = 6) -> Path {
        var p = Path()
        var c = ((r.minX + r.minY) / spacing).rounded(.down) * spacing
        while c <= r.maxX + r.maxY {
            p.move(to: CGPoint(x: c - r.maxY, y: r.maxY))
            p.addLine(to: CGPoint(x: c - r.minY, y: r.minY))
            c += spacing
        }
        return p
    }
}

// MARK: - Memory chart
