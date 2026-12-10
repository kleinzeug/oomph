import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// The popup's memory chart. One view for every range, on the TimeAxis it is handed: a range switch
/// animates the axis, so the chart morphs and every point visibly travels to its new place. Each frame
/// re-buckets the preloaded history into ~360 columns; nothing is reloaded.
struct MemoryChart: View, Animatable {
    var points: [Point]          // oldest first, multi-resolution (Store.multires)
    var gaps: [Gap]
    var incidents: [Incident]
    var events: [ChartEvent]
    var ram: Double?
    var axis: TimeAxis
    /// The agents' reservations, drawn as a strip of blocks under the chart on the same time axis.
    var reservations: [ResBlock] = []
    var stripHeight: CGFloat = 0 // 0 = no strip
    /// With the resources on: the strip's head over its bands, a caption and a hairline that part it from the charts.
    var stripHead: CGFloat = 0
    /// With the resources on: the strip's bands, each with its blocks, the first tall (02 §3.7.6); none: the one
    /// memory strip of `reservations`. A small band's height; the reservation a row of the list points at.
    var bands: [(kind: Resource, blocks: [ResBlock])] = []
    var smallBand: CGFloat = 12
    var highlight: String? = nil
    /// The strip is the one empty band of a ledger with nothing booked in the 14 days kept (PopoverView.stripBands),
    /// and what it says: "No reservations", or nothing while another machine's ledger is on its way (its list says
    /// "fetching…"). Nil: the bands are of bookings.
    var emptyBand: String? = nil
    // With the resources on (roadmap 02 §3.7): the resource with the big chart, the small charts under it (in
    // tile order) and their height, and the scales the charts need from the current sample.
    var focus: Resource = .memory
    var rows: [Resource] = []
    var rowHeight: CGFloat = 22
    var cores: Double?
    var floors: (low: Double, crit: Double)?
    /// The network's (NET 12.15): the line's figure each way, what agents hold of it each way, and what of the download
    /// they can share (the band's scale).
    var netCap: (down: Double?, up: Double?) = (nil, nil)
    var netShare: (down: Double, up: Double) = (0, 0)
    var netLine: Double?
    /// The wired series' name: "Kernel" on a Linux tab (03 §3.9: the same field, `wired_gb`).
    var wiredName = "Wired"
    /// A Linux tab's facts (nil on a Mac's): its hover card keeps 03 §3.9's row budget (L3).
    var linux: LinuxTab.Facts? = nil
    @Environment(\.colorScheme) private var scheme
    /// The pointer's x over the chart (overlay coordinates), nil when it isn't hovering.
    @State private var hoverX: CGFloat? = renderHoverX
    /// The pointer over the reservation strip (strip coordinates).
    @State private var stripHover: CGPoint? = renderStripHover

    var animatableData: AnimatablePair<Double, Double> {
        get { axis.animatableData }
        set { axis.animatableData = newValue }
    }

    var now: Double { axis.now }

    static let series = ["Wired", "App", "Compressed", "Swap"]

    struct Entry: Identifiable { let id: Int; let x: Double; let kind: String; let gb: Double }

    var body: some View {
        GeometryReader { geo in
            let f = axis.mapper()
            let plotW = (MemoryChart.plotWidth(geo.size.width))
            let (entries, away) = columns(f)
            let gaps = TimeAxis.gapBands(self.gaps, f)
            let missing = TimeAxis.gapBands(self.gaps, f, missing: true)
            let grid = axis.gridLines(f, plotW: plotW)
            let labels = axis.axisLabels(f, plotW: plotW)
            VStack(spacing: MemoryChart.stripGap) {
                resourceChart(f, entries: entries, away: away, gaps: gaps, missing: missing, grid: grid, labels: labels)
                
                if !rows.isEmpty {
                    Color.clear.frame(height: rowsHeight).tourAnchor("rows")
                }
                if stripHeight > 0 {
                    Color.clear.frame(height: stripHeight + stripHead).tourAnchor("strip")
                }
            }
            // drawn over both: the strip needs the chart's plot frame, and the tooltips reach over
            // the other part (the chart's tooltip over the strip, the strip's over the chart)
            .overlayPreferenceValue(PlotRectKey.self) { plot in
                ZStack(alignment: .topLeading) {
                    if let plot {
                        if !rows.isEmpty {
                            rowsLayer(plot: plot, top: rowsTop(geo.size.height), mapper: f, grid: grid, labels: labels)
                        }
                        if stripHeight > 0 && stripHead > 0 { stripHeadLayer(top: geo.size.height - stripHeight - stripHead, width: geo.size.width) }
                        if stripHeight > 0 { stripLayer(plot: plot, top: geo.size.height - stripHeight, mapper: f, grid: grid, missing: missing) }
                        hoverLayer(plot: plot, mapper: f, stripTop: geo.size.height - stripHeight,
                                   rowsTop: rows.isEmpty ? nil : rowsTop(geo.size.height))
                        if stripHeight > 0 { stripCard(plot: plot, top: geo.size.height - stripHeight, width: geo.size.width, mapper: f) }
                    }
                }
                .frame(width: geo.size.width, height: geo.size.height, alignment: .topLeading)
            }
        }
    }

    static let seriesColors: [Color] = [.gray, .blue, .orange, .red]
    static let stripGap: CGFloat = 4

    // MARK: four resources (roadmap 02 §3.4.3, §3.7)

    /// The small charts' room: each with the gap above it.
    var rowsHeight: CGFloat { CGFloat(rows.count) * (rowHeight + 3) }
    /// Where the small charts begin, in a chart of height h: under the big chart, above the strip.
    func rowsTop(_ h: CGFloat) -> CGFloat { h - (stripHeight > 0 ? stripHeight + stripHead + MemoryChart.stripGap : 0) - rowsHeight }

    /// The focus's series, as the big chart and its legend name and colour them.
    var seriesStyle: (names: [String], colors: [Color]) {
        switch focus {
        case .memory: return (MemoryChart.series, MemoryChart.seriesColors)
        case .cpu: return (["System", "User"], [.gray, Resource.cpu.color])
        case .gpu: return (["Full speed", "Busy time", "Busy"],
                           [Resource.gpu.color, Resource.gpu.color.opacity(0.3), Resource.gpu.color.opacity(0.95)])
        case .disk: return (["Free", "Free line"], [Resource.disk.color.opacity(0.16), Resource.disk.color])
        case .net: return (["Down", "Up", "Down peak", "Up peak"],
                           [Resource.net.color.opacity(0.85), Resource.net.color.opacity(0.5), Resource.net.color, Resource.net.color.opacity(0.7)])
        }
    }

    /// The first of 1, 2, 4, 8 × 10ⁿ at or above v: the Disk row's scale (02 §3.4.3).
    static func niceStep(_ v: Double) -> Double {
        guard v > 0 else { return 1 }
        let e = pow(10, (log10(v)).rounded(.down))
        for m in [1.0, 2, 4, 8, 10] where m * e >= v - 1e-9 { return m * e }
        return 10 * e
    }

    /// The big chart's y scale: memory to the next 10 GB above RAM or the highest stack (02 §8), the cores with
    /// room for their dashed line, the GPU to 100 %, free disk on the Disk row's steps over the range in view.
    func yTop(_ entries: [Entry]) -> Double {
        var stack: [Double: Double] = [:]
        for e in entries where e.kind != "Busy" && e.kind != "Free line" { stack[e.x, default: 0] += e.gb }
        let peak = stack.values.max() ?? 0
        if focus == .net {          // one scale both ways (12.15): the figures and the busiest moment in view
            let most: Double = entries.map { abs($0.gb) }.max() ?? 0
            return Tile.netScale(max(netCap.down ?? 0, netCap.up ?? 0, most))
        }
        switch focus {
        case .memory: return max(10, (max(ram ?? 0, peak) / 10).rounded(.up) * 10)
        case .cpu: return max(cores ?? 0, peak, 1) * 1.08
        case .gpu: return 100
        case .disk: return MemoryChart.niceStep(max(peak, 2 * (floors?.low ?? 0), 1))
        case .net: return 1
        }
    }

    /// The focus's series by screen column (02 §3.4.3): for the rates each column's mean, the System part of
    /// the cores under the User part; the GPU at full speed solid, busy time faint with the busy line over
    /// it; free disk as a faint area under its line. Zero at both edges of every gap, as memory's.
    func resourceEntries(_ f: (Double) -> Double) -> [Entry] {
        let cols = axis.columns(points, time: { $0.id }, gaps: gaps, f, reduce: Store.worst)
        let kinds = seriesStyle.names
        var out: [Entry] = []
        var id = 0
        func v(_ x: Float?) -> Double { x.map { $0.isNaN ? 0 : Double($0) } ?? 0 }
        func add(_ x: Double, _ p: Point?) {
            var vals: [Double] = []
            switch focus {
            case .cpu:
                let busy = v(p?.cpu), sys = min(v(p?.cpuSys), busy)
                vals = [sys, busy - sys]
            case .gpu:
                let k = p?.gpuKind ?? 0, u = v(p?.gpu)
                vals = [k == 2 ? u : 0, k == 1 ? u : 0, k == 2 ? v(p?.gpuBusy) : 0]
            case .disk: vals = [v(p?.disk), v(p?.disk)]
            case .net:              // down above the axis, up mirrored below it; each column's mean and its peak
                let d = v(p?.netDown), u = v(p?.netUp)
                vals = [d, -u, max(d, v(p?.netDownPeak)), -max(u, v(p?.netUpPeak))]
            case .memory: return
            }
            for (k, name) in kinds.enumerated() { out.append(Entry(id: id, x: x, kind: name, gb: vals[k])); id += 1 }
        }
        for c in cols {
            if c.gapBefore { add(c.x - 1e-6, nil) }
            add(c.x, c.p)
            if c.gapAfter { add(c.x + 1e-6, nil) }
        }
        return out
    }

