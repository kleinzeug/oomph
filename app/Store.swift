import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// What the app's build says while it runs: its step and its last 400 lines.
final class BuildLog: ObservableObject {
    @Published var progress = ""
    @Published var lines: [String] = []
}

/// The AI report's progress line while one runs (APP-A-6, the second controller): it changes with every step of the
/// report, and only the Report button's tooltip shows it, so it redraws that, not the popup.
final class AIRun: ObservableObject {
    @Published var progress = ""
}

final class Store: ObservableObject {
    /// The chart's range in seconds; .infinity = all history on a log time axis.
    /// Remembered across launches and upgrades (1.15.5): "1h", "6h", "24h" or "all"; a render keeps 24 h.
    @Published var range: Double = Store.savedRange {
        didSet { if !renderMode { UserDefaults.standard.set(Store.rangeKey(range), forKey: "chartRange") } }
    }
    static let ranges: [(String, Double)] = [("1h", 3600), ("6h", 6 * 3600), ("24h", 24 * 3600), ("all", .infinity)]
    static func rangeKey(_ r: Double) -> String { ranges.first { $0.1 == r }?.0 ?? "24h" }
    static var savedRange: Double {
        guard !renderMode, let k = UserDefaults.standard.string(forKey: "chartRange") else { return 24 * 3600 }
        return ranges.first { $0.0 == k }?.1 ?? 24 * 3600
    }
    @Published var launchAtLogin = FileManager.default.fileExists(atPath: agentPlist)
    @Published var busy = false

    /// The machines: This Mac first. Mirrors join with tabs (roadmap 01, R1a); until then only a
    /// render shows one. The popup draws `machine`, the menu-bar chip is always `local`.
    @Published var machines: [MachineStore] = [MachineStore(logDir: logDir, ledgerDir: ledgerDir)] { didSet { watchMachines() } }
    @Published var selected = 0
    var machine: MachineStore { machines[min(max(selected, 0), machines.count - 1)] }
    var local: MachineStore { machines[0] }
    private var watching: [AnyCancellable] = []

    init() { watchMachines() }

    /// A change in a machine is a change of the popup.
    private func watchMachines() {
        // This Mac's (the chip, the badge) and the shown tab's changes re-render the popup; another tab's sync events
        // redraw its own tab only (MachineTab observes its machine; APP-A-3: every machine's re-rendered the chart)
        watching = machines.map { m in
            m.objectWillChange.sink { [weak self, weak m] _ in
                guard let self, let m else { return }
                if m.isLocal || self.machines.indices.contains(self.selected) && self.machines[self.selected] === m {
                    self.objectWillChange.send()
                }
            }
        }
    }

    // MARK: resources (roadmap 02 §3.7, 1.11.0)

    /// The remembered selection (§3.7.9): `selectedResources` (in tile order) and `focusResource` in
    /// UserDefaults, written on every change the user makes. Default: Memory alone.
    @Published var resSelection: [Resource] = Store.storedSelection()
    @Published var resFocus: Resource = Resource(rawValue: UserDefaults.standard.string(forKey: "focusResource") ?? "") ?? .memory
    /// The resource the verdict named when the popup opened: focused and added for this opening, never written
    /// back (§3.4.9, §3.7.9).
    @Published var trouble: Resource?
    /// The compact level (§3.7.5): chosen when the popup opens and again when the selection changes, never
    /// otherwise while it is open. `--ai lvl:N` draws one.
    @Published var compactLevel = 0
    /// The popup is taller than the screen lets the panel be (AppDelegate.position): its content then fits
    /// itself to the panel (the incidents scroll) instead of keeping its full height.
    @Published var popupClamped = false
    /// A click on the focus shown alone: the biggest consumers open (PopoverView toggles its callout).
    @Published var calloutAsked = 0
    /// The last refused ⌘-click (the tile shakes): which tile, and a count that changes each time.
    @Published var refused: (Resource, Int)?
    /// macOS marks the network expensive (a phone's hotspot) or Low Data Mode is on (NWPathMonitor; NET 12.15): this
    /// Mac's Network tile says "metered?" while its network has no cap. Nothing is assumed from it. Renders read
    /// `-netMetered YES`.
    @Published var netMetered = renderMode && UserDefaults.standard.bool(forKey: "netMetered")
    private var pathMonitor: NWPathMonitor?

    /// Starts watching the system's network path (with the resources on, once): the path without tunnels (12.15: the
    /// physical interface's, which is what is metered; under a VPN the default path is the utun's, of type .other).
    func watchPath() {
        guard pathMonitor == nil, !renderMode else { return }
        let pm = NWPathMonitor(prohibitedInterfaceTypes: [.other])
        pm.pathUpdateHandler = { [weak self] p in
            let metered: Bool = p.status == .satisfied && (p.isExpensive || p.isConstrained)
            DispatchQueue.main.async { if self?.netMetered != metered { self?.netMetered = metered } }
        }
        pm.start(queue: DispatchQueue(label: "local.oomph.path", qos: .utility))
        pathMonitor = pm
    }
    var onSelectionChanged: (() -> Void)?

    static func storedSelection() -> [Resource] {
        let a = (UserDefaults.standard.array(forKey: "selectedResources") as? [String]) ?? ["memory"]
        let r = Resource.allCases.filter { a.contains($0.rawValue) }
        return r.isEmpty ? [.memory] : r
    }

    /// What the popup draws for machine `m`: the remembered selection with the resource in trouble added and
    /// focused, over the tiles that machine has.
    func selection(for m: MachineStore) -> Selection {
        var sel = resSelection, focus = resFocus
        if let t = trouble { if !sel.contains(t) { sel.append(t) }; focus = t }
        return Selection.shown(sel, focus: focus, available: Resource.available(m.current))
    }

    /// A click, ⌘-click or ⇧-click on a tile, or its key (m c g d, ⇧ for the toggle). A change is written
    /// back, keeping a remembered resource this machine does not have unless the click showed one alone.
    @discardableResult
    func resourceGesture(_ g: Selection.Gesture, _ r: Resource) -> Selection.Outcome {
        let avail = Resource.available(machine.current)
        let (next, out) = selection(for: machine).apply(g, r, available: avail)
        switch out {
        case .callout: calloutAsked += 1
        case .refused: refused = (r, (refused?.1 ?? 0) + 1)
        case .changed:
            let keep = g == .click ? [] : resSelection.filter { !avail.contains($0) }
            trouble = nil
            resSelection = Resource.allCases.filter { next.shown.contains($0) || keep.contains($0) }
            resFocus = next.focus
            if !renderMode {
                UserDefaults.standard.set(resSelection.map(\.rawValue), forKey: "selectedResources")
                UserDefaults.standard.set(resFocus.rawValue, forKey: "focusResource")
            }
            onSelectionChanged?()
        case .none: break
        }
        return out
    }

    /// Opening the popup on trouble (§3.4.9): this Mac's verdict, while its logger reports.
    func resourcesOpened() {
        let m = machine
        trouble = (m.daemonRunning || !m.isLocal) ? m.current.flatMap { Verdict.trouble(Verdict.capsule($0)) } : nil
    }

