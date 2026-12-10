import Foundation

/// One reservation of the agents' memory ledger: live (ledger.json) or finished (reservations.jsonl).
struct Reservation: Identifiable {
    let id: String                       // "r12@1795172655": unique across ledger resets
    let rid: String                      // "r12"
    var purpose: String
    var project: String?
    var holder: String?                  // session / process / run
    var user: String?                    // the account that asked (03 §6.5; the ledger open to every account)
    var segments: [(t: Double, gb: Double)]  // its size over time (one entry unless edited)
    var requested: Double
    var granted: Double?
    var ended: Double?                   // nil while live
    var outcome: String?
    var peak = 0.0
    var used: Double?
    var expires: Double?
    var queue: Int?                      // its place in ledger.json's list of leases: the queue's order
    var agentSlot = -1                   // its agent's place in the palette (D11), -1 "agent not known"
    var agentKey: String?                // its agent's key, whose first four digits the card names
    // What it holds besides memory (02 §6.2; B3, 1.12.3; drawn with the resources on): Reservation.vector,
    // oomph_view.res_vector. Cores and GB of disk granted (asked while queued), nil where not held.
    var holdsMemory = true               // a vector without `ram` whose gb is the 0.01 mirror holds none
    var cpu: Double?
    var disk: Double?
    var diskPool: String?
    var diskName: String?
    var cpuUsed: Double?
    var diskWrote: Double?               // what its trees wrote since the grant (res.disk.w)
    var flags: [Resource: (flag: String, since: Double?)] = [:]  // a grant's advice: over, idle (02 §6.3)
    var waitingFor: [Resource] = []      // a queued one: what it waits for (waiting_on), in tile order
    var resSegs: [Resource: [(t: Double, v: Double)]] = [:]     // cores and disk over time (segments[].res)
    // The network (NET 12.9, 1.15; oomph_view.res_vector): the rate each way in Mbit/s (granted, else asked; nil for
    // an unmanaged part), the volume, what it moved, the download it uses, when it should be done, unmanaged.
    var net: Double?
    var netUp: Double?
    var netGB: Double?
    var netUpGB: Double?
    var netMoved: Double?
    var netUpMoved: Double?
    var netUsed: Double?
    var netEta: Double?
    var netUnmanaged = false
    // The GPU (1.15.4; oomph_view.res_vector): a card's memory in GB (not a Mac's unified memory, charged as memory),
    // the card it was granted on, what it uses there, and a share of the GPU's time in %.
    var vram: Double?
    var vramDev: String?
    var vramUsed: Double?
    var gpuPct: Double?

    var live: Bool { ended == nil }
    var gb: Double { segments.last?.gb ?? 0 }
    func gb(at t: Double) -> Double { (segments.last { $0.t <= t } ?? segments.first)?.gb ?? 0 }
    var projectName: String? { project.map { ($0 as NSString).lastPathComponent }.flatMap { $0.isEmpty ? nil : $0 } }

    /// An `agent` {key, slot} as the ledger and the history log hold it: its palette slot, or -1 for "agent not
    /// known" (oomph_view.agent_index; tools/vectors/chart.json): a key of 8 hex digits and an integer slot 0–5.
    static func agentIndex(_ a: Any?) -> Int {
        guard let d = a as? [String: Any], let k = d["key"] as? String, k.count == 8,
              k.allSatisfy({ "0123456789abcdef".contains($0) }), let n = d["slot"] as? NSNumber,
              CFGetTypeID(n) != CFBooleanGetTypeID(), !CFNumberIsFloatType(n), (0..<6).contains(n.intValue) else { return -1 }
        return n.intValue
    }

    /// The palette index of a purpose. Shared with `oomph top` (tools/vectors/chart.json).
    static func colorIndex(_ purpose: String) -> Int {
        var h: UInt32 = 5381
        for u in purpose.unicodeScalars { h = (h &* 33) ^ u.value }
        return Int(h % UInt32(Reservation.palette.count))
    }

    /// The order of the reservation list (roadmap C13, 02 §3.4.6), the same in `oomph top`
    /// (tools/vectors/chart.json): waiting first, in queue order (the ledger's: a queued request that
    /// grows moves to the back; by request time where the place is unknown); then grants by time left,
    /// the one that ends soonest first, a grant without a ttl last. With a cap, the rows that explain
    /// why an agent waits are the ones that stay.
    /// With `flagsFirst` (the resources on, 02 §3.4.6) a grant with an `over` or `idle` flag comes before them all.
    static func listOrder(_ live: [Reservation], flagsFirst: Bool = false) -> [Reservation] {
        let waiting = live.filter { $0.granted == nil }.sorted { a, b in
            let ka: (Int, Int, Double, String) = (a.queue == nil ? 1 : 0, a.queue ?? 0, a.requested, a.id)
            let kb: (Int, Int, Double, String) = (b.queue == nil ? 1 : 0, b.queue ?? 0, b.requested, b.id)
            return ka < kb
        }
        let granted = live.filter { $0.granted != nil }.sorted { a, b in
            let ka: (Int, Double, Double, String) = (a.expires == nil ? 1 : 0, a.expires ?? 0, a.requested, a.id)
            let kb: (Int, Double, Double, String) = (b.expires == nil ? 1 : 0, b.expires ?? 0, b.requested, b.id)
            return ka < kb
        }
        if flagsFirst { return granted.filter { !$0.flags.isEmpty } + waiting + granted.filter { $0.flags.isEmpty } }
        return waiting + granted
    }

    /// From a ledger lease, a ledger history entry or a reservations.jsonl record.
    init?(_ o: [String: Any], ended: Double? = nil, outcome: String? = nil) {
        func num(_ k: String) -> Double? { (o[k] as? NSNumber)?.doubleValue }
        guard let rid = o["id"] as? String, let req = num("requested"), let gb = num("gb") else { return nil }
        self.rid = rid
        id = (o["key"] as? String) ?? "\(rid)@\(Int(req))"
        purpose = (o["purpose"] as? String) ?? "?"
        project = o["project"] as? String
        holder = (o["holder"] as? String) ?? ((o["holder"] as? [String: Any])?["kind"] as? String)
        user = (o["user"] as? String).flatMap { $0.isEmpty ? nil : String($0.prefix(32)) }
        requested = req
        granted = num("granted")
        self.ended = ended ?? num("ended")
        self.outcome = outcome ?? (o["outcome"] as? String)
        peak = num("peak_gb") ?? 0
        used = num("used_gb")
        expires = num("expires")
        let segs = ((o["segments"] as? [[String: Any]]) ?? []).compactMap { x -> (t: Double, gb: Double)? in
            guard let t = (x["t"] as? NSNumber)?.doubleValue, let g = (x["gb"] as? NSNumber)?.doubleValue else { return nil }
            return (t, g)
        }
        segments = segs.isEmpty ? [(req, gb)] : segs
        agentSlot = Reservation.agentIndex(o["agent"])
        agentKey = ((o["agent"] as? [String: Any])?["key"] as? String).flatMap { $0.count == 8 ? $0 : nil }
        readVector(o)
    }

    // MARK: its resources (B3, 1.12.3; 02 §3.4.5, §3.4.6, §3.7.7; held to oomph_view by tools/vectors/chart.json)

    /// An amount of the shared ledger, which any user can write: a finite number 0 … 1e6, else nil.
    static func amt(_ x: Any?) -> Double? {
        guard let d = number(x) else { return nil }
        return d.isFinite && d >= 0 && d <= 1e6 ? d : nil
    }
    static func since(_ x: Any?) -> Double? {
        guard let d = number(x) else { return nil }
        return d.isFinite && d > 0 && d < 1e11 ? d : nil
    }
    /// A JSON number that is not a bool (JSONSerialization hands both as NSNumber; APP-A-9: the test four times).
    static func number(_ x: Any?) -> Double? {
        guard let n = x as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        return n.doubleValue
    }
    /// A JSON `true` itself, not a number that reads as one (APP-A-9: the test twice).
    static func strictTrue(_ x: Any?) -> Bool {
        guard let n = x as? NSNumber else { return false }
        return CFGetTypeID(n) == CFBooleanGetTypeID() && n.boolValue
    }
    /// The resource of a pool id in `waiting_on` (02 §6.4): ram, mem and "critical" are memory's; cpu; gpu, vram;
    /// net.down, net.up, net.quota the network's (NET 1.15); disk:<id>.
    static func waited(_ id: String) -> Resource? {
        if id.hasPrefix("net.") { return .net }
        return id == "ram" || id == "mem" || id == "critical" ? .memory : id == "cpu" ? .cpu
            : id.hasPrefix("gpu") || id.hasPrefix("vram") ? .gpu : .disk
    }