    @ChartContentBuilder func resourceMarks(_ entries: [Entry]) -> some ChartContent {
        ForEach(entries) { (e: Entry) in
            if e.kind == "Down" || e.kind == "Up" {     // the network: each from the axis, never stacked
                AreaMark(x: .value("time", e.x), yStart: .value("axis", 0.0), yEnd: .value("value", e.gb),
                         series: .value("kind", e.kind))
                    .foregroundStyle(by: .value("kind", e.kind))
            } else if e.kind == "Down peak" || e.kind == "Up peak" {
                LineMark(x: .value("time", e.x), y: .value("value", e.gb), series: .value("kind", e.kind))
                    .foregroundStyle(by: .value("kind", e.kind))
                    .lineStyle(StrokeStyle(lineWidth: 0.5))
            } else if e.kind == "Busy" || e.kind == "Free line" {
                LineMark(x: .value("time", e.x), y: .value("value", e.gb), series: .value("kind", e.kind))
                    .foregroundStyle(by: .value("kind", e.kind))
                    .lineStyle(StrokeStyle(lineWidth: 1))
            } else {
                AreaMark(x: .value("time", e.x), y: .value("value", e.gb))
                    .foregroundStyle(by: .value("kind", e.kind))
            }
        }
    }

    /// What the focus is measured against: RAM, the cores, a watched pool's "low" and "critical" floors.
    @ChartContentBuilder var capacityMarks: some ChartContent {
        if focus == .memory {
            ramMark
        } else if focus == .cpu, let n = cores {
            RuleMark(y: .value("cores", n))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                .foregroundStyle(Color.primary.opacity(0.6))
        } else if focus == .net {
            netCapacityMarks
        } else if focus == .disk, let fl = floors {
            RuleMark(y: .value("low", fl.low))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                .foregroundStyle(Color.orange.opacity(0.8))
            RuleMark(y: .value("critical", fl.crit))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                .foregroundStyle(Color.red.opacity(0.8))
        }
    }

    /// The network's lines (12.15): its figure each way dashed (down above, up below the axis), the agents' share thin,
    /// the axis itself.
    @ChartContentBuilder var netCapacityMarks: some ChartContent {
        RuleMark(y: .value("axis", 0.0)).lineStyle(StrokeStyle(lineWidth: 0.75)).foregroundStyle(Color.primary.opacity(0.45))
        if let d = netCap.down {
            RuleMark(y: .value("line down", d)).lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                .foregroundStyle(Color.primary.opacity(0.6))
        }
        if let u = netCap.up {
            RuleMark(y: .value("line up", -u)).lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                .foregroundStyle(Color.primary.opacity(0.6))
        }
        if netShare.down > 0 {
            RuleMark(y: .value("agents down", netShare.down)).lineStyle(StrokeStyle(lineWidth: 1))
                .foregroundStyle(Resource.net.color.opacity(0.9))
        }
        if netShare.up > 0 {
            RuleMark(y: .value("agents up", -netShare.up)).lineStyle(StrokeStyle(lineWidth: 1))
                .foregroundStyle(Resource.net.color.opacity(0.9))
        }
    }

    /// The big chart with the resources on: memory's four series, or the focus's, on an explicit y scale.
    @ViewBuilder
    func resourceChart(_ f: @escaping (Double) -> Double, entries: [Entry], away: [TimeAxis.Band], gaps: [TimeAxis.Band],
                       missing: [TimeAxis.Band], grid: [TimeAxis.GridLine], labels: [TimeAxis.Label]) -> some View {
        let rentries: [Entry] = focus == .memory ? entries : resourceEntries(f)
        let top: Double = yTop(rentries)
        let chart = resourceChart(f, rentries, top: top, away: away, gaps: gaps, missing: missing, grid: grid, labels: labels)
        // every label in a gutter of one width, whatever the focus or the machine: the plot (and the rows and the strip
        // drawn on its frame) spans the same x on every resource ("8" and "1.5k" no longer move its right edge)
        if focus == .net {          // the scale both ways, as magnitudes: ↓ above the axis, ↑ below it (12.15)
            chart.chartYAxis {
                AxisMarks(position: .trailing, values: [-top, -top / 2, 0, top / 2, top]) { (v: AxisValue) in
                    AxisGridLine()
                    AxisValueLabel { MemoryChart.gutterLabel(MemoryChart.netAxisLabel(v.as(Double.self) ?? 0)) }
                }
            }
        } else {
            chart.chartYAxis {
                AxisMarks(position: .trailing) { (v: AxisValue) in   // no ticks, as the network's: one spacing off the plot
                    AxisGridLine()
                    AxisValueLabel { MemoryChart.gutterLabel(MemoryChart.axisNumber(v.as(Double.self) ?? 0)) }
                }
            }
        }
    }

    /// The y labels' gutter right of the plot (with the resources on): wide enough for the widest label any resource
    /// draws ("↓500", "↑2.5k", "1.5k"); a longer one shrinks to fit instead of narrowing the plot.
    static let yGutter: CGFloat = 30
    /// The width the chart leaves of `w` for its plot: the gutter and the labels' spacing off it.
    static func plotWidth(_ w: CGFloat) -> CGFloat { max(w - yGutter - 4, 50) }
    static func gutterLabel(_ s: String) -> some View {
        Text(s).lineLimit(1).minimumScaleFactor(0.6).frame(width: yGutter, alignment: .leading)
    }
    /// A y label: as Charts writes it up to 999, then in thousands ("1.5k", "20k"), so it fits the gutter.
    static func axisNumber(_ v: Double) -> String {
        guard abs(v) >= 1000 else { return v.formatted() }
        let k = abs(v) / 1000
        return (v < 0 ? "-" : "") + (abs(k - k.rounded()) < 0.05 ? String(format: "%.0fk", k) : String(format: "%.1fk", k))
    }

    /// A label of the network's y axis: "↓200" above the axis, "↑200" below it, "0" on it.
    static func netAxisLabel(_ v: Double) -> String {
        abs(v) < 1e-9 ? "0" : (v > 0 ? "↓" : "↑") + (abs(v) >= 1000 ? axisNumber(abs(v)) : Tile.mbps(abs(v)))
    }

    func resourceChart(_ f: @escaping (Double) -> Double, _ rentries: [Entry], top: Double, away: [TimeAxis.Band],
                       gaps: [TimeAxis.Band], missing: [TimeAxis.Band], grid: [TimeAxis.GridLine],
                       labels: [TimeAxis.Label]) -> some View {
        let style = seriesStyle
        return Chart {
            TimeAxis.gridMarks(grid, color: .primary, scale: 1)
            if focus == .memory { areaMarks(rentries) } else { resourceMarks(rentries) }
            TimeAxis.gridMarks(grid, color: .white, scale: 0.45)
            capacityMarks
            TimeAxis.incidentMarks(TimeAxis.incidentXs(incidents, f))
        }
        .chartXScale(domain: 0...1)
        .chartYScale(domain: (focus == .net ? -top : 0)...top)
        .chartXAxis {
            AxisMarks(values: labels.map(\.x)) { _ in
                AxisTick(length: 3)
                AxisValueLabel { Text(" ").font(.system(size: 10)) }
            }
        }
        .chartForegroundStyleScale(domain: style.names, range: style.colors)
        .chartLegend(.hidden)
        .transaction { $0.animation = nil }
        .chartBackground { proxy in TimeAxis.bandLayer(proxy, away: away, gaps: gaps, missing: missing) }
        .chartOverlay { proxy in
            ZStack(alignment: .topLeading) {
                axisLabelLayer(proxy, labels: labels)
                hoverTracker(proxy)
            }
        }
    }

    /// A small chart's value of a point, and its scale (02 §3.4.3: memory used, cores busy, the GPU, free disk
    /// of the tile's pool; disk on its steps over all history, so it does not move with the range).
    func rowValue(_ r: Resource, _ p: Point) -> Float {
        switch r {
        case .memory: return Float(p.used)
        case .cpu: return p.cpu
        case .gpu: return p.gpu
        case .disk: return p.disk
        case .net: return p.netDown
        }
    }

    func rowScale(_ r: Resource) -> Double {
        switch r {
        case .memory: return max(ram ?? 0, points.map(\.used).max() ?? 0, 1)
        case .cpu: return max(cores ?? Double(points.map(\.cpuN).filter { !$0.isNaN }.max() ?? 1), 1)
        case .gpu: return 100
        case .disk:
            return MemoryChart.niceStep(max(Double(points.map(\.disk).filter { !$0.isNaN }.max() ?? 1), 2 * (floors?.low ?? 0)))
        case .net:
            let most: Float = points.map { max($0.netDownPeak.isNaN ? 0 : $0.netDownPeak, $0.netUpPeak.isNaN ? 0 : $0.netUpPeak) }.max() ?? 0
            return Tile.netScale(max(netCap.down ?? 0, netCap.up ?? 0, Double(most)))
        }
    }

    /// The reading a small chart shows in the gutter: its newest value.
    func rowReading(_ r: Resource) -> String {
        guard let p = points.last(where: { !rowValue(r, $0).isNaN }) else { return "–" }
        let v = Double(rowValue(r, p))
        switch r {
        case .memory, .disk: return v < 9.95 ? String(format: "%.1fG", v) : String(format: "%.0fG", v)
        case .cpu: return String(format: "%.1f", v)
        case .gpu: return String(format: "%.0f%%", v)
        case .net: return "↓" + Tile.mbps(v)
        }
    }