    /// m c g d and M C G D while the popup is key and no text field has the keyboard (§3.7.3).
    func resourceKey(_ e: NSEvent) -> Bool {
        guard e.type == .keyDown, !(e.window?.firstResponder is NSText) else { return false }
        let mods = e.modifierFlags.intersection([.command, .control, .option])
        guard mods.isEmpty, let c = e.characters, c.count == 1,
              let r = Resource.allCases.first(where: { $0.letter == c.lowercased() }) else { return false }
        resourceGesture(c == c.lowercased() ? .click : .cmd, r)
        return true
    }

    // MARK: machines (roadmap 01 R1a): tabs for the machines added with `oomph remote add`

    /// The machine whose pane was on screen during this opening: only their incidents become seen.
    var shownThisOpening = Set<String>()
    /// When each machine's tab was last chosen: who goes behind » first.
    var lastSelected: [String: Double] = [:]
    /// A tab just closed with its ×: one click brings it back for six seconds.
    @Published var undoUnpin: (mid: String, title: String)?
    // the + (R1b): the connect popover, its draft, Share this Mac (roadmap 01 §3.7–§3.10)
    /// The connect popover is up (an NSPopover on the +; a sheet on the popup with `connectSheet`).
    @Published var connectShown = false
    /// What the popover holds: in memory only, kept 15 minutes after the last edit (§3.8 rule 2).
    let draft = ConnectDraft()
    /// Every machine of machines.json (tabs and Recents), as the popover lists and completes them.
    @Published var known: [MachineEntry] = []
    /// `oomph share status --json` as it was last read (public files, no prompt).
    @Published var share: ShareStatus?
    /// The code made in this session, kept until it is spent or expires (§3.8 rule 6).
    @Published var shareCode: ShareCode?
    /// A fresh code waits for the other machine: the panel stays where it is (§3.8 rule 3).
    @Published var shareWaiting = false
    @Published var sharePaired: String?
    @Published var shareError: String?
    /// The share switch was flipped and its action runs (the administrator prompt, then the CLI): where it was
    /// flipped to. The switch shows that, with a spinner beside it, and can't be flipped again until it ends.
    @Published var shareSwitchPending: Bool?
    /// The tab to select once machines.json names it (a Recents row, a pairing just made).
    var pendingSelect: String?
    /// Where the + is, in the popup's coordinates (top left): the popover points at it, also when it
    /// moves from the line into the strip of tabs (a pairing just made).
    var plusRect: CGRect = .zero { didSet { if plusRect != oldValue { onPlusMoved?() } } }
    var onPlusMoved: (() -> Void)?
    var addProcess: Process?
    var addIn: FileHandle?
    var addBuf = Data()
    var addOpen = 0
    var addResult: AddReply?   // remote add's result line, read once the process ended
    /// The panel's height follows its content (the tour's strip): AppDelegate places it again.
    var onResize: (() -> Void)?
    /// The panel stays up (under the administrator prompt, while a code waits; §3.8 rule 3).
    var holdsPanel: Bool { (busy || shareWaiting) }
    private var engine: Process?
    private var engineIn: FileHandle?
    private var engineBuf = Data()
    private var engineTries = 0
    var engineRunning: Bool { engine != nil }
    var popupOpen = false
    private var linkPoll: Timer?
    /// The tab being dragged in the strip (its mirror name), from the drag's start to its drop.
    var tabDrag: String?

    /// The tabs: This Mac, then every pinned machine of machines.json (at most twelve). Stores are
    /// kept across reloads, so a mirror is not read from scratch again.
    func reloadMachines() {
        let was = machine.mid
        known = MachineEntry.loadAll(machinesDir)
        var next: [MachineStore] = [local]
        for e in MachineEntry.load(machinesDir).prefix(12) {
            let dir = machinesDir + "/" + e.mid
            let m = machines.first { $0.mirror == dir } ?? MachineStore(mirror: dir)
            m.entry = e
            next.append(m)
        }
        if next.map(\.mid) != machines.map(\.mid) { machines = next }
        selected = machines.firstIndex { $0.mid == was } ?? 0
        if let p = pendingSelect, let i = machines.firstIndex(where: { $0.mid == p }) {
            pendingSelect = nil
            select(i)
        }
    }

    /// This Mac has something to say (D9): critical pressure, an open or unseen incident, or a logger
    /// that is installed but silent. Warning, a low disk and the like show on its tile and tab only.
    var localHasSay: Bool {
        guard installed else { return false }
        let l = local
        return !l.daemonRunning || l.current?.pressure == 4 || l.incidentOpen || l.hasUnseen
    }

    /// The opening rule (roadmap 01 §3.3 rule 4, D9): the tab the popup was closed on, unless This Mac
    /// has something to say. Opening on This Mac then does not change which tab is remembered.
    func applyOpeningRule() {
        reloadMachines()
        let remembered = UserDefaults.standard.string(forKey: "selectedMachine") ?? "local"
        selected = localHasSay ? 0 : (machines.firstIndex { $0.mid == remembered } ?? 0)
        shownThisOpening = [machine.mid]
    }

    /// A tab chosen by a click: remembered for the next opening, and backfilled first.
    func select(_ i: Int) {
        guard machines.indices.contains(i) else { return }
        selected = i
        let m = machines[i]
        UserDefaults.standard.set(m.mid, forKey: "selectedMachine")
        lastSelected[m.mid] = wallNow()
        shownThisOpening.insert(m.mid)
        m.refreshAll()
        sendWatch()
    }

    /// A tab dropped in the strip: it goes before the tab at `before` (an index of `machines`; its count: the end),
    /// never before This Mac. The strip follows at once; the engine writes machines.json's `order` under
    /// machines.lock (`oomph remote order` does the same from a terminal), and its "machines" confirms it.
    func moveTab(_ mid: String, before: Int) {
        guard let from = machines.firstIndex(where: { $0.mid == mid }) else { return }
        let ids = Store.moved(machines.map(\.mid), from: from, before: before)
        guard ids != machines.map(\.mid) else { return }
        let shown = machine.mid
        machines = ids.compactMap { id in machines.first { $0.mid == id } }
        selected = machines.firstIndex { $0.mid == shown } ?? 0
        engineCommand(["cmd": "order", "ids": machines.dropFirst().map(\.mid)])
    }

    /// The tabs after the one at `from` is dropped before the one at `before` (`ids.count`: at the end); This Mac,
    /// the first, neither moves nor is passed. Pure (tools/vectors/tabs.json).
    static func moved(_ ids: [String], from: Int, before: Int) -> [String] {
        guard from > 0, from < ids.count else { return ids }
        var next = ids
        let m = next.remove(at: from)
        next.insert(m, at: max(1, min(before > from ? before - 1 : before, next.count)))
        return next
    }