    /// oomph_view.res_vector: what a lease (`res` of parts) or a record (`res` of amounts) holds besides its gb.
    mutating func readVector(_ o: [String: Any]) {
        let isGranted = granted != nil
        let open = ended == nil
        func waits(_ deflt: [String]) {
            guard !isGranted && open else { return }
            let w = ((o["waiting_on"] as? [Any]) ?? []).prefix(16).compactMap { $0 as? String }
            let got = Set((w.isEmpty ? deflt : w).compactMap(Reservation.waited))
            waitingFor = Resource.allCases.filter { got.contains($0) }
        }
        guard let res = o["res"] as? [String: Any] else {
            // another machine's queued lease as its mirror carries it (no `res`, no `waiting_on`) without memory: it
            // waits for what the mirror does not say (the network's parts): "waiting", never "0G … for memory"
            // (N4-4). A granted one stays as 1.14.2 had it: a CPU-, disk- or GPU-only grant carries gb 0.01 too.
            if !isGranted && open && (Reservation.amt(o["gb"]) ?? 0) <= 0.015 && o["waiting_on"] == nil {
                holdsMemory = false; return
            }
            waits(["ram"]); return
        }
        let lease = res.values.contains { $0 is [String: Any] }
        holdsMemory = res["ram"] != nil || (Reservation.amt(o["gb"]) ?? 0) > 0.015
        func s(_ x: Any?) -> String? { (x as? String).map { String($0.prefix(200)) } }
        if lease {
            for (k, r) in [("cpu", Resource.cpu), ("disk", Resource.disk)] {
                let part = (res[k] as? [String: Any]) ?? [:]
                let a = (isGranted ? Reservation.amt(part["got"]) : nil) ?? Reservation.amt(part["ask"])
                if r == .cpu { cpu = a } else { disk = a }
                if a != nil, isGranted, let f = part["flag"] as? String, f == "over" || f == "idle" {
                    flags[r] = (f, Reservation.since(part[f == "over" ? "over_t" : "low_t"]))
                }
            }
            let v = (res["vram"] as? [String: Any]) ?? [:], g = (res["gpu"] as? [String: Any]) ?? [:]
            let unified: Bool = Reservation.strictTrue(v["unified"])
            func pos(_ x: Any?) -> Double? { Reservation.amt(x).flatMap { $0 > 0 ? $0 : nil } }
            if !unified { vram = (isGranted ? pos(v["got"]) : nil) ?? pos(v["ask"]) }
            gpuPct = (isGranted ? pos(g["got"]) : nil) ?? pos(g["ask"])
            if vram != nil {
                vramDev = s(v["dev"]).map { String($0.prefix(8)) } ?? (Reservation.number(v["dev"]) != nil ? (v["dev"] as? NSNumber).map { "gpu\($0.intValue)" } : nil)
                vramUsed = pos(v["used"])
            }
            if isGranted, flags[.gpu] == nil {
                for part in [v, g] {
                    if let f = part["flag"] as? String, f == "over" || f == "idle" {
                        flags[.gpu] = (f, Reservation.since(part[f == "over" ? "over_t" : "low_t"])); break
                    }
                }
            }
            let d = (res["disk"] as? [String: Any]) ?? [:]
            if disk != nil { diskPool = s(d["pool"]); diskName = s(d["name"]) }
            cpuUsed = Reservation.amt((res["cpu"] as? [String: Any])?["used"])
            diskWrote = Reservation.amt(d["w"])
            for k in ["net", "net_up"] {
                guard let part = res[k] as? [String: Any] else { continue }
                // an unmanaged part has no rate (its `ask` is kept for a later network's figure)
                let unmanaged: Bool = Reservation.strictTrue(part["unmanaged"])
                let rate: Double? = unmanaged ? nil
                    : (isGranted ? Reservation.amt(part["got"]) : nil) ?? Reservation.amt(part["ask"])
                let gb = Reservation.amt(part["gb"]), moved = Reservation.amt(part["moved"])
                if k == "net" { net = rate; netGB = gb; netMoved = moved; netUsed = Reservation.amt(part["used"]) }
                else { netUp = rate; netUpGB = gb; netUpMoved = moved }
                if netEta == nil { netEta = Reservation.since(part["eta"]) }
                if unmanaged { netUnmanaged = true }
                if isGranted, flags[.net] == nil, let f = part["flag"] as? String, f == "over" || f == "idle" {
                    flags[.net] = (f, Reservation.since(part[f == "over" ? "over_t" : "low_t"]))
                }
            }
        } else {
            cpu = Reservation.amt(res["cpu"]); disk = Reservation.amt(res["disk"])
            if disk != nil { diskPool = s(res["disk_pool"]) }
            net = Reservation.amt(res["net"]); netUp = Reservation.amt(res["net_up"])
            netGB = Reservation.amt(res["net_gb"]); netUpGB = Reservation.amt(res["net_up_gb"])
            gpuPct = Reservation.amt(res["gpu"]).flatMap { $0 > 0 ? $0 : nil }
            if let dev = s(res["gpu_dev"]) {   // a card's memory (a Mac's record names no card: its memory is memory)
                vram = Reservation.amt(res["vram"]).flatMap { $0 > 0 ? $0 : nil }
                if vram != nil && !dev.hasPrefix("GPU-") && !dev.hasPrefix("MIG-") { vramDev = String(dev.prefix(8)) }  // a UUID is too long
            }
        }
        for (k, r) in [("cpu", Resource.cpu), ("disk", Resource.disk), ("net", Resource.net)] where (r == .cpu ? cpu : r == .disk ? disk : net) != nil {
            let seq = ((o["segments"] as? [[String: Any]]) ?? []).compactMap { sg -> (t: Double, v: Double)? in
                guard let t = (sg["t"] as? NSNumber)?.doubleValue, let x = Reservation.amt((sg["res"] as? [String: Any])?[k])
                else { return nil }
                return (t, x)
            }
            if !seq.isEmpty { resSegs[r] = seq }
        }
        var asked: [String] = holdsMemory ? ["ram"] : []
        if cpu != nil { asked.append("cpu") }
        if disk != nil { asked.append("disk") }
        if vram != nil { asked.append("vram") }
        if gpuPct != nil { asked.append("gpu") }
        if holds(.net, band: true) { asked.append("net.down") } else if holds(.net) { asked.append("net.up") }
        waits(asked)
    }

    /// Does it hold resource k (the disk: on `pool`, when one is named)? `band`: in k's band, which for the network is
    /// the download's (NET 12.15): a lease with an upload part alone has a row but no block there.
    func holds(_ k: Resource, pool: String? = nil, band: Bool = false) -> Bool {
        switch k {
        case .memory: return holdsMemory
        case .cpu: return cpu != nil
        case .gpu: return vram != nil || gpuPct != nil
        case .disk: return disk != nil && (pool == nil || diskPool == pool)
        case .net: return net != nil || netGB != nil || (!band && (netUp != nil || netUpGB != nil))   // a rate or a volume
        }
    }
    /// Its amount of k over time, the first from its request.
    func amountSegs(_ k: Resource) -> [(t: Double, v: Double)] {
        if k == .memory { return segments.map { ($0.t, $0.gb) } }
        return resSegs[k] ?? [(requested, (k == .cpu ? cpu : k == .net ? net : k == .gpu ? vram : disk) ?? 0)]
    }
    func amount(_ k: Resource, at t: Double) -> Double {
        if k == .memory { return gb(at: t) }
        let s = amountSegs(k)
        return (s.last { $0.t <= t } ?? s.first)?.v ?? 0
    }

    /// The popup's strip: a band per resource booked in the 14 days kept, in tile order whatever the focus and the
    /// tiles shown, so it stays put while the charts above it change; the first is the tall one. The Disk band has
    /// every pool's bookings. (`oomph top` keeps `bands`.)
    static let stripResources: [Resource] = [.memory, .cpu, .gpu, .disk, .net]
    static func stripBands(_ rs: [Reservation]) -> [Resource] {
        stripResources.filter { k in rs.contains { $0.holds(k, band: true) } }
    }
    /// A band's scale: the strip's round figures; GB of disk go on up to 64 TB; the network's what the line has to
    /// share (`line`: its figure less the margin, NET 12.15: a block's height is got / (cap − margin)), else 1, 2, 5 × 10ⁿ.
    static func bandTop(_ vis: Double, _ k: Resource, line: Double? = nil) -> Double {
        if k == .net {
            if let line, line.isFinite, line >= max(vis, 1) { return line }
            return Tile.netScale(vis)
        }
        if k == .disk && vis > 256 {
            return [384.0, 512, 768, 1024, 1536, 2048, 3072, 4096, 8192, 16384, 32768, 65536].first { $0 >= vis } ?? vis
        }
        return Fmt.stripTop(vis)
    }

    static let word: [Resource: String] = [.memory: "memory", .cpu: "CPU", .gpu: "GPU", .disk: "disk", .net: "the network"]
    static func amtG(_ x: Double) -> String { abs(x - x.rounded()) < 0.05 ? "\(Int(x.rounded()))G" : String(format: "%.1fG", x) }
    static func coresWords(_ x: Double) -> String {
        var t = String(format: "%.1f", x)
        if t.hasSuffix(".0") { t.removeLast(2) }
        return t + (t == "1" ? " core" : " cores")
    }
    static func and(_ w: [String]) -> String { w.count <= 1 ? (w.first ?? "") : w.dropLast().joined(separator: ", ") + " and " + w.last! }