    /// The small charts under the big one, on its time axis: the grid, no-data hatching, incident rules, one
    /// curve in the resource's colour (disk the calmest: a line over a faint fill), the name at the left over a
    /// halo, the newest reading in the gutter. Not a click target (§3.7.2).
    func rowsLayer(plot: CGRect, top: CGFloat, mapper f: @escaping (Double) -> Double, grid: [TimeAxis.GridLine],
                   labels: [TimeAxis.Label]) -> some View {
        let W = plot.width, H = rowHeight
        let cols = axis.columns(points, time: { $0.id }, gaps: gaps, f, reduce: Store.worst)
        let hatch = TimeAxis.gapBands(gaps, f)
        let incs = TimeAxis.incidentXs(incidents, f)
        let bg = Color(nsColor: .windowBackgroundColor)
        return ZStack(alignment: .topLeading) {
            ForEach(Array(rows.enumerated()), id: \.offset) { i, r in
                let scale = rowScale(r), reading = rowReading(r)
                Canvas { ctx, _ in
                    let w = Double(W), h = Double(H)
                    for l in grid {
                        ctx.fill(Path(CGRect(x: l.x * w - 0.25, y: 0, width: 0.5, height: h)), with: .color(.primary.opacity(l.alpha)))
                    }
                    ctx.fill(Path(CGRect(x: 0, y: h - 0.5, width: w, height: 0.5)), with: .color(.primary.opacity(0.2)))
                    var hp = Path()
                    for b in hatch { hp.addRect(CGRect(x: b.from * w, y: 0, width: max((b.to - b.from) * w, 1), height: h)) }
                    if !hp.isEmpty {
                        ctx.fill(hp, with: .color(.gray.opacity(0.06)))
                        var c = ctx
                        c.clip(to: hp)
                        c.stroke(TimeAxis.hatchLines(in: CGRect(x: 0, y: 0, width: w, height: h)), with: .color(.gray.opacity(0.4)), lineWidth: 1)
                    }
                    if r == .net {
                        MemoryChart.netRow(&ctx, cols: cols, w: w, h: h, scale: scale, cap: netCap)
                    } else {
                    var line = Path(), area = Path()
                    var open = false, startX = 0.0, lastX = 0.0
                    func close() {
                        if open {
                            area.addLine(to: CGPoint(x: lastX, y: h)); area.addLine(to: CGPoint(x: startX, y: h)); area.closeSubpath()
                        }
                        open = false
                    }
                    for c in cols {
                        let v = rowValue(r, c.p)
                        if v.isNaN || c.gapBefore { close() }
                        if v.isNaN { continue }
                        let x = c.x * w, y = h - min(Double(v) / scale, 1) * (h - 2)
                        if open { line.addLine(to: CGPoint(x: x, y: y)); area.addLine(to: CGPoint(x: x, y: y)) } else {
                            line.move(to: CGPoint(x: x, y: y)); area.move(to: CGPoint(x: x, y: h)); area.addLine(to: CGPoint(x: x, y: y))
                            open = true; startX = x
                        }
                        lastX = x
                        if c.gapAfter { close() }
                    }
                    close()
                    let color = r.color
                    ctx.fill(area, with: .color(color.opacity(r == .disk ? 0.10 : 0.35)))
                    ctx.stroke(line, with: .color(color.opacity(0.9)), lineWidth: 1)
                    }
                    for x in incs { ctx.fill(Path(CGRect(x: x * w - 0.5, y: 0, width: 1, height: h)), with: .color(.red)) }
                    let name = ctx.resolve(Text(r.name).font(.system(size: 8.5, weight: .medium)).foregroundColor(.secondary))
                    let sz = name.measure(in: CGSize(width: 200, height: 20))
                    ctx.fill(Path(roundedRect: CGRect(x: 1, y: 1, width: sz.width + 6, height: sz.height), cornerRadius: 3),
                             with: .color(bg.opacity(0.75)))
                    ctx.draw(name, at: CGPoint(x: 4, y: 1), anchor: .topLeading)
                    ctx.draw(Text(reading).font(.system(size: 8.5)).foregroundColor(.secondary), at: CGPoint(x: w + 4, y: h / 2), anchor: .leading)
                }
                .frame(width: W + 40, height: H)
                .offset(x: plot.minX, y: top + CGFloat(i) * (H + 3))
            }
        }
        .allowsHitTesting(false)
    }

    /// The network's small chart (12.15): 11 pt each side of a middle axis, the download rising above it and the upload
    /// falling below, each column's mean filled and its peak a hairline; the line's figures dashed where they fit.
    static func netRow(_ ctx: inout GraphicsContext, cols: [TimeAxis.Column<Point>], w: Double, h: Double, scale: Double,
                       cap: (down: Double?, up: Double?)) {
        let mid: Double = h / 2
        let half: Double = mid - 1
        var down = Path(), up = Path(), peak = Path()
        func y(_ v: Float, _ sign: Double) -> Double { mid - sign * min(Double(v) / scale, 1) * half }
        for c in cols {
            let x: Double = c.x * w
            let d = c.p.netDown, u = c.p.netUp
            if !d.isNaN && d > 0 { down.addRect(CGRect(x: x - 0.5, y: y(d, 1), width: 1.2, height: mid - y(d, 1))) }
            if !u.isNaN && u > 0 { up.addRect(CGRect(x: x - 0.5, y: mid, width: 1.2, height: y(u, -1) - mid)) }
            let dp = c.p.netDownPeak, up_ = c.p.netUpPeak
            if !dp.isNaN && dp > d { peak.addRect(CGRect(x: x - 0.5, y: y(dp, 1), width: 1.2, height: 0.5)) }
            if !up_.isNaN && up_ > u { peak.addRect(CGRect(x: x - 0.5, y: y(up_, -1) - 0.5, width: 1.2, height: 0.5)) }
        }
        let color = Resource.net.color
        ctx.fill(down, with: .color(color.opacity(0.75)))
        ctx.fill(up, with: .color(color.opacity(0.45)))
        ctx.fill(peak, with: .color(color.opacity(0.9)))
        ctx.fill(Path(CGRect(x: 0, y: mid - 0.25, width: w, height: 0.5)), with: .color(.primary.opacity(0.35)))
        for (v, sign) in [(cap.down, 1.0), (cap.up, -1.0)] {
            guard let v, v <= scale else { continue }
            let yy: Double = mid - sign * (v / scale) * half
            var dash = Path()
            var x = 0.0
            while x < w { dash.addRect(CGRect(x: x, y: yy - 0.25, width: 3, height: 0.5)); x += 6 }
            ctx.fill(dash, with: .color(.primary.opacity(0.45)))
        }
    }

    // MARK: reservation strip

    /// Every reservation as blocks on the chart's time axis: height ∝ GB, stacked where they
    /// overlap, solid while granted, hatched while queued. The scale's top is a round figure above
    /// the highest stack in view.
    func stripRects(_ f: (Double) -> Double, W: CGFloat, H: CGFloat, blocks: [ResBlock]? = nil,
                    kind: Resource = .memory) -> (rects: [(i: Int, r: CGRect, queued: Bool)], top: Double) {
        let reservations = blocks ?? self.reservations
        var vis = 0.0
        for b in reservations where f(b.end) >= 0 {
            for st in b.steps where f(st.b) >= 0 { vis = max(vis, st.hi) }
        }
        let top = MemoryChart.gpuPercent(kind, reservations) ? max(vis, 100)
            : Reservation.bandTop(vis, kind, line: kind == .net ? netLine : nil)
        let usable = H - 4
        var out: [(i: Int, r: CGRect, queued: Bool)] = []
        for (i, b) in reservations.enumerated() {
            let bx0 = f(b.res.requested) * W, bx1 = f(b.end) * W
            guard bx1 >= 0, bx0 <= W else { continue }
            let widen = max(0, 1.5 - (bx1 - bx0))  // even a 10-second reservation stays visible
            for (k, st) in b.steps.enumerated() {
                let x0 = max(f(st.a) * W, 0), x1 = min(f(st.b) * W + (k == b.steps.count - 1 ? widen : 0), W)
                guard x1 > x0 else { continue }
                let y0 = H - CGFloat(st.hi / top) * usable, y1 = H - CGFloat(st.lo / top) * usable
                let queued = b.res.granted.map { st.a < $0 } ?? true
                // half a point off top and bottom: stacked blocks get a hairline between them
                out.append((i, CGRect(x: x0, y: y0 + 0.5, width: x1 - x0, height: max(y1 - y0 - 1, 0.75)), queued))
            }
        }
        return (out, top)
    }

    /// The GPU band in % of the GPU: none of its bookings names a card's memory (MachineStore.bandBlocks).
    static func gpuPercent(_ kind: Resource, _ blocks: [ResBlock]) -> Bool { kind == .gpu && !blocks.contains { $0.res.vram != nil } }

    // With the resources on (B3, 02 §3.4.5, §3.7.6): a band per resource booked, each on its own scale.
    static let bandGap: CGFloat = 4
    /// The strip's bands as drawn: (resource, its blocks, top, height); the first is tall and takes what the others
    /// leave of stripHeight. Without bands: the one memory strip of every reservation.
    var bandRects: [(kind: Resource, blocks: [ResBlock], y: CGFloat, h: CGFloat)] {
        guard !bands.isEmpty else { return [(.memory, reservations, 0, stripHeight)] }
        let tall: CGFloat = stripHeight - CGFloat(bands.count - 1) * (smallBand + MemoryChart.bandGap)
        var out: [(kind: Resource, blocks: [ResBlock], y: CGFloat, h: CGFloat)] = [(bands[0].kind, bands[0].blocks, 0, tall)]
        var y: CGFloat = tall
        for b in bands.dropFirst() {
            y += MemoryChart.bandGap
            out.append((b.kind, b.blocks, y, smallBand))
            y += smallBand
        }
        return out
    }

