// The parity harness (PARITY-8): the app's answers to tools/vectors/*.json, run by `oomph --chart-vectors FILE`,
// `--connect-vectors FILE` and `--linux-vectors FILE` (Main). Compiled with the app by the same swiftc call
// (build-app.sh's app/*.swift); nothing here runs unless one of those arguments is given.
import AppKit
import Charts
import SwiftUI

/// `oomph --connect-vectors FILE`: the popover's pure functions (ConnectInput) over the inputs of FILE
/// (tools/vectors/connect.json), answered as JSON. tools/connectvectors.py compares them with the file,
/// whose link, code and kind answers the CLI must give too (oomph_sync.parse_link, parse_target).
/// A vector file as the harnesses read it (APP-B-9: each of the three wrote this out): its groups' cases, and the
/// answers written as one JSON object on stdout.
struct VectorFile {
    let v: [String: Any]

    init?(_ path: String, flag: String) {
        guard let data = FileManager.default.contents(atPath: path),
              let v = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            FileHandle.standardError.write("oomph: \(flag): can't read \(path)\n".data(using: .utf8)!)
            return nil
        }
        self.v = v
    }

    func cases(_ k: String) -> [[String: Any]] { (v[k] as? [[String: Any]]) ?? [] }

    static func emit(_ out: [String: Any]) -> Int32 {
        guard let j = try? JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]) else { return 1 }
        FileHandle.standardOutput.write(j)
        FileHandle.standardOutput.write("\n".data(using: .utf8)!)
        return 0
    }
}

func connectVectors(_ path: String) -> Int32 {
    guard let file = VectorFile(path, flag: "--connect-vectors") else { return 2 }
    let cases = file.cases
    func str(_ c: [String: Any], _ k: String = "s") -> String { (c[k] as? String) ?? "" }
    var out: [String: Any] = [:]
    out["link"] = cases("link").map { c -> Any in ConnectInput.link(str(c)).map { [$0.target, $0.code] as Any } ?? NSNull() }
    out["code"] = cases("code").map { c -> Any in ConnectInput.normCode(str(c)) as Any? ?? NSNull() }
    out["kind"] = cases("kind").map { ConnectInput.kind(str($0)) }
    out["ssh_command"] = cases("ssh_command").map { ConnectInput.sshCommand(str($0)) }
    out["host"] = cases("host").map { ConnectInput.host(str($0)) }
    // a line of `remote add --json --ask` as the connect flow reads it (APP-B-6)
    out["add_reply"] = cases("add_reply").map { c -> [Any] in
        let d = (try? JSONSerialization.data(withJSONObject: c["line"] ?? [:])) ?? Data()
        let o = (try? JSONDecoder().decode(AddReply.self, from: d)) ?? AddReply()
        let m = o.machine?.v, k = o.known?.v
        func n(_ x: Any?) -> Any { x ?? NSNull() }
        return [n(o.ev?.v), n(k?.mid?.v), n(k?.label?.v), n(o.ok?.v), n(o.new?.v), n(m?.mid?.v), n(m?.os?.v), n(m?.name?.v),
                n(m?.os_version?.v), n(m?.ram_gb?.v), n(m?.version?.v), n(o.error?.v), n(o.detail?.v), n(o.side?.v),
                n(o.fast?.v), n(o.fp?.v), n(o.fp_short?.v), n(o.revoked?.v), n(o.message?.v)]
    }
    out["ago"] = cases("ago").map { c in
        ConnectInput.ago((c["t"] as? NSNumber)?.doubleValue ?? 0, now: (c["now"] as? NSNumber)?.doubleValue ?? 0)
    }
    out["matches"] = cases("matches").map { c -> [[String]] in
        let known = ((c["known"] as? [[String: Any]]) ?? []).map { k in ((k["mid"] as? String) ?? "", (k["names"] as? [String]) ?? []) }
        return ConnectInput.matches(str(c, "text"), known).map { [$0.mid, $0.matched] }
    }
    out["message"] = cases("message").map { c in
        ConnectInput.message(str(c, "code"), target: str(c, "target"), detail: str(c, "detail"), side: c["side"] as? String)
    }
    // a message of the error box with words from elsewhere in its target or detail (1.14.1): as shown, and its links
    out["message_shown"] = cases("message_shown").map { c -> [Any] in
        let a = ConnectInput.noteText(ConnectInput.message(str(c, "code"), target: str(c, "target"), detail: str(c, "detail"),
                                                           side: c["side"] as? String))
        return [String(a.characters), a.runs.filter { $0.link != nil }.count]
    }
    // a note with words from elsewhere put in (1.14.1): the text as shown, and how many links it holds
    out["note"] = cases("note").map { c -> [Any] in
        let a = ConnectInput.noteText(str(c).replacingOccurrences(of: "{}", with: ConnectInput.md(str(c, "v"))))
        return [String(a.characters), a.runs.filter { $0.link != nil }.count]
    }
    // connect.log's redaction (ConnectLog.redact): no pairing code, no link's code, ever
    out["log_redact"] = cases("log_redact").map { ConnectLog.redact(str($0)) }
    return VectorFile.emit(out)
}