    /// The tab's ×: the engine unpins it (it stays in Recents), and Undo can pin it again.
    func unpin(_ i: Int) {
        guard machines.indices.contains(i), i > 0 else { return }
        let m = machines[i]
        sendEngine(["cmd": "unpin", "id": m.mid])
        if selected == i { selected = 0 } else if selected > i { selected -= 1 }
        machines.remove(at: i)
        undoUnpin = (m.mid, m.title)
        let mid = m.mid
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in
            if self?.undoUnpin?.mid == mid { self?.undoUnpin = nil }
        }
        sendWatch()
    }

    func undoLastUnpin() {
        guard let u = undoUnpin else { return }
        sendEngine(["cmd": "pin", "id": u.mid])
        undoUnpin = nil
    }

    /// The tab's context menu: try now instead of waiting out the backoff.
    func reconnect(_ i: Int) {
        guard machines.indices.contains(i), i > 0 else { return }
        sendEngine(["cmd": "retry", "id": machines[i].mid])
    }

    /// The tab's context menu: a label of its own (empty: the name the machine gives itself again).
    func rename(_ i: Int) {
        guard machines.indices.contains(i), i > 0 else { return }
        let m = machines[i]
        let a = NSAlert()
        a.messageText = "Rename \(m.title)"
        a.informativeText = "The tab's name on this Mac. Leave it empty for the name the machine gives itself."
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 240, height: 22))
        field.stringValue = m.entry?.label ?? ""
        field.placeholderString = m.info?.name ?? m.entry?.name ?? m.mid
        a.accessoryView = field
        a.addButton(withTitle: "Rename")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = field
        let done: (NSApplication.ModalResponse) -> Void = { [weak self] r in
            guard r == .alertFirstButtonReturn else { return }
            self?.sendEngine(["cmd": "rename", "id": m.mid, "label": String(field.stringValue.prefix(64))])
        }
        // a sheet on the popup: it stays open (it closes when another window takes the keyboard)
        if let w = NSApp.keyWindow { a.beginSheetModal(for: w, completionHandler: done) } else { done(a.runModal()) }
    }

    /// Forget… on a tab (roadmap 01 §3.9): one confirmation, then mirror, key and token go.
    func confirmForget(_ i: Int) {
        guard machines.indices.contains(i), i > 0 else { return }
        let m = machines[i]
        let a = NSAlert()
        a.messageText = "Forget \(m.title)?"
        a.informativeText = "Its history on this Mac is deleted and you'll need a new pairing code to connect again."
        a.addButton(withTitle: "Forget")
        a.addButton(withTitle: "Cancel")
        let done: (NSApplication.ModalResponse) -> Void = { [weak self] r in
            guard let self, r == .alertFirstButtonReturn else { return }
            if let j = self.machines.firstIndex(where: { $0.mid == m.mid }) {
                if self.selected == j { self.selected = 0 } else if self.selected > j { self.selected -= 1 }
                self.machines.remove(at: j)
            }
            self.forget(m.mid)
            self.sendWatch()
        }
        if let w = NSApp.keyWindow { a.beginSheetModal(for: w, completionHandler: done) } else { done(a.runModal()) }
    }

    static func openLocalNetworkSettings() {
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_LocalNetwork") {
            NSWorkspace.shared.open(u)
        }
    }

    /// Keys while the popup is open and tabs are on (roadmap 01 §3.2): ⌘1…⌘9 choose a tab, ⌃⇥ and
    /// ⌃⇧⇥ the next and previous one. True when the key was taken.
    func machineKey(_ e: NSEvent) -> Bool {
        guard e.type == .keyDown else { return false }
        let mods = e.modifierFlags.intersection(.deviceIndependentFlagsMask)
        if mods == .command, e.charactersIgnoringModifiers == "n" { toggleConnect(); return true }  // ⌘N: the + (R1b)
        guard machines.count > 1 else { return false }
        if mods == .command, let c = e.charactersIgnoringModifiers, let n = Int(c), (1...9).contains(n) {
            if machines.indices.contains(n - 1) { select(n - 1) }
            return true
        }
        if e.keyCode == 48 && mods.contains(.control) {  // ⇥
            let step = mods.contains(.shift) ? machines.count - 1 : 1
            select((selected + step) % machines.count)
            return true
        }
        return false
    }

    /// Opening the popup: machines connect only now, and until a minute after it closed (D8).
    func machinesOpened() {
        popupOpen = true
        refreshShare()   // "shared with 2 machines" in the status line
        // every tab's status.json again every 2 s (LinkRule): the links' heartbeats tell the app nothing
        linkPoll?.invalidate()
        linkPoll = renderMode ? nil : Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            self?.machines.dropFirst().forEach { $0.pollLink() }
        }
        guard machines.count > 1 else { return }
        for m in machines.dropFirst() { m.refreshCurrent(); m.markOpened(); m.reloadPoints(); m.loadIncidents() }
        startEngine()
    }

    /// Closing it: incidents become seen only on the panes that were on screen; the engine is told
    /// to go idle (it disconnects a minute later).
    func machinesClosed() {
        popupOpen = false
        linkPoll?.invalidate()
        linkPoll = nil
        tabDrag = nil      // a drag that ended outside the strip says nothing
        for m in machines where shownThisOpening.contains(m.mid) {
            if let first = m.incidents.first?.id { m.lastSeenIncident = first }
        }
        sendEngine(["cmd": "idle"])
    }

    /// The engine, started if it is not running (a pin from Recents, a pairing made in the popover).
    func ensureEngine() { startEngine() }

    /// An edit of machines.json (pin, forget, rename): the engine makes it, so it is started for it.
    func engineCommand(_ obj: [String: Any]) {
        if engine == nil { startEngine() }
        sendEngine(obj)
    }

    /// `oomph remote sync --json`, the bundled CLI: the only thing here that talks to other
    /// machines. It writes the mirrors; the app reads them when it says what changed.
    private func startEngine() {
        if engine != nil { sendWatch(); return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-B", cliPath, "remote", "sync", "--json"]
        let inp = Pipe(), out = Pipe()
        p.standardInput = inp
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        let rd = out.fileHandleForReading
        rd.readabilityHandler = { [weak self] h in
            let d = h.availableData
            // at the end of output the handler fires again and again with nothing: it goes now
            if d.isEmpty { h.readabilityHandler = nil; return }
            DispatchQueue.main.async { self?.engineData(d) }
        }
        p.terminationHandler = { [weak self] _ in
            rd.readabilityHandler = nil
            DispatchQueue.main.async { self?.engineEnded() }
        }
        do { try p.run() } catch { return }
        engine = p
        engineIn = inp.fileHandleForWriting
        sendWatch()
    }

    private func sendEngine(_ obj: [String: Any]) {
        guard let h = engineIn, var d = try? JSONSerialization.data(withJSONObject: obj) else { return }
        d.append(0x0A)
        try? h.write(contentsOf: d)
    }

    func sendWatch() {
        sendEngine(["cmd": "watch", "ids": machines.dropFirst().map(\.mid),
                    "focus": machine.isLocal ? NSNull() as Any : machine.mid as Any])
    }

    private func engineData(_ d: Data) {
        guard !d.isEmpty else { return }
        engineBuf.append(d)
        if engineBuf.count > 1 << 20 { engineBuf.removeAll() }
        while let i = engineBuf.firstIndex(of: 0x0A) {
            let line = engineBuf.subdata(in: engineBuf.startIndex..<i)
            engineBuf.removeSubrange(engineBuf.startIndex...i)
            guard let o = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
            let id = o["id"] as? String
            switch o["ev"] as? String {
            case "state":
                engineTries = 0
                machines.first { $0.mid == id }?.refreshCurrent()
            case "changed":
                if let m = machines.first(where: { $0.mid == id }) {
                    m.refreshCurrent()
                    let what = (o["what"] as? [String]) ?? []
                    // only the tab on show reads its history again; another reloads when selected (select → refreshAll):
                    // every followed machine's tick re-parsed its days, shown or not (APP-A-4)
                    if what.contains("samples") || what.contains("ledger") || what.contains("events"),
                       machines.indices.contains(selected), machines[selected] === m { m.reloadPoints() }
                    if what.contains("incidents") { m.loadIncidents() }
                }
            case "machines":
                reloadMachines()
                sendWatch()
            default: break
            }
        }
    }

    /// The engine ended: on its own after the idle minute, or it died. While the popup is open it is
    /// started again, after 1, 2, 4 … at most 60 s.
    private func engineEnded() {
        engine = nil
        engineIn = nil
        engineBuf.removeAll()
        for m in machines.dropFirst() { m.refreshCurrent() }
        guard popupOpen, machines.count > 1 else { engineTries = 0; return }
        engineTries += 1
        let wait = min(60.0, pow(2.0, Double(engineTries - 1)))
        DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
            if let self, self.popupOpen, self.engine == nil { self.startEngine() }
        }
    }

    /// Which tabs fit the strip (roadmap 01 §3.2, simplified): This Mac and the selected tab always;
    /// then the others, most recently chosen first, at least 92 pt each; the rest go behind ».
    func fitTabs(width: CGFloat = 426) -> (visible: [Int], hidden: [Int]) {
        let font = NSFont.systemFont(ofSize: 11.5)
        func natural(_ i: Int) -> CGFloat {
            let w: CGFloat = (machines[i].title as NSString).size(withAttributes: [.font: font]).width
            let cap: CGFloat = i == selected ? 180 : 150
            return min(cap, w + (i == 0 ? 33 : 38))
        }
        let all = Array(machines.indices)
        let total: CGFloat = all.reduce(CGFloat(0)) { $0 + natural($1) + 2 }
        if total <= width { return (all, []) }
        var budget: CGFloat = width - 47 - natural(0) - 2
        if selected != 0 { budget -= max(92, min(natural(selected), 120)) + 2 }
        let others = all.filter { $0 != 0 && $0 != selected }
            .sorted { (lastSelected[machines[$0].mid] ?? -Double($0)) > (lastSelected[machines[$1].mid] ?? -Double($1)) }
        var shown: [Int] = []
        for i in others where budget >= 94 {
            shown.append(i)
            budget -= 94
        }
        let visible = all.filter { $0 == 0 || $0 == selected || shown.contains($0) }
        return (visible, all.filter { !visible.contains($0) })
    }

    // AI reports
    @Published var aiOn = UserDefaults.standard.bool(forKey: "aiOn") { didSet { UserDefaults.standard.set(aiOn, forKey: "aiOn") } }
    @Published var aiProvider = AIProvider(rawValue: UserDefaults.standard.string(forKey: "aiProvider") ?? "") ?? .claude {
        didSet { UserDefaults.standard.set(aiProvider.rawValue, forKey: "aiProvider") }
    }
    @Published var aiRunning = false
    @Published var aiConnecting = false     // `oomph ai-check` confirming a new connection
    @Published var aiConnectError: String?
    let aiRun = AIRun()
    @Published var aiError: String?
    private var aiProcess: Process?
    /// Tokens read or pasted in this session: the keychain is asked at most once per launch.
    private var sessionTokens: [AIProvider: String] = [:]

    // upgrades ("Upgrade" replaces this app with a newer version; "Update" installs the bundled logger)
    @Published var upgradeButton: UpgradeButton = .hidden
    @Published var upgradeCheckError: String?
    @Published var changelog: [ChangelogEntry] = []
    @Published var showChangelog = false
    @Published var optionHeld = false     // ⌥ down while the popup is up: Check becomes a forced Upgrade
    @Published var forceUpgrade = false   // the changelog was opened with ⌥: rebuild main even if it isn't newer
    private var flagsMonitor: Any?
    @Published var loadingChangelog = false
    @Published var building = false
    /// The build's progress and output (APP-A-6): their own observable, so each of up to 400 lines redraws the
    /// drawer's log, not the popup.
    let buildLog = BuildLog()
    @Published var buildError: String?
    @Published var buildVersion = ""
    @Published var alertText: String?
    private var buildProcess: Process?
    var buildCancelled = false
    /// The `oomph upgrade install` this upgrade serves (its id in request.json), or "" (Upgrade.swift).
    var upgradeRequest = ""
    var watchTimer: Timer?
    var launchedObserver: NSObjectProtocol?
    /// The app delegate's: hide the menu-bar item while the new copy starts (true), or show it and the
    /// popup again after a rollback (false).
    var onStepDown: ((Bool) -> Void)?
    private var aiStarted = Date()
    private var aiAborted = false

    var installed: Bool { FileManager.default.fileExists(atPath: "/Library/LaunchDaemons/local.oomph.daemon.plist") }

    static func version(at path: String) -> String? {
        guard let s = try? String(contentsOfFile: path, encoding: .utf8),
              let r = s.range(of: #"VERSION = "([^"]+)""#, options: .regularExpression) else { return nil }
        return String(s[r]).replacingOccurrences(of: "VERSION = ", with: "").replacingOccurrences(of: "\"", with: "")
    }
    var installedVersion: String? { Store.version(at: "/usr/local/libexec/oomph/oomph.py") }
    var bundledVersion: String? { Store.version(at: (Bundle.main.resourcePath ?? "") + "/oomph.py") }
    var needsUpdate: Bool { installed && installedVersion != nil && bundledVersion != nil && installedVersion != bundledVersion }


    var allHistory: Bool { range.isInfinite }


    /// What a later history record's null does not undo (oomph.MERGE_KEEP).
    static let mergeKeep: Set<String> = ["res", "peak", "v", "agent", "user"]

    /// The merge behind loadReservations, without files or the kernel: the records of the history log
    /// merged per key (a later record overrides the fields it has, a null not those of mergeKeep; an
    /// "end" is never undone by a later record of another kind, an "edit" or a newer writer's "grant"),
    /// the ledger's own short history, then the live leases. A live lease whose holder is gone, that
    /// expired or whose queue place lapsed ends there (the logger retires it within a sample; an older
    /// logger may not have yet). A holder in another pid namespace (`holder.ns`, Linux) is not looked
    /// up: its pid means something else here.
    /// `oomph top` does the same (oomph_view.merge_reservations; tools/vectors/chart.json).
    static func mergeReservations(records: Data?, ledger: [String: Any], now: Double,
                                  holderGone: (Int32) -> Bool) -> [Reservation] {
        let h = mergeHistory(records)
        return mergeReservations(history: h.byKey, events: h.events, ledger: ledger, now: now, holderGone: holderGone)
    }

    /// The history log's records merged per reservation (APP-A-5: what depends only on the file, kept while its
    /// stamp is the same; the ledger, the clock and the holders' liveness are applied to it each time).
    static func mergeHistory(_ records: Data?) -> (byKey: [String: Reservation], events: [String: String]) {
        var byKey: [String: Reservation] = [:]
        var events: [String: String] = [:]
        if let d = records {
            var merged: [String: [String: Any]] = [:]
            var order: [String] = []
            for line in d.split(separator: 0x0A) {
                guard let o = (try? JSONSerialization.jsonObject(with: Data(line))) as? [String: Any],
                      let r = Reservation(o) else { continue }
                let ev = (o["event"] as? String) ?? "end"
                if var m = merged[r.id] {
                    if ev == "end" || events[r.id] != "end" {
                        for (f, x) in o where !(x is NSNull && mergeKeep.contains(f)) { m[f] = x }
                        merged[r.id] = m
                        events[r.id] = ev
                    }
                } else {
                    merged[r.id] = o; events[r.id] = ev; order.append(r.id)
                }
            }
            for k in order { if let o = merged[k], let r = Reservation(o) { byKey[k] = r } }
        }
        return (byKey, events)
    }

    static func mergeReservations(history: [String: Reservation], events: [String: String], ledger: [String: Any],
                                  now: Double, holderGone: (Int32) -> Bool) -> [Reservation] {
        var byKey = history
        for h in (ledger["history"] as? [[String: Any]]) ?? [] {
            if let r = Reservation(h), byKey[r.id] == nil { byKey[r.id] = r }
        }
        for (pos, l) in ((ledger["leases"] as? [[String: Any]]) ?? []).enumerated() {
            guard var r = Reservation(l) else { continue }
            r.queue = pos
            let seen = (l["seen"] as? NSNumber)?.doubleValue ?? r.requested
            let h = l["holder"] as? [String: Any]
            let ns: Any? = h?["ns"]
            let pid: Int32 = (ns == nil || ns is NSNull) ? ((h?["pid"] as? NSNumber)?.int32Value ?? 0) : 0
            if let e = r.expires, r.granted != nil, e < now { r.ended = e; r.outcome = "expired" }
            else if r.granted == nil, now - seen > 180 { r.ended = seen + 180; r.outcome = "lapsed" }
            else if pid > 0, holderGone(pid) { r.ended = max(seen, r.granted ?? r.requested); r.outcome = "holder_gone" }
            byKey[r.id] = r
        }
        // an edit record whose reservation neither ended nor is live: the ledger was reset under it
        for (k, ev) in events where ev != "end" && byKey[k]?.live == true {
            if !((ledger["leases"] as? [[String: Any]]) ?? []).contains(where: { Reservation($0)?.id == k }),
               var r = byKey[k] {
                r.ended = r.segments.last?.t ?? r.requested; r.outcome = "unknown"
                byKey[k] = r
            }
        }
        let keep = now - 14 * 86400
        return byKey.values.filter { ($0.ended ?? now) >= keep }
    }


    /// Thins the history so its resolution falls with age: buckets max(30 s, age/720) wide, each
    /// keeping its worst point (spikes survive). Fine enough for any linear range at 720 px and
    /// for the log axis, small enough (a few thousand points) to remap on every animation frame.
    /// Longer than this without a sample is a gap (the logger samples every 30 s; the report uses 5 min).
    static let gapSeconds: Double = 300

    /// Stretches without samples in the history as logged (before thinning), and from the last
    /// sample to now. Shared with `oomph top` (tools/vectors/chart.json).
    static func findGaps(_ all: [Point], now: Double) -> [Gap] {
        var gaps: [Gap] = []
        for i in all.indices.dropFirst() where all[i].id - all[i - 1].id > Store.gapSeconds {
            gaps.append(Gap(from: all[i - 1].id, to: all[i].id))
        }
        if let last = all.last, now - last.id > Store.gapSeconds { gaps.append(Gap(from: last.id, to: now)) }
        return gaps
    }

    /// Shared with `oomph top`, like worst (tools/vectors/chart.json). `aggregate`: a bucket's other resources too
    /// (the switch; the vectors force it, so "net_row" tests the path the chart draws).
    static func multires(_ pts: [Point], now: Double, aggregate: Bool = true) -> [Point] {
        var out: [Point] = []
        var j = pts.count - 1
        while j >= 0 {
            let width = max(30, (now - pts[j].id) / 720)
            var i = j
            // never across a gap: a bucket spanning one would bridge it
            while i > 0 && pts[i - 1].id > pts[j].id - width && pts[i].id - pts[i - 1].id <= gapSeconds { i -= 1 }
            out.append(worst(pts[i...j], aggregate: aggregate))
            j = i - 1
        }
        return out.reversed()
    }

    /// The worst point of a bucket, so spikes survive downsampling (the charts' `reduce`), with the switch.
    static func worst(_ slice: ArraySlice<Point>) -> Point { worst(slice, aggregate: true) }
    /// ... and with `aggregate` its other resources' (Point.aggregate) whatever the switch.
    static func worst(_ slice: ArraySlice<Point>, aggregate: Bool) -> Point {
        guard slice.count > 1 else { return slice.first! }
        let w = slice.max { ($0.app + $0.comp + $0.swap) < ($1.app + $1.comp + $1.swap) }!
        var p = Point(id: w.id, date: w.date, wired: w.wired, app: w.app, comp: w.comp,
                      swap: w.swap, away: slice.contains { $0.away }, kills: slice.reduce(0) { $0 + $1.kills })
        if slice.contains(where: { !$0.stall.isNaN }) {  // a Linux machine's stall time: the highest of the bucket
            func top(_ k: KeyPath<Point, Float>) -> Float { slice.map { $0[keyPath: k] }.filter { !$0.isNaN }.max() ?? .nan }
            p.stall = top(\.stall); p.stallFull = top(\.stallFull); p.stallLimit = top(\.stallLimit)
        }
        if aggregate { p.aggregate(slice) }
        return p
    }


    // MARK: actions
    func runPrivileged(_ script: String, completion: @escaping (String?) -> Void) {
        guard let res = Bundle.main.resourcePath else { return }
        busy = true
        DispatchQueue.global().async {
            let r = Admin.run([res + "/" + script],
                              prompt: "\(brand) needs administrator rights to install or remove its memory-logging daemon.")
            DispatchQueue.main.async {
                self.busy = false
                if let e = r.error, !r.cancelled { completion(e) } else { completion(nil) }
                DispatchQueue.main.asyncAfter(deadline: .now() + 3) { self.local.refreshAll() }
            }
        }
    }

    func setLaunchAtLogin(_ on: Bool) {
        if on {
            let exe = Bundle.main.executablePath ?? ""
            let plist: [String: Any] = ["Label": agentLabel, "ProgramArguments": [exe], "RunAtLoad": true,
                                        "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua"]
            try? FileManager.default.createDirectory(atPath: NSHomeDirectory() + "/Library/LaunchAgents", withIntermediateDirectories: true)
            (plist as NSDictionary).write(toFile: agentPlist, atomically: true)
        } else {
            try? FileManager.default.removeItem(atPath: agentPlist)
        }
        launchAtLogin = FileManager.default.fileExists(atPath: agentPlist)
    }

    func open(_ inc: Incident) {
        // always re-render, so old incidents show in the current report design; another machine's is
        // drawn here from its data, fetched for it (R2, roadmap 01 §4.8)
        runCLI(machineArgs + ["incident", inc.id, "--html"])
    }

    /// The CLI's words for the selected tab: nothing for This Mac, `--machine <mirror>` for another one.
    var machineArgs: [String] { machine.isLocal ? [] : ["--machine", machine.mid] }

    // Reports are drawn by the CLI bundled with this app (reading the logs needs no
    // privileges), so they always match the app's version, even before Update.
    var cliPath: String {
        // the launcher (ARCH-1), which imports oomph.py from the bundle's bytecode (ARCH-2); oomph.py where a bundle
        // has none. The installed CLI only where the bundle has neither, and only of this app's minor (1.16.0: a
        // minor is a format line; another one's flags and files are not this app's): else the bundle's path, and
        // the run fails rather than ask another format
        let res = Bundle.main.resourcePath ?? ""
        let fm = FileManager.default
        for p in [res + "/oomph", res + "/oomph.py"] where fm.fileExists(atPath: p) { return p }
        func minor(_ v: String?) -> String? { v.map { $0.split(separator: ".").prefix(2).joined(separator: ".") } }
        if let mine = minor(bundledVersion), minor(installedVersion) == mine {
            for p in ["/usr/local/libexec/oomph/oomph", "/usr/local/libexec/oomph/oomph.py"] where fm.fileExists(atPath: p) { return p }
        }
        return res + "/oomph"
    }

    func runCLI(_ args: [String]) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-B", cliPath] + args
        try? p.run()
    }

    // MARK: Upgrades

    let defaults = UserDefaults.standard
    var upgradeAuto: Bool {
        get { defaults.object(forKey: "upgradeAuto") as? Bool ?? true }   // on by default
        set { defaults.set(newValue, forKey: "upgradeAuto"); objectWillChange.send() }
    }
    var availableVersion: String { defaults.string(forKey: "upgradeAvailable") ?? "" }
    var availableCommit: String { defaults.string(forKey: "upgradeAvailableCommit") ?? "" }
    var lastUpgradeCheck: Double { defaults.double(forKey: "upgradeLastCheck") }
    var bundleCommit: String { Bundle.main.object(forInfoDictionaryKey: "OOMPHCommit") as? String ?? "" }

    /// A newer version that was found earlier and not skipped (it survives closing the popup).
    /// Newer than this app, not just different: an app built or installed another way (build-app.sh,
    /// a copy) must not offer the version an older app had found as an "upgrade".
    var rememberedUpgrade: Bool {
        !availableCommit.isEmpty && availableCommit != defaults.string(forKey: "upgradeSkipped")
            && !bundleCommit.hasPrefix(availableCommit) && availableVersion != bundledVersion
            && Store.isNewer(availableVersion, than: bundledVersion ?? "")
    }

    /// "1.9.6" → [1, 9, 6, 0]; "1.9.6-3-gabc1234" → [1, 9, 6, 3]; "-dirty" ignored. nil when it isn't one.
    static func versionKey(_ v: String) -> [Int]? {
        var parts: [Substring] = v.split(separator: "-")
        if parts.last == "dirty" { parts.removeLast() }
        guard let head = parts.first else { return nil }
        let nums: [Int] = head.split(separator: ".").compactMap { Int($0) }
        guard nums.count == 3, nums.count == head.split(separator: ".").count else { return nil }
        let ahead: Int = parts.count >= 3 ? (Int(parts[1]) ?? 0) : 0
        return nums + [ahead]
    }

    /// Whether version `a` comes after `b`; when either isn't a version, whether they differ (as before).
    static func isNewer(_ a: String, than b: String) -> Bool {
        guard let x = versionKey(a), let y = versionKey(b) else { return a != b }
        return x.lexicographicallyPrecedes(y) == false && x != y
    }

    /// Forget a remembered "upgrade" that isn't newer than this app.
    private func dropStaleUpgrade() {
        if !availableCommit.isEmpty && !rememberedUpgrade && availableCommit != defaults.string(forKey: "upgradeSkipped") {
            defaults.removeObject(forKey: "upgradeAvailable")
            defaults.removeObject(forKey: "upgradeAvailableCommit")
        }
    }

    /// Every time the popup opens: tools once a day, then the button, then the daily check
    /// (no background timer — it only runs while you look).
    func popupOpened() {
        if upgradeButton == .upToDate { upgradeButton = .check }
        watchOption()
        let now = Date().timeIntervalSince1970  // real time: what is saved and scheduled, never a render's clock
        if now - defaults.double(forKey: "upgradeToolsChecked") > 86400 {
            runUpgradeCLI(["tools", "--json"]) { [weak self] data, _ in
                guard let self else { return }
                let ok = ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["ok"] as? Bool ?? false
                self.defaults.set(ok, forKey: "upgradeToolsOK")
                self.defaults.set(now, forKey: "upgradeToolsChecked")
                self.continueUpgradeSetup()
            }
        } else {
            continueUpgradeSetup()
        }
    }

    private func continueUpgradeSetup() {
        guard defaults.bool(forKey: "upgradeToolsOK") else { upgradeButton = .hidden; return }
        dropStaleUpgrade()
        if upgradeButton == .hidden || (upgradeButton == .upgrade && !rememberedUpgrade) {
            upgradeButton = rememberedUpgrade ? .upgrade : .check
        }
        if upgradeAuto && Date().timeIntervalSince1970 - lastUpgradeCheck > 86400 && upgradeButton != .checking && !building {
            checkForUpgrade(manual: false)
        }
    }

    func checkForUpgrade(manual: Bool) {
        upgradeButton = .checking
        upgradeCheckError = nil
        runUpgradeCLI(["check", "--json"]) { [weak self] data, status in
            guard let self else { return }
            guard status == 0, let r = try? JSONDecoder().decode(UpgradeCheck.self, from: data) else {
                let e = ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["error"] as? String
                self.upgradeCheckError = e ?? "the check failed"
                self.upgradeButton = self.rememberedUpgrade ? .upgrade : .check
                return
            }
            self.defaults.set(Date().timeIntervalSince1970, forKey: "upgradeLastCheck")
            if r.newer {
                self.defaults.set(r.available, forKey: "upgradeAvailable")
                self.defaults.set(r.commit, forKey: "upgradeAvailableCommit")
                // the daily check doesn't offer a skipped version again; pressing Check does
                let skipped = r.commit == self.defaults.string(forKey: "upgradeSkipped")
                self.upgradeButton = (manual || !skipped) ? .upgrade : .check
                if manual && skipped { self.defaults.removeObject(forKey: "upgradeSkipped") }
            } else {
                self.defaults.removeObject(forKey: "upgradeAvailable")
                self.defaults.removeObject(forKey: "upgradeAvailableCommit")
                self.upgradeButton = .upToDate
            }
        }
    }

    /// Follow the ⌥ key while the app is active (the popup is its key window).
    func watchOption() {
        optionHeld = NSEvent.modifierFlags.contains(.option)
        guard flagsMonitor == nil else { return }
        flagsMonitor = NSEvent.addLocalMonitorForEvents(matching: .flagsChanged) { [weak self] e in
            let down: Bool = e.modifierFlags.contains(.option)
            if self?.optionHeld != down { self?.optionHeld = down }
            return e
        }
    }

    func openUpgrade(force: Bool = false) {
        forceUpgrade = force
        showChangelog = true
        loadingChangelog = true
        changelog = []
        runUpgradeCLI(["log", "--json"]) { [weak self] data, status in
            guard let self else { return }
            self.loadingChangelog = false
            if status == 0, let entries = try? JSONDecoder().decode([ChangelogEntry].self, from: data) {
                if entries.isEmpty && !self.forceUpgrade {  // nothing newer after all: say so instead of an empty changelog
                    self.showChangelog = false
                    self.defaults.removeObject(forKey: "upgradeAvailable")
                    self.defaults.removeObject(forKey: "upgradeAvailableCommit")
                    self.upgradeButton = .upToDate
                    return
                }
                self.changelog = entries
                if let top = entries.first {  // the newest is what will be installed
                    self.defaults.set(top.version, forKey: "upgradeAvailable")
                    self.defaults.set(top.commit, forKey: "upgradeAvailableCommit")
                }
            } else {
                let e = ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["error"] as? String
                self.showChangelog = false
                self.alertText = "Couldn't load the changelog: " + (e ?? "unknown error")
            }
        }
    }

    func skipThisVersion() {
        defaults.set(availableCommit, forKey: "upgradeSkipped")
        showChangelog = false
        upgradeButton = .check
    }

    /// Clone/checkout, build-app.sh into a staging folder (progress streamed), then the checked swap
    /// (Upgrade.swift). It signs with this app's own certificate when the keychain has it, else ad hoc.
    func upgradeNow() {
        showChangelog = false
        guard !building else { return }
        building = true
        buildError = nil
        buildLog.lines = []
        buildCancelled = false
        buildVersion = availableVersion
        buildLog.progress = "Starting"
        UpgradeStatus.set("building", ["progress": "Starting", "from": bundledVersion ?? "", "to": buildVersion], request: upgradeRequest)
        DispatchQueue.global().async { [weak self] in
            let sign = Signing.forUpgrade()  // `security find-identity`: off the main thread
            DispatchQueue.main.async { self?.startBuild(sign) }
        }
    }

    private func startBuild(_ sign: (identity: String?, note: String)) {
        guard building, !buildCancelled else { return }
        buildLog.lines.append(sign.note)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-B", cliPath, "upgrade", "build"]
        var env = ProcessInfo.processInfo.environment
        env["CODESIGN_IDENTITY"] = sign.identity ?? "-"
        p.environment = env
        let out = Pipe()
        p.standardOutput = out
        p.standardError = out
        var buffer = Data()
        var builtApp: String?
        var builtCommit = ""
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty else { return }
            buffer.append(d)
            while let nl = buffer.firstIndex(of: 0x0a) {
                let line = buffer.subdata(in: buffer.startIndex..<nl)
                buffer.removeSubrange(buffer.startIndex...nl)
                let j = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any]
                let text = String(data: line, encoding: .utf8) ?? ""
                DispatchQueue.main.async {
                    guard let self else { return }
                    guard let j else { self.buildLog.lines.append(text); return }
                    if let v = j["version"] as? String { self.buildVersion = v }
                    if let m = j["progress"] as? String {
                        self.buildLog.progress = m
                        UpgradeStatus.set("building", ["progress": m, "from": self.bundledVersion ?? "", "to": self.buildVersion])
                    }
                    if let l = j["line"] as? String { self.buildLog.lines.append(l) }
                    if let e = j["error"] as? String { self.buildError = e }
                    if let a = j["done"] as? String { builtApp = a; builtCommit = j["commit"] as? String ?? "" }
                    if self.buildLog.lines.count > 400 { self.buildLog.lines.removeFirst(self.buildLog.lines.count - 400) }
                }
            }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self else { return }
                out.fileHandleForReading.readabilityHandler = nil
                self.buildProcess = nil
                if self.buildCancelled { self.building = false; return }
                if proc.terminationStatus == 0, let app = builtApp {
                    self.installUpgrade(app, commit: builtCommit, identity: sign.identity)
                } else {
                    self.buildError = self.buildError ?? "The build failed (exit \(proc.terminationStatus))."
                    UpgradeStatus.set("failed", ["error": self.buildError ?? ""])
                }
            }
        }
        do { try p.run(); buildProcess = p } catch {
            buildError = "Couldn't start the build: \(error.localizedDescription)"
            UpgradeStatus.set("failed", ["error": buildError ?? ""])
        }
    }

    func cancelBuild() {
        buildCancelled = true
        buildProcess?.terminate()
        building = false
        UpgradeStatus.set("cancelled")
    }

    func closeBuild() { building = false; buildError = nil }

    /// Runs `oomph upgrade …` from the bundled CLI off the main thread; hands back stdout.
    func runUpgradeCLI(_ args: [String], done: @escaping (Data, Int32) -> Void) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-B", cliPath, "upgrade"] + args
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        DispatchQueue.global().async {
            do { try p.run() } catch { DispatchQueue.main.async { done(Data(), -1) }; return }
            let d = out.fileHandleForReading.readDataToEndOfFile()  // read before waiting: no full-pipe stall
            p.waitUntilExit()
            DispatchQueue.main.async { done(d, p.terminationStatus) }
        }
    }

    // MARK: AI settings + report

    func aiModel(_ p: AIProvider) -> String { UserDefaults.standard.string(forKey: "aiModel." + p.rawValue) ?? p.defaultModel }
    func setAIModel(_ m: String, _ p: AIProvider) { UserDefaults.standard.set(m, forKey: "aiModel." + p.rawValue) }
    var ollamaURL: String {
        get { UserDefaults.standard.string(forKey: "ollamaURL") ?? "http://localhost:11434" }
        set { UserDefaults.standard.set(newValue, forKey: "ollamaURL") }
    }
    /// Reports include an AI analysis from this provider. Connect switches it on only once the token
    /// is saved, so this needs no look into the keychain (which would ask for access, 1.9.9).
    var aiConnected: Bool { aiOn }

    /// The token for a report: this session's, else the keychain's (the one read that may ask, once
    /// per launch; "Always Allow" makes it once per build). nil: aiError says why.
    func reportToken(_ p: AIProvider) -> String? {
        if !p.needsToken { return "" }
        if let t = sessionTokens[p], !t.isEmpty { return t }
        let (t, st) = Keychain.get(p.rawValue)
        if let t, !t.isEmpty {
            sessionTokens[p] = t
            return t
        }
        if st == errSecItemNotFound || st == errSecSuccess || st == errSecDecode {
            aiOn = false   // nothing to report with: connected no more, the dialog asks for the key
            aiError = "The \(p.title) key is no longer in your keychain, so this report has no AI analysis. "
                + "Connect again with the key."
        } else {
            aiError = "The keychain didn't hand over the \(p.title) key. Try Report again and allow access, "
                + "or disconnect and connect again with the key."
        }
        return nil
    }

    /// Connect: confirm the provider takes the token and knows the model (one cheap request
    /// via `oomph ai-check`, no tokens spent), then save the token and switch AI reports on.
    func connectAI(_ p: AIProvider, token: String, model: String, url: String, done: @escaping (Bool) -> Void) {
        aiConnecting = true
        aiConnectError = nil
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        var args = ["-I", "-B", cliPath, "ai-check", "--provider", p.rawValue]
        if !model.isEmpty { args += ["--model", model] }
        if p == .ollama { args += ["--base-url", url] }
        proc.arguments = args
        var env = ProcessInfo.processInfo.environment
        env["OOMPH_AI_TOKEN"] = token  // via the environment, not argv
        proc.environment = env
        let out = Pipe()
        proc.standardOutput = out
        proc.standardError = FileHandle.nullDevice
        DispatchQueue.global().async {
            var reply: [String: Any] = [:]
            do {
                try proc.run()
                let d = out.fileHandleForReading.readDataToEndOfFile()
                proc.waitUntilExit()
                let last = String(decoding: d, as: UTF8.self).split(separator: "\n").last.map(String.init) ?? ""
                reply = (try? JSONSerialization.jsonObject(with: Data(last.utf8)) as? [String: Any]) ?? [:]
            } catch {
                reply = ["error": "couldn't run the check: \(error.localizedDescription)"]
            }
            DispatchQueue.main.async {
                self.aiConnecting = false
                guard reply["ok"] as? Bool == true else {
                    self.aiConnectError = (reply["error"] as? String) ?? "the connection check failed"
                    done(false)
                    return
                }
                if p.needsToken {
                    Keychain.set(token, p.rawValue)
                    self.sessionTokens[p] = token
                }
                self.setAIModel(model.isEmpty ? (reply["model"] as? String ?? "") : model, p)
                if p == .ollama { self.ollamaURL = url }
                self.aiProvider = p
                self.aiOn = true
                done(true)
            }
        }
    }

    /// Disconnect: reports go back to plain HTML, and the token is forgotten (here and in the
    /// keychain): a reconnect takes it pasted again, as Update takes the password only when used.
    /// Only this build's item can be deleted without a prompt (Keychain.forget): an earlier build's
    /// stays in the login keychain until the user deletes it in Keychain Access.
    func disconnectAI() {
        aiOn = false
        aiConnectError = nil
        for p in AIProvider.allCases where p.needsToken {
            sessionTokens[p] = nil
            if !renderMode { Keychain.forget(p.rawValue) }
        }
    }

    var aiSummary: String {
        let m = aiModel(aiProvider)
        return aiProvider.title + (m.isEmpty ? "" : " · " + m)
    }

    func runReport() {
        if aiRunning { return }
        // another machine's report is drawn here from its data (R2); its AI analysis only where it allows it (D7)
        if aiConnected && machine.allowsAI { runAIReport() } else { runCLI(machineArgs + ["html", "--last", "24h", "--open"]) }
    }

    func runAIReport() {
        aiError = nil   // a second identical failure is news again
        guard let token = reportToken(aiProvider) else {
            if !aiOn { runCLI(machineArgs + ["html", "--last", "24h", "--open"]) }  // the key is gone: the plain report still opens
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        var args = ["-I", "-B", cliPath] + machineArgs + ["ai-report", "--provider", aiProvider.rawValue, "--last", "24h", "--open"]
        let model = aiModel(aiProvider)
        if !model.isEmpty { args += ["--model", model] }
        if aiProvider == .ollama { args += ["--base-url", ollamaURL] }
        p.arguments = args
        var env = ProcessInfo.processInfo.environment
        env["OOMPH_AI_TOKEN"] = token  // via the environment, not argv
        p.environment = env
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        var buffer = Data()
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty else { return }
            buffer.append(d)
            while let nl = buffer.firstIndex(of: 0x0a) {
                let line = buffer.subdata(in: buffer.startIndex..<nl)
                buffer.removeSubrange(buffer.startIndex...nl)
                guard let j = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else { continue }
                DispatchQueue.main.async {
                    guard let self else { return }
                    if let m = j["progress"] as? String { self.aiRun.progress = m }
                    if let e = j["error"] as? String, !self.aiAborted { self.aiError = "AI report failed: " + e }
                }
            }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self else { return }
                out.fileHandleForReading.readabilityHandler = nil
                self.aiRunning = false
                self.aiProcess = nil
                if proc.terminationStatus != 0 && !self.aiAborted && self.aiError == nil {
                    self.aiError = "AI report failed (exit \(proc.terminationStatus))."
                }
            }
        }
        do {
            aiAborted = false
            aiError = nil
            aiStarted = Date()
            aiRun.progress = "Starting"
            try p.run()
            aiProcess = p
            aiRunning = true
        } catch {
            aiError = "Couldn't start the AI report: \(error.localizedDescription)"
        }
    }

    func abortAI() {
        aiAborted = true
        aiProcess?.terminate()
    }

    func aiTooltip(_ progress: String) -> String {
        let s = Int(Date().timeIntervalSince(aiStarted))
        return "\(progress) · \(s / 60):" + String(format: "%02d", s % 60) + " · \(aiSummary)"
    }
}


