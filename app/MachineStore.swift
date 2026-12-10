import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// One machine's data, as the popup draws it: this Mac from its own directories, or another
/// machine from its mirror (…/machines/<mid>/: log/, ledger/, status.json, sync.json,
/// machine.json, written by `oomph remote sync`). Everything per machine lives here; the app's
/// own state (AI, upgrades, the range) stays in Store. Until tabs exist the popup shows This
/// Mac; `--render-popup … --mirror DIR` draws a mirror.
final class MachineStore: ObservableObject {
    let logDir: String
    let ledgerDir: String
    /// The mirror's directory; nil for this Mac.
    let mirror: String?
    var isLocal: Bool { mirror == nil }

    @Published var current: Sample?
    @Published var currentAge: Double = .infinity
    /// All logged history, oldest first, finer near now (see Store.multires): every range draws from it.
    @Published var history: [Point] = []
    /// When `history` was loaded: the chart measures ages from here (for a mirror, on its clock).
    @Published var historyNow = wallNow()
    /// Stretches without samples (asleep, off, logger stopped), found in the raw samples; for a
    /// mirror also the stretches it has not received (Gap.kind).
    @Published var gaps: [Gap] = []
    /// events.jsonl(.1), oldest first, for the hover tooltip.
    @Published var events: [ChartEvent] = []
    /// The agents' reservations, live and of the last 14 days, stacked for the strip under the chart.
    @Published var reservations: [ResBlock] = []
    var liveReservations: [Reservation] { Reservation.listOrder(reservations.map(\.res).filter(\.live), flagsFirst: true) }
    private var eventsStamp = ""
    // the history log merged, and the stamp it was read at (APP-A-5; on loadQueue, as the cache)
    private var historyStamp = ""
    private var historyMerged: (byKey: [String: Reservation], events: [String: String])?
    @Published var incidents: [Incident] = []
    /// A Linux machine's quiet incidents (containers at their own limit, 03 §5.6), newest first: one folded grey
    /// row, never unseen, never on the tab's badge.
    @Published var quiet: [Incident] = []
    /// A mirror's link, coverage and machine (nil for this Mac). `link` is not published: refreshCurrent and
    /// pollLink announce a change of it, and pollLink only one a tab would show (not the heartbeat's `updated`).
    var link: LinkStatus?
    /// When status.json was read into `link` (LinkRule: its freshness is judged at the read).
    var linkReadAt: Double = 0
    @Published var sync: SyncState?
    @Published var info: MachineInfo?

    // history loading runs on its own queue; the cache and its decoder belong to that queue
    private let loadQueue = DispatchQueue(label: "local.oomph.history", qos: .userInitiated)
    /// Per file: its identity (a mirror renames a rewritten day over it, and appends new rows in place), how far it was read, its points.
    private var cache: [String: (ino: UInt64, offset: UInt64, pts: [Point])] = [:]
    private let loadDecoder = JSONDecoder()
    private var loading = false, loadAgain = false
    /// False until the history has been loaded once: the chart shows a spinner meanwhile.
    @Published var historyLoaded = false
    private let decoder = JSONDecoder()

    init(logDir: String, ledgerDir: String, mirror: String? = nil) {
        self.logDir = logDir; self.ledgerDir = ledgerDir; self.mirror = mirror
    }

    convenience init(mirror dir: String) {
        self.init(logDir: dir + "/log", ledgerDir: dir + "/ledger", mirror: dir)
    }

    var daemonRunning: Bool {
        guard let c = current else { return false }
        return currentAge < 3 * (c.daemon?.interval ?? 30) + 15
    }

    /// The machine's clock: a mirror's times are the remote's own, corrected by the offset measured
    /// at the handshake (roadmap 01 §4.6).
    var now: Double { wallNow() + (isLocal ? 0 : sync?.offset_s ?? 0) }