    /// The strip's head: "Bookings" and a hairline across the chart's width. What is under it is every booking, the
    /// same whichever chart is shown above.
    static let stripHeadHeight: CGFloat = 16
    func stripHeadLayer(top: CGFloat, width: CGFloat) -> some View {
        HStack(spacing: 6) {
            Text("Bookings").font(.caption).foregroundStyle(.secondary).fixedSize()
            Rectangle().fill(Color(nsColor: .separatorColor)).frame(height: 1)
        }
        .frame(width: width, height: MemoryChart.stripHeadHeight - 4, alignment: .leading)
        .offset(y: top + 2)
        .allowsHitTesting(false)
    }

    func stripLayer(plot: CGRect, top: CGFloat, mapper f: @escaping (Double) -> Double, grid: [TimeAxis.GridLine],
                    missing: [TimeAxis.Band] = []) -> some View {
        let W = plot.width
        let rects = bandRects
        return ZStack(alignment: .topLeading) {
            ForEach(Array(rects.enumerated()), id: \.offset) { i, b in
                bandCanvas(b.blocks, kind: b.kind, tall: i == 0, W: W, H: b.h, mapper: f, grid: grid, missing: missing)
                    .offset(y: b.y)
            }
            Rectangle().fill(Color.clear).contentShape(Rectangle())
                .frame(width: W, height: stripHeight)
                .onContinuousHover { phase in
                    switch phase {
                    case .active(let p): stripHover = p
                    case .ended: stripHover = nil
                    }
                }
                .help(stripHover.flatMap { stripHit($0, f, W: W) } != nil ? "" : bands.isEmpty
                      ? "Memory reserved by agents (Claude sessions, oomph run), one block per reservation: height = GB reserved, hatched while queued, stacked where they overlap. Hover a block for details."
                      : "What agents reserve (Claude sessions, oomph run), a band per resource booked, whichever chart is shown above, each on its own scale: one block per reservation in its agent's colour, height = the amount, hatched while queued, stacked where they overlap. Hover a block for details.")
        }
        .offset(x: plot.minX, y: top)
    }

    /// One band: its blocks on the chart's time axis. The tall one has its scale, the time left of live grants and
    /// purpose labels; a small one is a baseline, its blocks and its name in the gutter (02 §3.4.5).
    func bandCanvas(_ blocks: [ResBlock], kind: Resource, tall: Bool, W: CGFloat, H: CGFloat, mapper f: (Double) -> Double,
                    grid: [TimeAxis.GridLine], missing: [TimeAxis.Band]) -> some View {
        let (rects, scaleTop) = stripRects(f, W: W, H: H, blocks: blocks, kind: kind)
        let now = now, dark = scheme == .dark
        let lit = highlight
        return Canvas { ctx, size in
                let usable = H - 4
                for l in grid where tall {
                    ctx.fill(Path(CGRect(x: l.x * W - 0.25, y: 0, width: 0.5, height: H)), with: .color(.primary.opacity(l.alpha)))
                }
                ctx.fill(Path(CGRect(x: 0, y: H - 0.5, width: W, height: 0.5)), with: .color(.primary.opacity(0.25)))
                if tall && emptyBand == nil {
                    var topLine = Path()
                    topLine.move(to: CGPoint(x: 0, y: H - usable)); topLine.addLine(to: CGPoint(x: W, y: H - usable))
                    ctx.stroke(topLine, with: .color(.primary.opacity(0.12)), style: StrokeStyle(lineWidth: 0.5, dash: [2, 2]))
                }
                var plotCtx = ctx
                plotCtx.clip(to: Path(CGRect(x: 0, y: 0, width: W, height: H)))
                if !missing.isEmpty {
                    let w = Double(W)
                    TimeAxis.drawMissing(plotCtx, missing.map { ($0.from * w, $0.to * w) }, height: H)
                }
                var solid: [Int: Path] = [:], waiting: [Int: Path] = [:]
                for x in rects {
                    if x.queued { waiting[x.i, default: Path()].addRect(x.r) } else { solid[x.i, default: Path()].addRect(x.r) }
                }
                // a row of the list or a block under the pointer: its blocks stay, the rest dims (linked highlighting)
                func dim(_ i: Int) -> Double { lit == nil || blocks[i].res.id == lit ? 1 : 0.3 }
                // in the blocks' order: a Dictionary's changes with every launch, and so would the edges
                for (i, p) in solid.sorted(by: { $0.key < $1.key }) { plotCtx.fill(p, with: .color(blocks[i].res.tint(dark: dark).opacity(0.8 * dim(i)))) }
                for (i, p) in waiting.sorted(by: { $0.key < $1.key }) {
                    let c = blocks[i].res.tint(dark: dark)
                    plotCtx.fill(p, with: .color(c.opacity(0.12 * dim(i))))
                    var h = plotCtx
                    h.clip(to: p)
                    h.stroke(TimeAxis.hatchLines(in: p.boundingRect, spacing: 4), with: .color(c.opacity(0.75 * dim(i))), lineWidth: 1)
                }
                if let lit {
                    for x in rects where blocks[x.i].res.id == lit {
                        plotCtx.stroke(Path(x.r.insetBy(dx: -0.5, dy: -0.5)), with: .color(.primary.opacity(0.7)), lineWidth: 1)
                    }
                }
                // purpose labels on the widest granted part of each block, when it fits
                var best: [Int: CGRect] = [:]
                for x in rects where !x.queued && x.r.height >= 9 && x.r.width > (best[x.i]?.width ?? 0) { best[x.i] = x.r }
                for (i, r) in best.sorted(by: { $0.key < $1.key }) where r.width >= 24 && tall {
                    let purpose = blocks[i].res.purpose
                    var n = purpose.count
                    while n >= 4 {
                        let s = n == purpose.count ? purpose : String(purpose.prefix(n)) + "…"
                        let t = plotCtx.resolve(Text(s).font(.system(size: 8.5, weight: .medium)).foregroundColor(.white))
                        if t.measure(in: CGSize(width: 1000, height: 20)).width <= r.width - 6 {
                            plotCtx.draw(t, at: CGPoint(x: r.minX + 3, y: r.midY), anchor: .leading)
                            break
                        }
                        n = n > 24 ? 24 : n - 3
                    }
                }
                if let empty = emptyBand {  // nothing booked at all: no scale, a quiet word
                    ctx.draw(Text(empty).font(.system(size: 9)).foregroundColor(.secondary.opacity(0.7)),
                             at: CGPoint(x: W / 2, y: H / 2), anchor: .center)
                    return
                }
                guard tall else {  // a small band: its name in the gutter, nothing else
                    ctx.draw(Text(kind == .net ? "Net" : kind.name).font(.system(size: 8.5)).foregroundColor(.secondary),
                             at: CGPoint(x: W + 4, y: H / 2), anchor: .leading)   // "Network" is wider than the gutter
                    return
                }
                // right of the plot: the scale, and how long each live grant has left
                var used: [CGFloat] = []
                for x in rects where blocks[x.i].res.live && !x.queued && x.r.maxX >= W - 0.5 {
                    guard let e = blocks[x.i].res.expires, !used.contains(where: { abs($0 - x.r.midY) < 9 }) else { continue }
                    used.append(x.r.midY)
                    ctx.draw(Text(Fmt.shortDuration(e - now)).font(.system(size: 8.5)).foregroundColor(.secondary),
                             at: CGPoint(x: W + 4, y: x.r.midY), anchor: .leading)
                }
                if !used.contains(where: { abs($0 - (H - usable)) < 9 }) {
                    let scale = String(format: kind == .cpu ? "%.0fc" : kind == .net ? "%.0fM"
                                       : MemoryChart.gpuPercent(kind, blocks) ? "%.0f%%" : "%.0fG", scaleTop)  // "24c": the gutter is 30 pt
                    ctx.draw(Text(scale).font(.system(size: 8.5)).foregroundColor(.secondary),
                             at: CGPoint(x: W + 4, y: H - usable), anchor: .leading)
                }
                if rects.isEmpty {
                    let none = kind == .memory ? "No reservations in this range" : "No \(kind.name) reservations in this range"
                    ctx.draw(Text(none).font(.system(size: 9)).foregroundColor(.secondary),
                             at: CGPoint(x: W / 2, y: H / 2), anchor: .center)
                }
            }
            .frame(width: W + 40, height: H)
            .allowsHitTesting(false)
    }

    /// The reservation under the pointer on the strip, if any, and its rect in strip coordinates (in its band).
    func stripHit(_ p: CGPoint, _ f: (Double) -> Double, W: CGFloat) -> (block: ResBlock, rect: CGRect)? {
        guard let band = bandRects.first(where: { p.y >= $0.y - 2 && p.y <= $0.y + $0.h + 2 }) else { return nil }
        let q = CGPoint(x: p.x, y: p.y - band.y)
        let (rects, _) = stripRects(f, W: W, H: band.h, blocks: band.blocks, kind: band.kind)
        let hit = rects.last { $0.r.insetBy(dx: -2, dy: -1).contains(q) }
            ?? rects.filter { q.x >= $0.r.minX - 2 && q.x <= $0.r.maxX + 2 }.min { abs($0.r.midY - q.y) < abs($1.r.midY - q.y) }
        return hit.map { (band.blocks[$0.i], $0.r.offsetBy(dx: 0, dy: band.y)) }
    }