/// `oomph --linux-vectors FILE`: runs a Linux tab's words (LinuxTab, 03 §3.9; 1.13.3) over the inputs of FILE
/// (tools/vectors/linux.json) and prints their answers as JSON; tools/linuxvectors.py compares them with the
/// file's expected values and holds those to the CLI and to the gate's rules (no Wired, no "Idle 0 s" …).
@MainActor
func linuxVectors(_ path: String) -> Int32 {
    guard let file = VectorFile(path, flag: "--linux-vectors") else { return 2 }
    let cases = file.cases
    func json<T: Decodable>(_ x: Any?, _ t: T.Type) -> T? {
        guard let x, JSONSerialization.isValidJSONObject(x), let d = try? JSONSerialization.data(withJSONObject: x) else { return nil }
        return try? JSONDecoder().decode(t, from: d)
    }
    func opt(_ x: String?) -> Any { x.map { $0 as Any } ?? NSNull() }
    var out: [String: Any] = [:]
    // a Linux machine's Memory tile (the eight tiles' words, gap G3), as the logger's view block says it (PARITY-6)
    out["memory"] = cases("tiles").map { c -> Any in
        guard let s = json(c["sample"], Sample.self), let t = Tile.facts(s, Verdict.capsule(s))[.memory] else { return NSNull() }
        return [t.reading, opt(t.flag), opt(t.top)] as [Any]
    }
    out["event"] = cases("event").map { c -> Any in
        guard let e = ChartEvent((c["e"] as? [String: Any]) ?? [:]) else { return NSNull() }
        return [e.text, e.alarming] as [Any]
    }
    out["rows"] = cases("rows").map { c -> [[Any]] in
        let a: [Incident] = json(c["incidents"], [Incident].self) ?? [], q: [Incident] = json(c["quiet"], [Incident].self) ?? []
        return LinuxTab.rows(a, quiet: q).map { r -> [Any] in
            switch r {
            case .incident(let id): return ["incident", id]
            case .quiet(let id, let n): return ["quiet", id, n]
            }
        }
    }
    out["who"] = cases("who").map { c -> Bool in
        let rs = ((c["leases"] as? [[String: Any]]) ?? []).compactMap { Reservation($0) }
        return LinuxTab.showsWho(rs)
    }
    out["remedy"] = cases("remedy").map { c -> Any in
        guard let q = LinuxTab.Quiet(rawValue: (c["state"] as? String) ?? "") else { return NSNull() }
        let r = LinuxTab.remedy(q, os: c["os"] as? String, name: (c["name"] as? String) ?? "", user: c["user"] as? String,
                                at: (c["at"] as? String) ?? "")
        return [r.0, r.1, r.2, r.3, r.4]
    }
    // a case with a sample: its series from the machine's facts, as a Linux tab's chart takes them (1.13.4)
    func legendOf(_ c: [String: Any]) -> ChartLegend {
        let f: LinuxTab.Facts? = json(c["sample"], Sample.self).map { LinuxTab.Facts($0, info: nil) }
        return ChartLegend(missing: (c["missing"] as? Bool) ?? false, linux: (c["linux"] as? Bool) ?? false,
                           away: (c["away"] as? Bool) ?? true,
                           compressed: f.map { $0.compressed } ?? (c["compressed"] as? Bool) ?? true,
                           swap: f.map { $0.swap } ?? (c["swap"] as? Bool) ?? true)
    }
    out["legend"] = cases("legend").map { c -> [[String]] in legendOf(c).shownRows.map { $0.map(\.name) } }
    // L3 (1.13.4): the legend's texts, the capsule's tooltip, the hover card's Linux lines, the callout and the tour
    out["legend_help"] = cases("legend").map { c -> [String] in legendOf(c).shownRows.flatMap { $0.map(\.help) } }
    out["capsule"] = cases("tiles").map { c -> Any in
        guard let s = json(c["sample"], Sample.self) else { return NSNull() }
        return LinuxTab.capsuleHelp(s, LinuxTab.Facts(s, info: json(c["machine"], MachineInfo.self)))
    }
    func num(_ x: Any?) -> Double { (x as? NSNumber)?.doubleValue ?? .nan }
    out["hover"] = cases("hover").map { c -> [Any] in
        let pts = ((c["points"] as? [[String: Any]]) ?? []).map { p -> Point in
            var q = Point(id: num(p["t"]), date: Date(timeIntervalSince1970: num(p["t"])), wired: num(p["wired"]), app: num(p["app"]),
                          comp: num(p["comp"]), swap: num(p["swap"]), away: false, kills: 0)
            q.stall = Float(num(p["some"])); q.stallFull = Float(num(p["full"])); q.stallLimit = Float(num(p["limit"]))
            return q
        }
        let f = LinuxTab.Facts(zram: (c["zram"] as? Bool) ?? false, swap: (c["swap"] as? Bool) ?? true)
        return [LinuxTab.hoverSeries(f), opt(LinuxTab.availText(pts, ram: num(c["ram"]))), opt(LinuxTab.stallText(pts))]
    }
    // the hover's merged line over one pixel's oom_kill events, huge counts from a hostile mirror included (1.14.1)
    out["merged"] = cases("merged").map { c -> [Any] in
        let m = LinuxTab.merged((c["es"] as? [[String: Any]]) ?? [])
        return [LinuxTab.killText(m).0, m["kills"] ?? NSNull(), m["cgroup"] ?? NSNull()]
    }
    out["words"] = [LinuxTab.calloutTitle, LinuxTab.calloutFoot] + LinuxTab.tourNotes
    out["labeled"] = cases("labeled").map { c -> Bool in (c["os"] as? String).map { MachineEntry.labeled.contains($0) } ?? true }
    return VectorFile.emit(out)
}

