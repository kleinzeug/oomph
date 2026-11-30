import Foundation

struct Away: Decodable { var idle_s: Int?; var display_on: Bool?; var locked: Bool?; var sleep_preventers: [String]? }
extension Away {
    /// Away (02 §3): idle 300 s or more, the screen locked, or the display off: the one rule, for a sample and a point.
    var isAway: Bool { (idle_s ?? 0) >= 300 || (locked ?? false) || display_on == false }
}

/// A field that may be missing or of another shape (another machine's file, an older or newer logger): nil
/// then, instead of failing the whole sample.
struct Soft<T: Decodable>: Decodable {
    let v: T?
    init(from d: Decoder) throws { v = try? T(from: d) }
}
/// The sample's resource blocks (roadmap 02 §5.1, logged since 1.9.1).
struct CPUBlock: Decodable { var n: Double?; var busy: Double?; var user: Double?; var sys: Double?; var therm: Double?
                             var p: Double?; var e: Double? }
struct GPUBlock: Decodable { var id: String?; var name: String?; var util: Double?; var active: Double?; var src: String?
                             var mem_gb: Double?; var mem_alloc_gb: Double?; var mem_limit_gb: Double? }
struct DiskPool: Decodable { var id: String?; var name: String?; var free_gb: Double?; var total_gb: Double?
                             var roles: [String]?; var watch: Bool?; var low_gb: Double?; var crit_gb: Double?; var level: String? }
/// What the verdict reads of a Linux sample's own block (oomph._verdict_parts: strict overcommit), and what a
/// Linux tab's tiles read of it (03 §3.9): the kernel's swap figures, zram's size.
struct LinuxBlock: Decodable { var overcommit: Soft<Double>?; var commit_pct: Soft<Double>?
                               var kswap_total_gb: Soft<Double>?; var kswap_free_gb: Soft<Double>?; var zram_disk_gb: Soft<Double>? }
/// A Linux sample's memory stall time (`psi`, % of the last 10 s; 03 §5.3) and the part of it taken out for
/// containers at their own limit (`limit`).
struct PSILimit: Decodable { var some: Double?; var full: Double?; var cgroups: [String]? }
struct PSIBlock: Decodable { var mem_some: Double?; var mem_full: Double?; var limit: Soft<PSILimit>? }
/// A Linux logger inside a limited cgroup (`scope`, 03 §5.14): the figures are the cgroup's, the host's are here.
struct ScopeBlock: Decodable { var kind: String?; var id: String?; var limit_gb: Double?; var host_ram_gb: Double?
                               var host_avail_gb: Double? }
/// What a machine's logger can measure (`machine.measures`, 03 §6.4): the facts a Linux tab's tiles follow.
/// zswap is "unseen" on a kernel without its fields: that reads as nil.
struct Measures: Decodable { var psi: Soft<Bool>?; var kills: Soft<String>?; var zram: Soft<Bool>?; var zswap: Soft<Bool>?
                             var all_procs: Soft<Bool>? }
/// The machine block the logger puts into current.json (`daemon.machine`): its kind and measures.
struct DaemonMachine: Decodable { var kind: String?; var measures: Soft<Measures>? }
struct RateProc: Decodable { var name: String?; var g: String?; var cpu: Double?; var gpu: Double?; var w: Double? }
/// The sample's internet line (NET 12.5, logged from 1.15): the physical interface (nil offline), whether the egress is a
/// tunnel, whether the figures told the LAN from the internet (`src` "flows"), the rates in Mbit/s of payload.
struct NetBlock: Decodable { var `if`: Soft<String>?; var vpn: Soft<Bool>?; var src: Soft<String>?
                             var down_mbps: Soft<Double>?; var up_mbps: Soft<Double>?; var network: Soft<String>? }
/// One of net_names: the busiest names on the line, Mbit/s each way.
struct NetName: Decodable { var name: Soft<String>?; var down: Soft<Double>?; var up: Soft<Double>?; var n: Soft<Double>? }
struct Group: Decodable { var name: String; var mb: Int; var n: Int? }
struct Session: Decodable { var pid: Int; var cwd: String?; var mb: Int; var n: Int }
struct DaemonInfo: Decodable { var pid: Int?; var version: String?; var interval: Double?; var incident: String?; var root: Bool?
                               var machine: Soft<DaemonMachine>?; var all_procs: Soft<Bool>? }
