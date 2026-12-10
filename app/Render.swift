import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

@MainActor
func renderPopup(to path: String, dark: Bool, ai: String = "", mirror: String? = nil) {
    renderMode = true
    let store = Store()
    // `--mirror DIR` draws another machine's mirror (…/machines/<mid>/, as `oomph remote sync` writes it)
    if let dir = mirror { store.machines.append(MachineStore(mirror: dir)); store.selected = 1 }
    // with `-machinesUI YES`: the tabs of OOMPH_MACHINES_DIR, opened by the opening rule
    // (`-selectedMachine MID` is the remembered tab)
    if mirror == nil {
        store.local.refreshCurrent()
        store.local.loadIncidents()
        store.applyOpeningRule()
        // a render is the popup just opened (roadmap 01 §3.6); `-openedAgo S` draws it S seconds later
        let opened: Double = wallNow() - UserDefaults.standard.double(forKey: "openedAgo")
        for m in store.machines.dropFirst() { m.refreshCurrent(); m.markOpened(at: opened); m.loadIncidents() }
    }
    if mirror == nil { renderConnect(store, ai) }
    store.machine.refreshCurrent()
    store.machine.loadIncidents()
    if ai != "loading" { store.machine.reloadPoints(sync: true) }  // `--ai loading` draws the spinner
    // with `-resourcesUI YES` (and `-selectedResources "(memory,cpu)" -focusResource cpu`): opened on trouble,
    // as the popup opens; `--ai lvl:N` draws compact level N (02 §3.7.5)
    store.resourcesOpened()
    if ai.hasPrefix("lvl:") { store.compactLevel = min(max(Int(ai.dropFirst(4)) ?? 0, 0), 5) }
    // `--ai callout|on|running` draws the AI states (render only; nothing is saved)
    if ai == "on" || ai == "running" { store.aiOn = true; store.aiProvider = .ollama }
    // `--ai connected:claude|openai|ollama`, `connecting`, `dialog-connected`, `dialog-error` (render only)
    if ai.hasPrefix("connected:") { store.aiOn = true; store.aiProvider = AIProvider(rawValue: String(ai.dropFirst(10))) ?? .claude }
    if ai == "connecting" { store.aiConnecting = true }
    if ai == "dialog-connected" { store.aiOn = true; store.aiProvider = .claude }
    if ai == "dialog-error" { store.aiConnectError = "api.anthropic.com returned 401: invalid x-api-key" }
    if ai == "running" { store.aiRunning = true; store.aiRun.progress = "Tracing WebKit.GPU" }
    // `--ai upgrade|changelog|build` draws the upgrade states (render only)
    if ai == "upgrade" { store.upgradeButton = .upgrade }
    if ai == "check" { store.upgradeButton = .check }
    if ai == "checking" { store.upgradeButton = .checking }
    if ai == "uptodate" { store.upgradeButton = .upToDate }
    if ai.hasPrefix("hover:") || ai.hasPrefix("hoverlog:") {
        // `hover:X`, `hover:X:6h` (the 6 h range, below)
        renderHoverX = Double(ai.split(separator: ":").dropFirst().first ?? "").map { CGFloat($0) }
        if ai.hasPrefix("hoverlog:") { store.range = .infinity }
    }
    if ai.hasPrefix("blend:") { renderBlend = Double(ai.dropFirst(6)) }
    if ai.hasPrefix("rowhover:") { renderResRowHover = Int(ai.dropFirst(9)) }  // the pointer on a row of the list
    if ai.hasPrefix("rhover:") {  // rhover:X:Y — the reservation strip's tooltip at (X, Y) in strip points
        let v = ai.split(separator: ":").dropFirst().compactMap { Double($0) }
        if v.count >= 2 { renderStripHover = CGPoint(x: v[0], y: v[1]) }
    }
    if ai == "log" { store.range = .infinity }  // the ∞ range: all history on a log time axis
    if ai == "6h" || ai.hasSuffix(":6h") { store.range = 6 * 3600 }    // e.g. `--ai 6h`, `--ai rhover:200:20:6h`
    if ai == "1h" || ai.hasSuffix(":1h") { store.range = 3600 }
    if ai == "changelog" {
        store.upgradeButton = .upgrade
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-B", store.cliPath, "upgrade", "log", "--json"]
        let out = Pipe(); p.standardOutput = out
        try? p.run()
        let d = out.fileHandleForReading.readDataToEndOfFile(); p.waitUntilExit()
        store.changelog = (try? JSONDecoder().decode([ChangelogEntry].self, from: d)) ?? []
        store.showChangelog = true
    }
    if ai == "build" {
        store.building = true; store.buildVersion = "1.5.0"; store.buildLog.progress = "Compiling \(brand) 1.5.0"
        store.buildLog.lines = ["==> Compiling \(brand) 1.5.0", "app/oomph.swift:42: note: building for macOS 14"]
    }
    // `--ai tour:N` draws step N of the guided tour (1-based), on the selected tab (a Linux tab's in its words, L3)
    let tour = ai.hasPrefix("tour:") ? Int(ai.dropFirst(5)).map { $0 - 1 } : nil
    let view = PopoverView(store: store, showAI: ["callout", "dialog-connected", "dialog-error"].contains(ai), showTopApps: ai == "top",
                           tourStep: tour, showAllReservations: ai == "resmore", showRemedy: ai == "remedy")
        .background(Color(nsColor: .windowBackgroundColor))
        .frame(minHeight: store.connectShown ? 820 : nil, alignment: .top)  // room for the popover under the +
        .environment(\.colorScheme, dark ? .dark : .light)
    let r = ImageRenderer(content: view)
    r.scale = 2
    guard let cg = r.cgImage,
          let png = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:]) else { return }
    try? png.write(to: URL(fileURLWithPath: path))
}