/// `oomph --chart-vectors FILE`: runs the chart's pure functions over the inputs of FILE (the shared
/// vectors, tools/vectors/chart.json) and prints their answers as JSON. tools/chartvectors.py compares
/// them with the file's expected values, which are this output; `oomph top` must reproduce them too.
@MainActor
func chartVectors(_ path: String) -> Int32 {
    guard let file = VectorFile(path, flag: "--chart-vectors") else { return 2 }
    func num(_ x: Any?) -> Double { (x as? NSNumber)?.doubleValue ?? 0 }
    let cases = file.cases
    var out: [String: Any] = [:]
    // every kind ChartEvent reads, with its words, whether it is alarming and the kills it adds up (PARITY-4)
    out["event"] = cases("event").map { c -> Any in
        guard let e = ChartEvent((c["e"] as? [String: Any]) ?? [:]) else { return NSNull() }
        return [e.text, e.alarming, e.kills] as [Any]
    }
    // another machine's chart: its coverage map's gaps and their kinds (PARITY-5: MachineStore.mirrorGaps)
    out["mirror_gaps"] = cases("mirror_gaps").map { c -> [[Any]] in
        func spans(_ x: Any?) -> [(Double, Double)] {
            ((x as? [[NSNumber]]) ?? []).compactMap { $0.count == 2 ? ($0[0].doubleValue, $0[1].doubleValue) : nil }
        }
        let names: [GapKind: String] = [.noData: "no_data", .notReceived: "not_received", .notConnected: "not_connected",
                                        .gone: "gone"]
        let gaps = MachineStore.mirrorGaps(spans(c["no_data"]).map { Gap(from: $0.0, to: $0.1) }, have: spans(c["have"]),
                                           gone: spans(c["gone"]), oldest: (c["oldest"] as? NSNumber)?.doubleValue,
                                           now: num(c["now"]), down: (c["down"] as? Bool) ?? false)
        return gaps.map { [$0.from, $0.to, names[$0.kind] ?? "?"] as [Any] }
    }
    out["mapper"] = cases("mapper").map { c -> [Double] in
        let span = (c["span"] as? NSNumber)?.doubleValue
        let f = TimeAxis.mapper(now: num(c["now"]), first: num(c["first"]), lgRange: log10(span ?? 86400),
                                   blend: span == nil ? 1 : 0)
        return ((c["t"] as? [NSNumber]) ?? []).map { f($0.doubleValue) }
    }
    // the hover's inversion, x back to time, as an age (TimeAxis.time(at:); oomph_view.time_at), on an axis that
    // starts where TimeAxis.start puts it: "first" the first point loaded, "oldest" another machine's oldest sample
    out["invert"] = cases("invert").map { c -> [Double] in
        let now = num(c["now"]), span = (c["span"] as? NSNumber)?.doubleValue
        let first = TimeAxis.start(oldest: (c["oldest"] as? NSNumber)?.doubleValue,
                                   firstPoint: (c["first"] as? NSNumber)?.doubleValue, now: now)
        let axis = TimeAxis(now: now, first: first, lgRange: log10(span ?? 86400), blend: span == nil ? 1 : 0)
        let f = axis.mapper()
        return ((c["u"] as? [NSNumber]) ?? []).map { now - axis.time(at: $0.doubleValue, f) }
    }
    out["color_index"] = cases("color_index").map { Reservation.colorIndex(($0["purpose"] as? String) ?? "") }
    out["strip_top"] = cases("strip_top").map { Fmt.stripTop(num($0["tallest"])) }
    func points(_ x: Any?) -> [Point] {
        ((x as? [[String: Any]]) ?? []).map { p in
            Point(id: num(p["t"]), date: Date(timeIntervalSince1970: num(p["t"])), wired: num(p["wired"]),
                  app: num(p["app"]), comp: num(p["comp"]), swap: num(p["swap"]),
                  away: (p["away"] as? Bool) ?? false, kills: Int(num(p["kills"])))
        }
    }
    out["multires"] = cases("multires").map { c -> [[Any]] in
        Store.multires(points(c["points"]), now: num(c["now"])).map { [$0.id, $0.wired, $0.app, $0.comp, $0.swap, $0.away, $0.kills] }
    }
    out["gaps"] = cases("gaps").map { c -> [[Double]] in
        Store.findGaps(points(c["points"]), now: num(c["now"])).map { [$0.from, $0.to] }
    }
    func spans(_ x: Any?) -> [(Double, Double)] { ((x as? [[NSNumber]]) ?? []).compactMap { $0.count >= 2 ? ($0[0].doubleValue, $0[1].doubleValue) : nil } }
    out["calm_bands"] = cases("calm_bands").map { c -> [String: Any] in
        let r = TimeAxis.calmBands(away: spans(c["away"]), gaps: spans(c["gaps"]), tolerance: num(c["tolerance"]))
        return ["grey": r.grey.map { [$0.0, $0.1] }, "hatched": r.hatched.map { [$0.0, $0.1] }]
    }
    out["stack"] = cases("stack").map { c -> [[String: Any]] in
        let rs = ((c["reservations"] as? [[String: Any]]) ?? []).compactMap { Reservation($0) }
        return ResBlock.stack(rs, now: num(c["now"])).map { b in
            ["key": b.res.id, "lane": b.lane, "steps": b.steps.map { [$0.a, $0.b, $0.lo, $0.hi] }] as [String: Any]
        }
    }
    out["merge"] = cases("merge").map { c -> [[String: Any]] in
        let lines = ((c["records"] as? [Any]) ?? []).compactMap { r -> String? in
            (try? JSONSerialization.data(withJSONObject: r)).flatMap { String(data: $0, encoding: .utf8) }
        }
        let gone = Set(((c["gone"] as? [NSNumber]) ?? []).map { $0.int32Value })
        let rs = Store.mergeReservations(records: lines.joined(separator: "\n").data(using: .utf8),
                                         ledger: (c["ledger"] as? [String: Any]) ?? [:], now: num(c["now"]),
                                         holderGone: { gone.contains($0) })
        return rs.sorted { ($0.requested, $0.id) < ($1.requested, $1.id) }.map { r -> [String: Any] in
            ["key": r.id, "ended": r.ended.map { $0 as Any } ?? NSNull(), "outcome": r.outcome.map { $0 as Any } ?? NSNull(),
             "gb": r.gb, "segments": r.segments.count]
        }
    }
    out["order"] = cases("order").map { c -> [String] in
        let rs: [Reservation]
        if let ledger = c["ledger"] as? [String: Any] {     // through the merge: places in the queue
            rs = Store.mergeReservations(records: nil, ledger: ledger, now: num(c["now"]), holderGone: { _ in false })
        } else {
            rs = ((c["reservations"] as? [[String: Any]]) ?? []).compactMap { Reservation($0) }
        }
        return Reservation.listOrder(rs.filter(\.live)).map(\.id)
    }
    // the hover card over a column (`oomph top`'s inspect readout must say the same): day names in English,
    // as the terminal writes them; the time zone is the environment's (TZ), as for both programs
    TimeAxis.dayFmt.locale = Locale(identifier: "en_US_POSIX")
    out["hover"] = cases("hover").map { c -> [[String: Any]] in
        let now = num(c["now"]), span = (c["span"] as? NSNumber)?.doubleValue
        let rs = ((c["reservations"] as? [[String: Any]]) ?? []).compactMap { Reservation($0) }
        let incs: [Incident] = ((c["incidents"] as? [[String: Any]]) ?? []).compactMap { d in
            (try? JSONSerialization.data(withJSONObject: d)).flatMap { try? JSONDecoder().decode(Incident.self, from: $0) }
        }
        let evs = ((c["events"] as? [[String: Any]]) ?? []).compactMap { ChartEvent($0) }.sorted { $0.t < $1.t }
        let pts = points(c["points"])
        let axis = TimeAxis(now: now, first: TimeAxis.start(oldest: num(c["first"]), firstPoint: pts.first?.id, now: now),
                            lgRange: log10(span ?? 86400), blend: span == nil ? 1 : 0)
        let chart = MemoryChart(points: pts, gaps: spans(c["gaps"]).map { Gap(from: $0.0, to: $0.1) },
                                incidents: incs, events: evs, ram: nil, axis: axis,
                                reservations: ResBlock.stack(rs, now: now))
        let f = axis.mapper()
        return ((c["u"] as? [NSNumber]) ?? []).map { u -> [String: Any] in
            let i = chart.hoverInfo(u: u.doubleValue, du: num(c["du"]), mapper: f)
            return ["when": i.when, "ago": i.ago, "samples": i.samples, "peak": i.peak, "away": i.away,
                    "readings": i.readings.map { [$0.name, $0.lo, $0.hi] as [Any] },
                    "no_data": i.noData.map { $0 as Any } ?? NSNull(), "incidents": i.incidents,
                    "events": i.events.map { [$0.0, $0.1] as [Any] }, "more_events": i.moreEvents,
                    "reserved": i.reserved.map { $0.0 }, "more_reserved": i.moreReserved]
        }
    }
    // the four resources (1.11.0): the selection's gestures, the capsule's words, what each tile says, an agent's slot
    out["selection"] = cases("selection").map { c -> [Any] in
        let sel = ((c["sel"] as? [String]) ?? []).compactMap { Resource(rawValue: $0) }
        let avail = ((c["avail"] as? [String]) ?? []).compactMap { Resource(rawValue: $0) }
        let now = Selection.shown(sel, focus: Resource(rawValue: (c["focus"] as? String) ?? "") ?? .memory, available: avail)
        let (next, outcome) = now.apply(Selection.Gesture(rawValue: (c["gesture"] as? String) ?? "") ?? .click,
                                        Resource(rawValue: (c["res"] as? String) ?? "") ?? .memory, available: avail)
        return [next.shown.map(\.rawValue), next.focus.rawValue, outcome.rawValue]
    }
    func sample(_ x: Any?) -> Sample? {
        (x as? [String: Any]).flatMap { try? JSONSerialization.data(withJSONObject: $0) }.flatMap { try? JSONDecoder().decode(Sample.self, from: $0) }
    }
    out["capsule"] = cases("capsule").map { c -> Any in
        guard let s = sample(c["sample"]) else { return NSNull() }
        let v = Verdict.capsule(s)
        return ["text": v.text, "level": v.level, "memory": v.memory, "disk": v.disk, "network": v.network] as [String: Any]
    }
    out["tiles"] = cases("tiles").map { c -> Any in
        guard let s = sample(c["sample"]) else { return NSNull() }
        var waiting: [Resource: Int] = [:]
        for (k, n) in (c["waiting"] as? [String: Any]) ?? [:] { if let r = Resource(rawValue: k) { waiting[r] = (n as? NSNumber)?.intValue ?? 0 } }
        let t = Tile.facts(s, Verdict.capsule(s), waiting: waiting, hint: (c["hint"] as? Bool) ?? false)
        return Resource.allCases.map { r -> [Any] in
            let x = t[r]!
            func opt(_ s: String?) -> Any { s.map { $0 as Any } ?? NSNull() }
            return [x.reading, x.flagText, x.level, x.queue, opt(x.top), x.meter, opt(x.short), opt(x.note)]
        }
    }
    // the flag slot as a tile draws it at each narrowness (APP-A-8): the app's own (oomph top draws its flags its way)
    out["flag_parts"] = cases("flag_parts").map { c -> Any in
        let t = Tile(flag: c["flag"] as? String, queue: (c["queue"] as? NSNumber)?.intValue ?? 0)
        return (0...4).map { k in t.flagParts(k).map { [$0.text, $0.ink.rawValue] } }
    }
    // the network (NET N4): the chart's scale, and its row thinned with each bucket's mean and peak
    out["net_scale"] = cases("net_scale").map { Tile.netScale(num($0["top"])) }
    out["net_row"] = cases("net_row").map { c -> [String: Any] in
        let pts: [Point] = ((c["points"] as? [[String: Any]]) ?? []).map { p in
            var x = Point(id: num(p["t"]), date: Date(timeIntervalSince1970: num(p["t"])), wired: num(p["wired"]), app: num(p["app"]),
                          comp: num(p["comp"]), swap: num(p["swap"]), away: false, kills: 0)
            if let d = (p["nd"] as? NSNumber)?.doubleValue { x.netDown = Float(d); x.netDownPeak = Float(d) }
            if let u = (p["nu"] as? NSNumber)?.doubleValue { x.netUp = Float(u); x.netUpPeak = Float(u) }
            x.netFlows = (p["nf"] as? Bool) ?? false
            x.netKey = UInt8(clamping: (p["nk"] as? NSNumber)?.intValue ?? 0)
            return x
        }
        let row = Store.multires(pts, now: num(c["now"]), aggregate: true)   // the chart's own path, the switch forced
        // to 3 decimals: a point keeps Float, Python doubles (the inputs are whole Mbit/s, so no mean ends in a half there)
        func f(_ v: Float) -> Any { v.isNaN ? NSNull() : (Double(v) * 1000).rounded() / 1000 as Any }
        let most: Double = row.map { Double(max($0.netDownPeak.isNaN ? 0 : $0.netDownPeak, $0.netUpPeak.isNaN ? 0 : $0.netUpPeak)) }.max() ?? 0
        let cap = (c["cap"] as? [Any]) ?? []
        let cd: Double = cap.first.flatMap { ($0 as? NSNumber)?.doubleValue } ?? 0
        let cu: Double = cap.count > 1 ? ((cap[1] as? NSNumber)?.doubleValue ?? 0) : 0
        return ["scale": Tile.netScale(max(cd, cu, most)),
                "points": row.map { [$0.id, f($0.netDown), f($0.netUp), f($0.netDownPeak), f($0.netUpPeak), $0.netFlows,
                                     Int($0.netKey)] as [Any] }]
    }
    out["agent"] = cases("agent").map { Reservation.agentIndex($0["agent"]) }
    // a band per reserved resource and the list's words (B3, 1.12.3): the bands of a selection, the rows of what holds a
    // shown resource in their order with their amounts and status, the caption, the line for the rest
    func merged(_ c: [String: Any]) -> [Reservation] {
        let lines = ((c["records"] as? [Any]) ?? []).compactMap { r -> String? in
            (try? JSONSerialization.data(withJSONObject: r)).flatMap { String(data: $0, encoding: .utf8) }
        }
        return Store.mergeReservations(records: lines.joined(separator: "\n").data(using: .utf8),
                                       ledger: (c["ledger"] as? [String: Any]) ?? [:], now: num(c["now"]), holderGone: { _ in false })
            .sorted { ($0.requested, $0.id) < ($1.requested, $1.id) }
    }
    out["rows"] = cases("rows").map { c -> [String: Any] in
        let all = merged(c), now = num(c["now"])
        let shown = ((c["shown"] as? [String]) ?? []).compactMap { Resource(rawValue: $0) }
        let focus = Resource(rawValue: (c["focus"] as? String) ?? "") ?? .memory
        let pool = c["pool"] as? String
        let live = Reservation.listOrder(all.filter(\.live), flagsFirst: true)
        let (rows, rest) = PopoverView.split(live, shown)
        func opt(_ s: String?) -> Any { s.map { $0 as Any } ?? NSNull() }
        let bands: [String] = Reservation.stripBands(all).map(\.rawValue)   // the popup's strip (APP-A-8)
        let words: [[String]] = rows.map { (r: Reservation) -> [String] in
            [r.id, r.amountsText(pool: pool), r.statusText(shown: shown, focus: focus, now: now)]
        }
        var o: [String: Any] = ["bands": bands, "rows": words, "rest": rest.map(\.id)]
        o["caption"] = Reservation.captionText(rows, shown: shown, day: Int(num(c["day"])))
        o["other"] = opt(Reservation.otherText(rest, short: false))
        o["other_short"] = opt(Reservation.otherText(rest, short: true))
        return o
    }
    out["band_stack"] = cases("band_stack").map { c -> [[String: Any]] in
        let k = Resource(rawValue: (c["kind"] as? String) ?? "") ?? .memory
        let pool = c["pool"] as? String
        let rs = merged(c).filter { $0.holds(k, pool: pool, band: true) }
        return ResBlock.stack(rs, now: num(c["now"]), kind: k).map { b in
            ["key": b.res.id, "lane": b.lane, "steps": b.steps.map { [$0.a, $0.b, $0.lo, $0.hi] }] as [String: Any]
        }
    }
    out["band_top"] = cases("band_top").map { c -> Double in
        Reservation.bandTop(num(c["tallest"]), Resource(rawValue: (c["kind"] as? String) ?? "") ?? .memory,
                            line: (c["line"] as? NSNumber)?.doubleValue)
    }
    return VectorFile.emit(out)
}