    /// Every amount of a row as text (02 §3.8.5): "5G · 6 cores · 20G disk"; disk on another pool is named.
    func amountsText(pool: String?) -> String {
        var parts: [String] = []
        if holdsMemory { parts.append(Reservation.amtG(gb)) }
        if let c = cpu { parts.append(Reservation.coresWords(c)) }
        if let d = disk {
            let other = pool != nil && diskPool != nil && diskPool != pool
            parts.append(Reservation.amtG(d) + " " + (other ? Tile.midFit(diskName ?? diskPool ?? "?", 12) : "disk"))
        }
        parts += gpuAmounts + netAmounts
        return parts.isEmpty ? "–" : parts.joined(separator: " · ")
    }
    /// The GPU's amounts (1.15.4; oomph_view.gpu_amounts): "18G VRAM gpu1", "GPU 60 %".
    var gpuAmounts: [String] {
        var out: [String] = []
        if let v = vram { out.append(Reservation.amtG(v) + " VRAM" + (vramDev.map { " " + Tile.midFit($0, 8) } ?? "")) }
        if let p = gpuPct { out.append(String(format: "GPU %.0f %%", p.rounded())) }
        return out
    }
    /// A rate or a volume of the network as people write it: 150, 18.5, 0.5.
    static func netNum(_ x: Double) -> String { abs(x - x.rounded()) < 0.05 ? "\(Int(x.rounded()))" : String(format: "%.1f", x) }
    /// The network's amounts (NET 12.15): "150 Mbit/s · 40 GB", "↑20 Mbit/s · ↑5 GB"; a volume alone "↓40 GB".
    var netAmounts: [String] {
        var out: [String] = []
        if let n = net { out.append(Reservation.netNum(n) + " Mbit/s") }
        if let g = netGB { out.append((net == nil ? "↓" : "") + Reservation.netNum(g) + " GB") }
        if let n = netUp { out.append("↑" + Reservation.netNum(n) + " Mbit/s") }
        if let g = netUpGB { out.append("↑" + Reservation.netNum(g) + " GB") }
        return out
    }
    /// One use figure of a grant: "using 2.1G", "using 5.2 cores", "wrote 11G of 20G", "12.3 of 40 GB · ≈ 24 min left";
    /// nil where not measured.
    func useFigure(_ k: Resource, now: Double? = nil) -> String? {
        switch k {
        case .net:
            if let g = netGB, let m = netMoved {
                var text: String = String(format: "%.1f of ", m) + Reservation.netNum(g) + " GB"
                if let e = netEta, let now, e > now { text += " · ≈ " + Fmt.duration(e - now) + " left" }
                return text
            }
            return netUsed.map { "using " + Tile.mbps($0) + " Mbit/s" }
        case .memory: return String(format: "using %.1fG", used ?? 0)
        case .cpu: return cpuUsed.map { "using " + Reservation.coresWords($0) }
        case .disk:
            guard let w = diskWrote, let d = disk else { return nil }
            let text: String = "wrote " + Reservation.amtG(w)
            return text + " of " + Reservation.amtG(d)
        case .gpu: return vramUsed.map { String(format: "using %.1fG VRAM", $0) }
        }
    }
    /// The status column (02 §3.4.6, §3.7.7): "waiting 40 s · for CPU"; a grant's flag ("over", "idle 12 min", "over on
    /// CPU" when not about the focus), one use figure (the focus's, else the first shown one's; none after idle), the time left.
    func statusText(shown: [Resource], focus: Resource, now: Double) -> String {
        if granted == nil {
            let w = waitingFor.compactMap { Reservation.word[$0] }
            return "waiting " + Fmt.duration(now - requested) + (w.isEmpty ? "" : " · for " + Reservation.and(w))
        }
        var parts: [String] = []
        var idle = false
        let order: [Resource] = [focus] + Resource.allCases
        if let fk = order.first(where: { flags[$0] != nil }), let f = flags[fk] {
            var word: String = f.flag
            if fk != focus { word += " on " + (Reservation.word[fk] ?? "") }
            if f.flag == "idle", let t = f.since { word += " " + Fmt.duration(now - t) }
            parts.append(word)
            idle = f.flag == "idle"
        }
        let held: [Resource] = Resource.allCases.filter { holds($0) }
        if !idle, let first = held.first {
            let u: Resource = held.contains(focus) ? focus : (held.first { shown.contains($0) } ?? first)
            if let fig = useFigure(u, now: now) { parts.append(fig) }
        }
        if let e = expires { parts.append(Fmt.shortDuration(e - now) + " left") }
        return parts.joined(separator: " · ")
    }
    /// The granted totals of `which` over rs, as words: "14.0 GB", "6 cores", "20 GB disk".
    static func totals(_ rs: [Reservation], _ which: [Resource]) -> [String] {
        let g = rs.filter { $0.granted != nil }
        var out: [String] = []
        if which.contains(.memory), g.contains(where: \.holdsMemory) {
            out.append(String(format: "%.1f GB", g.filter(\.holdsMemory).reduce(0) { $0 + $1.gb }))
        }
        if which.contains(.cpu), g.contains(where: { $0.cpu != nil }) {
            let n: Double = g.reduce(0.0) { (a: Double, r: Reservation) in a + (r.cpu ?? 0) }
            out.append(coresWords(n))
        }
        if which.contains(.disk), g.contains(where: { $0.disk != nil }) {
            let n: Double = g.reduce(0.0) { (a: Double, r: Reservation) in a + (r.disk ?? 0) }
            out.append(String(amtG(n).dropLast()) + " GB disk")
        }
        if which.contains(.gpu), g.contains(where: { $0.vram != nil }) {
            let n: Double = g.reduce(0.0) { (a: Double, r: Reservation) in a + (r.vram ?? 0) }
            out.append(String(amtG(n).dropLast()) + " GB VRAM")
        }
        if which.contains(.gpu), g.contains(where: { $0.gpuPct != nil }) {
            let n: Double = g.reduce(0.0) { (a: Double, r: Reservation) in a + (r.gpuPct ?? 0) }
            out.append(String(format: "%.0f %% GPU", n.rounded()))
        }
        if which.contains(.net), g.contains(where: { $0.net != nil }) {
            let n: Double = g.reduce(0.0) { (a: Double, r: Reservation) in a + (r.net ?? 0) }
            out.append(netNum(n) + " Mbit/s")
        }
        if which.contains(.net), g.contains(where: { $0.netUp != nil }) {
            let n: Double = g.reduce(0.0) { (a: Double, r: Reservation) in a + (r.netUp ?? 0) }
            out.append("↑" + netNum(n) + " Mbit/s")
        }
        return out
    }
    /// The caption (02 §3.7.7): the shown resources' live grants summed, and the last 24 h: "14.0 GB · 6 cores · 46 in the last 24 h".
    static func captionText(_ live: [Reservation], shown: [Resource], day: Int) -> String {
        (totals(live, shown) + ["\(day) in the last 24 h"]).joined(separator: " · ")
    }
    /// The line for what holds no shown resource: "On other resources: 6 cores and 20 GB disk reserved · 1 waiting for CPU";
    /// short "Other: 6 cores, 20 GB disk · 1 waiting". nil when there is nothing.
    static func otherText(_ rest: [Reservation], short: Bool) -> String? {
        guard !rest.isEmpty else { return nil }
        let tot = totals(rest, Resource.allCases)
        let waiting = rest.filter { $0.granted == nil }
        let what = Resource.allCases.filter { k in waiting.contains { $0.waitingFor.contains(k) } }.compactMap { word[$0] }
        let sep: String = !tot.isEmpty && !waiting.isEmpty ? " · " : ""
        let count: String = waiting.isEmpty ? "" : "\(waiting.count) waiting"
        if short { return "Other: " + tot.joined(separator: ", ") + sep + count }
        let reserved: String = tot.isEmpty ? "" : and(tot) + " reserved"
        let forWhat: String = waiting.isEmpty || what.isEmpty ? "" : " for " + and(what)
        return "On other resources: " + reserved + sep + count + forWhat
    }
    /// The words of a grant's advice on resource k (the card): "over on CPU since 13:26: it uses more than it got".
    static func adviceWords(_ k: Resource, _ f: (flag: String, since: Double?), now: Double, clock: (Double) -> String) -> String {
        var text: String = f.flag + " on " + (word[k] ?? "")
        if f.flag == "idle" {
            if let t = f.since { text += " for " + Fmt.duration(now - t) }
            return text + ": it could be released or made smaller"
        }
        if let t = f.since { text += " since " + clock(t) }
        return text + ": " + (k == .disk ? "it wrote more than it reserved" : "it uses more than it got")
    }
}

/// A reservation laid out on the strip: steps of [a, b) in time with the stacked GB below (lo) and
/// at its top (hi). Reservations overlapping in time stack in lanes, so the top of the stack is the
/// total reserved; lanes are packed first-fit by start time. Shared with `oomph top` (tools/vectors/chart.json).
struct ResBlock: Identifiable {
    let res: Reservation
    var lane = 0
    var end: Double
    var steps: [(a: Double, b: Double, lo: Double, hi: Double)] = []
    var id: String { res.id }