    @ViewBuilder func stripCard(plot: CGRect, top: CGFloat, width: CGFloat, mapper f: (Double) -> Double) -> some View {
        if let p = stripHover, let (b, r) = stripHit(p, f, W: plot.width) {
            let x = plot.minX + p.x
            let w = MemoryChart.cardWidth
            if bands.count > 1 {  // the same reservation in every other band (linked highlighting)
                ForEach(Array(otherRects(of: b.res.id, besides: r, f, W: plot.width).enumerated()), id: \.offset) { _, o in
                    Rectangle().strokeBorder(Color.primary.opacity(0.7), lineWidth: 1)
                        .frame(width: max(o.width, 1.5) + 2, height: o.height + 2)
                        .offset(x: plot.minX + o.minX - 1, y: top + o.minY - 1)
                        .allowsHitTesting(false)
                }
            }
            Rectangle().strokeBorder(Color.primary.opacity(0.7), lineWidth: 1)
                .frame(width: max(r.width, 1.5) + 2, height: r.height + 2)
                .offset(x: plot.minX + r.minX - 1, y: top + r.minY - 1)
                .allowsHitTesting(false)
            ReservationCard(res: b.res, now: now)
                .frame(width: w, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(width: w, height: max(top - 6, 1), alignment: .bottom)  // above the strip, over the chart
                .offset(x: min(max(x - w / 2, 0), width - w))
                .allowsHitTesting(false)
        }
    }

    /// The rects of reservation `id` in every band but the one hovered, in strip coordinates.
    func otherRects(of id: String, besides hit: CGRect, _ f: (Double) -> Double, W: CGFloat) -> [CGRect] {
        var out: [CGRect] = []
        for band in bandRects where !(hit.minY >= band.y - 1 && hit.maxY <= band.y + band.h + 1) {
            let (rects, _) = stripRects(f, W: W, H: band.h, blocks: band.blocks, kind: band.kind)
            out += rects.filter { band.blocks[$0.i].res.id == id }.map { $0.r.offsetBy(dx: 0, dy: band.y) }
        }
        return out
    }

    func axisLabelLayer(_ proxy: ChartProxy, labels: [TimeAxis.Label]) -> some View {
        GeometryReader { g in
            let plot = proxy.plotFrame.map { g[$0] } ?? CGRect(origin: .zero, size: g.size)
            ForEach(Array(labels.enumerated()), id: \.offset) { _, l in
                if let x = proxy.position(forX: l.x) {
                    Text(l.text).font(.system(size: 10)).foregroundStyle(.secondary).fixedSize()
                        .position(x: plot.minX + x, y: plot.maxY + 11)
                }
            }
        }
        .allowsHitTesting(false)
    }

    // MARK: hover

    /// Follows the pointer over the chart, and hands the plot's frame to the layers drawn over
    /// the chart and the strip.
    func hoverTracker(_ proxy: ChartProxy) -> some View {
        GeometryReader { g in
            let plot = proxy.plotFrame.map { g[$0] } ?? CGRect(origin: .zero, size: g.size)
            Rectangle().fill(Color.clear).contentShape(Rectangle())
                .onContinuousHover { phase in
                    switch phase {
                    case .active(let p): hoverX = p.x
                    case .ended: hoverX = nil
                    }
                }
                .preference(key: PlotRectKey.self, value: plot)
        }
    }

    /// A vertical line following the pointer and a live tooltip for the time under it.
    @ViewBuilder func hoverLayer(plot: CGRect, mapper f: @escaping (Double) -> Double, stripTop: CGFloat,
                                 rowsTop: CGFloat? = nil) -> some View {
        if let x = hoverX, x >= plot.minX, x <= plot.maxX {
            let info = hoverInfo(u: Double((x - plot.minX) / plot.width), du: 1 / Double(plot.width), mapper: f)
            Rectangle().fill(Color.primary.opacity(0.55))
                .frame(width: 1, height: plot.height)
                .offset(x: x - 0.5, y: plot.minY)
                .allowsHitTesting(false)
            if stripHeight > 0 {  // the same moment on the reservation strip
                Rectangle().fill(Color.primary.opacity(0.4))
                    .frame(width: 1, height: stripHeight)
                    .offset(x: x - 0.5, y: stripTop)
                    .allowsHitTesting(false)
            }
            if let rt = rowsTop {  // and through every small chart (02 §3.4.4)
                Rectangle().fill(Color.primary.opacity(0.4))
                    .frame(width: 1, height: max(rowsHeight - 3, 1))
                    .offset(x: x - 0.5, y: rt)
                    .allowsHitTesting(false)
            }
            HoverCard(info: info)
                .frame(width: MemoryChart.cardWidth, alignment: .leading)
                .offset(x: x < plot.midX ? x + 10 : x - 10 - MemoryChart.cardWidth, y: plot.minY + 2)
                .allowsHitTesting(false)
        }
    }

    static let cardWidth: CGFloat = 230

    struct Reading { let name: String; let lo: Double; let hi: Double }
    struct HoverInfo {
        var when = ""
        var ago = ""
        var samples = 0
        var peak = 0.0                      // the highest stacked total among the readings
        var readings: [Reading] = []
        var away = false
        var noData: String?
        var noDataIcon = "slash.circle"
        var incidents: [String] = []
        var events: [(String, Bool)] = []   // text, alarming
        var moreEvents = 0
        var reserved: [(String, Color)] = []  // reservations active under the pointer
        var moreReserved = 0
        var others: [(String, String, Color)] = []  // with the resources on: CPU, GPU and disk in this pixel
        // a Linux tab (03 §3.9, L3): what was available in place of the peak, the one Stalled line, the row budget
        var linux = false
        var avail: String?
        var stalled: String?
    }

    /// Everything under one horizontal pixel, aggregated: on the log axis one pixel can hold hours.
    func hoverInfo(u: Double, du: Double, mapper f: (Double) -> Double) -> HoverInfo {
        var info = HoverInfo()
        let t0 = axis.time(at: max(u - du / 2, 0), f), t1 = axis.time(at: min(u + du / 2, 1), f)
        let tc = (t0 + t1) / 2
        // the time under the pointer
        let day = TimeAxis.dayFmt, clock = TimeAxis.timeFmt
        let d0 = Date(timeIntervalSince1970: t0), d1 = Date(timeIntervalSince1970: t1)
        if t1 - t0 < 90 {
            info.when = day.string(from: Date(timeIntervalSince1970: tc)) + " " + clock.string(from: Date(timeIntervalSince1970: tc))
        } else if Calendar.current.isDate(d0, inSameDayAs: d1) {
            info.when = "\(day.string(from: d0)) \(clock.string(from: d0))–\(clock.string(from: d1))"
        } else {
            info.when = "\(day.string(from: d0)) \(clock.string(from: d0)) – \(day.string(from: d1)) \(clock.string(from: d1))"
        }
        info.ago = now - tc < 90 ? "now" : Fmt.duration(now - tc) + " ago"
        // samples in the pixel; on a fine axis the nearest one, unless the pointer is in a gap
        let gapHere = gaps.first { $0.from < tc && $0.to > tc }
        var pts = slice(points, from: t0, to: t1, key: \.id)
        if pts.isEmpty && gapHere == nil, let near = nearest(tc), abs(near.id - tc) <= 60 { pts = [near] }
        info.samples = pts.count
        if !pts.isEmpty {
            var cols: [(String, KeyPath<Point, Double>)] = [("App", \.app), ("Compressed", \.comp), (wiredName, \.wired), ("Swap", \.swap)]
            if let lf = linux {  // the series the machine has (03 §3.9's row budget)
                let have = Set(LinuxTab.hoverSeries(lf))
                cols = cols.filter { have.contains($0.0) }
                info.avail = ram.flatMap { LinuxTab.availText(pts, ram: $0) }
                info.stalled = LinuxTab.stallText(pts)
            }
            info.readings = cols.map { (name, k) in
                Reading(name: name, lo: pts.map { $0[keyPath: k] }.min()!, hi: pts.map { $0[keyPath: k] }.max()!)
            }
            info.away = pts.contains { $0.away }
            info.peak = pts.map { $0.wired + $0.app + $0.comp + $0.swap }.max() ?? 0
            info.others = MemoryChart.otherReadings(pts, cores: cores) 
        }
        let overlapping = gaps.filter { $0.from < t1 && $0.to > t0 }
        let kinds = Set(overlapping.map(\.kind))
        if kinds.count == 1, let g = overlapping.first, g.kind != .noData {
            // another machine's stretch this dashboard has not received: which kind, and whether it fills in
            let span = "\(Fmt.when(overlapping.map(\.from).min()!))–\(clock.string(from: Date(timeIntervalSince1970: overlapping.map(\.to).max()!)))"
            info.noDataIcon = "circle.dotted"
            switch g.kind {
            case .notConnected: info.noData = "not connected since \(Fmt.when(g.from)): nothing is known after that; this fills in when the machine is back"
            case .gone: info.noData = "no longer available, before \(Fmt.when(g.to)): never received, and that machine keeps 14 days"
            default: info.noData = "not received \(span): not connected then and not fetched yet; it fills in when the machine is back"
            }
        } else if overlapping.count == 1, let g = overlapping.first {
            info.noData = "no data \(clock.string(from: Date(timeIntervalSince1970: g.from)))–\(clock.string(from: Date(timeIntervalSince1970: g.to))) (\(Fmt.duration(g.to - g.from)))"
        } else if overlapping.count > 1 {
            info.noData = "\(overlapping.count) stretches without data, \(Fmt.duration(overlapping.reduce(0) { $0 + $1.to - $1.from })) in all"
        }
        // incidents and events: catch the ones within a few pixels, they are thin lines
        let e0 = axis.time(at: max(u - 3 * du, 0), f), e1 = axis.time(at: min(u + 3 * du, 1), f)
        info.incidents = incidents.filter { $0.start <= e1 && ($0.end ?? now) >= e0 }.map { inc in
            "incident " + clock.string(from: Date(timeIntervalSince1970: inc.start))
                + (inc.reasons.first.map { ": " + $0.desc } ?? "")
        }
        let evs = slice(events, from: e0, to: e1, key: \.t)
        var lines: [(String, Bool)] = []
        var order: [String] = []
        var byKind: [String: [ChartEvent]] = [:]
        for e in evs { if byKind[e.kind] == nil { order.append(e.kind) }; byKind[e.kind, default: []].append(e) }
        for k in order {
            let es = byKind[k]!
            if es.count == 1 { lines.append((es[0].text, es[0].alarming)); continue }
            switch k {
            case "jetsam":
                let kills = es.reduce(0) { $0 + $1.kills }
                var top: [String: Int] = [:]
                for e in es { top.merge(e.top, uniquingKeysWith: +) }
                let names = top.sorted { $0.value > $1.value }.prefix(2).map { "\($0.key) ×\($0.value)" }.joined(separator: ", ")
                lines.append((kills > 0 ? "\(kills) killed by jetsam" + (names.isEmpty ? "" : " · " + names)
                                        : "\(es.count) jetsam reports", true))
            case "oom_kill":  // a Linux machine's kills in one pixel (03 §3.9)
                let k = LinuxTab.killText(LinuxTab.merged(es.map(\.raw)))  // the same words as each event's
                lines.append((k.0, !k.1))
            case "pressure_change":
                lines.append(("pressure changed \(es.count)× · last: " + es.last!.text.replacingOccurrences(of: "pressure ", with: ""), false))
            case "sleep_gap", "stall":
                lines.append(((k == "stall" ? "system stalled" : "asleep") + " \(es.count)×, "
                              + Fmt.duration(es.reduce(0) { $0 + $1.seconds }) + " in all", es[0].alarming))
            default:
                lines.append((es.last!.text + " ×\(es.count)", es[0].alarming))
            }
        }
        // the row budget of a Linux tab (03 §3.9): one incident, two events, two reservations; the Mac's six and four
        let lin = linux != nil
        info.linux = lin
        if lin { info.incidents = Array(info.incidents.prefix(1)) }
        let maxEv = lin ? 2 : 6, maxRes = lin ? 2 : 4
        info.events = Array(lines.prefix(maxEv))
        info.moreEvents = max(lines.count - maxEv, 0)
        let res = reservations.filter { $0.res.requested <= t1 && $0.end >= t0 }
        info.reserved = res.prefix(maxRes).map { b in
            let queued = (b.res.granted ?? .infinity) > tc
            return (String(format: "%.1f GB ", b.res.gb(at: min(max(tc, b.res.requested), b.end))) + b.res.purpose
                    + (queued ? " (queued)" : ""), (b.res.agentColor(dark: scheme == .dark)))
        }
        info.moreReserved = max(res.count - maxRes, 0)
        return info
    }

    /// The hover card's line per resource besides memory (02 §3.4.4), over the samples in the pixel.
    static func otherReadings(_ pts: [Point], cores: Double?) -> [(String, String, Color)] {
        func mean(_ xs: [Float]) -> Double? {
            let v = xs.filter { !$0.isNaN }
            return v.isEmpty ? nil : Double(v.reduce(0, +)) / Double(v.count)
        }
        var out: [(String, String, Color)] = []
        if let c = mean(pts.map(\.cpu)) {
            let n = cores ?? mean(pts.map(\.cpuN))
            out.append(("CPU", String(format: "%.1f", c) + (n.map { String(format: " of %.0f cores", $0) } ?? " cores"), Resource.cpu.color))
        }
        let kind = pts.last { $0.gpuKind > 0 }?.gpuKind ?? 0
        if let g = mean(pts.filter { $0.gpuKind == kind }.map(\.gpu)) {
            let mem = mean(pts.map(\.gpuMem)).map { String(format: " · %.1f GB", $0) } ?? ""
            out.append((kind == 2 ? "GPU" : "GPU busy", String(format: "%.0f %%", g) + mem, Resource.gpu.color))
        }
        if let d = pts.map(\.disk).filter({ !$0.isNaN }).min() {
            out.append(("Disk", String(format: "%.0f GB free", Double(d)), Resource.disk.color))
        }
        // the internet line (NET 12.15): "Network  ↓212 ↑8.1 Mbit/s · curl"
        let nd = mean(pts.map(\.netDown)), nu = mean(pts.map(\.netUp))
        if nd != nil || nu != nil {
            let top: String = pts.last { $0.netTop != nil }?.netTop.map { " · " + Tile.midFit($0, 24) } ?? ""
            out.append(("Network", "↓" + (nd.map(Tile.mbps) ?? "–") + " ↑" + (nu.map(Tile.mbps) ?? "–") + " Mbit/s" + top,
                        Resource.net.color))
        }
        return out
    }

    /// The elements of a sorted array with key in from...to.
    func slice<T>(_ a: [T], from: Double, to: Double, key: KeyPath<T, Double>) -> [T] {
        func lower(_ v: Double) -> Int {
            var lo = 0, hi = a.count
            while lo < hi { let m = (lo + hi) / 2; if a[m][keyPath: key] < v { lo = m + 1 } else { hi = m } }
            return lo
        }
        let i = lower(from), j = lower(to.nextUp)
        return i < j ? Array(a[i..<j]) : []
    }

    func nearest(_ t: Double) -> Point? {
        let after = slice(points, from: t, to: .infinity, key: \.id).first
        let before = slice(points, from: -.infinity, to: t, key: \.id).last
        switch (before, after) {
        case let (b?, a?): return t - b.id <= a.id - t ? b : a
        default: return before ?? after
        }
    }

    struct HoverCard: View {
        let info: HoverInfo
        static let colors: [String: Color] = ["App": .blue, "Compressed": .orange, "Wired": .gray, "Kernel": .gray, "Swap": .red]

        func gb(_ r: Reading) -> String {
            let lo = String(format: "%.1f", r.lo), hi = String(format: "%.1f", r.hi)
            return lo == hi ? hi + " GB" : "\(lo)–\(hi) GB"
        }

        /// A line of the card in the secondary colour: a name and its figure (a Linux tab's Available and Stalled).
        func cardLine(_ name: String, _ value: String) -> some View {
            HStack {
                Text(name).font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1)
                Spacer(minLength: 4)
                Text(value).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary).lineLimit(1)
            }
        }