/// current.json's pools as the verdict reads them (NET 12.8): a metered network's quota, its cap and what this
/// machine used this period (GB), and when it resets.
/// `to` and `label` are only the tooltip's: a mistyped one costs that word, never the warning (as oomph.quota_low).
struct QuotaPool: Decodable { var cap: Double?; var used: Double?; var to: Soft<Double>?; var label: Soft<String>? }
/// net.down and net.up (NET 12.8): the line's figure each way, what the household keeps, what agents hold, and the
/// logger's level ("busy").
struct NetPool: Decodable { var cap: Soft<Double>?; var margin: Soft<Double>?; var reserved: Soft<Double>?; var level: Soft<String>? }
struct PoolsBlock: Decodable {
    var quota: Soft<QuotaPool>?
    var down: Soft<NetPool>?
    var up: Soft<NetPool>?
    enum CodingKeys: String, CodingKey { case quota = "net.quota", down = "net.down", up = "net.up" }
}

struct Sample: Decodable {
    var t: Double
    var pressure: Int
    var free_pct: Int?
    var ram_gb: Double
    var app_gb: Double
    var wired_gb: Double
    var compressed_gb: Double
    var swap_used_gb: Double
    var swap_total_gb: Double
    var swapfiles: Int?
    var disk_free_gb: Double
    var jetsam_kills: Int?
    var away: Away?
    var groups: [Group]?
    var claude: [Session]?
    var daemon: DaemonInfo?
    // the other resources (1.9.1) and what the verdict reads besides memory; never a reason to drop the sample
    var cpu: Soft<CPUBlock>?
    var gpu: Soft<[GPUBlock]>?
    var disks: Soft<[DiskPool]>?
    var top_cpu: Soft<[RateProc]>?
    var top_gpu: Soft<[RateProc]>?
    var top_io: Soft<[RateProc]>?
    var unowned_gb: Soft<Double>?
    var os: Soft<String>?
    var linux: Soft<LinuxBlock>?
    // a Linux sample's own (03 §3.9): stall time, a cgroup's scope, file cache and unused memory
    var psi: Soft<PSIBlock>?
    var scope: Soft<ScopeBlock>?
    var cached_gb: Soft<Double>?
    var free_gb: Soft<Double>?
    // what only current.json has: the pools (02 §5.2); the verdict reads a metered network's quota (NET 12.8)
    var pools: Soft<PoolsBlock>?
    // the internet line (NET 12.5, 1.15): the Network tile's
    var net: Soft<NetBlock>?
    var net_names: Soft<[Soft<NetName>]>?
    /// The logger's words for the capsule and the tiles (PARITY-1, 1.16.0: computed once, by oomph_view.view_block;
    /// a mirror computes another machine's). Absent from a logger before 1.16: the basic view.
    var view: Soft<ViewBlock>?

    var isAway: Bool { away?.isAway ?? false }
}

/// What a stretch without samples is: the machine logged nothing (hatched), or, for another
/// machine's mirror, this dashboard has not received it (dotted), not since the link dropped, or
/// never will (that machine keeps 14 days).
enum GapKind { case noData, notReceived, notConnected, gone }

struct Gap { let from, to: Double; var kind: GapKind = .noData }

/// Just the fields the chart needs: decoding a whole Sample (process groups, sessions…) for two
/// weeks of history is most of the loading time.
struct ChartSample: Decodable {
    var t: Double
    var app_gb: Double
    var wired_gb: Double
    var compressed_gb: Double
    var swap_used_gb: Double
    var jetsam_kills: Int?
    var away: Away?
    var psi: Soft<PSIBlock>?
    // the resource blocks (Point.take), in the same decode (APP-A-4, 1.16.0: a second decode of every line before);
    // each one Soft, so a malformed resource field never costs the memory point or another block
    var cpu: Soft<CPUBlock>?
    var gpu: Soft<[GPUBlock]>?
    var disks: Soft<[DiskPool]>?
    var disk_free_gb: Soft<Double>?
    var net: Soft<NetBlock>?
    var net_names: Soft<[Soft<NetName>]>?
}

/// One line of events.jsonl, reduced to what the chart's hover tooltip shows.
struct ChartEvent {
    let t: Double
    let kind: String
    let text: String
    var kills = 0
    var top: [String: Int] = [:]
    var seconds = 0.0
    /// An oom_kill that is no news: kills only at a cgroup's own limit, routine on a container host (03 §5.6;
    /// oomph.calm_event).
    var calm = false
    /// An oom_kill's own counts (kills, cgroup, by, top), for the hover's merged line.
    var raw: [String: Any] = [:]
    var alarming: Bool {
        kind == "oom_kill" ? !calm
            : ["jetsam", "stall", "unowned_memory", "disk_low", "disk_filling", "pressure_flapping", "daemon_error"].contains(kind)
    }
    static let thermal = [0: "nominal", 1: "moderate", 2: "heavy", 3: "trapping", 4: "sleeping"]
    static let volumeWord = ["mounted": "mounted", "unmounted": "unmounted", "watched": "watched", "unwatched": "no longer watched"]