/// `oomph --tab-vectors FILE`: a tab's link and the strip's drag (LinkRule, TabDrop.slot, Store.moved) over the inputs
/// of FILE (tools/vectors/tabs.json), answered as JSON; tools/tabvectors.py compares them with the file and holds the
/// link's answers to `oomph top`'s (oomph_view.link_view) and to the rule that a link live when read is never
/// "Not connected", however long ago that read was.
@MainActor
func tabVectors(_ path: String) -> Int32 {
    guard let file = VectorFile(path, flag: "--tab-vectors") else { return 2 }
    let cases = file.cases
    func num(_ x: Any?) -> Double? { (x as? NSNumber)?.doubleValue }
    var out: [String: Any] = [:]
    out["link"] = cases("link").map { c -> [Any] in
        let st: LinkStatus? = (c["status"] as? [String: Any]).flatMap { o in
            (try? JSONSerialization.data(withJSONObject: o)).flatMap { try? JSONDecoder().decode(LinkStatus.self, from: $0) }
        }
        let f = LinkRule.Facts(status: st, readAt: num(c["read_at"]) ?? 0, pidAlive: (c["pid_alive"] as? Bool) ?? false,
                               ssh: (c["ssh"] as? Bool) ?? false, openedAt: num(c["opened_at"]),
                               openedLive: (c["opened_live"] as? Bool) ?? false,
                               probeDenied: (c["probe_denied"] as? Bool) ?? false, now: num(c["now"]) ?? 0)
        return [LinkRule.live(f), LinkRule.opening(f).rawValue, LinkRule.mark(f).rawValue]
    }
    out["slot"] = cases("slot").map { c -> Any in
        let visible = (c["visible"] as? [Int]) ?? []
        var frames: [Int: CGRect] = [:]
        for (i, x) in zip(visible, (c["frames"] as? [[Double]]) ?? []) where x.count == 2 {
            frames[i] = CGRect(x: x[0], y: 0, width: x[1] - x[0], height: 24)
        }
        return TabDrop.slot(x: CGFloat(num(c["x"]) ?? 0), dragged: (c["dragged"] as? Int) ?? 0, visible: visible,
                            frames: frames) as Any? ?? NSNull()
    }
    out["moved"] = cases("moved").map { c -> [String] in
        Store.moved((c["ids"] as? [String]) ?? [], from: (c["from"] as? Int) ?? 0, before: (c["before"] as? Int) ?? 0)
    }
    return VectorFile.emit(out)
}