/// `oomph --render-chip out.png [--dark]`: the menu-bar chip as the resources draw it (02 §3.5, §15.13, D9),
/// on a menu bar's grey at 4×. Top row: the body on the verdict's memory level (Normal, tight, critical) and
/// logging off; bottom row: the same with the critical disk's disc (31 pt wide). Each chip is drawn into a
/// bitmap of its own first, as the menu bar does, so its halo cuts only the chip.
@MainActor
func renderChip(to path: String, dark: Bool) {
    renderMode = true
    let look = NSAppearance(named: dark ? .darkAqua : .aqua)!
    NSApplication.shared.appearance = look
    let cells: [(running: Bool, body: Pressure, label: String?, mark: Int)] = [
        (true, .normal, "18G", 0), (true, .warn, "4.2G", 0), (true, .critical, "0.6G", 0), (false, .normal, nil, 0),
        (true, .normal, "18G", 2), (true, .warn, "4.2G", 2), (true, .critical, "0.6G", 2)]
    let scale: CGFloat = 4, cw: CGFloat = 44, ch: CGFloat = 26, pad: CGFloat = 4
    let w: CGFloat = 4 * cw + 2 * pad, h: CGFloat = 2 * ch + 2 * pad
    func bitmap(_ size: NSSize) -> NSBitmapImageRep? {
        let r = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * scale), pixelsHigh: Int(size.height * scale),
                                 bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                 colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)
        r?.size = size
        return r
    }
    func drawn(into rep: NSBitmapImageRep, _ body: () -> Void) {
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        look.performAsCurrentDrawingAppearance(body)
        NSGraphicsContext.restoreGraphicsState()
    }
    guard let out = bitmap(NSSize(width: w, height: h)) else { return }
    var chips: [(NSBitmapImageRep, NSRect)] = []
    for (i, c) in cells.enumerated() {
        let img = ChipIcon.make(running: c.running, pressure: c.body, label: c.label, mark: c.mark)
        guard let rep = bitmap(img.size) else { return }
        drawn(into: rep) { img.draw(in: NSRect(origin: .zero, size: img.size)) }
        let row: CGFloat = i < 4 ? 0 : 1, col: CGFloat = CGFloat(i < 4 ? i : i - 4)
        let x: CGFloat = pad + col * cw + (cw - img.size.width) / 2
        let y: CGFloat = h - pad - (row + 1) * ch + (ch - img.size.height) / 2
        chips.append((rep, NSRect(x: x, y: y, width: img.size.width, height: img.size.height)))
    }
    drawn(into: out) {
        (dark ? NSColor(white: 0.17, alpha: 1) : NSColor(white: 0.93, alpha: 1)).setFill()
        NSRect(x: 0, y: 0, width: w, height: h).fill()
        for (rep, r) in chips { rep.draw(in: r, from: .zero, operation: .sourceOver, fraction: 1, respectFlipped: false, hints: nil) }
    }
    guard let png = out.representation(using: .png, properties: [:]) else { return }
    try? png.write(to: URL(fileURLWithPath: path))
}