    static func pressureName(_ v: Any?) -> String {
        switch (v as? NSNumber)?.intValue { case 1: "normal"; case 2: "warning"; case 4: "critical"; default: "\(v ?? "?")" }
    }

    /// The disk an event is about: its name, else where it is mounted, else its pool id.
    static func volume(_ e: [String: Any]) -> String {
        for k in ["name", "mount", "pool"] { if let v = e[k] as? String, !v.isEmpty { return v } }
        return "?"
    }

    init?(_ e: [String: Any]) {
        guard let t = (e["t"] as? NSNumber)?.doubleValue, let kind = e["kind"] as? String else { return nil }
        func num(_ k: String) -> Double { (e[k] as? NSNumber)?.doubleValue ?? 0 }
        self.t = t; self.kind = kind
        switch kind {
        case "pressure_change": text = "pressure \(ChartEvent.pressureName(e["old"])) → \(ChartEvent.pressureName(e["new"]))"
        case "pressure_flapping": text = "pressure flapping, \(Int(num("flips"))) flips"
        case "jetsam":
            kills = Int(num("kills")); top = (e["top"] as? [String: Int]) ?? [:]
            text = kills > 0 ? "\(kills) killed by jetsam" : "jetsam report"
        case "sleep_gap": seconds = num("seconds"); text = "asleep " + Fmt.duration(seconds)
        case "stall": seconds = num("seconds"); text = "system stalled " + Fmt.duration(seconds)
        case "unowned_memory": text = String(format: "%.0f GB unowned memory (leak?)", num("gb"))
        case "unowned_memory_cleared": text = "unowned memory cleared"
        case "disk_low":
            if let name = e["name"] as? String, e["free_gb"] is NSNumber {
                text = "disk low: \(name) " + String(format: "%.1f GB free", num("free_gb"))
            } else {
                text = String(format: "disk low: %.1f GB free", num("disk_free_gb"))
            }
        case "disk_filling":
            text = "disk filling: \(ChartEvent.volume(e)), " + String(format: "full in %.0f min at %.1f GB/min", num("eta_min"), num("rate_gb_min"))
        case "volume": text = "disk \(ChartEvent.volumeWord[e["what"] as? String ?? ""] ?? "changed"): \(ChartEvent.volume(e))"
        case "thermal":
            text = "thermal \(ChartEvent.thermal[(e["old"] as? NSNumber)?.intValue ?? -1] ?? "?") → \(ChartEvent.thermal[(e["new"] as? NSNumber)?.intValue ?? -1] ?? "?")"
        case "cpu_saturated": text = String(format: "cores saturated: %.1f of %.0f busy for %.0f min", num("busy"), num("n"), num("minutes"))
        case "cpu_saturated_cleared": text = String(format: "cores no longer saturated, after %.0f min", num("minutes"))
        case "daemon_start": text = "logger started" + ((e["version"] as? String).map { " (v\($0))" } ?? "")
        case "daemon_stop": text = "logger stopped"
        case "daemon_error": text = "logger error (\(e["where"] as? String ?? "?"))"
        case "notified": text = "notified: \(e["title"] as? String ?? "")"
        case "log": text = "system log: " + String((e["msg"] as? String ?? "").prefix(60))
        case "oom_kill":  // a Linux machine's (03 §3.9): named, counted, or at a cgroup's own limit
            let k = LinuxTab.killText(e)
            text = k.0; calm = k.1; kills = k.2; top = k.3
            raw = e.filter { ["kills", "cgroup", "by", "top"].contains($0.key) }
        case "incident_open", "incident_close": return nil   // shown from the incidents themselves
        default: text = kind.replacingOccurrences(of: "_", with: " ")
        }
    }
}

struct Point: Identifiable {
    let id: Double
    let date: Date
    let wired, app, comp, swap: Double
    let away: Bool
    let kills: Int
    // the other resources, with the resources on (roadmap 02 §8); NaN where a sample has none. A bucket keeps
    // the mean and the peak of the rates, the most GPU memory and the least free disk (02 §3.4.3)
    var cpu: Float = .nan, cpuPeak: Float = .nan, cpuSys: Float = .nan, cpuN: Float = .nan
    var gpu: Float = .nan, gpuPeak: Float = .nan, gpuBusy: Float = .nan, gpuMem: Float = .nan
    /// 0 no GPU figure, 1 busy time only, 2 at full speed (IOReport): a bucket never averages the two (02 §3.4.11)
    var gpuKind: UInt8 = 0
    var disk: Float = .nan
    /// A Linux machine's stall time (PSI, % of 10 s; 03 §5.3): "some", "full" and what was taken out at a container's
    /// own limit; NaN where a sample has none (a Mac's). A bucket keeps the highest of each (L3, the hover's line).
    var stall: Float = .nan, stallFull: Float = .nan, stallLimit: Float = .nan
    /// The internet line (NET 12.15): download and upload in Mbit/s (a bucket's mean, and its peak), whether every
    /// sample of it told the LAN from the internet (the stale hint reads only those), and its busiest name.
    var netDown: Float = .nan, netUp: Float = .nan, netDownPeak: Float = .nan, netUpPeak: Float = .nan
    var netFlows = false
    /// The sample's network as a 7-bit mark (Tile.netKey; 255: a bucket over a change): the stale hint reads only
    /// samples of one network.
    var netKey: UInt8 = 0
    var netTop: String?