        var body: some View {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline) {
                    Text(info.when).font(.system(size: 11, weight: .semibold)).lineLimit(1)
                    Spacer(minLength: 4)
                    Text(info.ago).font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1)
                }
                if info.samples > 1 {
                    Text("\(info.samples) readings in this pixel · range shown")
                        .font(.system(size: 9)).foregroundStyle(.tertiary)
                }
                ForEach(info.readings, id: \.name) { r in
                    HStack(spacing: 5) {
                        Circle().fill(HoverCard.colors[r.name] ?? .gray).frame(width: 6, height: 6)
                        Text(r.name).font(.system(size: 10))
                        Spacer(minLength: 4)
                        Text(gb(r)).font(.system(size: 10, design: .monospaced))
                    }
                }
                if info.linux, !info.readings.isEmpty {  // in place of "all four, peak" (03 §3.9)
                    if let a = info.avail { cardLine("Available" + (info.away ? " · away" : ""), a) }
                    if let st = info.stalled { cardLine("Stalled", st) }
                } else if !info.readings.isEmpty {
                    HStack {
                        Text((info.samples > 1 ? "all four, peak" : "all four") + (info.away ? " · away" : ""))
                            .font(.system(size: 10)).foregroundStyle(.secondary)
                        Spacer()
                        Text(String(format: "%.1f GB", info.peak)).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                    }
                }
                ForEach(Array(info.others.enumerated()), id: \.offset) { _, o in
                    HStack(spacing: 5) {
                        RoundedRectangle(cornerRadius: 1.5).fill(o.2).frame(width: 6, height: 6)
                        Text(o.0).font(.system(size: 10))
                        Spacer(minLength: 4)
                        Text(o.1).font(.system(size: 10, design: .monospaced))
                    }
                }
                if let n = info.noData {
                    SwiftUI.Label(n, systemImage: info.noDataIcon).font(.system(size: 10)).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !info.incidents.isEmpty || !info.events.isEmpty { Divider().padding(.vertical, 1) }
                ForEach(Array(info.incidents.prefix(2).enumerated()), id: \.offset) { _, t in
                    Text(t).font(.system(size: 10, weight: .medium)).foregroundStyle(.red).lineLimit(info.linux ? 2 : 3)
                        .fixedSize(horizontal: false, vertical: true)
                }
                ForEach(Array(info.events.enumerated()), id: \.offset) { _, e in
                    Text("• " + e.0).font(.system(size: 10)).foregroundStyle(e.1 ? Color.red : Color.primary).lineLimit(info.linux ? 1 : 2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if info.moreEvents > 0 {
                    Text("+ \(info.moreEvents) more kinds of events").font(.system(size: 9)).foregroundStyle(.tertiary)
                }
                if !info.reserved.isEmpty {
                    Divider().padding(.vertical, 1)
                    Text("Reserved by agents").font(.system(size: 9)).foregroundStyle(.secondary)
                    ForEach(Array(info.reserved.enumerated()), id: \.offset) { _, r in
                        HStack(spacing: 5) {
                            RoundedRectangle(cornerRadius: 1.5).fill(r.1.opacity(0.8)).frame(width: 7, height: 7)
                            Text(r.0).font(.system(size: 10)).lineLimit(1).truncationMode(.tail)
                        }
                    }
                    if info.moreReserved > 0 {
                        Text("+ \(info.moreReserved) more").font(.system(size: 9)).foregroundStyle(.tertiary)
                    }
                }
            }
            .padding(8)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(Color.primary.opacity(0.12)))
            .shadow(color: .black.opacity(0.18), radius: 6, y: 2)
        }
    }

    /// The history bucketed into screen columns (worst point each), with the area dropping to
    /// zero at both edges of every gap instead of bridging it; plus the away spans.
    func columns(_ f: (Double) -> Double) -> ([Entry], [TimeAxis.Band]) {
        let cols = axis.columns(points, time: { $0.id }, gaps: gaps, f, reduce: Store.worst)
        var entries: [Entry] = []
        var id = 0
        func add(_ x: Double, _ p: Point?) {
            let v: [Double] = p.map { [$0.wired, $0.app, $0.comp, $0.swap] } ?? [0, 0, 0, 0]
            for (k, name) in MemoryChart.series.enumerated() {
                entries.append(Entry(id: id, x: x, kind: name, gb: v[k])); id += 1
            }
        }
        for c in cols {
            if c.gapBefore { add(c.x - 1e-6, nil) }
            add(c.x, c.p)
            if c.gapAfter { add(c.x + 1e-6, nil) }
        }
        return (entries, TimeAxis.awayBands(cols, away: { $0.away }))
    }

    @ChartContentBuilder func areaMarks(_ entries: [Entry]) -> some ChartContent {
        ForEach(entries) { (e: Entry) in
            AreaMark(x: .value("time", e.x), y: .value("GB", e.gb))
                .foregroundStyle(by: .value("kind", e.kind))
        }
    }

    @ChartContentBuilder var ramMark: some ChartContent {
        if let ram {
            RuleMark(y: .value("RAM", ram))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                .foregroundStyle(Color.primary.opacity(0.6))
        }
    }
}