    /// `kind`: the band's resource (its amounts over time); the caller passes the reservations that hold it.
    /// `percent`: the GPU band of a machine whose bookings name no card's memory, in % of the GPU.
    static func stack(_ rs: [Reservation], now: Double, kind: Resource = .memory, percent: Bool = false) -> [ResBlock] {
        // by request, then id: `rs` comes out of a Dictionary, whose order changes with every launch
        var blocks = rs.sorted { a, b in
            let ka: (Double, String) = (a.requested, a.id), kb: (Double, String) = (b.requested, b.id)
            return ka < kb
        }
            .map { ResBlock(res: $0, end: max($0.ended ?? now, $0.requested + 1)) }
        var laneEnd: [Double] = []
        for i in blocks.indices {
            if let k = laneEnd.firstIndex(where: { $0 <= blocks[i].res.requested }) {
                blocks[i].lane = k; laneEnd[k] = blocks[i].end
            } else {
                blocks[i].lane = laneEnd.count; laneEnd.append(blocks[i].end)
            }
        }
        var bps = Set<Double>()
        for b in blocks {
            bps.insert(b.res.requested); bps.insert(b.end)
            if let g = b.res.granted, g > b.res.requested, g < b.end { bps.insert(g) }
            if kind == .memory {
                for s in b.res.segments where s.t > b.res.requested && s.t < b.end { bps.insert(s.t) }
            } else {
                for s in b.res.amountSegs(kind) where s.t > b.res.requested && s.t < b.end { bps.insert(s.t) }
            }
        }
        let ts = bps.sorted()
        var active: [Int] = []
        var next = 0
        for (i, a) in ts.enumerated().dropLast() {
            let b = ts[i + 1]
            while next < blocks.count && blocks[next].res.requested <= a { active.append(next); next += 1 }
            active.removeAll { blocks[$0].end <= a }
            var acc = 0.0
            for j in active.sorted(by: { blocks[$0].lane < blocks[$1].lane }) {
                let hi = acc + (kind == .memory ? blocks[j].res.gb(at: a) : percent ? blocks[j].res.gpuPct ?? 0
                                : blocks[j].res.amount(kind, at: a))
                if let last = blocks[j].steps.last, last.b == a, last.lo == acc, last.hi == hi,
                   (blocks[j].res.granted ?? .infinity) != a {
                    blocks[j].steps[blocks[j].steps.count - 1].b = b
                } else {
                    blocks[j].steps.append((a, b, acc, hi))
                }
                acc = hi
            }
        }
        return blocks
    }
}

struct Reason: Decodable { var kind: String; var desc: String }
struct IncidentSummary: Decodable { var jetsam_kills: Int?; var max_swap_used_gb: Double?; var min_disk_free_gb: Double? }
struct Incident: Decodable, Identifiable {
    var id: String
    var start: Double
    var end: Double?
    var open: Bool?
    var reasons: [Reason]
    var summary: IncidentSummary?
    /// A Linux machine's containers at their own limit (03 §5.6): kept, never news.
    var quiet: Bool?
    var dir: String = ""
    enum CodingKeys: String, CodingKey { case id, start, end, open, reasons, summary, quiet }
}

enum Pressure: Int { case unknown = 0, normal = 1, warn = 2, critical = 4
    var label: String { switch self { case .normal: "Normal"; case .warn: "Warning"; case .critical: "Critical"; default: "–" } }
}

// MARK: - Four resources (roadmap 02 §3.7, §3.8; 1.11.0)

/// The resources a tile shows, in tile order. `oomph top` has the same (oomph_view.RESOURCES).
enum Resource: String, CaseIterable {
    case memory, cpu, gpu, disk, net
    var name: String { ["memory": "Memory", "cpu": "CPU", "gpu": "GPU", "disk": "Disk", "net": "Network"][rawValue]! }
    /// The key that shows it (§3.7.3): its initial; the network's w (n is `oomph top`'s next machine, NET 12.15).
    var letter: String { self == .net ? "w" : String(rawValue.prefix(1)) }
    var unit: String { ["memory": "GB", "cpu": "cores", "gpu": "%", "disk": "GB", "net": "Mbit/s"][rawValue]! }

    /// The tiles a machine shows: every resource, except a GPU the logger looked for and found none of
    /// (`gpu: []`, a VM), and the network where the logger reports none (before 1.15: four tiles, NET 12.15).
    /// Without the blocks (a logger older than 1.9.1, or none) the tiles stay and say "–".
    static func available(_ s: Sample?) -> [Resource] {
        Resource.allCases.filter { !($0 == .gpu && s?.gpu?.v?.isEmpty == true) && ($0 != .net || s?.net?.v != nil) }
    }
}

/// The selection of 02 §3.7.1: the resources shown (a set, in tile order, never empty) and the focus, which has
/// the big chart. Held to `oomph top`'s by tools/vectors/chart.json (oomph_view.selection_apply).
struct Selection: Equatable {
    var shown: [Resource]
    var focus: Resource
    enum Gesture: String { case click, cmd, shift }
    enum Outcome: String { case changed, callout, refused, none }

    /// A remembered selection as drawn: what is not available is skipped (and comes back with it), an
    /// unavailable focus gives way to the first shown, nothing at all is Memory alone (§3.7.9).
    static func shown(_ sel: [Resource], focus: Resource, available: [Resource]) -> Selection {
        var shown = Resource.allCases.filter { sel.contains($0) && available.contains($0) }
        if shown.isEmpty { shown = [.memory] }
        return Selection(shown: shown, focus: shown.contains(focus) ? focus : shown[0])
    }

    /// A gesture on a tile (§3.7.2): a click shows a resource alone (on the focus alone: the callout), a ⌘-click
    /// adds or removes one (the last one is refused), a ⇧-click adds the run from the focus. Only a click
    /// moves the focus, or removing it, which hands it to the next shown resource, wrapping round.
    func apply(_ g: Gesture, _ r: Resource, available: [Resource]) -> (Selection, Outcome) {
        let order = Resource.allCases
        guard available.contains(r) else { return (self, .none) }
        switch g {
        case .click:
            if r != focus { return (Selection(shown: [r], focus: r), .changed) }
            return shown.count > 1 ? (Selection(shown: [focus], focus: focus), .changed) : (self, .callout)
        case .cmd:
            if !shown.contains(r) { return (Selection(shown: order.filter { shown.contains($0) || $0 == r }, focus: focus), .changed) }
            if r != focus { return (Selection(shown: shown.filter { $0 != r }, focus: focus), .changed) }
            if shown.count == 1 { return (self, .refused) }
            let i = shown.firstIndex(of: r)!
            return (Selection(shown: shown.filter { $0 != r }, focus: shown[(i + 1) % shown.count]), .changed)
        case .shift:
            if r == focus { return (self, .none) }
            let avail = order.filter { available.contains($0) }
            let a = avail.firstIndex(of: focus) ?? 0, b = avail.firstIndex(of: r) ?? 0
            let run = avail[min(a, b)...max(a, b)]
            let out = order.filter { shown.contains($0) || run.contains($0) }
            return out == shown ? (self, .none) : (Selection(shown: out, focus: focus), .changed)
        }
    }
}

/// oomph's verdict, as the capsule and the menu-bar chip show it (02 §3.4.9, §3.5, §15.13): oomph.py's
/// `capsule` over `_verdict_parts`, held together by tools/vectors/chart.json, so the chip agrees with
/// `oomph check`. The machine-wide verdict: no one caller's coordination, no pins.
enum Verdict {
    struct Capsule: Equatable { var text: String; var level: Int; var memory: Int; var disk: Int; var network: Int = 0 }

    /// GB left of a metered network's cap while under 10 % of it (oomph.quota_low; NET D-N13): the one network
    /// state the capsule shows (D-N20). nil otherwise, and for figures oomph could not have written.
    /// Under this share of a metered cap left the network warns (oomph.QUOTA_LOW_X; NETGPU-8: a bare 0.1 before).
    static let quotaLowX = 0.1
    static func quotaLeft(_ s: Sample) -> Double? {
        guard let q = s.pools?.v?.quota?.v, let cap = q.cap, let used = q.used, cap.isFinite, used.isFinite,
              cap >= 0.1, cap <= 100000, used >= 0, used <= 1e6 else { return nil }
        let left: Double = cap - used
        return left < Verdict.quotaLowX * cap ? max(0, left) : nil
    }

    /// The capsule tooltip's line about a metered network under 10 % (NET 12.15), on a Mac's tab and a Linux
    /// machine's: what is left, until when, and the command. nil while it is not under 10 %.
    static func quotaHelp(_ s: Sample) -> String? {
        guard let left = quotaLeft(s), let q = s.pools?.v?.quota?.v, let cap = q.cap else { return nil }
        let label: String? = q.label?.v
        let name: String = (label?.isEmpty == false) ? "the metered network " + String(label!.prefix(32)) : "this metered network"
        var until = ""
        if let t = q.to?.v, t.isFinite, t > 0, t < 1e11 {
            until = " until " + Fmt.dayMonthPOSIX.string(from: Date(timeIntervalSince1970: t))
        }
        return String(format: "%@: %.1f of %g GB left%@ (oomph net)", name, left, cap, until)
    }