/// The + and its popover in a render (roadmap 01 §3.13), with `-machinesUI YES`: `--ai add`, `addhover`,
/// `nearby`, `addtype[:TEXT]`, `addssh[:TARGET]`, `pair[:link]`, `link[:URL]`, `addconnecting`, `adderr:CODE`, `ask`, `paired[:other]`,
/// `share[:off|update|activate]`, `sharepending`, `sharecode`. Recents come from OOMPH_MACHINES_DIR; everything else here
/// is invented. `--ai tour:4` is the tour's Machines step.
@MainActor
func renderConnect(_ store: Store, _ ai: String) {
    let d = store.draft
    let parts = ai.split(separator: ":", maxSplits: 1).map(String.init)
    let what = parts.first ?? "", arg = parts.count > 1 ? parts[1] : ""
    let now = wallNow()
    let fp = "sha256:328861212bbe5cc89a48359f4426b50b" + String(repeating: "0", count: 32)
    var share = ShareStatus(on: true, port: 6674, networks: [.init(iface: "en0", net: "192.168.1.0/24", router: "192.168.1.1")],
                            any_network: false,
                            clients: [.init(id: "c-4f2a9d10", name: "sams-macbook-pro", paired: now - 3 * 86400, last_seen: now - 40,
                                            last_addr: "192.168.1.12"),
                                      .init(id: "c-91be03f7", name: "air", paired: now - 30 * 86400, last_seen: now - 14 * 86400,
                                            last_addr: "192.168.1.40")],
                            reading: [.init(client: "c-4f2a9d10", peer: "192.168.1.12", since: now - 1800)],
                            pairing: .init(active: false, expires: nil, left: nil), fp: fp, host: "studio.local",
                            service: true, more: 0)
    store.known = MachineEntry.loadAll(machinesDir)
    switch what {
    case "add", "addhover":
        renderRowHover = what == "addhover"
    case "nearby":  // "On this network": Macs found through Bonjour (render-01 is a Recents entry of the fixture)
        Discovery.rendered = [NearbyMac(name: "Mac Studio", host: "Mac-Studio-2.local", port: 7000),
                              NearbyMac(name: "render-01", host: "render-01.local", port: 6674),
                              NearbyMac(name: "Sam’s MacBook Pro", host: "Sams-MacBook-Pro.local", port: 6674)]
    case "addtype":
        d.text = arg.isEmpty ? "stu" : arg
    case "addssh":
        d.step = .ssh; d.target = arg.isEmpty ? "sam@atlas" : arg
    case "pair":
        d.step = .code; d.target = "studio.local"; d.fp = fp; d.fpShort = "3288 6121 2BBE 5CC8"
        if arg == "link" { d.code = "K7QF-2M9X-D4TR"; d.fp = nil; d.fpShort = "" }  // a link sends nothing before Pair
    case "link":  // an oomph:// link opened through the URL scheme (R2): the code step, filled in, nothing sent
        store.openLink(arg.isEmpty ? "oomph://K7QF-2M9X-D4TR@studio.local" : arg)
    case "addconnecting":
        d.step = .connecting; d.target = "studio.local"
    case "adderr":
        let code = arg.isEmpty ? "refused" : arg
        d.text = "studio.local"; d.target = "studio.local"; d.errorCode = code; d.blocked = code == "local_network_denied"
        d.error = ConnectInput.message(code, target: "studio.local")
    case "ask":
        d.step = .ask; d.target = "studio.local"; d.askMid = "m-7f3a9c1e5b2d4a68"; d.askLabel = "studio"
    case "paired":
        d.step = .paired; d.pairedName = "studio.local"; d.pairedAbout = "macOS 27.2 · 64 GB · \(brand) 1.10.2"; d.tabName = "studio"
        if arg == "other" { d.pairedName = "atlas"; d.pairedAbout = "Ubuntu 24.04 · 251 GB · \(brand) 1.10.2"; d.pairedOther = true }
    case "share":
        d.step = .share
        if arg == "off" || arg == "update" || arg == "activate" { share.on = false; share.clients = []; share.reading = [] }
        store.share = share
        renderShareGate = arg == "update" || arg == "activate" ? arg : ""
    case "sharepending":  // the switch just flipped on: its spinner while the administrator prompt comes
        d.step = .share
        share.on = false; share.clients = []; share.reading = []
        store.share = share
        store.shareSwitchPending = true
        store.busy = true
        renderShareGate = ""
    case "sharecode":
        d.step = .share
        share.pairing = .init(active: true, expires: now + 581, left: 5)
        store.share = share
        store.shareCode = ShareCode(code: "K7QF-2M9X-D4TR", link: "oomph://K7QF-2M9X-D4TR@studio.local", expires: now + 581, before: [])
        store.shareWaiting = true
        renderShareGate = ""
    default:
        return
    }
    store.connectShown = true
}