/// The plot's frame inside the memory chart, for the layers drawn over the chart and the strip.
struct PlotRectKey: PreferenceKey {
    static var defaultValue: CGRect? = nil
    static func reduce(value: inout CGRect?, nextValue: () -> CGRect?) { value = value ?? nextValue() }
}

/// A reservation's details, for the strip's tooltip.
struct ReservationCard: View {
    let res: Reservation
    let now: Double
    @Environment(\.colorScheme) private var scheme

    static let clock: DateFormatter = { let f = DateFormatter(); f.dateFormat = "HH:mm"; return f }()
    static let dayClock: DateFormatter = { let f = DateFormatter(); f.dateFormat = "EEE d HH:mm"; return f }()
    func at(_ t: Double) -> String {
        let d = Date(timeIntervalSince1970: t)
        return isWallToday(d) ? ReservationCard.clock.string(from: d) : ReservationCard.dayClock.string(from: d)
    }
    static let outcomes = ["released": "released", "expired": "expired (not released in time)",
                           "holder_gone": "ended: its session or process exited", "lapsed": "lapsed: stopped waiting in the queue",
                           "cancelled": "cancelled while queued", "unknown": "ended (the ledger was reset)"]

    func row(_ k: String, _ v: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(k).font(.system(size: 10)).foregroundStyle(.secondary).frame(width: 58, alignment: .leading)
            Text(v).font(.system(size: 10)).fixedSize(horizontal: false, vertical: true)
        }
    }

    func cardCores(_ c: Double, on: Bool) -> String {
        var t: String = Reservation.coresWords(c)
        if on, let u = res.cpuUsed { t += " · using " + Reservation.coresWords(u) }
        return t
    }
    /// The network's line of the card (NET 12.15): its rates and volumes, what it moved and when it should be done, and
    /// whether the line had a figure.
    func cardNet(on: Bool) -> String {
        var text: String = res.netAmounts.joined(separator: " · ")
        if on, let fig = res.useFigure(.net, now: now) { text += " · " + fig }
        if res.netUnmanaged { text += " · unmanaged: the line has no figure" }
        return text
    }

    func cardDisk(_ d: Double, on: Bool) -> String {
        var t: String = Reservation.amtG(d) + " on " + Tile.midFit(res.diskName ?? res.diskPool ?? "?", 24)
        if on, let w = res.diskWrote { t += " · wrote " + Reservation.amtG(w) }
        return t
    }

    /// A queued one's "Now": with the resources on, what it waits for (02 §3.4.6), "queued, waiting for CPU".
    var queuedText: String {
        let w: [String] = (res.waitingFor.compactMap { Reservation.word[$0] })
        return w.isEmpty ? "queued, waiting for room" : "queued, waiting for " + Reservation.and(w)
    }

    var body: some View {
        let gbs = res.segments.map { String(format: "%.1f", $0.gb) }.joined(separator: " → ") + " GB"
        let edits = res.segments.count > 1 ? " (changed " + res.segments.dropFirst().map { at($0.t) }.joined(separator: ", ") + ")" : ""
        VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                RoundedRectangle(cornerRadius: 2).fill(res.tint(dark: scheme == .dark).opacity(0.85)).frame(width: 8, height: 8)
                Text(res.purpose).font(.system(size: 11, weight: .semibold)).lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Text(res.rid).font(.system(size: 9, design: .monospaced)).foregroundStyle(.tertiary)
            }
            if res.projectName != nil || res.holder != nil {
                // with the resources on the colour is the agent's, so the card says whose in words (02 §3.8.5)
                let agent = (res.agentKey.map { "agent " + String($0.prefix(4)) })
                Text([res.projectName, res.holder.map { $0 == "run" ? "oomph run" : $0 }, agent].compactMap { $0 }.joined(separator: " · "))
                    .font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1)
            }
            Divider().padding(.vertical, 1)
            if res.holdsMemory {
            row("Reserved", gbs + edits)
            row("Peak used", res.live && res.granted != nil
                ? String(format: "%.1f GB so far (%.1f GB now)", res.peak, res.used ?? 0)
                : String(format: "%.1f GB", res.peak))
            }
            // the vector card (02 §3.4.5): its cores and disk space, and the advice on them
            let on = res.live && res.granted != nil
            if let c = res.cpu { row("Cores", cardCores(c, on: on)) }
            if let d = res.disk { row("Disk", cardDisk(d, on: on)) }
            if res.holds(.net) { row("Network", cardNet(on: on)) }
            if on {
                ForEach(Resource.allCases.filter { res.flags[$0] != nil }, id: \.self) { (k: Resource) in
                    row("Advice", Reservation.adviceWords(k, res.flags[k]!, now: now, clock: { at($0) }))
                        .foregroundStyle(.orange)
                }
            }
            
            if let g = res.granted {
                row("Granted", at(g) + (g - res.requested >= 60 ? " · waited " + Fmt.duration(g - res.requested) : ""))
            } else {
                row("Requested", at(res.requested) + " · waited " + Fmt.duration((res.ended ?? now) - res.requested))
            }
            if let e = res.ended {
                row("Ended", at(e) + " · " + (ReservationCard.outcomes[res.outcome ?? ""] ?? (res.outcome ?? "")))
                if let g = res.granted { row("Held", Fmt.duration(e - g)) }
            } else if res.granted == nil {
                row("Now", queuedText)
            } else {
                row("Now", "active for " + Fmt.duration(now - (res.granted ?? now))
                    + (res.expires.map { " · expires in " + Fmt.duration(max($0 - now, 0)) } ?? ""))
            }
        }
        .padding(8)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(Color.primary.opacity(0.12)))
        .shadow(color: .black.opacity(0.18), radius: 6, y: 2)
    }
}

/// The chart's legend, two tiny rows next to the range buttons; every entry explains itself on hover.
struct ChartLegend: View {
    /// Another machine's chart with a stretch it has not received in view: the dots get an entry.
    var missing = false
    /// A Linux tab (03 §3.9): Wired is "Kernel"; a server has no "away" entry (no one sits at it); only the series the
    /// machine has, with Linux texts (L3: no Compressed without zram or zswap, no Swap without swap).
    var linux = false
    var away = true
    var compressed = true
    var swap = true
    struct Item { let name: String; let help: String; let kind: Int }  // 0 swatch, 1 away, 2 hatch, 3 incident, 4 dots
    static let rows: [[Item]] = [
        [Item(name: "Wired", help: "Wired: memory the kernel and drivers hold in RAM. It is never compressed or swapped out.", kind: 0),
         Item(name: "App", help: "App memory: what apps and processes use — Activity Monitor's App Memory.", kind: 0),
         Item(name: "Compressed", help: "Compressed: memory macOS squeezed to make room instead of swapping it out. It grows when RAM gets tight.", kind: 0),
         Item(name: "Swap", help: "Swap: memory written out to disk. Lasting swap means the work needs more RAM than the Mac has.", kind: 0)],
        [Item(name: "away", help: "Grey band: you were away — idle for 5 minutes or more, the screen locked or the display off. Stretches close together merge into one band.", kind: 1),
         Item(name: "no data", help: "Hatched: no samples — the Mac was asleep or off, or the logger wasn't running.", kind: 2),
         Item(name: "incident", help: "Red line: an incident starts — high memory pressure, apps killed for memory, or a stall. Each one is listed under Incidents with its report.", kind: 3)],
    ]

    @ViewBuilder func swatch(_ it: Item, _ color: Color) -> some View {
        switch it.kind {
        case 0: RoundedRectangle(cornerRadius: 1.5).fill(color).frame(width: 7, height: 7)
        case 1: RoundedRectangle(cornerRadius: 1.5).fill(Color.gray.opacity(0.3)).frame(width: 9, height: 7)
        case 2:
            Canvas { ctx, size in
                let r = CGRect(origin: .zero, size: size)
                ctx.fill(Path(r), with: .color(.gray.opacity(0.08)))
                ctx.clip(to: Path(r))
                ctx.stroke(TimeAxis.hatchLines(in: r, spacing: 3.5), with: .color(.gray.opacity(0.75)), lineWidth: 1)
            }
            .frame(width: 9, height: 7)
        case 4:
            Canvas { ctx, size in
                let r = CGRect(origin: .zero, size: size)
                ctx.fill(Path(r), with: .color(.gray.opacity(0.06)))
                ctx.fill(TimeAxis.dots(in: r, spacing: 3), with: .color(.gray.opacity(0.75)))
            }
            .frame(width: 9, height: 7)
        default: Rectangle().fill(Color.red).frame(width: 1.5, height: 8).frame(width: 5)
        }
    }