    /// The verdict (oomph.capsule): the logger's, from current.json's view block (PARITY-1, 1.16.0). A logger before
    /// 1.16 writes none: the basic view, from the pressure and the free disk alone, until it is upgraded.
    static func capsule(_ s: Sample) -> Capsule {
        if let c = s.view?.v?.capsule {
            func lv(_ x: Int?) -> Int { min(2, max(0, x ?? 0)) }
            return Capsule(text: c.text, level: lv(c.level), memory: lv(c.memory), disk: lv(c.disk),
                           network: lv(c.network))
        }
        return basic(s)
    }

    /// The basic view's verdict (a logger before 1.16): memory from the pressure, a Mac's disk from what is free.
    static func basic(_ s: Sample) -> Capsule {
        let mem: Int = s.pressure >= 4 ? 2 : s.pressure >= 2 ? 1 : 0
        let mac = (s.os?.v ?? "macos") == "macos"
        let dsk: Int = !mac ? 0 : s.disk_free_gb < 5 ? 2 : s.disk_free_gb < 20 ? 1 : 0
        let worst = max(mem, dsk)
        let text: String = worst == 0 ? "Normal" : mem == worst ? (mem == 2 ? "Memory critical" : "Memory tight")
            : (dsk == 2 ? "Disk critical" : "Disk low")
        return Capsule(text: text, level: worst, memory: mem, disk: dsk)
    }


    /// The resource the popup opens on when something is critical (§3.4.9, §3.7.9), memory first. Only
    /// Critical steers the opening (D9): a standing tight or low stays on the capsule and the tile.
    static func trouble(_ c: Capsule) -> Resource? { c.memory == 2 ? .memory : c.disk == 2 ? .disk : nil }
}

/// What a tile says (02 §3.4.1; oomph_view.tiles, held together by tools/vectors/chart.json).
/// current.json's `view` (PARITY-1): {"v", "capsule": {text, level, memory, disk, network}, "tiles": {resource: …}}.
struct ViewBlock: Decodable {
    struct Cap: Decodable { let text: String; let level: Int; let memory: Int; let disk: Int; let network: Int? }
    struct T: Decodable {
        let reading: String?; let short: String?; let flag: String?; let level: Int?; let top: String?
        let meter: Double?; let note: String?; let full: Bool?
    }
    let v: Int
    let capsule: Cap
    let tiles: [String: T]
}

struct Tile {
    var reading = "–"
    var short: String?          // the reading where five tiles leave too little room (NET 12.15)
    var note: String?           // the network's line 4 in place of the biggest consumer: stale, metered?, not tested
    var flag: String?           // the one flag slot
    var level = 0               // 2 red, 1 amber: the border and the glyph; 0 quiet
    var queue = 0               // requests waiting for this resource
    var top: String?            // the biggest consumer
    var meter = 0.0             // 0…1; a tank for Disk
    var full = false            // the GPU figure is at full speed

    /// The ink of a part of the flag slot (FlagPart): the views map it to a colour.
    enum FlagInk: String { case secondary, primary, red, orange, resource }

    /// The flag slot as the tile draws it (§3.4.1), part by part (APP-A-8, 1.16: what ResourceTile.flag draws and the
    /// vectors pin): a shape and a word, never colour alone; the queue after a flag of rank 1 to 6, or "n waiting" on
    /// its own (outranking busy). A two-digit queue drops the word.
    /// `short`: 0 every word; 1 "n" for "n waiting" and the network's cap without "metered · ", what is left without
    /// "left"; 2 and up the network's figures shorter still (its flag in a fifth of the row, NET 12.15): what is left
    /// outranks the queue ("▲ 1.8 GB", then "▲ 1.8"), and only where even that does not fit the glyph and the queue.
    func flagParts(_ short: Int) -> [(text: String, ink: FlagInk)] {
        let f = flag, q = queue
        var out: [(text: String, ink: FlagInk)] = []
        if let f, f.hasPrefix("metered · ") {      // the network's metered cap, not a warning (NET 12.15)
            let cap: String = String(f.dropFirst("metered · ".count))
            out.append((short == 0 ? f : short == 1 ? cap : cap.replacingOccurrences(of: " GB", with: ""), .secondary))
            if q > 0 { out.append(("◻\(q)", .resource)) }
        } else if let f, f != "busy" {
            let critical: Bool = f.hasSuffix("critical")
            out.append((critical ? "●" : f == "throttled" ? "△" : "▲", critical ? .red : f == "throttled" ? .primary : .orange))
            let low: Bool = f.hasSuffix(" GB left")     // the network's "1.8 GB left": "1.8 GB", "1.8", the glyph
            if !low || short < 4 {
                let amount: String = String(f.dropLast(" left".count))
                out.append((!low || short == 0 ? f : short == 3 ? String(amount.dropLast(" GB".count)) : amount, .primary))
            }
            if q > 0 && !(low && (short == 2 || short == 3)) { out.append(("◻\(q)", .resource)) }
        } else if q > 0 {
            out.append(("◻", .resource))
            out.append((q > 9 || short != 0 ? "\(q)" : "\(q) waiting", .primary))
        } else if f == "busy" {
            out.append(("busy", .secondary))
        }
        return out
    }

    /// The flag slot in words (the tile's VoiceOver label and tooltip): a flag of rank 1 to 6 keeps the queue after
    /// it; a queue alone outranks busy.
    var flagText: String {
        if queue > 0 && (flag == nil || flag == "busy") { return "\(queue) waiting" }
        if let f = flag, queue > 0 { return "\(f) ◻\(queue)" }
        return flag ?? ""
    }

    /// The pool the Disk tile shows: the home folder's or the temp directory's, else the first watched one,
    /// else the first.
    static func pool(_ disks: [DiskPool]?) -> (pool: DiskPool?, at: Int?, pools: [DiskPool]) {
        let pools = (disks ?? []).filter { $0.free_gb != nil }
        let rules: [(DiskPool) -> Bool] = [{ ($0.roles ?? []).contains { $0 == "home" || $0 == "tmp" } },
                                           { $0.watch == true }, { _ in true }]
        for want in rules { if let i = pools.firstIndex(where: want) { return (pools[i], i, pools) } }
        return (nil, nil, pools)
    }

    /// A name shortened in its middle to n characters (02 §3.4.2).
    static func midFit(_ t: String, _ n: Int) -> String {
        let c = Array(t)
        guard c.count > n else { return t }
        let a = n / 2
        return String(c[..<a]) + "…" + String(c[(c.count - (n - 1 - a))...])
    }

    /// What each tile says: the logger's words from current.json's view block (PARITY-1, 1.16.0; oomph_view.tiles),
    /// with what only the app knows: the queue (`waiting`, the ledger's) and the network's "metered?" (`hint`, the
    /// system's, this Mac's tab only). A logger before 1.16 writes no view: the basic view, memory and disk alone.
    static func facts(_ s: Sample, _ cap: Verdict.Capsule, waiting: [Resource: Int] = [:], hint: Bool = false) -> [Resource: Tile] {
        var out: [Resource: Tile] = [:]
        if let v = s.view?.v {
            for r in Resource.allCases {
                guard let x = v.tiles[r.rawValue] else { out[r] = Tile(); continue }
                var t = Tile(reading: x.reading ?? "–", short: x.short, note: x.note, flag: x.flag,
                             level: min(2, max(0, x.level ?? 0)), top: x.top)
                if let m = x.meter, m.isFinite { t.meter = m }
                t.full = x.full ?? false
                out[r] = t
            }
            if hint, netPools(s).quota == nil, !(out[.net]?.note ?? "").hasPrefix("seen ") { out[.net]?.note = "metered?" }
        } else {
            for r in Resource.allCases { out[r] = Tile() }
            let used = s.app_gb + s.wired_gb + s.compressed_gb
            out[.memory] = Tile(reading: String(format: "%.1f / %.0f GB", used, s.ram_gb), short: String(format: "%.1f/%.0f GB", used, s.ram_gb),
                                flag: cap.memory == 2 ? "critical" : cap.memory == 1 ? "tight" : nil, level: cap.memory,
                                top: s.groups?.first(where: { !$0.name.isEmpty })?.name, meter: s.ram_gb > 0 ? min(1, used / s.ram_gb) : 0)
            let d = pool(s.disks?.v).pool
            let free = d?.free_gb ?? s.disk_free_gb
            var t = Tile(reading: String(format: "%.0f GB free", free), short: String(format: "%.0f GB", free),
                         flag: cap.disk == 2 ? "critical" : cap.disk == 1 ? "low" : nil, level: cap.disk)
            if let tot = d?.total_gb, tot > 0 { t.meter = min(1, free / tot) }
            out[.disk] = t
        }
        for r in Resource.allCases { out[r]!.queue = waiting[r] ?? 0 }
        return out
    }

    // MARK: the network (NET N4, 1.15: 12.15; oomph_view.net_tile, held together by tools/vectors/chart.json)