    /// A mirror is live while its engine says so and had rewritten status.json within 10 s of when it was
    /// last read (every 2 s while the popup is open), from a process that still exists; in every other case it
    /// is drawn stale, so a crashed engine can never leave a pane looking live (roadmap 01 §4.4). LinkRule.
    var linkLive: Bool { !isLocal && LinkRule.live(linkFacts) }
    /// What the tab's link is judged from: status.json as read, the pid asked now, the opening.
    var linkFacts: LinkRule.Facts {
        let pid = link?.pid ?? 0
        return LinkRule.Facts(status: link, readAt: linkReadAt,
                              pidAlive: pid > 0 && (noLiveness || kill(pid, 0) == 0 || errno == EPERM), ssh: isSSH,
                              openedAt: openedAt, openedLive: openedLive, probeDenied: probeDenied, now: wallNow())
    }
    /// The tab's glyph (LinkRule.mark).
    var linkMark: LinkRule.Mark { isLocal ? .live : LinkRule.mark(linkFacts) }
    /// Another machine that is not live: what claims to be now is drawn grey (roadmap 01 §3.5),
    /// except during the grace of an opening.
    var stale: Bool { !isLocal && !linkLive && !inGrace }

    /// When the popup last opened, and whether this machine's link was live when it closed: the
    /// three opening steps of roadmap 01 §3.6 (grace, Connecting…, the verdict). Every opening is a
    /// reconnect (D8), so a machine that was fine is not called "Not connected" while it reconnects.
    var openedAt: Double?
    var openedLive = false
    typealias Opening = LinkRule.Opening

    func markOpened(at t: Double = wallNow()) {
        openedAt = t
        openedLive = !isLocal && ((link?.state == "idle" && link?.was == "live") || linkLive)
        guard openedLive, !renderMode else { return }
        // the steps change with time alone: draw again then (after the grace the chart shows what
        // was not received, unless the link is live by then)
        DispatchQueue.main.asyncAfter(deadline: .now() + grace + 0.05) { [weak self] in
            guard let self, self.openedAt == t else { return }
            if !self.linkLive { self.reloadPoints() }
            self.objectWillChange.send()
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + openTimeout + 0.05) { [weak self] in
            if let self, self.openedAt == t { self.objectWillChange.send() }
        }
    }
    var isSSH: Bool { (link?.transport ?? entry?.transport) == "ssh" }
    /// Twice what the last connection took, at least 0.8 s and at most 3 s (ssh 1.5 s and 6 s).
    var grace: Double { LinkRule.grace(linkFacts) }
    var openTimeout: Double { LinkRule.timeout(ssh: isSSH) }
    /// The step of this opening: none once live, for a machine that was not live at the last close,
    /// and after a definite failure or the timeout (the verdict).
    var opening: Opening { isLocal ? .none : LinkRule.opening(linkFacts) }
    var inGrace: Bool { opening == .grace }
    var connecting: Bool { opening == .connecting }
    /// Where this dashboard's knowledge of the machine ends: the end of a mirror's coverage.
    var knownUntil: Double? { sync?.spans.last?.1 ?? history.last?.id }
    /// A mirror's list that has not had its first sync says "fetching…", never "nothing".
    var fetchingLedger: Bool { !isLocal && sync?.synced?.ledger != true }
    var fetchingIncidents: Bool { !isLocal && sync?.synced?.incidents != true }
    /// Its ledger is there to show: this Mac's always; another machine's once its mirror read it, or while it says it
    /// serves one ("ledger" in its caps, machine.json's or else machines.json's) and the first sync is still to come.
    /// Such a machine always has a bookings strip, an empty one when nothing was booked (PopoverView.stripBands).
    var sharesLedger: Bool { isLocal || sync?.synced?.ledger == true || (info?.caps ?? entry?.caps ?? []).contains("ledger") }