/// A command run as root behind the administrator prompt (APP-B-6 step 2: two hand-built AppleScripts before). Every
/// argument goes to the shell as AppleScript's `quoted form of`, so no argument is ever read by it: a path with a
/// quote or a space, a word from elsewhere, stays one argument.
enum Admin {
    /// An AppleScript string literal of `s`: its backslashes and double quotes escaped.
    static func literal(_ s: String) -> String {
        "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
    }

    /// The script that runs `argv` (`admin`: behind the administrator prompt, with `prompt`).
    static func script(_ argv: [String], prompt: String, admin: Bool = true) -> String {
        let cmd = argv.map { "quoted form of " + literal($0) }.joined(separator: " & \" \" & ")
        return "do shell script " + cmd + (admin ? " with prompt " + literal(prompt) + " with administrator privileges" : "")
    }

    /// Runs `argv` as root; blocks, so call it off the main thread. `out`: what it printed; `error`: AppleScript's
    /// message when it failed, `cancelled` when the person closed the prompt (-128).
    static func run(_ argv: [String], prompt: String) -> (out: String?, error: String?, cancelled: Bool) {
        var err: NSDictionary?
        let out = NSAppleScript(source: script(argv, prompt: prompt))?.executeAndReturnError(&err)
        guard let e = err else { return (out?.stringValue, nil, false) }
        return (nil, (e[NSAppleScript.errorMessage] as? String) ?? "failed", (e[NSAppleScript.errorNumber] as? Int) == -128)
    }
}

// MARK: - Views