    var used: Double { wired + app + comp }

    /// One sample's resource blocks into this point.
    mutating func take(_ r: ChartSample) {
        if let c = r.cpu?.v {
            if let b = c.busy { cpu = Float(b); cpuPeak = Float(b) }
            if let x = c.sys { cpuSys = Float(x) }
            if let n = c.n { cpuN = Float(n) }
        }
        if let g = r.gpu?.v?.first {
            if let u = g.util { gpu = Float(u); gpuPeak = Float(u); gpuKind = g.src == "ioreport" ? 2 : 1 }
            if let a = g.active { gpuBusy = Float(a) }
            if let m = g.mem_gb { gpuMem = Float(m) }
        }
        if let d = Tile.pool(r.disks?.v).pool?.free_gb { disk = Float(d) } else if let d = r.disk_free_gb?.v { disk = Float(d) }
        if let n = r.net?.v {
            if let x = Tile.rate(n.down_mbps?.v) { netDown = Float(x); netDownPeak = Float(x) }
            if let x = Tile.rate(n.up_mbps?.v) { netUp = Float(x); netUpPeak = Float(x) }
            netFlows = n.src?.v == "flows"
            netKey = Tile.netKey(n.network?.v)
            netTop = Tile.netTop(r.net_names?.v)
        }
    }

    /// The resource fields of a bucket (Store.worst keeps memory's worst point and its time).
    mutating func aggregate(_ slice: ArraySlice<Point>) {
        func mean(_ xs: [Float]) -> Float { xs.isEmpty ? .nan : xs.reduce(0, +) / Float(xs.count) }
        let c = slice.filter { !$0.cpu.isNaN }
        cpu = mean(c.map(\.cpu)); cpuSys = mean(c.compactMap { $0.cpuSys.isNaN ? nil : $0.cpuSys })
        cpuPeak = c.map { max($0.cpu, $0.cpuPeak.isNaN ? $0.cpu : $0.cpuPeak) }.max() ?? .nan
        cpuN = c.map(\.cpuN).filter { !$0.isNaN }.max() ?? .nan
        let kind = slice.last { $0.gpuKind > 0 }?.gpuKind ?? 0
        let g = slice.filter { $0.gpuKind == kind && kind > 0 }
        gpuKind = kind
        gpu = mean(g.map(\.gpu)); gpuBusy = mean(g.compactMap { $0.gpuBusy.isNaN ? nil : $0.gpuBusy })
        gpuPeak = g.map { max($0.gpu, $0.gpuPeak.isNaN ? $0.gpu : $0.gpuPeak) }.max() ?? .nan
        gpuMem = slice.map(\.gpuMem).filter { !$0.isNaN }.max() ?? .nan
        disk = slice.map(\.disk).filter { !$0.isNaN }.min() ?? .nan
        aggregateNet(slice)
    }

    /// The network's fields of a bucket (oomph_view.res_agg): the mean each way, the peak, every sample flows.
    mutating func aggregateNet(_ slice: ArraySlice<Point>) {
        func mean(_ xs: [Float]) -> Float { xs.isEmpty ? .nan : xs.reduce(0, +) / Float(xs.count) }
        let d = slice.filter { !$0.netDown.isNaN }, u = slice.filter { !$0.netUp.isNaN }
        netDown = mean(d.map(\.netDown)); netUp = mean(u.map(\.netUp))
        netDownPeak = d.map { $0.netDownPeak.isNaN ? $0.netDown : $0.netDownPeak }.max() ?? .nan
        netUpPeak = u.map { $0.netUpPeak.isNaN ? $0.netUp : $0.netUpPeak }.max() ?? .nan
        netFlows = slice.allSatisfy { $0.netFlows }
        let k: UInt8 = slice.first?.netKey ?? 0
        netKey = slice.allSatisfy { $0.netKey == k } ? k : Tile.netMixed
        netTop = slice.last { $0.netTop != nil }?.netTop
    }
}