    /// A series' colour by its name (a Linux tab may leave some out).
    static func color(_ name: String) -> Color {
        let i = MemoryChart.series.firstIndex(of: name == "Kernel" ? "Wired" : name) ?? 0
        return MemoryChart.seriesColors[i]
    }

    static let kernel = Item(name: "Kernel", help: "Kernel: slab, page tables, drivers and reserves; what is neither app memory nor available.", kind: 0)

    /// The rows as this tab shows them.
    var shownRows: [[Item]] {
        var r = ChartLegend.rows
        if linux {
            r[0][0] = ChartLegend.kernel
            r[0] = r[0].filter { ($0.name != "Compressed" || compressed) && ($0.name != "Swap" || swap) }
                .map { Item(name: $0.name, help: LinuxTab.legendHelp[$0.name] ?? $0.help, kind: $0.kind) }
            r[1] = r[1].map { Item(name: $0.name, help: LinuxTab.legendHelp[$0.name] ?? $0.help, kind: $0.kind) }
        }
        if !away { r[1].removeAll { $0.kind == 1 } }
        if missing { r[1].append(ChartLegend.notReceived) }
        return r
    }

    static let notReceived = Item(name: "not received", help: "Dotted: this Mac has not received this stretch from that machine — it was not connected then. It fills in when the machine is back; a stretch older than what it keeps never will.", kind: 4)

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(shownRows.enumerated()), id: \.offset) { r, row in
                HStack(spacing: 7) {
                    ForEach(Array(row.enumerated()), id: \.offset) { _, it in
                        HStack(spacing: 3) {
                            swatch(it, r == 0 ? ChartLegend.color(it.name) : .clear)
                            Text(it.name)
                        }
                        .contentShape(Rectangle())
                        .help(it.help)
                    }
                }
            }
        }
        .font(.system(size: 9))
        .foregroundStyle(.secondary)
        .fixedSize()
    }
}

/// The legend with the resources on (roadmap 02 §3.4.2): the focus's series with their live values in row 1,
/// the away, no-data and incident entries in row 2 as before. Values come from the current sample.
struct ResourceLegend: View {
    let focus: Resource
    let sample: Sample?
    var missing = false
    var linux = false
    var away = true
    var compressed = true
    var hasSwap = true

    struct Entry { let name: String; let value: String?; let color: Color; let line: Bool; let help: String }

    static func unitHelp(_ r: Resource) -> String {
        switch r {
        case .memory: return "Memory in GB; the dashed line is the Mac's RAM. "
        case .cpu: return "Cores busy, of the logical cores; the dashed line is all of them. "
        case .gpu: return "The GPU in % of what it can do at full speed, or of the time it was busy where the speed is not reported. "
        case .disk: return "Free space in GB on the disk the tile shows; dashed: its low and critical floors. "
        case .net: return "This Mac's internet traffic in Mbit/s: download above the axis, upload below; dashed: the line's figure, "
            + "thin: what agents reserved. "
        }
    }

    var entries: [Entry] {
        let s = sample
        func f1(_ x: Double?) -> String? { x.map { String(format: "%.1f", $0) } }
        switch focus {
        case .memory:
            let swap = s.map { $0.swap_used_gb > 0 ? String(format: "%.1f / %.0f", $0.swap_used_gb, $0.swap_total_gb)
                                                   : String(format: "%.1f", $0.swap_used_gb) }
            let wired = linux ? ChartLegend.kernel : ChartLegend.rows[0][0]
            let all = [Entry(name: wired.name, value: f1(s?.wired_gb), color: .gray, line: false, help: wired.help),
                       Entry(name: "App", value: f1(s?.app_gb), color: .blue, line: false, help: ChartLegend.rows[0][1].help),
                       Entry(name: "Compressed", value: f1(s?.compressed_gb), color: .orange, line: false, help: ChartLegend.rows[0][2].help),
                       Entry(name: "Swap", value: swap, color: .red, line: false, help: ChartLegend.rows[0][3].help)]
            guard linux else { return all }  // a Linux tab: its series and texts (L3)
            return all.filter { ($0.name != "Compressed" || compressed) && ($0.name != "Swap" || hasSwap) }
                .map { Entry(name: $0.name, value: $0.value, color: $0.color, line: $0.line, help: LinuxTab.legendHelp[$0.name] ?? $0.help) }
        case .cpu:
            let c = s?.cpu?.v
            let user = c?.busy.map { $0 - (c?.sys ?? 0) }
            return [Entry(name: "System", value: f1(c?.sys), color: .gray, line: false, help: "Cores busy in the kernel."),
                    Entry(name: "User", value: f1(user), color: Resource.cpu.color, line: false, help: "Cores busy in apps and processes."),
                    Entry(name: c?.p != nil && c?.e != nil ? String(format: "%.0f P + %.0f E cores", c!.p!, c!.e!) : c?.n.map { String(format: "%.0f cores", $0) } ?? "cores",
                          value: nil, color: .clear, line: false, help: "The logical cores of this Mac.")]
        case .gpu:
            let g = s?.gpu?.v?.first
            let mem = g?.mem_gb.map { String(format: "%.1f GB", $0) }
            if g?.src == "ioreport" {
                return [Entry(name: "Full speed", value: g?.util.map { String(format: "%.0f", $0) }, color: Resource.gpu.color, line: false,
                              help: "The share of what the GPU can do at full speed."),
                        Entry(name: "Busy", value: g?.active.map { String(format: "%.0f", $0) }, color: Resource.gpu.color, line: true,
                              help: "The share of time the GPU was working, at any speed."),
                        Entry(name: "Memory", value: mem, color: .gray, line: false, help: "GPU memory in use.")]
            }
            return [Entry(name: "Busy", value: g?.util.map { String(format: "%.0f", $0) }, color: Resource.gpu.color.opacity(0.4), line: false,
                          help: "the share of time the GPU was working, at any speed. This Mac does not report how fast the GPU ran, so light work reads higher here than it weighs: an idle desktop shows 30 to 50 %"),
                    Entry(name: "Memory", value: mem, color: .gray, line: false, help: "GPU memory in use."),
                    Entry(name: "speed not reported", value: nil, color: .clear, line: false,
                          help: "Busy time only: the full-speed figure needs the IOReport helper (`oomph doctor`).")]
        case .disk:
            let d = Tile.pool(s?.disks?.v).pool
            let free = d?.free_gb ?? s?.disk_free_gb
            let name = "Free on " + Tile.midFit((d?.name?.isEmpty == false ? d?.name : nil) ?? "disk", 12)
            let of = d?.total_gb.map { String(format: " of %.0f GB", $0) } ?? " GB"
            return [Entry(name: name, value: free.map { String(format: "%.0f", $0) + of }, color: Resource.disk.color, line: false,
                          help: "Free space on the disk that holds your home folder and the temporary files.")]
        case .net:
            let n = s?.net?.v
            return [Entry(name: "Down", value: Tile.rate(n?.down_mbps?.v).map(Tile.mbps), color: Resource.net.color, line: false,
                          help: "What this Mac downloads from the internet now (the LAN not counted)."),
                    Entry(name: "Up", value: Tile.rate(n?.up_mbps?.v).map(Tile.mbps), color: Resource.net.color.opacity(0.55), line: false,
                          help: "What this Mac uploads to the internet now."),
                    Entry(name: "Mbit/s", value: nil, color: .clear, line: false,
                          help: "Megabits per second of payload, the unit of speed tests and of every limiter.")]
        }
    }

    /// Row 1 at a level of shortening (§3.4.2's overflow rule: values are never dropped; "Compressed" becomes
    /// "Compr.", then the names go, the swatch and the value stay).
    func valuesRow(_ short: Int) -> some View {
        HStack(spacing: 4) {
            ForEach(Array(entries.enumerated()), id: \.offset) { _, e in
                HStack(spacing: 2.5) {
                    if e.line {
                        Rectangle().fill(e.color).frame(width: 8, height: 1.5)
                    } else if e.color != .clear {
                        RoundedRectangle(cornerRadius: 1.5).fill(e.color).frame(width: 7, height: 7)
                    } else {
                        Text("·")
                    }
                    if short < 2 || e.value == nil { Text(short >= 1 && e.name == "Compressed" ? "Compr." : e.name) }
                    if let v = e.value { Text(v).fontWeight(.semibold).foregroundStyle(.primary).monospacedDigit() }
                }
                .contentShape(Rectangle())
                .help(e.help)
            }
        }
        .fixedSize()
    }

    var body: some View {
        let legend = ChartLegend(missing: missing, linux: linux, away: away, compressed: compressed, swap: hasSwap)
        VStack(alignment: .trailing, spacing: 2) {
            ViewThatFits(in: .horizontal) { valuesRow(0); valuesRow(1); valuesRow(2) }
            HStack(spacing: 7) {
                ForEach(Array(legend.shownRows[1].enumerated()), id: \.offset) { _, it in
                    HStack(spacing: 3) {
                        legend.swatch(it, .clear)
                        Text(it.name)
                    }
                    .contentShape(Rectangle())
                    .help(it.help)
                }
            }
        }
        .font(.system(size: 9))
        .foregroundStyle(.secondary)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: 246, alignment: .trailing)
    }
}