    /// The mirror's name (…/machines/<mid>); "local" for this Mac.
    var mid: String { mirror.map { ($0 as NSString).lastPathComponent } ?? "local" }
    /// Its line in machines.json (nil for this Mac).
    var entry: MachineEntry?
    /// The tab's name: "This Mac", or the label someone gave it, or what it calls itself.
    var title: String { isLocal ? "This Mac" : (entry?.label ?? info?.name ?? entry?.name ?? entry?.host ?? mid) }
    /// Whether its data may go to an AI model: this Mac's always (the person chose a provider), another's
    /// only when its owner allows it there (`oomph share ai on`; D7).
    var allowsAI: Bool { isLocal || (info?.caps ?? entry?.caps ?? []).contains("ai") }
    /// Another machine that runs Linux (03 §3.9): its tab speaks Linux, and since L3 (1.13.4) so does the AI
    /// prompt, so ✦ follows its owner's consent there as on a Mac.
    var isLinux: Bool { !isLocal && (current?.os?.v ?? info?.os ?? entry?.os) == "linux" }
    /// The facts a Linux tab's tiles follow.
    var facts: LinuxTab.Facts { LinuxTab.Facts(current, info: info) }
    /// A server (or a container) sits in no one's room: no "away" for it.
    var hasPresence: Bool { !isLinux || facts.desktop }
    /// A machine that is reached but has little to show (03 §3.9, states A to C): connected, and its logger
    /// stopped writing, or this account may not read its logs, or nothing is logged there.
    var quietState: LinuxTab.Quiet? {
        guard !isLocal, linkLive else { return nil }
        let logs = info?.logs?.v
        if logs == "denied" { return .denied }
        guard let c = current else { return logs == "absent" ? .absent : nil }
        // a current.json left by an earlier logger is old, not live; while catching up it is not rewritten yet
        // (as the terminal dashboard: oomph_view.link_view)
        guard link?.state != "catching_up" else { return nil }
        return currentAge > 3 * (c.daemon?.interval ?? 30) + 15 ? .stopped : nil
    }
    /// The texts of that state.
    var remedy: (capsule: String, status: String, title: String, text: String, command: String)? {
        guard let q = quietState else { return nil }
        let at = current.map { Fmt.when($0.t - (sync?.offset_s ?? 0)) } ?? "?"
        let r = LinuxTab.remedy(q, os: info?.os ?? entry?.os, name: title, user: entry?.user, at: at)
        return (r.0, r.1, r.2, r.3, r.4)
    }
    /// Pressure as a tab shows it: critical only while live.
    var critical: Bool { (isLocal ? daemonRunning : linkLive) && current?.pressure == 4 }
    /// An incident open there now (the red badge).
    var incidentOpen: Bool { current?.daemon?.incident != nil || incidents.first?.open == true }