    /// Mbit/s as the tiles say them: 212, 41, 8.1, 0.4.
    static func mbps(_ x: Double) -> String { x >= 10 ? String(format: "%.0f", x) : String(format: "%.1f", x) }
    /// A figure between lo and hi, else nil (another logger's numbers are anything).
    static func fig(_ x: Double?, _ lo: Double, _ hi: Double) -> Double? {
        guard let x, x.isFinite, x >= lo, x <= hi else { return nil }
        return x
    }
    static func rate(_ x: Double?) -> Double? { fig(x, 0, 1e6) }

    /// What the pools say about the network: (down, up) as (cap, margin, reserved, busy) while the line has a figure,
    /// and a metered cap and what was used (GB).
    struct NetPools {
        var down: (cap: Double, margin: Double, reserved: Double, busy: Bool)?
        var up: (cap: Double, margin: Double, reserved: Double, busy: Bool)?
        var quota: (cap: Double, used: Double)?
    }
    static func netPools(_ s: Sample?) -> NetPools {
        var out = NetPools()
        func one(_ p: NetPool?) -> (cap: Double, margin: Double, reserved: Double, busy: Bool)? {
            guard let p, let cap = fig(p.cap?.v, 0.5, 1e5) else { return nil }
            return (cap, fig(p.margin?.v, 0, cap) ?? 0, fig(p.reserved?.v, 0, 1e6) ?? 0, p.level?.v == "busy")
        }
        let pools = s?.pools?.v
        out.down = one(pools?.down?.v); out.up = one(pools?.up?.v)
        if let q = pools?.quota?.v, let cap = fig(q.cap, 0.1, 1e5), let used = fig(q.used, 0, 1e6) { out.quota = (cap, used) }
        return out
    }

    /// A bucket's netKey when its samples were on more than one network.
    static let netMixed: UInt8 = 255
    /// A sample's network as a 7-bit mark, 1-127 (0: none named; oomph_view.net_key, by another hash: the marks are
    /// only compared with each other). Two networks share one a time in 127; the hint may then read the one before.
    static func netKey(_ k: String?) -> UInt8 {
        guard let k, !k.isEmpty else { return 0 }
        var h: UInt32 = 2166136261                         // FNV-1a
        for b in k.utf8.prefix(200) { h = (h ^ UInt32(b)) &* 16777619 }
        return UInt8(1 + h % 127)
    }

    /// The busiest of net_names, by down + up (a tie keeps the earlier row).
    static func netTop(_ rows: [Soft<NetName>]?) -> String? {
        var best: String?, most = -1.0
        for row in rows ?? [] {
            guard let x = row.v, let n = x.name?.v, !n.isEmpty else { continue }
            let v: Double = (rate(x.down?.v) ?? 0) + (rate(x.up?.v) ?? 0)
            if v > most { best = String(n.prefix(200)); most = v }
        }
        return best
    }


    /// The network chart's scale (12.15): 0 to the first 1, 2, 5 × 10ⁿ Mbit/s at or above top, at least 1.
    static func netScale(_ top: Double) -> Double {
        let v: Double = max(top.isFinite ? top : 0, 1)
        let e: Double = pow(10, log10(v).rounded(.down))
        for m in [1.0, 2, 5, 10] where m * e >= v - 1e-9 { return m * e }
        return 10 * e
    }

    /// How many queued requests wait for each resource, from ledger.json's leases (oomph_view.waiting_on): a
    /// request without `waiting_on` (every writer before 1.12) waits for memory.
    static func waiting(_ leases: [[String: Any]]) -> [Resource: Int] {
        var out: [Resource: Int] = [:]
        for l in leases where (l["state"] as? String) == "queued" {
            let ids = ((l["waiting_on"] as? [Any]) ?? []).map { "\($0)" }
            let got = Set((ids.isEmpty ? ["ram"] : ids).compactMap(Reservation.waited))  // "critical": memory's
            for r in got { out[r, default: 0] += 1 }
        }
        return out
    }
}

// MARK: - A Linux tab (roadmap 03 §3.9, the Linux-tab gate; 1.13.3)

/// What a tab whose machine runs Linux says in place of the Mac's words: the tile matrix (a tile's meaning
/// follows facts of the machine, never its momentary state), Kernel for Wired, the OOM killer's kills, quiet
/// incidents folded, who holds a reservation, and the texts of a machine that is reached but has little to
/// show (states A to E). Pure functions over a sample and the machine's facts: `oomph --linux-vectors FILE`
/// runs them over tools/vectors/linux.json (tools/linuxvectors.py).
enum LinuxTab {
    /// The facts the tiles follow (03 §3.9 "Which figure goes where"): the machine's kind (a desktop or laptop
    /// has presence, a server or container stall time), whether stall time is measured (PSI), whether memory is
    /// compressed there (zram or zswap), how kills are seen, whether the logger sees every process.
    struct Facts: Equatable {
        var desktop = false
        var psi: Bool?
        var zram = false
        var zswap = false
        var kills: String?
        var allProcs: Bool?
        /// Whether it has swap (on disk; zram's own figures are its tile's): the chart has no Swap series without (L3)
        var swap = true
        var compressed: Bool { zram || zswap }

        init(desktop: Bool = false, psi: Bool? = nil, zram: Bool = false, zswap: Bool = false, kills: String? = nil, allProcs: Bool? = nil,
             swap: Bool = true) {
            self.desktop = desktop; self.psi = psi; self.zram = zram; self.zswap = zswap; self.kills = kills; self.allProcs = allProcs
            self.swap = swap
        }

        /// From the sample's own machine block, else from what the machine said when it was reached.
        init(_ s: Sample?, info: MachineInfo?) {
            let dm = s?.daemon?.machine?.v
            let ms = dm?.measures?.v ?? info?.measures?.v
            let kind = dm?.kind ?? info?.kind ?? "server"
            self.init(desktop: kind == "desktop" || kind == "laptop", psi: ms?.psi?.v, zram: ms?.zram?.v ?? false,
                      zswap: ms?.zswap?.v ?? false, kills: ms?.kills?.v, allProcs: s?.daemon?.all_procs?.v ?? ms?.all_procs?.v,
                      swap: s.map { $0.swap_total_gb > 0 || $0.swap_used_gb > 0 || ($0.swapfiles ?? 0) > 0 } ?? true)
        }
    }

    static func gb(_ x: Double) -> String { String(format: "%.1f GB", x) }
    /// A stall figure: one decimal under 10 %, whole numbers above.
    static func pct(_ x: Double) -> String { x < 9.95 ? String(format: "%.1f %%", x) : String(format: "%.0f %%", x) }

    /// An oom_kill event (03 §5.5): "3 killed by the OOM killer: java ×2, node", by systemd-oomd or earlyoom when
    /// they did it, "(names not known)" where kills are only counted, and kills at a cgroup's own limit said so:
    /// alone ("6 killed at their cgroup's limit"), or after the machine's own ("5 killed by the OOM killer (+1 at
    /// their limit)"): those are the container's, not the machine's.
    /// (text, whether it is no news (oomph.calm_event: only kills at a limit), all kills, names)
    static func killText(_ e: [String: Any]) -> (String, Bool, Int, [String: Int]) {
        func int(_ x: Any?) -> Int { (x as? NSNumber).map { max(0, min($0.intValue, 1_000_000)) } ?? 0 }
        let machine = int(e["kills"]), atLimit = int(e["cgroup"]), all = machine + atLimit
        var top: [String: Int] = [:]
        for (k, v) in ((e["top"] as? [String: Any]) ?? [:]).prefix(64) where int(v) > 0 { top[String(k.prefix(64))] = int(v) }
        let by = ((e["by"] as? [String: Any]) ?? [:]).filter { $0.key != "cgroup" && int($0.value) > 0 }.map(\.key)
        let killer = by.count == 1 && by[0] == "systemd-oomd" ? "systemd-oomd" : by.count == 1 && by[0] == "earlyoom" ? "earlyoom"
            : "the OOM killer"
        let head = machine == 0 && atLimit > 0 ? "\(atLimit) killed at their cgroup's limit"
            : "\(max(machine, 1)) killed by \(killer)" + (atLimit > 0 ? " (+\(atLimit) at their limit)" : "")
        let names = top.sorted { $0.value != $1.value ? $0.value > $1.value : $0.key < $1.key }
        let calm = e["cgroup"] != nil && machine == 0
        guard !names.isEmpty else { return (head + " (names not known)", calm, all, top) }
        let list = names.prefix(3).map { $0.value > 1 ? "\($0.key) ×\($0.value)" : $0.key }.joined(separator: ", ")
        return (head + ": " + list + (names.count > 3 ? ", …" : ""), calm, all, top)
    }