    var lastSeenKey: String { isLocal ? "lastSeenIncident" : "lastSeenIncident." + (info?.id ?? (mirror! as NSString).lastPathComponent) }
    var lastSeenIncident: String {
        get { UserDefaults.standard.string(forKey: lastSeenKey) ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: lastSeenKey); objectWillChange.send() }
    }
    var hasUnseen: Bool { (incidents.first?.id ?? "") > lastSeenIncident }

    /// The app's own answer to "is macOS blocking this?" (roadmap 01 §7.6), from the probe below.
    @Published var probeDenied = false
    private var probe: NWConnection?
    private var probedAt: Double = 0
    /// Blocked by macOS: the engine said so (a fixture) or the probe found `localNetworkDenied`.
    var blocked: Bool { !isLocal && !linkLive && (link?.error == "local_network_denied" || probeDenied) }

    /// When the engine reports a connection that failed at once, the app opens one NWConnection to
    /// the same host and port (it sends nothing; cancelled within 5 s) and reads the path: only
    /// `localNetworkDenied` is "Blocked by macOS", anything else stays "No answer". From the app's own
    /// long-lived process, the one the system's alert names. At most every 30 s per machine; the only
    /// networking the Swift side does.
    func probeLocalNetwork() {
        guard !renderMode, probe == nil, let e = entry, e.transport != "ssh", let host = e.host, !host.isEmpty,
              Date().timeIntervalSince1970 - probedAt > 30,
              let port = NWEndpoint.Port(rawValue: UInt16(clamping: e.port ?? 6674)) else { return }
        probedAt = Date().timeIntervalSince1970
        let c = NWConnection(host: NWEndpoint.Host(host), port: port, using: .tcp)
        probe = c
        c.stateUpdateHandler = { [weak self] st in
            DispatchQueue.main.async {
                guard let self, self.probe === c else { return }
                switch st {
                case .waiting, .failed:
                    self.probeDenied = c.currentPath?.unsatisfiedReason == .localNetworkDenied
                    self.endProbe()
                case .ready:
                    self.probeDenied = false
                    self.endProbe()
                default: break
                }
            }
        }
        c.start(queue: .main)
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in
            if let self, self.probe === c { self.endProbe() }
        }
    }

    private func endProbe() {
        probe?.stateUpdateHandler = nil
        probe?.cancel()
        probe = nil
    }

    private func readLink() -> LinkStatus? {
        mirror.flatMap { m in
            FileManager.default.contents(atPath: m + "/status.json").flatMap { try? decoder.decode(LinkStatus.self, from: $0) }
        }
    }

    /// `probe`: an engine report or a change of the file (refreshCurrent, pollLink on a change), not a heartbeat's read.
    private func setLink(_ l: LinkStatus?, probe: Bool = true) {
        link = l
        linkReadAt = wallNow()
        if linkLive {
            if probeDenied { probeDenied = false }   // (published: assigned only when it changes)
        } else if probe && link?.state == "offline" && link?.fast == true {
            probeLocalNetwork()
        }
    }

    /// status.json read again (Store's 2 s timer while the popup is open): the link's heartbeat rewrites it every
    /// 5 s without a word to the app, and a link that went silent says nothing either. The tab is drawn again only
    /// when it would show something else: a change of state, error, attempt …, or a verdict that moved with the
    /// clock or the pid (APP-A-3: a heartbeat redraws nothing).
    func pollLink() {
        guard mirror != nil else { return }
        let was = (linkMark, linkLive)
        let l = readLink()
        let shown = l.map { $0.shows(like: link) } ?? (link == nil)
        if !shown { objectWillChange.send() }
        setLink(l, probe: !shown)
        if shown && (linkMark, linkLive) != was { objectWillChange.send() }
    }

    func refreshCurrent() {
        if let m = mirror {
            objectWillChange.send()   // (`link` is not published)
            setLink(readLink())
            info = FileManager.default.contents(atPath: m + "/machine.json").flatMap { try? decoder.decode(MachineInfo.self, from: $0) }
            sync = FileManager.default.contents(atPath: m + "/sync.json").flatMap { try? decoder.decode(SyncState.self, from: $0) }
        }
        let p = logDir + "/current.json"
        guard let d = FileManager.default.contents(atPath: p), let s = try? decoder.decode(Sample.self, from: d) else {
            current = nil; currentAge = .infinity; return
        }
        current = s
        currentAge = now - s.t
    }

    func refreshAll() {
        refreshCurrent()
        reloadPoints()
        loadIncidents()
    }

    /// Loads every samples file (14 days are kept), so switching ranges never waits for data.
    /// In the background: the popup opens at once and keeps showing the previous history
    /// until the new one is ready (or a spinner, the first time). `sync` is for renders.
    func reloadPoints(sync: Bool = false) {
        let state = self.sync, down = stale, grace = inGrace, oldest = info?.oldest
        if sync {
            let r = loadQueue.sync { loadHistory(state, down: down, grace: grace, oldest: oldest) }
            apply(r); historyLoaded = true
            return
        }
        if loading { loadAgain = true; return }
        loading = true
        loadQueue.async { [weak self] in
            guard let self else { return }
            let r = self.loadHistory(state, down: down, grace: grace, oldest: oldest)
            DispatchQueue.main.async {
                self.apply(r)
                if !self.historyLoaded { withAnimation(.easeIn(duration: 0.33)) { self.historyLoaded = true } }
                self.loading = false
                if self.loadAgain { self.loadAgain = false; self.reloadPoints() }
            }
        }
    }

    private struct Loaded { let history: [Point]; let gaps: [Gap]; let now: Double; let events: [ChartEvent]?
                            let reservations: [ResBlock]; var waiting: [Resource: Int] = [:]
                            var bands: [String: [ResBlock]] = [:] }

    private func apply(_ r: Loaded) {
        history = r.history
        gaps = r.gaps
        historyNow = r.now
        if let e = r.events { events = e }
        reservations = r.reservations
        waiting = r.waiting; bandBlocks = r.bands
        // the strip's bands, made once a load (APP-B-2 step 2): the same arrays every body until the next load, so
        // SwiftUI's own comparison of the chart's inputs can find them unchanged
        stripAll = Reservation.stripBands(reservations.map(\.res)).map { k in (k, blocks(for: k, pool: nil)) }
        stripSolo = Array(stripAll.prefix(1))
    }

    /// With the resources on, the blocks of each band the strip can draw (B3, 02 §3.4.5), stacked at the load:
    /// "memory" (what holds memory), "cpu", and "disk:<pool id>" per disk pool reserved (the band shows the tile's).
    @Published var bandBlocks: [String: [ResBlock]] = [:]
    private var bandsLoaded: [String: [ResBlock]] = [:]
    /// The strip's bands with their blocks (PopoverView.stripBands), every resource booked and the solo level's first.
    private(set) var stripAll: [(kind: Resource, blocks: [ResBlock])] = []
    private(set) var stripSolo: [(kind: Resource, blocks: [ResBlock])] = []
    func blocks(for k: Resource, pool: String?) -> [ResBlock] {
        bandBlocks[k == .disk ? pool.map { "disk:" + $0 } ?? "disk" : k.rawValue] ?? []
    }
    static func bandBlocks(_ rs: [Reservation], now: Double) -> [String: [ResBlock]] {
        var out: [String: [ResBlock]] = [:]
        out["memory"] = ResBlock.stack(rs.filter(\.holdsMemory), now: now)
        let cpu = rs.filter { $0.cpu != nil }
        if !cpu.isEmpty { out["cpu"] = ResBlock.stack(cpu, now: now, kind: .cpu) }
        let disk = rs.filter { $0.disk != nil }
        if !disk.isEmpty { out["disk"] = ResBlock.stack(disk, now: now, kind: .disk) }   // a sample that names no pool
        for p in Set(disk.compactMap(\.diskPool)) {
            out["disk:" + p] = ResBlock.stack(disk.filter { $0.diskPool == p }, now: now, kind: .disk)
        }
        let net = rs.filter { $0.holds(.net, band: true) }   // the line's band: the download's rate (NET 12.15)
        if !net.isEmpty { out["net"] = ResBlock.stack(net, now: now, kind: .net) }
        // the GPU's: the cards' memory booked (VRAM GB), or where no booking names any (a Mac's), the GPU's %
        let gpu = rs.filter { $0.holds(.gpu) }
        if !gpu.isEmpty { out["gpu"] = ResBlock.stack(gpu, now: now, kind: .gpu, percent: !gpu.contains { $0.vram != nil }) }
        return out
    }

    /// Queued requests by the resource they wait for (the tiles' "n waiting"), as of the last load.
    @Published var waiting: [Resource: Int] = [:]
    private var waitingLoaded: [Resource: Int] = [:]

    /// Finished reservations from the history log and the ledger's own short history, plus the live
    /// ones, stacked for the strip. On loadQueue only. A mirror's pids are another machine's: its
    /// logger retires leases itself, and while it is not connected the blocks end where knowledge
    /// ends instead of running on to now.
    private func loadReservations(now: Double) -> [ResBlock] {
        // the history log is read and merged again only when its stamp changed (APP-A-5); the ledger, the clock and
        // the holders' liveness are applied every time, so a dead holder's lease still ends at once
        let hp = ledgerDir + "/reservations.jsonl"
        let a = try? FileManager.default.attributesOfItem(atPath: hp)
        let stamp = "\(a?[.size] ?? 0)/\((a?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0)/\(a?[.systemFileNumber] ?? 0)"
        if stamp != historyStamp || historyMerged == nil {
            historyMerged = Store.mergeHistory(readShared(hp, cap: historyCap, tail: true))
            historyStamp = stamp
        }
        let ledger = readShared(ledgerDir + "/ledger.json", cap: ledgerCap)
            .flatMap { (try? JSONSerialization.jsonObject(with: $0)) as? [String: Any] } ?? [:]
        let local = isLocal
        let rs = Store.mergeReservations(history: historyMerged?.byKey ?? [:], events: historyMerged?.events ?? [:],
                                         ledger: ledger, now: now,
                                         holderGone: { pid in local && !noLiveness && kill(pid, 0) != 0 && errno == ESRCH })
        waitingLoaded = Tile.waiting((ledger["leases"] as? [[String: Any]]) ?? [])
        bandsLoaded = MachineStore.bandBlocks(rs, now: now)
        
        return ResBlock.stack(rs, now: now)
    }

    /// On loadQueue only. For a mirror: its coverage, whether its link is down (or in the grace of
    /// an opening: the stretch from its last data to now is then left blank), its oldest sample.
    private func loadHistory(_ state: SyncState?, down: Bool, grace: Bool = false, oldest: Double?) -> Loaded {
        let now = wallNow() + (isLocal ? 0 : state?.offset_s ?? 0)
        let fmt = Fmt.isoDay
        let today = fmt.string(from: wallDate())
        let files = (try? FileManager.default.contentsOfDirectory(atPath: logDir)) ?? []
        var days = Set(files.compactMap { f -> String? in
            guard f.hasPrefix("samples-"), f.hasSuffix(".jsonl") || f.hasSuffix(".jsonl.gz") else { return nil }
            return String(f.dropFirst("samples-".count).prefix(10))
        })
        days.insert(today)
        var all: [Point] = []
        for day in days.sorted() { all += loadDay(day, isToday: day == today) }
        all.sort { $0.id < $1.id }
        var gaps = Store.findGaps(all, now: now)
        var known = now
        if !isLocal, let st = state {
            gaps = MachineStore.mirrorGaps(gaps, have: st.spans, gone: st.goneSpans, oldest: oldest, now: now, down: down)
            if down || grace { known = st.spans.last?.1 ?? all.last?.id ?? now }
            if grace { gaps.removeAll { $0.kind == .notReceived && $0.to >= now - 1 } }
        }
        // drop cached files that are gone (a day's plain file once it is gzipped)
        let present = Set(files.map { "\(logDir)/\($0)" })
        for k in cache.keys where !present.contains(k) { cache[k] = nil }
        let res = loadReservations(now: known)
        return Loaded(history: Store.multires(all, now: now), gaps: gaps, now: now, events: loadEvents(),
                      reservations: res, waiting: waitingLoaded, bands: bandsLoaded)
    }

    /// A mirror's gaps (roadmap 01 §3.5, §5.7): inside the coverage map, the stretches without
    /// samples stay *no data* (the machine logged nothing); outside it, from the remote's oldest
    /// sample (or the first covered moment) to now, a stretch the remote no longer keeps is
    /// *gone*, the one that reaches now while the link is down is *not connected*, every other one
    /// *not received*. While the link is up, the youngest stretch is not drawn until it is longer
    /// than a local chart's gap (the remote's logger vouches for its samples a little later).
    static func mirrorGaps(_ noData: [Gap], have: [(Double, Double)], gone: [(Double, Double)], oldest: Double?,
                           now: Double, down: Bool) -> [Gap] {
        // every list sorted and merged first, then walked once (oomph_view.mirror_gaps; PARITY-5: nested loops over
        // the lists as they came before, which agreed only on the engine's tidy sync.json)
        let noData = merged(noData.map { ($0.from, $0.to) }), have = merged(have), gone = merged(gone)
        var out: [Gap] = []
        var i = 0, j = 0
        while i < noData.count && j < have.count {
            let a = max(noData[i].0, have[j].0), b = min(noData[i].1, have[j].1)
            if b > a { out.append(Gap(from: a, to: b, kind: .noData)) }
            if noData[i].1 < have[j].1 { i += 1 } else { j += 1 }
        }
        guard let h0 = have.first?.0 else {
            return out + [Gap(from: oldest ?? now - 14 * 86400, to: now, kind: down ? .notConnected : .notReceived)]
        }
        var at = min(h0, gone.first?.0 ?? h0, oldest ?? h0)
        var holes: [(Double, Double)] = []
        for (a, b) in have {
            if a > at { holes.append((at, a)) }
            at = max(at, b)
        }
        if now - at > (down ? 0 : Store.gapSeconds) { holes.append((at, now)) }
        var k = 0
        for (a, b) in holes {
            var x = a
            while k < gone.count && gone[k].1 <= x { k += 1 }
            while k < gone.count && gone[k].0 < b {
                let (ga, gb) = gone[k]
                if ga > x { out.append(Gap(from: x, to: ga, kind: .notReceived)) }
                out.append(Gap(from: max(ga, x), to: min(gb, b), kind: .gone))
                x = min(gb, b)
                if gb > b { break }   // it reaches into the next hole
                k += 1
            }
            if b > x { out.append(Gap(from: x, to: b, kind: down && b >= now - 1 ? .notConnected : .notReceived)) }
        }
        return out.sorted { $0.from != $1.from ? $0.from < $1.from : $0.to < $1.to }
    }

    /// Spans sorted by start, overlapping and touching ones joined (oomph_view._merged).
    static func merged(_ spans: [(Double, Double)]) -> [(Double, Double)] {
        var out: [(Double, Double)] = []
        for (a, b) in spans.sorted(by: { $0.0 != $1.0 ? $0.0 < $1.0 : $0.1 < $1.1 }) {
            if let last = out.last, a <= last.1 { out[out.count - 1].1 = max(last.1, b) } else { out.append((a, b)) }
        }
        return out
    }

    /// The events, or nil when the files haven't changed since the last load. On loadQueue only.
    private func loadEvents() -> [ChartEvent]? {
        let paths = ["events.jsonl.1", "events.jsonl"].map { "\(logDir)/\($0)" }
        let stamp = paths.map { p -> String in
            let a = try? FileManager.default.attributesOfItem(atPath: p)
            return "\(a?[.size] ?? 0)/\((a?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0)/\(a?[.systemFileNumber] ?? 0)"
        }.joined(separator: ",")
        guard stamp != eventsStamp else { return nil }
        eventsStamp = stamp
        var out: [ChartEvent] = []
        for p in paths {
            guard let d = FileManager.default.contents(atPath: p) else { continue }
            for line in d.split(separator: 0x0A) {
                if let o = (try? JSONSerialization.jsonObject(with: Data(line))) as? [String: Any], let e = ChartEvent(o) {
                    out.append(e)
                }
            }
        }
        return out.sorted { $0.t < $1.t }
    }

    /// A file's identity: the cache keys on it, because a mirror renames a rewritten day over its name (new rows are appended).
    private func inode(_ path: String) -> UInt64 {
        var st = stat()
        return lstat(path, &st) == 0 ? UInt64(st.st_ino) : 0
    }

    private func loadDay(_ day: String, isToday: Bool) -> [Point] {
        let plain = "\(logDir)/samples-\(day).jsonl"
        let gz = plain + ".gz"
        let fm = FileManager.default
        if fm.fileExists(atPath: plain) {
            let ino = inode(plain)
            var entry = cache[plain] ?? (ino, 0, [])
            if entry.ino != ino { entry = (ino, 0, []) }
            guard let fh = FileHandle(forReadingAtPath: plain) else { return entry.pts }
            defer { try? fh.close() }
            let size = (try? fh.seekToEnd()) ?? 0
            if size < entry.offset { entry = (ino, 0, []) }
            try? fh.seek(toOffset: entry.offset)
            let data = fh.readDataToEndOfFile()
            if let lastNL = data.lastIndex(of: 0x0A) {
                let chunk = data[data.startIndex...lastNL]
                entry.pts += parse(chunk)
                entry.offset += UInt64(chunk.count)
            }
            cache[plain] = entry
            return entry.pts
        } else if fm.fileExists(atPath: gz) {
            let ino = inode(gz)
            if let c = cache[gz], c.ino == ino { return c.pts }
            let p = Process(); p.executableURL = URL(fileURLWithPath: "/usr/bin/gzip"); p.arguments = ["-dc", gz]
            let pipe = Pipe(); p.standardOutput = pipe
            do { try p.run() } catch { return [] }
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            let pts = parse(data[...])
            cache[gz] = (ino, 0, pts)
            return pts
        }
        return []
    }

    private func parse(_ data: Data.SubSequence) -> [Point] {
        var out: [Point] = []
        var names: [String: String] = [:]    // the busiest names, one copy each: a long one is not stored per point
        for line in data.split(separator: 0x0A) {
            let d = Data(line)
            guard let s = try? loadDecoder.decode(ChartSample.self, from: d) else { continue }
            let away = s.away?.isAway ?? false
            var p = Point(id: s.t, date: Date(timeIntervalSince1970: s.t), wired: s.wired_gb, app: s.app_gb,
                          comp: s.compressed_gb, swap: s.swap_used_gb, away: away, kills: s.jetsam_kills ?? 0)
            if let q = s.psi?.v {  // a Linux machine's (L3): the hover's Stalled line
                if let x = q.mem_some { p.stall = Float(x) }
                if let x = q.mem_full { p.stallFull = Float(x) }
                if let x = q.limit?.v?.some { p.stallLimit = Float(x) }
            }
            p.take(s)
            if let n = p.netTop { if let k = names[n] { p.netTop = k } else if names.count < 4096 { names[n] = n } }
            out.append(p)
        }
        return out
    }

    func loadIncidents() {
        let dir = logDir + "/incidents"
        // newest first until 30 of the machine's own, with every quiet one among them (at most 200 folders: a mirror
        // keeps 90 days): on a container host that opens a quiet one a day they would otherwise push the real ones
        // out, and "+N earlier" would stop at 29
        let ids = ((try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? []).sorted(by: >).prefix(200)
        var own: [Incident] = [], still: [Incident] = []
        for id in ids where own.count < 30 {
            let p = "\(dir)/\(id)/incident.json"
            guard let d = FileManager.default.contents(atPath: p), var inc = try? decoder.decode(Incident.self, from: d) else { continue }
            inc.dir = "\(dir)/\(id)"
            if inc.quiet == true { still.append(inc) } else { own.append(inc) }
        }
        incidents = own
        // only a Linux tab folds them into its list (This Mac never has any)
        quiet = isLinux ? still : []
    }
}

// MARK: - Store