    /// The oom_kill events of one pixel as one (the hover's line): the kills, those at a limit, the killers and
    /// the names added up; a cgroup count only where an event had one (oomph.calm_event).
    /// The counts come from another machine's mirror: each is taken as killText takes it (0 to a million) and
    /// added without overflow (a plain + traps the app on hover with two huge ones; 1.14.1).
    static func merged(_ es: [[String: Any]]) -> [String: Any] {
        func int(_ x: Any?) -> Int { (x as? NSNumber).map { max(0, min($0.intValue, 1_000_000)) } ?? 0 }
        func sum(_ a: Int, _ b: Int) -> Int { let r = a.addingReportingOverflow(b); return r.overflow ? Int.max : r.partialValue }
        func add(_ a: inout [String: Int], _ x: Any?) {
            for (k, v) in ((x as? [String: Any]) ?? [:]).prefix(64) { a[k] = sum(a[k] ?? 0, int(v)) }
        }
        var kills = 0, atLimit = 0, by: [String: Int] = [:], top: [String: Int] = [:]
        for e in es {
            kills = sum(kills, int(e["kills"])); atLimit = sum(atLimit, int(e["cgroup"]))
            add(&by, e["by"]); add(&top, e["top"])
        }
        var out: [String: Any] = ["kind": "oom_kill", "kills": kills, "by": by, "top": top]
        if es.contains(where: { $0["cgroup"] != nil }) { out["cgroup"] = atLimit }
        return out
    }

    /// The incidents list of a tab (03 §3.9 state 9): the machine's own incidents, and the quiet ones (containers
    /// at their own limit) folded into one grey row for the latest with how many came before it, in date order.
    enum Row: Hashable { case incident(String), quiet(String, earlier: Int) }
    static func rows(_ incidents: [Incident], quiet: [Incident]) -> [Row] {
        var out: [(Double, Row)] = incidents.map { ($0.start, .incident($0.id)) }
        if let q = quiet.max(by: { $0.start < $1.start }) { out.append((q.start, .quiet(q.id, earlier: quiet.count - 1))) }
        return out.sorted { $0.0 > $1.0 }.map(\.1)
    }

    /// Whether the reservation rows say who holds them: once more than one account holds a live one (state 8).
    static func showsWho(_ live: [Reservation]) -> Bool { Set(live.compactMap(\.user)).count > 1 }

    /// A machine that is reached but has little to show (03 §3.9, states A to C), as the capsule, the status
    /// line and the remedy say it: A its logger stopped (`at`: when it last wrote), B this account may not
    /// read the logs, C nothing is logged there. (capsule, status line, title, text, the command to copy)
    enum Quiet: String { case stopped, denied, absent }
    static func remedy(_ q: Quiet, os: String?, name: String, user: String?, at: String) -> (String, String, String, String, String) {
        let lin = os == "linux"
        let who = user ?? "this Mac's account"
        switch q {
        case .stopped:
            if !lin {  // a Mac's: Activate in its app, or the command its doctor gives (with the reason)
                return ("No readings", "Connected, but its logger stopped at \(at)", "The logger on \(name) is not running.",
                        "It wrote its last reading at \(at). Start it there with Activate in its \(brand) app; the command below, run on \(name), says why it stopped and how to start it.",
                        "oomph doctor")
            }
            return ("No readings", "Connected, but its logger stopped at \(at)", "The logger on \(name) is not running.",
                    "It wrote its last reading at \(at). Start it there. If it stops again: journalctl -u oomphd -n 20 and oomph doctor on \(name) say why.",
                    "sudo systemctl restart oomphd")
        case .denied:
            return ("No access", "Connected, but \(who) may not read the logs there", "The logs on \(name) are closed to \(who).",
                    (user.map { "This Mac connects as \($0), who may not read them there." } ?? "This Mac may not read them there.")
                        + (lin ? " The logger there is running; an administrator there can open its logs to every account again, in the checkout on \(name) (it puts the log folder and its files right):"
                               : " The logger there is running; on \(name), this says why:"),
                    lin ? "sudo linux/install.sh --system" : "oomph doctor")
        case .absent:
            return ("No logger", "Connected, but nothing is logged there",
                    lin ? "\(brand) on \(name) runs from a checkout." : "\(name) has no logger.",
                    "Agents take turns there, but nothing is recorded: no history, no incidents. To get both, in the checkout on \(name)"
                        + (lin ? ":" : " (or Activate in its \(brand) app):"),
                    lin ? "sudo linux/install.sh --system" : "sudo ./install.sh")
        }
    }

    // MARK: L3 (1.13.4): the hover card, the capsule's tooltip, the legend, the callout and the tour in Linux words

    /// The hover card's series on a Linux tab, top to bottom (03 §3.9's row budget: the ones the machine has, 2 to
    /// 4 lines): App, Compressed where memory is compressed, Kernel, Swap where it has swap.
    static func hoverSeries(_ f: Facts) -> [String] {
        ["App"] + (f.compressed ? ["Compressed"] : []) + ["Kernel"] + (f.swap ? ["Swap"] : [])
    }

    /// "lo–hi" of one decimal, or one figure when both read the same (the card's ranges).
    static func range(_ lo: Double, _ hi: Double, _ fmt: (Double) -> String) -> String {
        let a = fmt(lo), b = fmt(hi)
        return a == b ? b : a.replacingOccurrences(of: " %", with: "").replacingOccurrences(of: " GB", with: "") + "–" + b
    }

    /// The card's Available line, in place of the Mac's "all four, peak": what was available in the pixel
    /// (RAM less app, kernel and compressed memory), lowest to highest.
    static func availText(_ pts: [Point], ram: Double) -> String? {
        guard !pts.isEmpty, ram > 0 else { return nil }
        let av = pts.map { max(0, ram - $0.app - $0.wired - $0.comp) }
        return range(av.min()!, av.max()!, gb)
    }

    /// The card's one Stalled line: "28–35 % · fully 10–12 %", with stall time taken out at a container's own
    /// limit "0.0 % · +97 % at a limit"; nil where the pixel's samples have no stall time.
    static func stallText(_ pts: [Point]) -> String? {
        func r(_ k: KeyPath<Point, Float>) -> (Double, Double)? {
            let v = pts.map { $0[keyPath: k] }.filter { !$0.isNaN }.map(Double.init)
            return v.isEmpty ? nil : (v.min()!, v.max()!)
        }
        guard let some = r(\.stall) else { return nil }
        var t = range(some.0, some.1, pct)
        if let lim = r(\.stallLimit), lim.1 >= 0.05 {
            t += " · +" + pct(lim.1) + " at a limit"
        } else if let full = r(\.stallFull), full.1 >= 0.05 {
            t += " · fully " + range(full.0, full.1, pct)
        }
        return t
    }

    /// The capsule's tooltip on a Linux tab (Mockup B): the level in Linux terms, "Stalled on memory 14 % (fully
    /// 3 %) over the last 10 s. 2.7 GB available; zram 76 % full.", after oomph's verdict.
    static func capsuleHelp(_ s: Sample, _ f: Facts) -> String {
        let v = Verdict.capsule(s)
        var lines = [brand + "'s verdict, the same as `oomph check` there: memory " + ["ok", "tight", "critical"][v.memory]]
        var t = ""
        let p = s.psi?.v
        if f.psi != false, let some = p?.mem_some {
            let full = p?.mem_full ?? 0
            t = "Stalled on memory " + pct(some) + (full >= 0.05 ? " (fully " + pct(full) + ")" : "") + " over the last 10 s"
            if let lim = p?.limit?.v, let more = lim.some, more >= 0.05 {
                t += ", and " + pct(more) + " more inside " + (lim.cgroups?.first ?? "a container") + " at its own limit (not this machine's)"
            }
            t += ". "
        } else {
            t = "Stall time is not measured on this kernel (PSI is off). "
        }
        let avail = max(0, s.ram_gb - s.app_gb - s.wired_gb - s.compressed_gb)
        t += String(format: "%.1f GB available", avail)
        let lx = s.linux?.v
        if f.zram, let tot = lx?.kswap_total_gb?.v, let free = lx?.kswap_free_gb?.v, let size = lx?.zram_disk_gb?.v, size > 0 {
            let used = max(0, tot - free - s.swap_used_gb)
            t += String(format: "; zram %.0f %% full", 100 * used / size)
        } else if s.swap_total_gb > 0 {
            t += String(format: "; swap %.1f of %.0f GB", s.swap_used_gb, s.swap_total_gb)
        }
        lines.append(t + ".")
        if let h = Verdict.quotaHelp(s) { lines.append(h) }   // a metered network under 10 % (NET 12.15)
        return lines.joined(separator: "\n")
    }

    /// The chart legend's series on a Linux tab with their texts (03 §3.9): Kernel for Wired, App, Compressed and
    /// Swap only where the machine has them; "no data" without the Mac's sleep.
    static let legendHelp: [String: String] = [
        "Kernel": "Kernel: slab, page tables, drivers and reserves; what is neither app memory nor available.",
        "App": "App: anonymous and shared memory of processes; it can only be swapped, not dropped.",
        "Compressed": "Compressed: RAM that holds compressed pages (zram, zswap).",
        "Swap": "Swap: pages written to disk.",
        "no data": "Hatched: no samples — the machine was off or suspended, or the logger wasn't running."]

    /// The biggest-consumers callout on a Linux tab: its title and footnote (03 §3.9).
    static let calloutTitle = "Biggest groups now"
    static let calloutFoot = "A group is a systemd unit, a container or a program with all its processes. Sizes are private memory (anonymous + swapped); shared memory is not attributed."

    /// The tour's notes that speak of the system, on a Linux tab (03 §3.9): (Right now ×2, Incidents).
    static let tourNotes = [
        "The glyph's colour is this machine's memory pressure: how long tasks waited for memory, and what is left. The badge on the right names it; the menu bar always shows this Mac.",
        "Updated every 30 seconds: the figures `free` and /proc/meminfo give. Click the biggest group for the twelve largest.",
        "Each stretch of high memory pressure, or a kill by the kernel's OOM killer, with what was killed. Red: still open. Orange: new since you last looked.",
    ]

    /// State E: kills cannot be seen at all on this machine (the Incidents caption says so at the right).
    static let killsHidden = "kills are not visible on this machine"
    static let killsHiddenHelp = "This kernel has no kill counter and the logger cannot read the kernel log, so an OOM kill shows only as a process that disappeared. `oomph doctor` there says how to change that."
}

// MARK: - One machine

/// A mirror's status.json: the state of the link to that machine (roadmap 01 §5.7).
struct LinkStatus: Decodable, Equatable {
    var state: String?
    var was: String?
    var since: Double?
    var last_contact: Double?
    var error: String?
    var detail: String?
    /// The connection failed at once (the engine's word for "maybe macOS's Local Network privacy").
    var fast: Bool?
    var pid: Int32?
    var updated: Double?
    /// How long the last connection took to its first frame: the opening grace (roadmap 01 §3.6).
    var connect_ms: Double?
    /// When the engine tries again after a failure (backoff, §6.2).
    var next_try: Double?
    var transport: String?

    /// The same as `o` for everything a tab shows: a live link's heartbeat rewrites `updated` and `last_contact`
    /// every 5 s and nothing else.
    func shows(like o: LinkStatus?) -> Bool {
        guard var o else { return false }
        o.updated = updated; o.last_contact = last_contact
        return o == self
    }
}

/// A tab's link as the strip, the header and the chart judge it (roadmap 01 §3.2–§3.6, §4.4; `oomph top`'s is
/// oomph_view.link_view): pure, held by tools/vectors/tabs.json. Live is what status.json said when it was read:
/// live or catching up, rewritten (by the link's heartbeat, every 5 s) less than 10 s before that read, by a process
/// that exists. How long ago the app read it never counts: while the popup is open every tab's status.json is read
/// again every 2 s (MachineStore.pollLink). Up to 1.16.7 it was read only when the engine reported something, while
/// the 10 s were measured to the moment of drawing, so a quiet machine (a sample every 30 s and nothing else to
/// tell: a Linux server) turned "Not connected" between its samples on any redraw, and green again on a click.
/// Not connected is said only after an attempt failed (offline), when a followed link went silent (the file older
/// than 10 s when read, or its process gone), or when nothing follows it after an opening's grace and Connecting….
enum LinkRule {
    static let freshS = 10.0
    enum Opening: String { case none, grace, connecting }
    /// The tab's glyph: a dot (live; dimmed in the grace), a dotted circle, the orange triangle, the hand, a slashed circle.
    enum Mark: String { case live, grace, connecting, attention, blocked, notConnected = "not_connected" }

    struct Facts {
        var status: LinkStatus?
        /// When status.json was read (this Mac's clock).
        var readAt: Double
        /// Its pid exists (asked when drawn).
        var pidAlive: Bool
        var ssh: Bool
        /// When the popup opened, and whether the link was live when it last closed (01 §3.6).
        var openedAt: Double?
        var openedLive: Bool
        /// The app's own probe found macOS blocking it.
        var probeDenied: Bool
        var now: Double
    }

    static func live(_ f: Facts) -> Bool {
        guard let s = f.status, s.state == "live" || s.state == "catching_up", let u = s.updated, (s.pid ?? 0) > 0
        else { return false }
        return f.readAt - u < freshS && f.pidAlive
    }

    /// Twice what the last connection took, at least 0.8 s and at most 3 s (ssh 1.5 s and 6 s).
    static func grace(_ f: Facts) -> Double {
        let ms: Double = f.status?.connect_ms ?? 0
        return min(f.ssh ? 6 : 3, max(f.ssh ? 1.5 : 0.8, 2 * ms / 1000))
    }
    static func timeout(ssh: Bool) -> Double { ssh ? 20 : 8 }

    /// The step of an opening: none once live, for a machine that was not live at the last close, and after a
    /// definite failure or the timeout (the verdict).
    static func opening(_ f: Facts) -> Opening {
        guard f.openedLive, let t = f.openedAt, !live(f) else { return .none }
        let s = f.status
        if s?.state == "offline" || s?.state == "needs_attention" || s?.error == "local_network_denied" || f.probeDenied {
            return .none
        }
        let age = f.now - t
        return age < grace(f) ? .grace : age < timeout(ssh: f.ssh) ? .connecting : .none
    }

    static func mark(_ f: Facts) -> Mark {
        let s = f.status
        let state = s?.state == "idle" ? s?.was : s?.state
        if state == "needs_attention" { return .attention }
        let up = live(f)
        if !up && (s?.error == "local_network_denied" || f.probeDenied) { return .blocked }
        let step = opening(f)
        if step == .grace { return .grace }
        if step == .connecting || !up && (state == "connecting" || state == "catching_up") && s?.state != "idle" {
            return .connecting
        }
        return up ? .live : .notConnected
    }
}

/// A mirror's sync.json: the coverage map (`have`: stretches of the remote's time received whole,
/// `gone`: stretches it no longer keeps), which lists have had their first sync, the clock offset.
struct SyncState: Decodable {
    struct Synced: Decodable { var ledger: Bool?; var reservations: Bool?; var incidents: Bool? }
    var have: [[Double]]?
    var gone: [[Double]]?
    var synced: Synced?
    var offset_s: Double?
    var spans: [(Double, Double)] { (have ?? []).compactMap { $0.count == 2 && $0[0] <= $0[1] ? ($0[0], $0[1]) : nil } }
    var goneSpans: [(Double, Double)] { (gone ?? []).compactMap { $0.count == 2 && $0[0] <= $0[1] ? ($0[0], $0[1]) : nil } }
}

/// A mirror's machine.json: what the machine said about itself when it was last reached.
struct MachineInfo: Decodable {
    var id: String?
    var name: String?
    var os: String?
    var os_version: String?
    var kind: String?
    var version: String?
    var oldest: Double?
    /// What it serves; "ai" when its owner allows AI analysis of its data (D7, off by default).
    var caps: [String]?
    /// What its logger can measure (a Linux machine's tiles follow it), and whether its logs can be read:
    /// "ok", "absent" (nothing is logged there), "denied" (03 §3.9, states B and C).
    var measures: Soft<Measures>?
    var logs: Soft<String>?
}

/// A machine of machines.json (roadmap 01 §5.6), as `oomph remote` writes it. The app reads it and
/// never writes it: every change goes through the engine.
struct MachineEntry: Decodable {
    var mid: String
    var label: String?
    var name: String?
    var host: String?
    var transport: String?
    var user: String?
    var port: Int?
    var version: String?
    var pinned: Bool?
    var order: Double?
    var caps: [String]?
    var os: String?
    var os_version: String?
    var ram_gb: Double?
    var addrs: [String]?
    var last_connected: Double?
    var added: Double?

    /// The systems the app can label (01 §4.3: a machine of another os is not drawn). Linux from 1.13.3, the
    /// Linux-tab gate (03 §3.9, ROADMAP's LG row): Kernel, the tile matrix, its kills and quiet incidents.
    static let labeled: Set<String> = ["macos", "linux"]

    /// The pinned machines (tabs), in their `order` (they are added at the end; a drag or `oomph remote order`
    /// moves them), then by when they were added, as `oomph top` and the engine sort them; entries whose mirror
    /// name is not of the fixed pattern are skipped, since that name becomes a path. Only systems the app can
    /// label (or a machine not yet reached).
    static func load(_ dir: String) -> [MachineEntry] {
        loadAll(dir).filter { $0.pinned == true }.sorted {
            ($0.order ?? 0, $0.added ?? 0) < ($1.order ?? 0, $1.added ?? 0)
        }
    }

    /// Every machine this Mac knows (tabs and Recents), under the same rules as `load`.
    static func loadAll(_ dir: String) -> [MachineEntry] {
        struct File: Decodable { var machines: [MachineEntry]? }
        guard let d = readShared(dir + "/machines.json", cap: 4 << 20),
              let f = try? JSONDecoder().decode(File.self, from: d) else { return [] }
        return (f.machines ?? []).filter { e in
            (e.os == nil || labeled.contains(e.os!))
                && e.mid.range(of: #"^m-[0-9a-f]{16}(-[0-9a-f]{8})?$"#, options: .regularExpression) != nil
        }
    }

    /// Recents (roadmap 01 §3.7): every machine that is not a tab now, the one connected last first.
    static func recents(_ dir: String) -> [MachineEntry] {
        loadAll(dir).filter { $0.pinned != true }.sorted { ($0.last_connected ?? 0) > ($1.last_connected ?? 0) }
    }
    /// The tab's name as the popover shows it before a store exists.
    var title: String { label ?? name ?? host ?? mid }
    var address: String {
        let h = host ?? "?"
        if transport == "ssh" { return (user.map { $0 + "@" } ?? "") + h }
        return port.map { $0 == 6674 ? h : "\(h):\($0)" } ?? h
    }
}
