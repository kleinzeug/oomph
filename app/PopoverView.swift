import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

struct PopoverView: View {
    @ObservedObject var store: Store
    @State private var error: String?
    @State private var copied = false
    @State var showAI = false
    @State var showTopApps = false
    @State var tourStep: Int? = nil  // the guided tour (the chip turns into a ? on hover)
    @State private var chipHover = false
    @State var showAllReservations = false  // the callout behind "+N more"
    /// The reservation whose row the pointer is on: its blocks are outlined in every band (02 §3.4.5, resources on).
    @State var hoveredRow: String? = nil
    /// The callout of a quiet machine's capsule: its logger stopped, and what starts it again (03 §3.9 state A).
    @State var showRemedy = false
    @State private var shakes: [Resource: Int] = [:]  // a refused ⌘-click shakes its tile (§3.7.2)
    @Environment(\.colorScheme) private var scheme
    private let series = ["Wired", "App", "Compressed", "Swap"]
    /// The machine on screen.
    var m: MachineStore { store.machine }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            SwiftUI.Group { if m.isLocal { header } else { mirrorHeader } }
                .padding(.horizontal, 14).padding(.vertical, 11)
                .frame(maxWidth: .infinity)
                .background(Color.primary.opacity(0.045))
                .tourAnchor("header")
            if store.machines.count > 1 {
                machineTabs.zIndex(2)   // the + on its bottom line reaches over the content's top
            } else {
                // one machine: the + on the hairline (roadmap 01 §3.1); it adds no height
                plusDivider
                    .tourAnchor("machines")
                    .zIndex(2)
            }
            VStack(alignment: .leading, spacing: 10) {
                if let r = m.remedy, m.quietState != .stopped {
                    remedyBlock(r).tourAnchor("stats")   // no tiles there: the remedy stands in their place (B, C)
                } else {
                    if m.stale || m.quietState == .stopped { tilesRow.grayscale(1).opacity(0.5).tourAnchor("stats") }
                    else { tilesRow.opacity(m.inGrace ? 0.6 : 1).tourAnchor("stats") }
                }
                chart.tourAnchor("chart").zIndex(1)
                if !m.reservations.isEmpty || m.fetchingLedger { reservedList(m.liveReservations).tourAnchor("leases") }
                incidentsList.tourAnchor("incidents")
                Divider()
                footer.tourAnchor("footer")
            }
            .padding(14)
            // the tour's bar has a strip of its own under the footer once the + sits where it floated (§3.12)
            if tourStep != nil { Color.clear.frame(height: 34) }
        }
        .frame(width: popupWidth)
        // the content keeps its full height and stays at the top while the panel animates to it, taller or
        // shorter: a growing popup shows its bottom as the panel reaches down, nothing is squeezed, nothing
        // overflows centred, and the content never asks AppKit for a window size of its own (min height 0),
        // so only the panel moves the window, its top edge in place; a render keeps its own size
        .fixedSize(horizontal: false, vertical: !renderMode && !store.popupClamped)
        .frame(minHeight: renderMode ? nil : 0, maxHeight: renderMode ? nil : .infinity, alignment: .top)
        .onChange(of: tourStep == nil) { _, _ in store.onResize?() }
        .sheet(isPresented: Binding(get: { store.connectShown && connectAsSheet && !renderMode },
                                    set: { if !$0 { store.connectShown = false } })) {
            ConnectView(store: store, draft: store.draft)
        }
        .overlayPreferenceValue(PlusAnchorKey.self) { anchor in
            // a render draws the popover where it opens, under the + (an NSPopover is a window of its own)
            GeometryReader { geo in
                if renderMode, store.connectShown, let anchor {
                    let r = geo[anchor]
                    let w: CGFloat = store.draft.step == .share ? 316 : 304
                    let left = min(max(6, r.midX - w + 34), geo.size.width - w - 6)
                    VStack(spacing: 0) {
                        CalloutArrow().rotation(Angle(degrees: 180)).fill(Color(nsColor: .windowBackgroundColor))
                            .frame(width: 18, height: 8).padding(.leading, r.midX - left - 9)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        ConnectView(store: store, draft: store.draft)
                            .background(Color(nsColor: .windowBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                            .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.primary.opacity(0.15), lineWidth: 0.5))
                    }
                    .frame(width: w)
                    .compositingGroup()
                    .shadow(color: .black.opacity(0.3), radius: 12, y: 4)
                    .padding(.leading, left)
                    .padding(.top, r.maxY + 1)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            }
        }
        .overlayPreferenceValue(StarAnchorKey.self) { anchor in
            GeometryReader { geo in
                if showAI, let anchor {
                    let r = geo[anchor]
                    let w: CGFloat = 316
                    let left = min(max(8, r.midX - w + 28), geo.size.width - w - 8)
                    AIConnectCallout(store: store, showAI: $showAI, arrowX: r.midX - left, width: w)
                        .frame(width: w)
                        .padding(.leading, left)
                        .padding(.bottom, geo.size.height - r.minY + 4)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
                        .transition(.opacity.combined(with: .scale(scale: 0.96, anchor: .bottomTrailing)))
                }
            }
        }
        .overlayPreferenceValue(TopAppAnchorKey.self) { anchor in
            GeometryReader { geo in
                if showTopApps, let anchor {
                    let r = geo[anchor]
                    let w: CGFloat = 320
                    let left = min(max(8, r.midX - w + 40), geo.size.width - w - 8)
                    ZStack(alignment: .topLeading) {
                        // a click anywhere outside the bubble closes it
                        Color.black.opacity(0.001)
                            .onTapGesture { withAnimation(.easeOut(duration: 0.15)) { showTopApps = false } }
                        focusCallout(arrowX: r.midX - left, width: w)
                            .frame(width: w)
                            .padding(.leading, left)
                            .padding(.top, r.maxY + 2)
                            .transition(.opacity.combined(with: .scale(scale: 0.96, anchor: .topTrailing)))
                    }
                }
            }
        }
        .overlayPreferenceValue(RemedyAnchorKey.self) { anchor in
            GeometryReader { geo in
                if showRemedy, let anchor, let r = m.remedy {
                    let a = geo[anchor]
                    let w: CGFloat = 300
                    let left = min(max(8, a.midX - w + 40), geo.size.width - w - 8)
                    ZStack(alignment: .topLeading) {
                        Color.black.opacity(0.001)
                            .onTapGesture { withAnimation(.easeOut(duration: 0.15)) { showRemedy = false } }
                        remedyCallout(r, arrowX: a.midX - left, width: w)
                            .frame(width: w)
                            .padding(.leading, left)
                            .padding(.top, a.maxY + 2)
                            .transition(.opacity.combined(with: .scale(scale: 0.96, anchor: .topTrailing)))
                    }
                }
            }
        }
        .overlayPreferenceValue(MoreAnchorKey.self) { anchor in
            GeometryReader { geo in
                if showAllReservations, let anchor {
                    let r = geo[anchor]
                    let w: CGFloat = (min(geo.size.width - 16, 470))
                    let left = min(max(8, r.minX + 40 - w / 2), geo.size.width - w - 8)
                    ZStack(alignment: .topLeading) {
                        Color.black.opacity(0.001)
                            .onTapGesture { withAnimation(.easeOut(duration: 0.15)) { showAllReservations = false } }
                        allReservationsCallout(arrowX: r.minX + 40 - left, width: w)
                            .frame(width: w)
                            .padding(.leading, left)
                            .padding(.bottom, geo.size.height - r.minY + 2)
                            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
                            .transition(.opacity.combined(with: .scale(scale: 0.96, anchor: .bottom)))
                    }
                }
            }
        }
        .overlayPreferenceValue(TourAnchorKey.self) { anchors in
            GeometryReader { geo in
                if let step = tourStep {
                    tourLayer(step: step, rects: anchors.mapValues { geo[$0] }, size: geo.size)
                        .transition(.opacity)
                }
            }
        }
        .overlay { if store.showChangelog { changelogSheet.transition(.opacity) } }
        .overlay(alignment: .bottom) {
            if store.building || store.buildError != nil { buildDrawer.transition(.move(edge: .bottom)) }
        }
        .animation(.easeOut(duration: 0.2), value: store.showChangelog)
        .animation(.easeOut(duration: 0.25), value: store.building)
        .onExitCommand { withAnimation(.easeOut(duration: 0.15)) { showTopApps = false; showAI = false; showAllReservations = false; showRemedy = false; tourStep = nil } }
        .onChange(of: store.calloutAsked) { _, _ in
            withAnimation(.easeOut(duration: 0.15)) { showTopApps.toggle(); showAI = false }
        }
        .onChange(of: store.refused?.1) { _, _ in
            guard let r = store.refused?.0 else { return }
            withAnimation(.linear(duration: 0.2)) { shakes[r, default: 0] += 1 }
        }
        .onChange(of: store.alertText) { _, e in
            if let e { error = e; store.alertText = nil }
        }
        .onChange(of: store.aiError) { _, e in
            if let e { error = e; store.aiError = nil }
        }
        .alert(brand, isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
            Button("OK") { error = nil }
        } message: { Text(error ?? "") }
    }

    var header: some View {
        let live = m.current != nil && m.daemonRunning
        let p = live ? (Pressure(rawValue: m.current!.pressure) ?? .unknown) : .unknown
        // with the resources on, the capsule and the chip's tile are oomph's verdict (02 §3.4.9, §15.13)
        let cap = live ? Verdict.capsule(m.current!) : nil
        let tint: Color = live ? (cap.map { Verdict.color($0.level) } ?? p.color) : .secondary
        return HStack(alignment: .center, spacing: 10) {
            // hover: the chip turns into a ?, a click starts the guided tour
            Button { startTour() } label: {
                headerTile(chipHover ? "questionmark" : "memorychip", size: 16, tint: chipHover ? Color.accentColor : tint)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain).focusable(false)
            .onHover { h in withAnimation(.easeOut(duration: 0.12)) { chipHover = h } }
            .help("Take a quick tour of the dashboard")
            .tourAnchor("chip")
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    (Text(brand).fontWeight(.bold) + Text((resourceDescriptor)).fontWeight(.medium))
                        .font(.system(size: 14))
                    if let v = store.bundledVersion {
                        Text("v" + v).font(.system(size: 10, design: .monospaced)).foregroundStyle(.tertiary)
                            .lineLimit(1).truncationMode(.middle)
                            .help(store.needsUpdate ? "Installed logger: v\(store.installedVersion ?? "?")" : "")
                    }
                }
                Text(statusLine).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                    .onTapGesture { if store.share?.shared == true { store.openConnect(share: true) } }
            }
            Spacer(minLength: 8)
            if let cap {
                capsule(Verdict.color(cap.level).opacity(0.2)) {
                    Text(cap.text).foregroundStyle(cap.level == 0 ? Color.primary : Verdict.color(cap.level))
                }
                .help(m.current.map { capsuleHelp($0) } ?? "")
            } else if !live {  // logging is off, or the logger says nothing (02 §3.4.9)
                capsule(Color.gray.opacity(0.2)) { Text("Off") }
            } else if live {
                capsule(p.color.opacity(0.2)) { Text(p.label).foregroundStyle(p == .normal ? Color.primary : p.color) }
            }
        }
    }

    /// The header's capsule, the one builder of every tab's (This Mac's and another machine's): its words at 11 pt
    /// semibold, 10 pt in from its ends and 4 above and below, on its fill, never cut.
    func capsule<Content: View>(_ fill: Color, @ViewBuilder _ content: () -> Content) -> some View {
        content()
            .font(.system(size: 11, weight: .semibold))
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(fill, in: Capsule())
            .fixedSize()
    }

    /// The header's 32 pt tile, every tab's: a symbol on its tint (This Mac's chip, another machine's kind).
    func headerTile(_ symbol: String, size: CGFloat, tint: Color) -> some View {
        Image(systemName: symbol)
            .font(.system(size: size, weight: .semibold))
            .foregroundStyle(tint)
            .frame(width: 32, height: 32)
            .background(tint.opacity(0.16), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    /// The capsule's tooltip: what the verdict found, memory and disk, in words.
    func capsuleHelp(_ c: Sample) -> String {
        let v = Verdict.capsule(c)
        var parts = [brand + "'s verdict, the same as `oomph check`: memory " + ["ok", "tight", "critical"][v.memory]
                     + ", disk " + ["ok", "low", "critical"][v.disk]]
        parts.append(String(format: "pressure %@ · %.1f GB free · swap %.1f / %.0f GB · %.0f GB disk free",
                            (Pressure(rawValue: c.pressure) ?? .unknown).label.lowercased(),
                            max(0, c.ram_gb - c.app_gb - c.wired_gb - c.compressed_gb), c.swap_used_gb, c.swap_total_gb, c.disk_free_gb))
        // The metered warning is measuring, behind no switch (NET 12.11): with resourcesUI off the pressure capsule's
        // tooltip carries this line too, the one place the switched-off popup says it (deliberate).
        if let h = Verdict.quotaHelp(c) { parts.append(h) }
        return parts.joined(separator: "\n")
    }

    /// The header of another machine (roadmap 01 §3.3, §3.5): its name, its kind's tile tinted by
    /// its pressure, its state in the status line and the capsule. Not connected: the tile and
    /// the capsule's fill are grey, the capsule's words stay in the primary colour.
    var mirrorHeader: some View {
        let live = !m.stale && m.current != nil && m.remedy == nil
        let p = live ? (Pressure(rawValue: m.current!.pressure) ?? .unknown) : .unknown
        let tint: Color = live ? p.color : .secondary
        let icon = ["laptop": "laptopcomputer", "server": "server.rack", "container": "shippingbox"][m.info?.kind ?? ""] ?? "desktopcomputer"
        let attention = m.link?.state == "needs_attention" || m.link?.was == "needs_attention"
        return HStack(alignment: .center, spacing: 10) {
            headerTile(icon, size: 15, tint: tint)
                .opacity(m.inGrace ? 0.6 : 1)
                .tourAnchor("chip")
            VStack(alignment: .leading, spacing: 2) {
                (Text(brand).fontWeight(.bold) + Text(": " + m.title).fontWeight(.medium))
                    .font(.system(size: 14)).lineLimit(1).truncationMode(.tail)
                if m.link?.next_try != nil, m.link?.state == "offline", store.engineRunning, !renderMode {
                    TimelineView(.periodic(from: .now, by: 1)) { _ in  // the countdown of "next try in 40 s"
                        Text(mirrorStatusLine).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                    }
                } else {
                    Text(mirrorStatusLine).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Spacer(minLength: 8)
            SwiftUI.Group {
                if let r = m.remedy {  // reached, but little to show (03 §3.9, A to C): grey; A's opens its remedy
                    if m.quietState == .stopped {
                        Button { withAnimation(.easeOut(duration: 0.15)) { showRemedy.toggle(); showTopApps = false } } label: {
                            capsule(Color.gray.opacity(0.22)) { Text(r.capsule) }
                        }
                        .buttonStyle(.plain)
                        .help(r.title + " Click for what starts it again.")
                        .anchorPreference(key: RemedyAnchorKey.self, value: .bounds) { $0 }
                    } else {
                        capsule(Color.gray.opacity(0.22)) { Text(r.capsule) }
                    }
                } else if live {
                    capsule(p.color.opacity(0.2)) { Text(p.label).foregroundStyle(p == .normal ? Color.primary : p.color) }
                        .help(m.isLinux ? LinuxTab.capsuleHelp(m.current!, m.facts) : capsuleHelp(m.current!))  // L3: Linux terms
                } else if m.blocked {
                    Button { Store.openLocalNetworkSettings() } label: {
                        capsule(Color.orange.opacity(0.22)) { Text("Local Network settings…") }
                    }
                    .buttonStyle(.plain)
                    .help("macOS does not let \(brand) reach the local network: allow it in System Settings › Privacy & Security › Local Network")
                } else if attention {
                    capsule(Color.orange.opacity(0.22)) { Text("Needs attention") }
                } else if m.connecting {
                    capsule(Color.gray.opacity(0.22)) {
                        HStack(spacing: 5) {
                            ProgressView().controlSize(.mini).scaleEffect(0.8).frame(width: 10, height: 10)
                            Text("Connecting…")
                        }
                    }
                } else {
                    capsule(Color.gray.opacity(0.22)) { Text("Not connected") }
                }
            }
            .opacity(m.inGrace ? 0.6 : 1)
        }
    }

    /// The line under the header becomes a strip of tabs once another machine is watched (roadmap 01
    /// §3.2): This Mac first, then each machine added with `oomph remote add`; » holds what does not
    /// fit. The header and everything below the strip belong to the selected tab. A tab is dragged to another
    /// place (TabStrip); » lists the others in the same order.
    var machineTabs: some View {
        let fit = store.fitTabs()
        return HStack(alignment: .bottom, spacing: 2) {
            TabStrip(store: store, visible: fit.visible)
            if !fit.hidden.isEmpty && renderMode {
                Text("» \(fit.hidden.count)").font(.system(size: 11.5)).foregroundStyle(.secondary)
                    .frame(height: 24).padding(.horizontal, 6)
            } else if !fit.hidden.isEmpty {
                Menu {
                    ForEach(fit.hidden, id: \.self) { i in
                        Button(store.machines[i].title) { store.select(i) }
                    }
                } label: {
                    Text("» \(fit.hidden.count)").font(.system(size: 11.5)).foregroundStyle(.secondary)
                }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                .frame(height: 24).padding(.horizontal, 6)
                .help("\(fit.hidden.count) more machine\(fit.hidden.count == 1 ? "" : "s")")
            }
            Spacer(minLength: 0)
            if let u = store.undoUnpin {
                Button("Undo") { store.undoLastUnpin() }
                    .buttonStyle(.link).font(.system(size: 11)).frame(height: 24)
                    .help("Watch \(u.title) again")
            }
            Color.clear.frame(width: 28, height: 24)   // the room of the +, which sits on the line below
        }
        .padding(.horizontal, 10)
        .frame(maxWidth: .infinity, minHeight: 27, maxHeight: 27, alignment: .bottomLeading)
        .background(Color.primary.opacity(0.045))
        .overlay(alignment: .bottom) { plusDivider }
        .tourAnchor("machines")
    }

    /// The line between the header and the content with the + centred on it (roadmap 01 §3.1): one view under the
    /// header alone and under the tabs, so the + moves down with the line when the tabs push it down.
    var plusDivider: some View {
        Divider().overlay(alignment: .trailing) { PlusButton(store: store).padding(.trailing, 14) }
    }

    var mirrorStatusLine: String {
        let last = m.knownUntil.map { Fmt.when($0) } ?? "never"
        if let r = m.remedy { return r.status }
        if !m.stale {
            if m.link?.state == "catching_up" { return "Catching up: fetching missed history…" }
            var s = "Logging every \(Int(m.current?.daemon?.interval ?? 30)) s"
            if let i = m.current?.daemon?.incident { s += " · incident \(i) open" }
            return s
        }
        if m.connecting { return "Last data " + last }
        let was = m.link?.state == "idle" ? m.link?.was : m.link?.state
        if was == "catching_up" { return "Fetching history…" }
        var s: String
        if m.blocked { return "Blocked by macOS · last data " + last }
        switch was {
        case "offline":
            s = "No answer since " + Fmt.when(m.link?.last_contact ?? m.knownUntil ?? 0)
            let left: Double = (m.link?.next_try ?? 0) - wallNow()
            if m.link?.state == "offline", store.engineRunning, left >= 0.5 { s += " · next try in \(Int(left.rounded())) s" }
        case "needs_attention":
            let why = ["identity_changed": "Its key changed", "revoked": "Access revoked", "ssh": "SSH can't sign in",
                       "incompatible": "Its version can't talk to this one"][m.link?.error ?? ""] ?? "Needs attention"
            s = why + " · last data " + last
        default: s = "Last data " + last
        }
        if let c = m.current, c.pressure != 1, let p = Pressure(rawValue: c.pressure) { s += " · pressure was " + p.label.lowercased() }
        return s
    }

    /// Whether the visible range holds a stretch this dashboard has not received: the legend
    /// then explains the dots (only then: it adds no row).
    var missingInView: Bool {
        guard !m.isLocal else { return false }
        let from = store.allHistory ? -Double.infinity : m.historyNow - store.range
        return m.gaps.contains { $0.kind != .noData && $0.to > from }
    }

    var statusLine: String {
        if !store.installed { return "Logging is off — click Activate" }
        if !m.daemonRunning { return "Daemon installed but not reporting" }
        let d = m.current?.daemon
        var s = "Logging every \(Int(d?.interval ?? 30)) s"
        if let i = d?.incident { s += " · incident \(i) open" }
        // a machine that listens says so where its owner looks (roadmap 01 §3.10)
        if let sh = store.share, sh.shared {
            let n = sh.clients?.count ?? 0
            s += n == 1 ? " · shared with 1 machine" : " · shared with \(n) machines"
        }
        return s
    }

    /// A command for the other machine and its Copy button (03 §3.9: inside the frame, never cut off).
    func commandRow(_ cmd: String) -> some View {
        HStack(spacing: 6) {
            Text(cmd).font(.system(size: 10.5, design: .monospaced)).lineLimit(1).truncationMode(.middle)
                .padding(.horizontal, 6).padding(.vertical, 3)
                .background(Color.primary.opacity(0.07), in: RoundedRectangle(cornerRadius: 4))
            Button("Copy") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(cmd, forType: .string)
            }
            .controlSize(.small).focusable(false)
            .help("Copy the command, to run it on \(m.title)")
        }
    }

    /// States B and C (03 §3.9): there are no tiles, so the remedy stands in their place.
    func remedyBlock(_ r: (capsule: String, status: String, title: String, text: String, command: String)) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            (Text(r.title).fontWeight(.semibold) + Text(" " + r.text))
                .font(.system(size: 11)).fixedSize(horizontal: false, vertical: true)
            commandRow(r.command)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: four resources (roadmap 02 §3.4.1, §3.7)

    /// The tiles, in the place of the two stats rows: the summary of every resource and the selector of what
    /// the charts show. A click shows one alone, ⌘-click adds or removes one, ⇧-click adds a run; a click on
    /// the focus shown alone opens its biggest consumers.
    var tilesRow: some View {
        let sel = store.selection(for: m)
        let live = m.current != nil && (m.isLocal ? m.daemonRunning : true)
        let facts: [Resource: Tile] = live ? Tile.facts(m.current!, Verdict.capsule(m.current!), waiting: m.waiting,
                                                        hint: m.isLocal && store.netMetered) : [:]
        let avail = Resource.available(m.current)
        // equal tiles (02 §3.4.1; at 576 pt since 1.15.2: five of 104.8 pt, four of 132.5, three of 178.7): the panel's content width shared out
        let n = CGFloat(avail.count)
        let width: CGFloat = (popupWidth - 28 - 6 * (n - 1)) / n
        return HStack(spacing: 6) {
            ForEach(avail, id: \.self) { r in tile(r, sel: sel, facts: facts, width: width) }
        }
        // the row keeps its own height: a reading may shrink (to 75 %) only for a narrow tile, never to give the
        // column a few points it is short of; without an incident list to give them (a tab with none recorded)
        // the readings that can shrink did, and those tiles came out smaller than the rest and than another tab's
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Resources")
    }

    /// What the network's charts are drawn against (NET 12.15): the line's figure each way, what agents were granted
    /// each way (the pools' `reserved`: managed grants on this network only, never an unmanaged part's asked rate),
    /// and what of the download they can share (the band's scale).
    var netFacts: (cap: (down: Double?, up: Double?), share: (down: Double, up: Double), line: Double?) {
        let p = Tile.netPools(m.current)
        let line: Double? = p.down.map { max(0, $0.cap - $0.margin) }
        return ((p.down?.cap, p.up?.cap), (p.down?.reserved ?? 0, p.up?.reserved ?? 0), line)
    }

    /// The tour names the network where its tile is shown (a 1.15 logger, NET 12.15).
    var tourNet: Bool { Resource.available(m.current).contains(.net) }

    /// One tile of the row, apart from it, its parts typed one by one: as one expression with the row
    /// the older Swift of CI (6.1) could not type-check it in time.
    func tile(_ r: Resource, sel: Selection, facts: [Resource: Tile], width: CGFloat) -> some View {
        let role: ResourceTile.Role = sel.focus == r ? .focus : sel.shown.contains(r) ? .shown : .plain
        let focus: Bool = role == .focus, plain: Bool = role == .plain
        let alone: Bool = sel.shown.count == 1
        let removable: Bool = !plain && !(focus && alone)
        let help: String = tileHelp(r, role: role, alone: alone, tile: facts[r])
        let base: ResourceTile = ResourceTile(resource: r, tile: facts[r] ?? Tile(), role: role, chevron: focus && alone,
                                              open: showTopApps && focus, compact: store.compactLevel >= 3,
                                              shake: shakes[r] ?? 0, help: help)
        let value: String = focus ? "shown with the big chart" : role == .shown ? "shown" : "not shown"
        let traits: AccessibilityTraits = plain ? [.isButton] : [.isButton, .isSelected]
        let hint: String = "Shows \(r.name) alone. Command-click \(plain ? "adds" : "removes") it."
        let toggle: String = plain ? "Add to view" : "Remove from view"
        let anchor: (Anchor<CGRect>) -> Anchor<CGRect>? = { focus ? $0 : nil }
        let clickable = base.contentShape(Rectangle()).onTapGesture { tapTile(r) }
        let menu = clickable.contextMenu { tileMenu(r, plain: plain, removable: removable) }
        let spoken = menu.accessibilityElement(children: .ignore).accessibilityLabel(tileLabel(r, tile: facts[r]))
            .accessibilityValue(value).accessibilityAddTraits(traits).accessibilityHint(hint)
        return spoken
            .accessibilityAction(named: "Show alone") { gesture(.click, r, alone: true) }
            .accessibilityAction(named: toggle) { gesture(.cmd, r) }
            .accessibilityAction(named: "Biggest apps") { biggestApps(r) }
            .frame(width: width)
            .anchorPreference(key: TopAppAnchorKey.self, value: .bounds, transform: anchor)
    }

    /// A tile's menu: show it alone, add it or remove it (not the focus shown alone), its biggest apps.
    @ViewBuilder func tileMenu(_ r: Resource, plain: Bool, removable: Bool) -> some View {
        Button("Show \(r.name) alone") { gesture(.click, r, alone: true) }
        if plain { Button("Add to view") { gesture(.cmd, r) } }
        if removable { Button("Remove from view") { gesture(.cmd, r) } }
        Button("Biggest apps…") { biggestApps(r) }
    }

    /// Shows a resource alone and opens its biggest consumers.
    func biggestApps(_ r: Resource) {
        gesture(.click, r, alone: true)
        openCallout()
    }

    /// A tile's spoken name: the resource, its reading and its flag.
    func tileLabel(_ r: Resource, tile: Tile?) -> String {
        let reading: String = tile?.reading ?? "no reading"
        let flag: String = tile?.flagText ?? ""
        return r.name + ", " + reading + (flag.isEmpty ? "" : ", " + flag)
    }

    /// A tile's tooltip (§3.7.2): its reading in words, then what the clicks do.
    func tileHelp(_ r: Resource, role: ResourceTile.Role, alone: Bool, tile: Tile?) -> String {
        var what = tile.map { r.name + ": " + $0.reading + (r == .net && $0.reading.hasPrefix("↓") ? " Mbit/s" : "")
                              + ($0.flagText.isEmpty ? "" : " · " + $0.flagText)
                              + ($0.top.map { " · biggest: " + $0 } ?? "") } ?? r.name
        if r == .net, let t = tile { what += PopoverView.netHelp(m.current, t, linux: m.isLinux, who: m.title) }
        let click = role == .focus && alone ? "Click: biggest apps · ⌘-click another tile to add it"
            : "Click: \(r == .gpu ? "the GPU" : r.name) alone · ⌘-click to \(role == .plain ? "add" : "remove")"
        return what + "\n" + click
    }

    /// The Network tile's tooltip lines (NET 12.15): the line's figure each way and what agents can share, or how to
    /// get one; the stale hint; the system's "metered?" with the command for a cap. In the tab's words: `who` the
    /// machine ("This Mac"); a Linux machine has no speed test, its figure is set by hand (D-N7).
    static func netHelp(_ s: Sample?, _ t: Tile, linux: Bool = false, who: String = "This Mac") -> String {
        let p = Tile.netPools(s)
        var lines: [String] = []
        if s?.net?.v?.vpn?.v == true { lines.append("Through a VPN: the network underneath is counted.") }
        if let d = p.down {
            var line: String = "The line: " + Tile.mbps(d.cap) + " down"
            if let u = p.up { line += " / " + Tile.mbps(u.cap) + " up" }
            line += " Mbit/s; agents can share " + Tile.mbps(max(0, d.cap - d.margin)) + " down, "
                + Tile.mbps(d.reserved) + " reserved."
            lines.append(line)
        } else if t.note == "line not tested" {
            lines.append("This network's line has no figure yet: "
                         + (linux ? "oomph net set DOWN/UP." : "oomph net test (or oomph net set DOWN/UP)."))
        }
        if let n = t.note, n.hasPrefix("seen ") {   // the logger's stale hint, "seen 940 > 500" (↑ for the upload)
            let parts = n.dropFirst(5).components(separatedBy: " > ")
            if parts.count == 2 {
                let up = parts[0].hasPrefix("↑")
                lines.append(who + " alone moved " + parts[0].replacingOccurrences(of: "↑", with: "") + " Mbit/s" + (up ? " up" : "")
                             + ", above the line's " + parts[1] + ": the figure looks stale. "
                             + (linux ? "oomph net set DOWN/UP" : "oomph net test"))
            }
        }
        if t.note == "metered?" {
            lines.append("macOS marks this network as expensive (or Low Data Mode is on). If it has a data cap: "
                         + "oomph net metered --cap 20G/month")
        }
        if let q = p.quota {
            lines.append(String(format: "Metered: %.1f of %g GB used this period.", q.used, q.cap))
        }
        return lines.isEmpty ? "" : "\n" + lines.joined(separator: "\n")
    }

    /// A click on a tile, with the modifiers held: ⌘ toggles, ⇧ adds a run.
    func tapTile(_ r: Resource) {
        let f = NSEvent.modifierFlags
        gesture(f.contains(.command) ? .cmd : f.contains(.shift) ? .shift : .click, r)
    }

    func gesture(_ g: Selection.Gesture, _ r: Resource, alone: Bool = false) {
        NSApp.keyWindow?.makeFirstResponder(nil)
        if alone && store.selection(for: m) == Selection(shown: [r], focus: r) { return }
        let reduce = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion || renderMode
        withAnimation(reduce ? nil : .easeInOut(duration: 0.2)) {
            if store.resourceGesture(g, r) == .changed { showTopApps = false; showAllReservations = false }
        }
    }

    func openCallout() {
        withAnimation(.easeOut(duration: 0.15)) { showTopApps = true; showAI = false }
    }

    // Memory Claude sessions and other agents reserved through `oomph reserve` / `oomph run` / the
    // MCP server, in the colours of their blocks on the strip above.
    /// The height contract for one machine (roadmap 01 §3.11): at most this many lines of
    /// reservations; with more, the last line is "+N more", which lists them all in a callout.
    static let reservationLines = 5

    func reservedList(_ all: [Reservation]) -> some View {
        // a machine that is not connected is shown as of the moment knowledge of it ends
        let now = m.isLocal ? wallNow() : m.stale || m.inGrace ? (m.knownUntil ?? m.now) : m.now
        let day = m.reservations.filter { ($0.res.ended ?? now) >= now - 86400 }.count
        // with the resources on (§3.7.7): the rows of what holds a shown resource (every reservation holds
        // memory until 1.12), the list's cap by the compact level, and one line for the rest
        let sel: Selection? = store.selection(for: m)
        let (live, other) = PopoverView.split(all, sel?.shown)
        let lines = store.compactLevel >= 3 ? 3 : store.compactLevel >= 1 ? 4 : PopoverView.reservationLines
        let capped = live.count > lines
        let shown = capped ? Array(live.prefix(lines - 1)) : live
        let reserved = live.filter { $0.granted != nil }.reduce(0) { $0 + $1.gb }
        var summary = live.isEmpty ? "\(day) in the last 24 h" : String(format: "%.1f GB reserved · %d in the last 24 h", reserved, day)
        if let s = sel, !live.isEmpty { summary = Reservation.captionText(live, shown: s.shown, day: day) }
        if m.stale && !live.isEmpty { summary = "as of " + Fmt.when(now) + String(format: ": %.1f GB reserved", reserved) }
        let amountsWidth: CGFloat = sel == nil ? 40 : min(150, max(40, 6.3 * CGFloat(shown.map { $0.amountsText(pool: tilePool).count }.max() ?? 0)))
        let nothing = sel.map { s in "Nothing reserved right now on " + ListFormatter.localizedString(byJoining: s.shown.map {
            $0 == .memory ? "memory" : $0.name }) } ?? "Nothing reserved right now"
        return VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline) {
                Text("Reserved by agents").font(.caption).foregroundStyle(.secondary)
                Spacer()
                if !m.fetchingLedger {
                    Text(summary)
                        .font(.system(size: 10)).foregroundStyle(.tertiary)
                }
            }
            if m.fetchingLedger {
                Text("fetching…").font(.caption).foregroundStyle(.tertiary)
            } else if live.isEmpty {
                Text(nothing).font(.caption).foregroundStyle(.tertiary)
            }
            ForEach(shown) { (r: Reservation) in
                if m.stale { reservationRow(r, now: now, amountsWidth: amountsWidth).grayscale(1).opacity(0.6) }
                else { reservationRow(r, now: now, amountsWidth: amountsWidth) }
            }
            if capped { moreLine(Array(live.dropFirst(shown.count))) }
            if !other.isEmpty && !m.fetchingLedger { otherLine(other) }
        }
    }

    /// (the live reservations that hold a shown resource, the rest) (02 §3.7.7); everything without a selection.
    static func split(_ all: [Reservation], _ shown: [Resource]?) -> (rows: [Reservation], rest: [Reservation]) {
        guard let shown else { return (all, []) }
        return (all.filter { r in shown.contains { r.holds($0) } }, all.filter { r in !shown.contains { r.holds($0) } })
    }
    /// The id of the disk pool the Disk tile shows (its band's).
    var tilePool: String? { Tile.pool(m.current?.disks?.v).pool?.id }
    /// The reservation a row points at: the one under the pointer, or in a render (`--ai rowhover:N`) row N.
    var rowHighlight: String? {
        if let h = hoveredRow { return h }
        guard let n = renderResRowHover else { return nil }
        let rows = PopoverView.split(m.liveReservations, store.selection(for: m).shown).rows
        return n >= 0 && n < rows.count ? rows[n].id : nil
    }

    /// "On other resources: 14.0 GB reserved · 1 waiting for memory ›" (§3.7.7): the live totals of the
    /// resources not shown and how many of the hidden requests wait; a click lists them all. Shorter from
    /// level 1, never without the count of waiting requests.
    func otherLine(_ rest: [Reservation]) -> some View {
        let text = Reservation.otherText(rest, short: store.compactLevel >= 1) ?? ""
        return Button {
            NSApp.keyWindow?.makeFirstResponder(nil)
            withAnimation(.easeOut(duration: 0.15)) { showAllReservations.toggle(); showTopApps = false; showAI = false }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "ellipsis").font(.system(size: 8, weight: .bold)).foregroundStyle(.secondary).frame(width: 8, height: 8)
                Text(text + " ›").font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                Spacer(minLength: 4)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).focusable(false).focusEffectDisabled()
        .help("Every live reservation, in a list")
        .anchorPreference(key: MoreAnchorKey.self, value: .bounds) { $0 }
    }

    func reservationRow(_ r: Reservation, now: Double, amountsWidth: CGFloat = 40) -> some View {
        let c = (r.agentColor(dark: scheme == .dark))
        let flagged = !r.flags.isEmpty && !m.stale
        return HStack(spacing: 6) {
            ZStack {
                RoundedRectangle(cornerRadius: 2).fill(c.opacity(r.granted == nil ? 0.15 : 0.8))
                if r.granted == nil {
                    RoundedRectangle(cornerRadius: 2).strokeBorder(c.opacity(0.8), lineWidth: 1)
                }
            }
            .frame(width: 8, height: 8)
            // every amount as text (02 §3.8.5)
            // never cut (02 §3.4.6): a row whose amounts outgrow the column widens it for itself
            Text(r.amountsText(pool: tilePool)).font(.system(size: 11, weight: .semibold)).monospacedDigit()
                .lineLimit(1).fixedSize().frame(minWidth: amountsWidth, alignment: .leading)
            
            // with the resources on, the project gives way first, then the purpose in its middle (02 §3.4.6)
            Text(r.purpose).font(.system(size: 11)).lineLimit(1)
                .truncationMode((.middle)).layoutPriority((1))
            if let p = rowDetail(r) {
                Text(p).font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 4)
            Text(reservationTail(r, now: now)).font(.system(size: 10, weight: flagged ? .semibold : .regular))
                .foregroundStyle(flagged ? .primary : .secondary).monospacedDigit()
                .lineLimit(1).fixedSize()
        }
        .contentShape(Rectangle())
        .onHover { inside in
            if inside { hoveredRow = r.id } else if hoveredRow == r.id { hoveredRow = nil }
        }
        .help(rowHelp(r))
    }

    func rowHelp(_ r: Reservation) -> String {
        let head: String = "\(r.rid): \(r.purpose)" + (r.project.map { " — " + $0 } ?? "")
        return head + " · " + r.amountsText(pool: tilePool) + String(format: " · peak %.1f GB so far", r.peak)
    }

    /// The fifth line when there are more: "+3 more · 5.0 GB reserved · 1 waiting" (of the ones
    /// not listed); a click lists them all.
    func moreLine(_ rest: [Reservation]) -> some View {
        let waiting = rest.filter { $0.granted == nil }.count
        var text = "+\(rest.count) more"
        // amounts of several kinds do not add up: how many are granted, how many wait (02 §3.4.6)
        var counts: [String] = []
        if rest.count - waiting > 0 && store.compactLevel < 1 { counts.append("\(rest.count - waiting) granted") }
        if waiting > 0 { counts.append("\(waiting) waiting") }
        if !counts.isEmpty { text += (store.compactLevel >= 1 ? " · " : ": ") + counts.joined(separator: ", ") }
        
        return Button {
            NSApp.keyWindow?.makeFirstResponder(nil)
            withAnimation(.easeOut(duration: 0.15)) { showAllReservations.toggle(); showTopApps = false; showAI = false }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "ellipsis").font(.system(size: 8, weight: .bold)).foregroundStyle(.secondary)
                    .frame(width: 8, height: 8)
                Text(text).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                Image(systemName: showAllReservations ? "chevron.down" : "chevron.up").font(.system(size: 7, weight: .bold))
                    .foregroundStyle(.secondary)
                Spacer(minLength: 4)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).focusable(false).focusEffectDisabled()
        .help("Every reservation, in a list")
        .anchorPreference(key: MoreAnchorKey.self, value: .bounds) { $0 }
    }

    /// Every live reservation, above the "+N more" line.
    func allReservationsCallout(arrowX: CGFloat, width: CGFloat = 360) -> some View {
        let live = m.liveReservations
        let now = m.isLocal ? wallNow() : m.stale || m.inGrace ? (m.knownUntil ?? m.now) : m.now
        let reserved = live.filter { $0.granted != nil }.reduce(0) { $0 + $1.gb }
        let rows = renderMode ? Array(live.prefix(14)) : live
        let aw: CGFloat = (min(120, max(40, 6.3 * CGFloat(rows.map { $0.amountsText(pool: tilePool).count }.max() ?? 0))))
        return Callout(arrow: .bottom, arrowX: arrowX, width: width) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Reserved by agents").font(.system(size: 13, weight: .semibold))
                    Spacer()
                    Text(String(format: "%d · %.1f GB reserved", live.count, reserved)).font(.system(size: 10)).foregroundStyle(.secondary)
                }
                .padding(.bottom, 3)
                if rows.count > 14 {
                    ScrollView { VStack(alignment: .leading, spacing: 3) { ForEach(rows) { reservationRow($0, now: now, amountsWidth: aw) } } }
                        .frame(maxHeight: 14 * 17)
                } else {
                    ForEach(rows) { reservationRow($0, now: now, amountsWidth: aw) }
                }
            }
        }
    }

    /// "who · project" on a Linux tab once several accounts hold reservations there (03 §3.9 state 8).
    var showsWho: Bool { m.isLinux && LinuxTab.showsWho(m.liveReservations) }
    /// After the purpose: the project, or "who · project".
    func rowDetail(_ r: Reservation) -> String? {
        let parts: [String] = [showsWho ? r.user : nil, r.projectName].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    func reservationTail(_ r: Reservation, now: Double) -> String {
        if m.stale { return r.granted == nil ? "was waiting" : String(format: "was using %.1fG", r.used ?? 0) }
        // what a reservation uses is not known where the logger sees only its own processes, or nothing is
        // logged (03 §3.9 states C and D)
        if m.isLinux && (m.facts.allProcs == false || m.quietState == .absent) && r.granted != nil {
            return r.expires.map { Fmt.shortDuration($0 - now) + " left" } ?? "granted"
        }
        // its flag, what it waits for, one use figure (02 §3.4.6)
        let sel = store.selection(for: m)
        return r.statusText(shown: sel.shown, focus: sel.focus, now: now)
    }

    // The biggest app: its size as the figure, its name below (shortened in the middle,
    // full name as tooltip). Click for the list of top apps.
    /// "com.apple.WebKit.WebContent" -> "WebKit.WebContent": drop a reverse-DNS prefix so short tiles stay readable.
    func friendlyName(_ n: String) -> String {
        let parts = n.split(separator: ".")
        guard parts.count >= 3, ["com", "org", "net", "io", "de", "app"].contains(parts[0].lowercased()) else { return n }
        return parts.dropFirst(2).joined(separator: ".")
    }

    /// The callout of a click on the focus shown alone: the biggest apps, or with the resources on the twelve
    /// biggest consumers of the focus (02 §3.4.1: by cores, by share of the GPU, by MB/s written).
    @ViewBuilder func focusCallout(arrowX: CGFloat, width: CGFloat) -> some View {
        let focus = (store.selection(for: m).focus)
        if focus == .memory { topAppsCallout(arrowX: arrowX, width: width) } else { consumersCallout(focus, arrowX: arrowX, width: width) }
    }

    func consumersCallout(_ r: Resource, arrowX: CGFloat, width: CGFloat) -> some View {
        let c = m.current
        let full = c?.gpu?.v?.first?.src == "ioreport"
        let (rows, key): ([RateProc], KeyPath<RateProc, Double?>) = r == .cpu ? (c?.top_cpu?.v ?? [], \.cpu)
            : r == .gpu ? (c?.top_gpu?.v ?? [], \.gpu) : (c?.top_io?.v ?? [], \.w)
        var tot: [String: (Double, Int)] = [:], order: [String] = []
        for x in r == .net ? [] : rows {
            guard let v = x[keyPath: key] else { continue }
            let name = (x.g?.isEmpty == false ? x.g : x.name) ?? "?"
            if tot[name] == nil { order.append(name) }
            tot[name] = ((tot[name]?.0 ?? 0) + v, (tot[name]?.1 ?? 0) + 1)
        }
        if r == .net {              // the busiest names on the internet line, down and up together (NET 12.15)
            for row in c?.net_names?.v ?? [] {
                guard let x = row.v, let name = x.name?.v, !name.isEmpty, tot[name] == nil else { continue }
                order.append(name)
                let n: Int = Int(min(max(x.n?.v ?? 1, 1), 9999))
                tot[name] = ((Tile.rate(x.down?.v) ?? 0) + (Tile.rate(x.up?.v) ?? 0), n)
            }
        }
        let items = Array(order.sorted { tot[$0]!.0 > tot[$1]!.0 }.prefix(12))
        let top = items.first.map { tot[$0]!.0 } ?? 1
        func fmt(_ v: Double) -> String {
            r == .net ? Tile.mbps(v) + " Mbit/s"
                : r == .cpu ? String(format: "%.1f cores", v) : r == .gpu ? String(format: "%.0f %%", v) : String(format: "%.1f MB/s", v)
        }
        let title = r == .net ? "Busiest on the internet" : r == .cpu ? "Busiest apps now" : r == .gpu ? "Busiest on the GPU" : "Biggest writers now"
        let note = r == .net ? "What each app moved through the internet line in the last sample, down and up together; the LAN is not counted."
            : r == .cpu ? "Cores an app keeps busy, all its processes together, over the last sample."
            : r == .gpu ? (full ? "Each app's share of the GPU at full speed." : "Each app's share of the time the GPU was busy, at any speed.")
            : "What each app wrote to disk, all its processes together, over the last sample."
        return Callout(arrow: .top, arrowX: arrowX, width: width) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline) {
                    Text(title).font(.system(size: 13, weight: .semibold))
                    Spacer()
                    Text(r.name).font(.system(size: 10)).foregroundStyle(.secondary)
                }
                ForEach(Array(items.enumerated()), id: \.offset) { i, name in
                    HStack(spacing: 8) {
                        Text("\(i + 1)").font(.system(size: 10)).foregroundStyle(.tertiary).monospacedDigit()
                            .frame(width: 14, alignment: .trailing)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 4) {
                                Text(name).font(.system(size: 11.5)).lineLimit(1).truncationMode(.middle)
                                if tot[name]!.1 > 1 {
                                    Text("\(tot[name]!.1)").font(.system(size: 9.5)).foregroundStyle(.secondary).monospacedDigit()
                                        .padding(.horizontal, 4).background(Color.primary.opacity(0.08), in: Capsule())
                                }
                            }
                            GeometryReader { geo in
                                Capsule().fill(r.color.opacity(i == 0 ? 0.75 : 0.45))
                                    .frame(width: max(2, geo.size.width * CGFloat(tot[name]!.0 / max(top, 1e-9))))
                            }.frame(height: 3)
                        }
                        Text(fmt(tot[name]!.0)).font(.system(size: 11, weight: .medium)).monospacedDigit()
                            .frame(width: 68, alignment: .trailing)
                    }
                    .help(name)
                }
                if items.isEmpty { Text("No data yet").font(.system(size: 11)).foregroundStyle(.secondary) }
                Text(note).font(.system(size: 9.5)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// State A's callout from the capsule (03 §3.9): the logger on the other machine stopped, and the command
    /// that starts it again there.
    func remedyCallout(_ r: (capsule: String, status: String, title: String, text: String, command: String), arrowX: CGFloat,
                       width: CGFloat) -> some View {
        Callout(arrow: .top, arrowX: arrowX, width: width, expand: true) {
            VStack(alignment: .leading, spacing: 6) {
                Text(r.title).font(.system(size: 12, weight: .semibold))
                Text(r.text).font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                commandRow(r.command)
            }
        }
    }

    func topAppsCallout(arrowX: CGFloat, width: CGFloat) -> some View {
        let gs = Array((m.current?.groups ?? []).prefix(12))
        let maxMB = Double(gs.first?.mb ?? 1)
        let total = Double(gs.reduce(0) { $0 + $1.mb }) / 1024
        return Callout(arrow: .top, arrowX: arrowX, width: width) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline) {
                    Text(m.isLinux ? LinuxTab.calloutTitle : "Biggest apps now").font(.system(size: 13, weight: .semibold))
                    Spacer()
                    Text(String(format: "%.1f GB in these %d", total, gs.count))
                        .font(.system(size: 10)).foregroundStyle(.secondary)
                }
                ForEach(Array(gs.enumerated()), id: \.offset) { i, g in
                    HStack(spacing: 8) {
                        Text("\(i + 1)").font(.system(size: 10)).foregroundStyle(.tertiary).monospacedDigit()
                            .frame(width: 14, alignment: .trailing)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 4) {
                                Text(g.name).font(.system(size: 11.5)).lineLimit(1).truncationMode(.middle)
                                if let n = g.n, n > 1 {
                                    Text("\(n)").font(.system(size: 9.5)).foregroundStyle(.secondary).monospacedDigit()
                                        .padding(.horizontal, 4).background(Color.primary.opacity(0.08), in: Capsule())
                                        .help("\(n) processes")
                                }
                            }
                            GeometryReader { geo in
                                Capsule().fill(Color.accentColor.opacity(i == 0 ? 0.75 : 0.45))
                                    .frame(width: max(2, geo.size.width * Double(g.mb) / maxMB))
                            }.frame(height: 3)
                        }
                        Text(String(format: "%.1f GB", Double(g.mb) / 1024))
                            .font(.system(size: 11, weight: .medium)).monospacedDigit()
                            .frame(width: 54, alignment: .trailing)
                    }
                    .help(g.name)
                }
                if gs.isEmpty { Text("No data yet").font(.system(size: 11)).foregroundStyle(.secondary) }
                Text(m.isLinux ? LinuxTab.calloutFoot : "An app counts all its helper processes; sizes are physical footprints like Activity Monitor's Memory column.")
                    .font(.system(size: 9.5)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    var chart: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                // ranges animate into each other (0.5 s): the chart morphs, nothing reloads
                RangeSegments(selection: Binding(get: { store.range }, set: { v in
                    withAnimation(.easeInOut(duration: 0.5)) { store.range = v }
                }))
                .tourAnchor("picker")
                if store.needsUpdate && m.isLocal {  // the logger is a different version than the one this app ships
                    // a button that says what it does, apart from the ranges (a margin, 1.15.5); busy, it says so.
                    // A logger before 1.16 writes no view block (PARITY-1): the popup shows the basic view, and says why
                    Button { store.runPrivileged("install.sh") { error = $0 } } label: {
                        Text(store.busy ? "Upgrading…" : m.current != nil && m.current?.view?.v == nil
                             ? "Logger " + (store.installedVersion ?? "?").split(separator: ".").prefix(2).joined(separator: ".") + " — upgrade"
                             : "Upgrade logger")
                    }
                    .buttonStyle(.borderedProminent).controlSize(.small).focusable(false).disabled(store.busy)
                    .padding(.leading, 8)
                    .help("Upgrade the logger: it runs v\(store.installedVersion ?? "?"), this app ships v\(store.bundledVersion ?? "?")")
                }
                Spacer(minLength: 6)
                let focus = store.selection(for: m).focus
                ResourceLegend(focus: focus, sample: m.current, missing: missingInView, linux: m.isLinux, away: m.hasPresence,
                               compressed: !m.isLinux || m.facts.compressed, hasSwap: !m.isLinux || m.facts.swap)
                Text(focus.unit).font(.caption).foregroundStyle(.secondary)
                    .help(ResourceLegend.unitHelp(focus) + (store.allHistory
                          ? "∞: all history on a logarithmic time axis — the last hours wide, older days squeezed."
                          : "Time runs left to right up to now."))
                
            }
            ZStack {
                if !m.historyLoaded {
                    VStack(spacing: 6) {
                        ProgressView().controlSize(.small)
                        Text("Loading history…").font(.caption).foregroundStyle(.secondary)
                    }
                } else if m.history.isEmpty && m.isLocal {
                    Text("No samples yet").font(.caption).foregroundStyle(.secondary)
                } else {
                    let sel = store.selection(for: m)
                    let pool = Tile.pool(m.current?.disks?.v).pool
                    let bands = stripBands, nf = netFacts   // (APP-B-3: each once a body, not three times)
                    let sh = stripHeight(bands)
                    MemoryChart(points: m.history, gaps: m.gaps, incidents: m.incidents, events: m.events,
                                ram: m.current?.ram_gb, axis: axis,
                                reservations: m.reservations, stripHeight: sh,
                                stripHead: sh > 0 ? MemoryChart.stripHeadHeight : 0,
                                bands: bands, smallBand: smallBandHeight, highlight: rowHighlight, emptyBand: emptyBand,
                                focus: sel.focus, rows: smallRows, rowHeight: smallRowHeight, cores: m.current?.cpu?.v?.n,
                                floors: pool?.watch == true ? pool.flatMap { p in p.low_gb.map { (low: $0, crit: p.crit_gb ?? 0) } } : nil,
                                netCap: nf.cap, netShare: nf.share, netLine: nf.line,
                                wiredName: m.isLinux ? "Kernel" : "Wired", linux: m.isLinux ? m.facts : nil)
                        .id(sel.focus)  // a plain click cross-fades the chart area (§3.7.4)
                        .transition(.opacity)
                }
            }
            .frame(maxWidth: .infinity)
            // while the history loads, the room of the strip's first band is kept for a machine that has one, so the pane
            // does not grow by it once loaded (a tab shown for the first time)
            .frame(height: chartHeight + smallRowsHeight + { (h: CGFloat) in h > 0 ? MemoryChart.stripGap + h
                                                                + MemoryChart.stripHeadHeight : 0 }(
                stripHeight(!m.historyLoaded && m.sharesLedger ? PopoverView.emptyStrip : stripBands)))
            .tourAnchor("plot")
            .zIndex(1)  // the hover tooltips may reach over what follows
        }
    }

    /// The time axis of the chart and of every row drawn with it (roadmap 02 §8): the range chosen, or ∞;
    /// another machine's spans back to the oldest sample it reported.
    var axis: TimeAxis {
        TimeAxis(now: m.historyNow,
                 first: TimeAxis.start(oldest: m.isLocal ? nil : m.info?.oldest, firstPoint: m.history.first?.id, now: m.historyNow),
                 lgRange: log10(store.allHistory ? 24 * 3600 : store.range), blend: renderBlend ?? (store.allHistory ? 1 : 0))
    }

    /// The reservation strip under the chart: a band per resource booked in the 14 days kept, whatever the focus; on
    /// a machine whose ledger is there to show (MachineStore.sharesLedger) one empty band when nothing was booked.
    func stripHeight(_ bands: [(kind: Resource, blocks: [ResBlock])]) -> CGFloat {
        // a band per resource booked (B3): the first 46 pt, each other one 12 (9 from level 2) and its gap
        bands.isEmpty ? 0 : 46 + CGFloat(bands.count - 1) * (smallBandHeight + MemoryChart.bandGap)
    }
    var smallBandHeight: CGFloat { store.compactLevel >= 2 ? 9 : 12 }
    /// With the resources on: the strip's bands (02 §3.4.5, §3.7.6), each with its blocks: every resource booked in
    /// the 14 days, in tile order whatever the focus and the tiles shown (the owner's: the strip does not change as the
    /// charts do); the Disk band has every pool's. At the solo level only the first.
    /// A ledger with nothing booked in the 14 days (another machine's that has never held a reservation, or this Mac's)
    /// has the strip all the same, as one empty band at the first band's height that says "No reservations"
    /// (`emptyBand`): a tab without a strip looked as if that machine did not share its ledger. A machine that does not
    /// serve its ledger has none.
    var stripBands: [(kind: Resource, blocks: [ResBlock])] {
        guard m.historyLoaded, !m.history.isEmpty || !m.isLocal else { return [] }
        // (APP-B-2: made once a load, MachineStore.apply); none drawn (only leases that hold nothing a band shows)
        // is the empty band too
        let bands = store.compactLevel >= 4 ? m.stripSolo : m.stripAll
        return bands.isEmpty && m.sharesLedger ? PopoverView.emptyStrip : bands
    }
    static let emptyStrip: [(kind: Resource, blocks: [ResBlock])] = [(.memory, [])]
    /// What the empty band says: nothing while another machine's ledger is still on its way (the list says "fetching…"),
    /// nor when the list has a lease the bands cannot draw.
    var emptyBand: String? {
        m.stripAll.isEmpty ? (m.reservations.isEmpty && !m.fetchingLedger ? "No reservations" : "") : nil
    }

    /// The big chart with its time labels: 140 pt and its axis, 118 at the tight level (§3.7.5).
    var chartHeight: CGFloat { store.compactLevel >= 3 ? 138 : 160 }
    /// The small charts: the other shown resources in tile order, the focus left out; none at the solo level.
    var smallRows: [Resource] {
        guard store.compactLevel < 4 else { return [] }
        let sel = store.selection(for: m)
        return sel.shown.filter { $0 != sel.focus }
    }
    var smallRowHeight: CGFloat { store.compactLevel >= 2 ? 16 : 22 }
    var smallRowsHeight: CGFloat { smallRows.isEmpty ? 0 : CGFloat(smallRows.count) * (smallRowHeight + 3) + MemoryChart.stripGap }

    var incidentsList: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text("Incidents").font(.caption).foregroundStyle(.secondary)
                if m.isLinux && m.facts.kills == "none" {  // 03 §3.9 state E
                    Spacer()
                    Text(LinuxTab.killsHidden).font(.system(size: 10)).foregroundStyle(.tertiary).help(LinuxTab.killsHiddenHelp)
                }
            }
            if m.fetchingIncidents {
                Text("fetching…").font(.caption).foregroundStyle(.tertiary)
            } else if m.incidents.isEmpty && m.quiet.isEmpty {
                Text("None recorded").font(.caption).foregroundStyle(.tertiary)
            } else if store.compactLevel >= 5, let inc = m.incidents.first {
                // the last resort (§3.4.8): the list becomes one line
                Button { store.open(inc) } label: {
                    Text("\(m.incidents.count) recorded · latest " + Fmt.when(inc.start) + (inc.open == true ? " · open" : "") + " ›")
                        .font(.system(size: 11)).foregroundStyle(inc.open == true ? Color.red : Color.secondary).lineLimit(1)
                }
                .buttonStyle(.plain)
            } else if !m.quiet.isEmpty {
                // a Linux tab: the quiet incidents fold into one grey row for the latest (03 §3.9 state 9). A render
                // draws the rows without the scroll view, whose content ImageRenderer leaves out
                if renderMode {
                    linuxRows.frame(maxHeight: store.compactLevel >= 1 ? 68 : 130, alignment: .top).clipped()
                } else {
                    ScrollView { linuxRows }.frame(maxHeight: store.compactLevel >= 1 ? 68 : 130)
                }
            } else {
                ScrollView {
                    VStack(spacing: 2) {
                        ForEach(m.incidents) { inc in incidentButton(inc) }
                    }
                }.frame(maxHeight: store.compactLevel >= 1 ? 68 : 130)
            }
        }
    }

    var linuxRows: some View {
        VStack(spacing: 2) {
            ForEach(LinuxTab.rows(m.incidents, quiet: m.quiet), id: \.self) { row in
                switch row {
                case .incident(let id):
                    if let inc = m.incidents.first(where: { $0.id == id }) { incidentButton(inc) }
                case .quiet(let id, let earlier):
                    if let inc = m.quiet.first(where: { $0.id == id }) { quietRow(inc, earlier: earlier) }
                }
            }
        }
    }

    /// One incident's row, on every tab: a click opens its report, another machine's drawn here from its data (R2;
    /// APP-B-10: the Linux rows and the compact line had kept 1.14.1's This-Mac-only guard).
    func incidentButton(_ inc: Incident) -> some View {
        Button { store.open(inc) } label: { row(inc) }
            .buttonStyle(.plain)
            .contextMenu {
                Button("Open report") { store.open(inc) }
                Button("Copy path") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(inc.dir, forType: .string)
                }
                Button("Reveal in Finder") { NSWorkspace.shared.selectFile(inc.dir + "/incident.json", inFileViewerRootedAtPath: inc.dir) }
            }
    }

    /// The quiet incidents of a Linux machine, folded (03 §3.9 state 9): grey, "· quiet" after the date, how many
    /// came before it where the kills sit; never orange, never on the tab's badge.
    func quietRow(_ inc: Incident, earlier: Int) -> some View {
        let f = Fmt.dayTime
        return HStack(alignment: .top, spacing: 6) {
            Circle().fill(Color.secondary.opacity(0.4)).frame(width: 6, height: 6).padding(.top, 5)
            VStack(alignment: .leading, spacing: 0) {
                Text(f.string(from: Date(timeIntervalSince1970: inc.start)) + " · quiet" + (inc.open == true ? " · open" : ""))
                    .font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                Text(inc.reasons.first?.desc ?? "containers at their own limit").font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            if earlier > 0 { Text("+\(earlier) earlier").font(.system(size: 10)).foregroundStyle(.secondary) }
        }
        .padding(.vertical, 3).padding(.horizontal, 4)
        .contentShape(Rectangle())
        .help("Containers at their own memory limit: kept, never news. Their stall time and kills are the containers', not this machine's.")
        .contextMenu {
            Button("Copy path") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(inc.dir, forType: .string)
            }
        }
    }

    func row(_ inc: Incident) -> some View {
        let f = Fmt.dayTime
        let kills = inc.summary?.jetsam_kills
        return HStack(alignment: .top, spacing: 6) {
            Circle().fill(inc.open == true ? Color.red : (inc.id > m.lastSeenIncident ? Color.orange : Color.secondary.opacity(0.4)))
                .frame(width: 6, height: 6).padding(.top, 5)
            VStack(alignment: .leading, spacing: 0) {
                Text(f.string(from: Date(timeIntervalSince1970: inc.start)) + (inc.open == true ? " · open" : ""))
                    .font(.system(size: 11, weight: .medium))
                Text(inc.reasons.first?.desc ?? "").font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            if let k = kills, k > 0 { Text("\(k) kills").font(.system(size: 10)).foregroundStyle(.red) }
        }
        .padding(.vertical, 3).padding(.horizontal, 4)
        .contentShape(Rectangle())
    }

    // MARK: Guided tour (click the chip's ? in the header)

    /// The tour's steps: Machines is the fourth of five (roadmap 01 §3.12).
    var tourSteps: [String] {
        (["Right now", "History", "Incidents", "Machines", "Actions"])
    }

    func startTour() {
        NSApp.keyWindow?.makeFirstResponder(nil)
        chipHover = false
        withAnimation(.easeOut(duration: 0.2)) { showAI = false; showTopApps = false; tourStep = 0 }
    }

    func goTour(_ step: Int?) {
        withAnimation(.easeInOut(duration: 0.35)) { tourStep = step }
    }

    /// One explanation bubble: its text, where it sits, and the point its stem reaches.
    struct TourNote {
        var title: String, text: String
        var left: CGFloat, width: CGFloat
        var above: Bool           // the bubble sits above its targets (stems downwards) or below them
        var xs: [CGFloat]         // one stem per target; the dots sit on line y
        var y: CGFloat
        var reach: CGFloat = 12   // stem length between bubble and dots
    }

    /// The step's zone (lit up, everything else dimmed) and its bubbles, laid out from the
    /// measured positions of the dashboard's parts.
    func tourPlan(_ step: Int, _ r: [String: CGRect], _ size: CGSize) -> (zone: CGRect, notes: [TourNote]) {
        let W = size.width, m: CGFloat = 12
        func union(_ ids: [String]) -> CGRect {
            ids.compactMap { r[$0] }.reduce(CGRect.null) { $0.union($1) }
        }
        switch tourSteps[min(max(step, 0), tourSteps.count - 1)] {
        case "Right now":
            let zone = union(["header", "stats"])
            let chip = r["chip"] ?? .zero, top = r["topapp"] ?? CGRect(x: W - 120, y: zone.maxY - 30, width: 100, height: 30)
            let half = (W - 2 * m - 8) / 2
            return (zone, [
                TourNote(title: ("Is anything short?"),
                         text: "The badge at the right names it: Memory tight, Disk low … or Normal, and the chip takes its colour. In the menu bar the chip is memory (colour and free GB); a ring or a disc on it means a disk needs attention. Hover the chip here to come back to this tour.",
                         left: m, width: half, above: false,
                         xs: [chip.midX], y: chip.maxY + 3, reach: zone.maxY - chip.maxY + 10),
                TourNote(title: ((tourNet ? "Five resources" : "Four resources")),
                         text: (tourNet ? "Memory, CPU, GPU, disk and the internet line right now. " : "Memory, CPU, GPU and disk right now. ")
                            + "Click a tile to see it alone; ⌘-click another to add it below. Click the one with the big chart again for its twelve biggest apps. One flag per tile says what needs you: critical, low, throttled, 2 waiting. Hover it for the rest.",
                         left: m + half + 8, width: half, above: false,
                         xs: [top.midX], y: top.maxY + 3, reach: zone.maxY - top.maxY + 10),
            ])
        case "History":
            let zone = union(["chart", "leases"])
            let picker = r["picker"] ?? .zero, plot = r["plot"] ?? zone
            let half = (W - 2 * m - 8) / 2
            let timeRange = TourNote(title: "Time range",
                                     text: "∞ shows all history on a logarithmic time axis: the last hours wide, older days and weeks squeezed. 24h, 6h and 1h are linear."
                                        + (self.m.isLocal ? " A blue ↻ beside it means the logger needs an update." : ""),
                                     left: m, width: half, above: true,
                                     xs: [picker.minX + 30], y: picker.minY - 3)
            // below the zone: above it, the right half belongs to the tour's bar
            guard let strip = r["strip"] else {
                return (zone, [timeRange,
                    TourNote(title: "Memory over time",
                             text: "Hover to read the values and events under the cursor; try it now. The legend above the chart explains the colours: hover an entry for more.",
                             left: W * 0.36, width: W * 0.64 - m, above: false,
                             xs: [plot.midX + 70], y: zone.maxY + 7, reach: 10)])
            }
            let chartBottom = strip.minY - 22 - (r["rows"]?.height ?? 0)
            let alone = store.selection(for: store.machine).shown.count == 1
            return (zone, [timeRange,
                TourNote(title: ("The big chart, then what you added"),
                         text: (alone ? "Hover to read the values under the cursor. ⌘-click a tile to add a thin row of it here, on the same time axis."
                                     : "The resource you clicked keeps the big chart. Each one you ⌘-click adds a thin row on the same time axis, so you see what else happened."),
                         left: m, width: half, above: false,
                         xs: [plot.minX + 90], y: chartBottom, reach: zone.maxY - chartBottom + 10),
                TourNote(title: "Reserved by agents",
                         text: "Claude sessions and other agents reserve before heavy work and take turns (the oomph skill). One band per resource shown, one colour per agent: every reservation of one session has its colour. Height is the amount, hatched while it waits. Hover a block or a row to find it in every band.",
                         left: m + half + 8, width: half, above: false,
                         xs: [strip.midX + 60], y: strip.maxY + 2, reach: zone.maxY - strip.maxY + 11),
            ])
        case "Incidents":
            let zone = union(["incidents"])
            return (zone, [
                TourNote(title: "Incidents",
                         text: self.m.isLinux ? LinuxTab.tourNotes[2]
                            : "Each stretch of high memory pressure, with the apps macOS killed to free memory. Red: still open. Orange: new since you last looked."
                                + " Click one for its report; right-click to copy its path or show it in Finder.",
                         left: m, width: W * 0.62, above: true,
                         xs: [zone.minX + 40], y: zone.minY - 7),
            ])
        case "Machines":
            // the line and nothing but the line: the strip with tabs; with one machine a band around the
            // hairline plus a disc around the + (tourLayer draws it as one shape)
            let line = r["machines"] ?? .zero, plus = r["plus"] ?? .zero
            let tabs = store.machines.count > 1
            let zone = tabs ? line : CGRect(x: line.minX, y: line.midY - 4, width: line.width, height: 8)
            let wide: CGFloat = min(W * 0.62, 300)
            let underPlus = TourNote(title: tabs ? "Connect or share" : "More machines",
                                     text: tabs ? "The + connects another machine or shares this one. Point at a tab for × to disconnect it; it stays in Recents under the +."
                                                : "The + connects another Mac, and each gets a tab on this line. The other side is here too: + › Share this Mac hands out a one-time pairing code.",
                                     left: W - m - wide, width: wide, above: false,
                                     xs: [plus.midX], y: (tabs ? line.maxY : plus.maxY + 4) + 3, reach: tabs ? 12 : 10)
            guard tabs else { return (zone, [underPlus]) }
            let half = (W - 2 * m - 8) / 2
            return (zone, [
                TourNote(title: "A tab per machine",
                         text: "The dot is that machine's memory pressure; a slashed circle means not connected, an orange triangle that it needs you. Everything under the line belongs to the selected tab.",
                         left: m, width: half, above: false,
                         xs: [line.minX + 130], y: line.maxY + 3, reach: 12),
                TourNote(title: underPlus.title, text: underPlus.text, left: m + half + 8, width: half, above: false,
                         xs: [plus.midX], y: line.maxY + 3, reach: 12),
            ])
        default:
            let zone = union(["footer"])
            let acts = r["actions"] ?? .zero, rep = r["report"] ?? .zero, login = r["login"] ?? .zero
            return (zone, [
                TourNote(title: "Actions",
                         text: """
                         **Deactivate** stops the background logger, **Activate** starts it; both ask for your password. **Check** asks GitHub for a newer \(brand), and **Upgrade** builds and installs it.
                         **Report** opens an HTML report of the last 24 hours; **✦** adds an AI analysis to it. The **link** copies the oomph skill, so Claude sessions can check memory before heavy work.
                         **Launch at login** and **Quit** concern only this menu-bar app: the logger keeps recording.
                         """,
                         left: m, width: W - 2 * m, above: true,
                         xs: [acts.minX + 30, rep.midX, login.midX], y: zone.minY - 7, reach: 14),
            ])
        }
    }

    func tourLayer(step: Int, rects: [String: CGRect], size: CGSize) -> some View {
        let plan = tourPlan(step, rects, size)
        let machines = tourSteps[min(step, tourSteps.count - 1)] == "Machines"
        let hole = plan.zone.isNull ? CGRect(x: size.width / 2, y: size.height / 2, width: 0, height: 0)
                                    : machines ? plan.zone : plan.zone.insetBy(dx: -4, dy: -4)
        // with one machine the lit zone is the hairline's band plus a disc around the +
        let disc = machines && store.machines.count <= 1 ? rects["plus"].map { $0.insetBy(dx: -5, dy: -5) } : nil
        let spot = TourSpotlight(hole: hole, disc: disc)
        return ZStack(alignment: .topLeading) {
            // the dim catches clicks; the lit zone stays live (hover the chart, click an incident)
            spot.fill(Color.black.opacity(0.42), style: FillStyle(eoFill: true))
                .contentShape(spot, eoFill: true)
                .onTapGesture {}
            TourSpotlight(hole: hole, disc: disc, frameOnly: true).stroke(Color.white.opacity(0.55), lineWidth: 1)
                .allowsHitTesting(false)
            ZStack(alignment: .topLeading) {
                ForEach(Array(plan.notes.enumerated()), id: \.offset) { _, n in tourBubble(n, size: size) }
            }
            .id(step)
            .transition(.opacity)
            // the + sits where the bar floated: the bar has its own strip under the footer (§3.12)
            tourBar(step)
                .padding(.bottom, 5)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
            
        }
        .frame(width: size.width, height: size.height)
    }

    func tourBubble(_ n: TourNote, size: CGSize) -> some View {
        let stem = VStack(spacing: 0) {
            if !n.above { Circle().fill(Color.white).frame(width: 6, height: 6) }
            Rectangle().fill(Color.white.opacity(0.85)).frame(width: 1.5, height: n.reach)
            if n.above { Circle().fill(Color.white).frame(width: 6, height: 6) }
        }
        .frame(width: 6)
        .shadow(color: .black.opacity(0.4), radius: 1.5)
        let stems = ZStack(alignment: .topLeading) {
            ForEach(Array(n.xs.enumerated()), id: \.offset) { _, x in
                stem.offset(x: min(max(x - n.left, 14), n.width - 14) - 3)
            }
        }
        .frame(width: n.width, height: n.reach + 6, alignment: .topLeading)
        let paragraphs = n.text.split(separator: "\n").map {
            (try? AttributedString(markdown: String($0))) ?? AttributedString(String($0))
        }
        let bubble = VStack(alignment: .leading, spacing: 4) {
            Text(n.title).font(.system(size: 12, weight: .semibold))
            ForEach(Array(paragraphs.enumerated()), id: \.offset) { _, t in
                Text(t).font(.system(size: 11)).foregroundStyle(.secondary).lineSpacing(1.5)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(10)
        .frame(width: n.width, alignment: .leading)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.25), radius: 10, y: 3)
        return VStack(alignment: .leading, spacing: 0) {
            if n.above { bubble; stems } else { stems; bubble }
        }
        .padding(.leading, n.left)
        // the dots sit on line y: measured from the bottom when the bubble is above, from the top when below
        .padding(n.above ? .bottom : .top, n.above ? size.height - n.y - 3 : n.y - 3)
        .frame(width: size.width, height: size.height, alignment: n.above ? .bottomLeading : .topLeading)
    }

    func tourBar(_ step: Int) -> some View {
        let last = tourSteps.count - 1
        return HStack(spacing: 2) {
            Button { goTour(step - 1) } label: {
                Image(systemName: "chevron.left").frame(width: 24, height: 22).contentShape(Rectangle())
            }
            .disabled(step == 0).keyboardShortcut(.leftArrow, modifiers: []).help("Previous")
            VStack(spacing: 0) {
                Text(tourSteps[min(step, last)]).font(.system(size: 11, weight: .semibold))
                Text("\(step + 1) of \(last + 1)").font(.system(size: 9)).foregroundStyle(.secondary).monospacedDigit()
            }
            .frame(width: 70)
            if step < last {
                Button { goTour(step + 1) } label: {
                    Image(systemName: "chevron.right").frame(width: 24, height: 22).contentShape(Rectangle())
                }
                .keyboardShortcut(.rightArrow, modifiers: []).help("Next")
            } else {
                Button { goTour(nil) } label: {
                    Text("Done").font(.system(size: 11, weight: .semibold)).foregroundStyle(Color.accentColor)
                        .frame(width: 40, height: 22).contentShape(Rectangle())
                }
                .keyboardShortcut(.defaultAction).help("End the tour")
            }
            Rectangle().fill(Color.primary.opacity(0.15)).frame(width: 1, height: 16).padding(.horizontal, 2)
            Button { goTour(nil) } label: {
                Image(systemName: "xmark").frame(width: 22, height: 22).contentShape(Rectangle())
            }
            .help("Close the tour (Esc)")
        }
        .font(.system(size: 11, weight: .semibold))
        .buttonStyle(.plain).focusable(false).focusEffectDisabled()
        .padding(.horizontal, 6).padding(.vertical, 2)
        .background(.regularMaterial, in: Capsule())
        .overlay(Capsule().stroke(Color.primary.opacity(0.15), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.3), radius: 8, y: 2)
        .transaction { $0.animation = nil }  // the bar stays put while the spotlight moves
    }

    // MARK: Upgrade button, changelog dialog, build drawer

    @ViewBuilder var upgradeButtonView: some View {
        let cur = store.bundledVersion ?? "?"
        switch store.upgradeButton {
        case .hidden:
            EmptyView()
        case .checking:  // the Check button, pressed: same size, a spinner instead of the label
            Button {} label: {
                Text("Check").hidden().overlay(ProgressView().controlSize(.small).scaleEffect(0.6))
            }.disabled(true).focusable(false)
                .help("Checking GitHub for a newer \(brand)…")
        case .check where store.optionHeld, .upToDate where store.optionHeld:
            forcedUpgradeButton(cur)
        case .check:
            Button("Check") { store.checkForUpgrade(manual: true) }
                .focusable(false)
                .help(store.upgradeCheckError.map { "The last check failed: \($0). Click to try again." }
                      ?? "Check GitHub for a newer \(brand) (this is \(cur))" + lastChecked)
                .contextMenu { autoCheckToggle }
        case .upgrade:
            Button("Upgrade") { store.openUpgrade() }
                .buttonStyle(.borderedProminent).focusable(false)
                .help("\(brand) \(cur) is installed — \(store.availableVersion) is available. Click to see what's new.")
                .contextMenu { autoCheckToggle }
        case .upToDate:
            Button("Up to date") {}
                .disabled(true).focusable(false)
                .help("\(brand) \(cur) is the newest version on GitHub")
        }
    }

    /// ⌥ held over Check or "Up to date": rebuild and reinstall GitHub's main even if it isn't newer.
    func forcedUpgradeButton(_ cur: String) -> some View {
        Button("Upgrade") { store.openUpgrade(force: true) }
            .buttonStyle(.borderedProminent).focusable(false)
            .help("Rebuild and reinstall the newest \(brand) from GitHub's main, even if it is \(cur) already")
    }

    var lastChecked: String {
        let t = store.lastUpgradeCheck
        guard t > 0 else { return "" }
        let f = RelativeDateTimeFormatter()
        return " — last checked " + f.localizedString(for: Date(timeIntervalSince1970: t), relativeTo: wallDate())
    }

    var autoCheckToggle: some View {
        Toggle("Check once a day when \(brand) opens", isOn: Binding(get: { store.upgradeAuto }, set: { store.upgradeAuto = $0 }))
    }

    static let isoIn = ISO8601DateFormatter()
    static let dayOut: DateFormatter = { let f = DateFormatter(); f.dateFormat = "d MMM yyyy"; return f }()

    var changelogSheet: some View {
        let cur = store.bundledVersion ?? "?"
        let newCount = store.changelog.filter { $0.status == "new" }.count
        return ZStack {
            Color.black.opacity(0.28).onTapGesture {}
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    Image(systemName: "arrow.down.app").foregroundStyle(Color.accentColor)
                    Text("Upgrade \(brand)").font(.system(size: 14, weight: .semibold))
                    Spacer()
                    Text("\(cur) → \(store.changelog.first?.version ?? store.availableVersion)")
                        .font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                }
                Text(store.loadingChangelog ? "Fetching the changelog from GitHub…"
                     : newCount == 0 && store.forceUpgrade ? "Nothing newer than yours. Upgrade Now rebuilds GitHub's main and installs it again."
                     : newCount == 1 ? "1 new version since yours. Each commit on main is a release."
                     : "\(newCount) new versions since yours. Each commit on main is a release.")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
                SwiftUI.Group {
                    if renderMode {
                        changelogList(Array(store.changelog.prefix(4))).frame(maxHeight: .infinity, alignment: .top)
                    } else {
                        ScrollView { changelogList(store.changelog) }
                    }
                }
                .frame(maxHeight: .infinity)
                .background(Color(nsColor: .textBackgroundColor).opacity(0.6), in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
                .overlay { if store.loadingChangelog { ProgressView().controlSize(.small) } }
                HStack {
                    Button("Cancel") { store.showChangelog = false }.keyboardShortcut(.cancelAction)
                    Spacer()
                    if newCount > 0 {
                        Button("Skip This Version") { store.skipThisVersion() }
                            .help("Don't offer this version again when \(brand) checks by itself (Check still finds it)")
                    }
                    Button("Upgrade Now") { store.upgradeFromPopup() }
                        .keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent)
                        .disabled(store.loadingChangelog || (newCount == 0 && !store.forceUpgrade))
                }
                .controlSize(.regular)
            }
            .padding(14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
            .shadow(color: .black.opacity(0.3), radius: 16, y: 6)
            .padding(.horizontal, 14).padding(.vertical, 18)
        }
    }

    func changelogList(_ entries: [ChangelogEntry]) -> some View {
        LazyVStack(alignment: .leading, spacing: 12) {
            ForEach(entries) { e in changelogEntry(e) }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// A commit body as the popup should wrap it: git's hard line breaks inside a paragraph or a list
    /// item are joined (else each wrapped line breaks again in the narrow sheet, a comb); blank lines
    /// and the start of a list item ("- ", "* ", "1. ") keep their line break.
    static func unwrap(_ body: String) -> String {
        var out: [String] = []
        for raw in body.components(separatedBy: "\n") {
            let line: String = raw.trimmingCharacters(in: .whitespaces)
            let item: Bool = line.hasPrefix("- ") || line.hasPrefix("* ") || line.hasPrefix("• ")
                || (line.first?.isNumber == true && line.contains(". ") && line.prefix(4).contains("."))
            if line.isEmpty {
                if out.last != "" { out.append("") }
            } else if item || out.isEmpty || out.last == "" || Self.isHeading(out[out.count - 1]) {
                let indent: String = String(raw.prefix(while: { $0 == " " }))
                out.append((item ? indent : "") + line)
            } else {
                out[out.count - 1] += " " + line
            }
        }
        while out.last == "" { out.removeLast() }
        return out.joined(separator: "\n")
    }

    /// A line that stands alone: all bold ("**Per file**"), or short and ending in a colon ("Per file:";
    /// a long one is a sentence that git wrapped after its colon).
    static func isHeading(_ line: String) -> Bool {
        let t: String = line.trimmingCharacters(in: .whitespaces)
        return (t.hasPrefix("**") && t.hasSuffix("**") && t.count > 4) || (t.hasSuffix(":") && t.count <= 40)
    }

    func changelogEntry(_ e: ChangelogEntry) -> some View {
        let day = Self.isoIn.date(from: e.date).map { Self.dayOut.string(from: $0) } ?? String(e.date.prefix(10))
        let text: String = Self.unwrap(e.body)
        let body = (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
            ?? AttributedString(text)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(e.version).font(.system(size: 11, weight: .semibold, design: .monospaced))
                Text(day).font(.system(size: 10)).foregroundStyle(.secondary)
                Spacer()
                if e.status == "new" {
                    Text("new").font(.system(size: 9, weight: .semibold)).foregroundStyle(.white)
                        .padding(.horizontal, 5).padding(.vertical, 1).background(Color.accentColor, in: Capsule())
                } else if e.status == "installed" {
                    Text("installed").font(.system(size: 9, weight: .semibold)).foregroundStyle(.green)
                        .padding(.horizontal, 5).padding(.vertical, 1).background(Color.green.opacity(0.15), in: Capsule())
                }
            }
            Text(e.subject).font(.system(size: 12, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
            if !e.body.isEmpty {
                Text(body).font(.system(size: 11)).foregroundStyle(.secondary).lineSpacing(1.5)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
            Divider().padding(.top, 4)
        }
        .opacity(e.status == "new" ? 1 : 0.6)
    }

    var buildDrawer: some View {
        VStack(alignment: .leading, spacing: 8) {
            Capsule().fill(Color.primary.opacity(0.2)).frame(width: 36, height: 4).frame(maxWidth: .infinity)
            HStack(alignment: .firstTextBaseline) {
                Text(store.buildError == nil ? "Upgrading to \(store.buildVersion.isEmpty ? "the newest version" : store.buildVersion)"
                     : "The upgrade didn't finish")
                    .font(.system(size: 13, weight: .semibold))
                Spacer()
                if store.buildError == nil {
                    Button("Cancel") { store.cancelBuild() }.controlSize(.small)
                } else {
                    Button("Close") { store.closeBuild() }.controlSize(.small).keyboardShortcut(.cancelAction)
                }
            }
            if let e = store.buildError {
                Text(e).font(.system(size: 11)).foregroundStyle(.red).fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            BuildOutput(log: store.buildLog, failed: store.buildError != nil)
            Text("When it's built and checked, \(brand) replaces itself and starts the new version (or puts itself back if that doesn't start), then updates the logger (one password prompt).")
                .font(.system(size: 10)).foregroundStyle(.tertiary)
        }
        .padding(14)
        .background(.regularMaterial, in: UnevenRoundedRectangle(cornerRadii: .init(topLeading: 12, topTrailing: 12)))
        .overlay(UnevenRoundedRectangle(cornerRadii: .init(topLeading: 12, topTrailing: 12)).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.25), radius: 12, y: -2)
    }

    // MARK: Report + AI pair

    var reportPair: some View {
        let running = store.aiRunning
        let lit = store.aiConnected && store.machine.allowsAI  // another machine's data goes to AI only where it allows it (D7)
        let of = store.machine.isLocal ? "" : " of \(store.machine.title), drawn here from its data"
        return HStack(spacing: 0) {
            Button { store.runReport() } label: {
                ZStack {
                    Text("Report").opacity(running ? 0 : 1)
                    if running { ProgressView().controlSize(.small).scaleEffect(0.6) }
                }
                .frame(minWidth: 46, minHeight: 20)
                .padding(.horizontal, 8)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .focusable(false)
            .foregroundStyle(running ? .secondary : .primary)
            .modifier(AIRunHelp(run: store.aiRun, running: running, store: store,
                                idle: lit ? "AI report of the last 24 h\(of) with \(store.aiSummary)" : "Open an HTML report of the last 24 h\(of)"))

            Rectangle().fill(Color.primary.opacity(0.15)).frame(width: 1, height: 14)

            // ✦ when not connected; a spinner while a connection is confirmed; then the provider's
            // mark. A click always opens the dialog, which shows (and changes) the connection.
            Button {
                if running { store.abortAI() } else { openAICallout() }
            } label: {
                SwiftUI.Group {
                    if running {
                        Image(systemName: "stop.fill").foregroundStyle(.red)
                    } else if store.aiConnecting {
                        ProgressView().controlSize(.small).scaleEffect(0.55)
                    } else if lit {
                        AIProviderMark(provider: store.aiProvider)
                    } else {
                        Image(systemName: "sparkles").foregroundStyle(.secondary)
                    }
                }
                .font(.system(size: 11, weight: .semibold))
                .frame(width: 30, height: 20)
                .background(showAI ? Color.primary.opacity(0.08) : .clear)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .focusable(false)
            .anchorPreference(key: StarAnchorKey.self, value: .bounds) { $0 }
            .help(running ? "Stop the AI report"
                  : store.aiConnecting ? "Checking the connection to \(store.aiProvider.title)…"
                  : lit ? "Reports include an AI analysis by \(store.aiSummary). Click to see or disconnect."
                  : store.aiConnected ? "\(store.machine.title) does not allow AI analysis of its data: its report comes without one. Click to see the connection."
                  : "Add an AI analysis to reports")

            Rectangle().fill(Color.primary.opacity(0.15)).frame(width: 1, height: 14)

            // the oomph skill for Claude sessions: copy a prompt or the raw link
            Menu {
                Section("Claude skill — paste into a session") {
                    Button("Copy prompt: add to the session's project") { copy(skillPrompt(allProjects: false)) }
                    Button("Copy prompt: add for all projects") { copy(skillPrompt(allProjects: true)) }
                }
                Button("Copy raw SKILL.md link") { copy(skillURL) }
            } label: {
                Image(systemName: copied ? "checkmark" : "link")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(copied ? Color.green : Color.secondary)
                    .frame(width: 30, height: 20)
                    .contentShape(Rectangle())
            }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
            .focusable(false)
            .help(copied ? "Copied — paste it into a Claude Code session" : "Share the oomph skill with a Claude session")
        }
        .font(.system(size: 12))
        .focusEffectDisabled()
        .background(Color.primary.opacity(0.07), in: RoundedRectangle(cornerRadius: 5))
        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
    }

    func openAICallout() {
        store.aiConnectError = nil
        withAnimation(.easeOut(duration: 0.15)) { showAI = true; showTopApps = false }
    }

    func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        copied = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { copied = false }
    }

    var footer: some View {
        HStack {
            if !m.isLocal {
                // another machine's pane: read-only, its own version and system, nothing of this Mac's
                // as much of the line as fits beside the Report group: its system goes first, then its version
                let parts: [String] = ["Read-only", m.info?.version.map { brand + " " + $0 }, m.info?.os_version].compactMap { $0 }
                ViewThatFits(in: .horizontal) {
                    ForEach((1...parts.count).reversed(), id: \.self) { n in
                        Text(parts.prefix(n).joined(separator: " · ")).lineLimit(1).fixedSize()
                    }
                }
                .font(.caption).foregroundStyle(.secondary)
                .help(parts.joined(separator: " · "))
                .tourAnchor("actions")
                // its reports are drawn here from its data (R2; 01 §3: in the same place as This Mac's)
                reportPair.tourAnchor("report")
                upgradeButtonView
            } else {
            HStack {
                if store.installed {
                    Button("Deactivate") {
                        store.runPrivileged("uninstall.sh") { error = $0 }
                    }.disabled(store.busy)
                    .help("Stop and remove the background logger (asks for your password). The logs are kept.")
                } else {
                    Button("Activate") {
                        store.runPrivileged("install.sh") { error = $0 }
                    }.buttonStyle(.borderedProminent).disabled(store.busy)
                    .help("Install and start the background logger that records memory every 30 s (asks for your password)")
                }
                upgradeButtonView
            }.tourAnchor("actions")
            reportPair.tourAnchor("report")
            }
            Spacer()
            Toggle("Launch at login", isOn: Binding(get: { store.launchAtLogin }, set: { store.setLaunchAtLogin($0) }))
                .toggleStyle(.checkbox).font(.caption).lineLimit(1).fixedSize()
                .help("Open \(brand) in the menu bar when you log in. The logger records either way.")
                .tourAnchor("login")
            Button {
                NSApp.terminate(nil)
            } label: { Image(systemName: "power") }
            .help("Quit oomph. The background logger keeps recording.")
        }
        .controlSize(.small)
    }
}

/// The strip's visible tabs, which a drag puts in another order: This Mac stays first and takes no drag; while a
/// tab is dragged over them a line shows where it would go (nothing where it would stay), and the drop moves it
/// (Store.moveTab: the strip at once, machines.json's `order` through the engine). The hidden tabs keep their
/// places in the order, so » lists them as before.
struct TabStrip: View {
    @ObservedObject var store: Store
    let visible: [Int]
    @State private var frames: [Int: CGRect] = [:]
    /// The slot of `visible` the dragged tab would go before (`visible.count`: after the last).
    @State private var slot: Int?

    var body: some View {
        if renderMode { tabs } else {
            tabs.onDrop(of: [.plainText], delegate: TabDrop(store: store, visible: visible, frames: frames, slot: $slot))
        }
    }

    var tabs: some View {
        HStack(alignment: .bottom, spacing: 2) {
            ForEach(visible, id: \.self) { i in
                let tab = MachineTab(store: store, index: i, m: store.machines[i])
                    .background(GeometryReader { g in
                        Color.clear.preference(key: TabFramesKey.self, value: [i: g.frame(in: .named("tabStrip"))])
                    })
                if i == 0 || renderMode {   // (a render can't draw a drag source: ImageRenderer's yellow)
                    tab
                } else {
                    tab.onDrag {
                        let mid = store.machines.indices.contains(i) ? store.machines[i].mid : ""
                        store.tabDrag = mid
                        return NSItemProvider(object: mid as NSString)
                    }
                }
            }
        }
        .coordinateSpace(name: "tabStrip")
        .onPreferenceChange(TabFramesKey.self) { frames = $0 }
        .overlay(alignment: .topLeading) {
            if let x = slotX {
                RoundedRectangle(cornerRadius: 1).fill(Color.accentColor).frame(width: 2, height: 18)
                    .offset(x: x - 1, y: 4).allowsHitTesting(false)
            }
        }
    }

    /// Where the line goes: in the 2 pt between two tabs, or just after the last.
    var slotX: CGFloat? {
        guard let k = slot else { return nil }
        if k < visible.count, let f = frames[visible[k]] { return f.minX - 1 }
        if let last = visible.last, let f = frames[last] { return f.maxX + 1 }
        return nil
    }
}

struct TabFramesKey: PreferenceKey {
    static var defaultValue: [Int: CGRect] = [:]
    static func reduce(value: inout [Int: CGRect], nextValue: () -> [Int: CGRect]) {
        value.merge(nextValue()) { $1 }
    }
}

/// The strip as a drop target for its own tabs (Store.tabDrag): the slot under the pointer, then the move.
struct TabDrop: DropDelegate {
    let store: Store
    let visible: [Int]
    let frames: [Int: CGRect]
    @Binding var slot: Int?

    /// The slot nearest the pointer: before the first tab whose middle is right of it, else after the last; never
    /// before This Mac, and none beside the dragged tab itself (it would stay where it is).
    static func slot(x: CGFloat, dragged: Int, visible: [Int], frames: [Int: CGRect]) -> Int? {
        guard dragged > 0, let at = visible.firstIndex(of: dragged) else { return nil }
        let k = max(1, visible.firstIndex { i in frames[i].map { x < $0.midX } ?? false } ?? visible.count)
        return k == at || k == at + 1 ? nil : k
    }

    func dragged() -> Int? { store.tabDrag.flatMap { mid in store.machines.firstIndex { $0.mid == mid } } }

    func validateDrop(info: DropInfo) -> Bool { dragged() != nil && info.hasItemsConforming(to: [.plainText]) }

    func dropUpdated(info: DropInfo) -> DropProposal? {
        guard let d = dragged() else { return DropProposal(operation: .forbidden) }
        let k = TabDrop.slot(x: info.location.x, dragged: d, visible: visible, frames: frames)
        if k != slot { slot = k }
        return DropProposal(operation: .move)
    }

    func dropExited(info: DropInfo) { slot = nil }

    func performDrop(info: DropInfo) -> Bool {
        defer { slot = nil }
        guard let k = slot, let mid = store.tabDrag, let p = info.itemProviders(for: [.plainText]).first else {
            store.tabDrag = nil
            return false
        }
        store.tabDrag = nil
        // before the tab at that slot, or right after the last visible one (a hidden tab after it stays after it)
        let before = k < visible.count ? visible[k] : (visible.last ?? 0) + 1
        let store = self.store
        // only the tab's own drag moves it (a text dragged in from elsewhere while one was left over says another)
        _ = p.loadObject(ofClass: NSString.self) { s, _ in
            let said = s as? String
            DispatchQueue.main.async { if said == mid { store.moveTab(mid, before: before) } }
        }
        return true
    }
}

/// One tab of the strip (roadmap 01 §3.2): the link's state as a glyph whose colour is the
/// machine's pressure, its name, and a 16 pt slot at the end that holds its badge (a red ! for an
/// open incident, an orange ring for an unseen one) or, under the pointer, the × that stops
/// watching it. This Mac has no ×. A tab at critical pressure that is not selected is tinted red.
struct MachineTab: View {
    @ObservedObject var store: Store
    let index: Int
    /// Its machine, observed here (APP-A-3: the store forwards only This Mac's and the shown tab's changes)
    @ObservedObject var m: MachineStore
    @State private var hover = false

    var body: some View {
        let sel = index == store.selected
        let alarm = m.critical && !sel
        return HStack(spacing: 6) {
            glyph(m)
            Text(m.title)
                .font(.system(size: 11.5, weight: sel ? .semibold : .regular))
                .italic(!m.isLocal && m.stale)
                .lineLimit(1).truncationMode(m.entry?.label == nil ? .middle : .tail)
                .foregroundStyle(alarm ? Color.red : sel ? Color.primary : Color.secondary)
                .frame(width: nameWidth(m.title, sel), alignment: .leading)
            if alarm && store.machines.count <= 4 { Text("critical").font(.system(size: 10)).foregroundStyle(.red) }
            if !m.isLocal || (!sel && (m.incidentOpen || m.hasUnseen)) {
                ZStack {
                    if hover && !m.isLocal {
                        Button { store.unpin(index) } label: {
                            Image(systemName: "xmark").font(.system(size: 8, weight: .bold)).foregroundStyle(.secondary)
                        }
                        .buttonStyle(.plain)
                        .help("Disconnect \(m.title) · it stays in Recents under +")
                    } else if !sel && m.incidentOpen {
                        Text("!").font(.system(size: 11, weight: .heavy)).foregroundStyle(.red)
                    } else if !sel && m.hasUnseen {
                        Circle().stroke(Color.orange, lineWidth: 1.5).frame(width: 7, height: 7)
                    }
                }
                .frame(width: 16, height: 16)
            }
        }
        .padding(.leading, 9).padding(.trailing, m.isLocal && !(!sel && (m.incidentOpen || m.hasUnseen)) ? 11 : 3)
        .frame(height: 24)
        .background(alarm ? Color.red.opacity(0.12) : sel ? Color(nsColor: .windowBackgroundColor) : Color.clear,
                    in: UnevenRoundedRectangle(topLeadingRadius: 7, topTrailingRadius: 7, style: .continuous))
        .contentShape(Rectangle())
        .onTapGesture { store.select(index) }
        .onHover { hover = $0 }
        .help(tooltip(m))
        .contextMenu {
            if m.isLocal {
                Button("Share this Mac…") { store.openConnect(share: true) }
            }
            if !m.isLocal {
                Button("Rename…") { store.rename(index) }
                Button("Reconnect") { store.reconnect(index) }
                Button("Copy address") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(m.entry?.address ?? m.mid, forType: .string)
                }
                if m.blocked { Button("Open Local Network settings") { Store.openLocalNetworkSettings() } }
                Divider()
                Button("Disconnect") { store.unpin(index) }
                Button("Forget…") { store.confirmForget(index) }
            }
        }
    }

    /// A filled dot: live, coloured by pressure (grey while that machine's logger is silent); a
    /// dotted circle while connecting; a slashed circle when not connected; an orange triangle
    /// when waiting will not help (its key changed, access revoked, ssh can't sign in, too old).
    /// Which of them is LinkRule.mark's (tools/vectors/tabs.json).
    @ViewBuilder func glyph(_ m: MachineStore) -> some View {
        switch m.linkMark {
        case .attention:
            Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 9)).foregroundStyle(.orange)
        case .blocked:
            Image(systemName: "hand.raised.fill").font(.system(size: 9)).foregroundStyle(.orange)
        case .connecting:
            Image(systemName: "circle.dotted").font(.system(size: 9)).foregroundStyle(.secondary)
        case .notConnected:
            Image(systemName: "circle.slash").font(.system(size: 10)).foregroundStyle(.secondary)
        case .live, .grace:
            let p = Pressure(rawValue: m.current?.pressure ?? 0) ?? .unknown
            let reporting = m.isLocal ? m.daemonRunning : m.inGrace || (m.current.map { m.now - $0.t < 3 * ($0.daemon?.interval ?? 30) + 15 } ?? false)
            Circle().fill(reporting ? p.color : Color.gray).frame(width: 7, height: 7).opacity(m.inGrace ? 0.6 : 1)
        }
    }

    /// The name's width: as wide as it is, at most 112 pt (142 when selected; roadmap 01 §3.2 caps a
    /// tab at 150 and 180 pt); a longer one is cut in the middle (a host name) or at the end (a label).
    func nameWidth(_ s: String, _ sel: Bool) -> CGFloat {
        let font = NSFont.systemFont(ofSize: 11.5, weight: sel ? .semibold : .regular)
        let w: CGFloat = ceil((s as NSString).size(withAttributes: [.font: font]).width) + 1
        return min(w, sel ? 142 : 112)
    }

    func tooltip(_ m: MachineStore) -> String {
        if m.isLocal { return "This Mac" }
        var parts = [m.title]
        if let e = m.entry { parts.append(e.address + (e.transport == "ssh" ? " (ssh)" : "")) }
        if let v = m.info?.os_version { parts.append((m.info?.os == "linux" ? "Linux " : "macOS ") + v) }
        if let v = m.info?.version { parts.append(brand + " " + v) }
        parts.append(m.allowsAI ? "AI analysis allowed there" : "AI analysis not allowed there")
        if m.linkLive { parts.append("connected") } else if let t = m.link?.last_contact {
            parts.append("last contact " + Fmt.when(t))
        }
        if m.blocked {
            parts.append("Blocked by macOS: allow \(brand) in System Settings › Privacy & Security › Local Network")
        } else if !m.linkLive, let d = m.link?.detail, !d.isEmpty {
            parts.append(d)
        }
        return parts.joined(separator: " · ")
    }
}

/// The connected provider's mark on the ✦ button: Claude's orange burst, OpenAI's aperture,
/// Ollama's llama. Drawn here (no bundled brand artwork).
struct AIProviderMark: View {
    let provider: AIProvider
    var body: some View {
        switch provider {
        case .claude:
            ClaudeBurst().fill(Color(red: 0.85, green: 0.47, blue: 0.34)).frame(width: 14, height: 14)
        case .openai:
            Image(systemName: "camera.aperture").font(.system(size: 12, weight: .semibold)).foregroundStyle(.primary)
        case .ollama:
            Text("🦙").font(.system(size: 12))
        }
    }
}

/// A burst of tapered rays of slightly varying length, after Claude's mark.
struct ClaudeBurst: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        let c = CGPoint(x: r.midX, y: r.midY), R = min(r.width, r.height) / 2
        let n = 12
        for i in 0..<n {
            // Everything CGFloat: older compilers find `cos` ambiguous with mixed Double/CGFloat.
            let a: CGFloat = CGFloat(i) / CGFloat(n) * 2 * .pi - .pi / 2
            let len: CGFloat = R * (i % 2 == 0 ? 1.0 : 0.84)
            let w: CGFloat = 0.26  // half the ray's angular width at its base
            let tip = CGPoint(x: c.x + cos(a) * len, y: c.y + sin(a) * len)
            let l = CGPoint(x: c.x + cos(a - w) * R * 0.3, y: c.y + sin(a - w) * R * 0.3)
            let rr = CGPoint(x: c.x + cos(a + w) * R * 0.3, y: c.y + sin(a + w) * R * 0.3)
            p.move(to: c); p.addLine(to: l); p.addLine(to: tip); p.addLine(to: rr); p.closeSubpath()
        }
        p.addEllipse(in: CGRect(x: c.x - R * 0.3, y: c.y - R * 0.3, width: R * 0.6, height: R * 0.6))
        return p
    }
}

/// A view's frame handed up to the popup, the first one reported winning: where a callout hangs from (APP-B-4: five
/// byte-identical keys before).
protocol FirstAnchorKey: PreferenceKey where Value == Anchor<CGRect>? {}
extension FirstAnchorKey {
    static var defaultValue: Anchor<CGRect>? { nil }
    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) { value = value ?? nextValue() }
}

struct MoreAnchorKey: FirstAnchorKey {}

struct TopAppAnchorKey: FirstAnchorKey {}

/// Where a quiet machine's capsule is: its remedy's callout hangs from it (03 §3.9 state A).
struct RemedyAnchorKey: FirstAnchorKey {}

/// The chart's time ranges as a segmented control drawn in SwiftUI. Every segment has a fixed
/// width, so nothing gets re-measured: the native NSSegmentedControl re-measured itself right
/// after the popup opened and briefly changed width.
struct RangeSegments: View {
    @Binding var selection: Double
    @Environment(\.colorScheme) private var scheme
    static let options: [(symbol: String?, label: String, value: Double, help: String)] = [
        ("infinity", "", .infinity, "All history, on a logarithmic time axis"),
        (nil, "24h", 24 * 3600, "The last 24 hours"),
        (nil, "6h", 6 * 3600, "The last 6 hours"),
        (nil, "1h", 3600, "The last hour"),
    ]
    let segment: CGFloat = 45, height: CGFloat = 22

    var body: some View {
        let opts = Self.options
        let idx = opts.firstIndex { $0.value == selection } ?? 0
        ZStack(alignment: .leading) {
            RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Color.primary.opacity(0.07))
            // separators between neighbours that aren't next to the selected segment
            ForEach(1..<opts.count, id: \.self) { i in
                Rectangle().fill(Color.primary.opacity(i == idx || i == idx + 1 ? 0 : 0.15))
                    .frame(width: 1, height: 12)
                    .offset(x: CGFloat(i) * segment - 0.5)
            }
            RoundedRectangle(cornerRadius: 5, style: .continuous)
                .fill(scheme == .dark ? Color.white.opacity(0.25) : Color.white)
                .shadow(color: .black.opacity(0.2), radius: 0.5, y: 0.5)
                .frame(width: segment - 4, height: height - 4)
                .offset(x: CGFloat(idx) * segment + 2)
                .animation(.easeOut(duration: 0.2), value: idx)
            HStack(spacing: 0) {
                ForEach(opts.indices, id: \.self) { i in
                    Button { if opts[i].value != selection { selection = opts[i].value } } label: {
                        SwiftUI.Group {
                            if let sym = opts[i].symbol { Image(systemName: sym).font(.system(size: 12, weight: .semibold)) }
                            else { Text(opts[i].label).font(.system(size: 12, weight: .medium)) }
                        }
                        .foregroundStyle(i == idx ? Color.primary : Color.primary.opacity(0.75))
                        .frame(width: segment, height: height)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).focusable(false)
                    .help(opts[i].help)
                }
            }
        }
        .frame(width: segment * CGFloat(opts.count), height: height)
        .focusEffectDisabled()
    }
}

/// Where the dashboard's parts are, for the guided tour's spotlight and bubbles.
struct TourAnchorKey: PreferenceKey {
    static var defaultValue: [String: Anchor<CGRect>] = [:]
    static func reduce(value: inout [String: Anchor<CGRect>], nextValue: () -> [String: Anchor<CGRect>]) {
        value.merge(nextValue()) { a, _ in a }
    }
}

extension View {
    func tourAnchor(_ id: String) -> some View {
        // transform, not set: a part inside another part (the chip in the header) keeps its own entry
        transformAnchorPreference(key: TourAnchorKey.self, value: .bounds) { $0[id] = $1 }
    }
}

/// The tour's dim: the whole panel minus a rounded hole, which glides from zone to zone.
struct TourSpotlight: Shape {
    var hole: CGRect
    /// A disc joined to the hole (the + on the hairline, roadmap 01 §3.12): one outline, no seam.
    var disc: CGRect? = nil
    var frameOnly = false
    var animatableData: AnimatablePair<AnimatablePair<CGFloat, CGFloat>, AnimatablePair<CGFloat, CGFloat>> {
        get { .init(.init(hole.minX, hole.minY), .init(hole.width, hole.height)) }
        set { hole = CGRect(x: newValue.first.first, y: newValue.first.second, width: newValue.second.first, height: newValue.second.second) }
    }
    func path(in r: CGRect) -> Path {
        var p = Path()
        if !frameOnly { p.addRect(r.insetBy(dx: -2, dy: -2)) }
        guard let d = disc, d.width > 0, d.minY < hole.minY, d.maxY > hole.maxY else {
            p.addRoundedRect(in: hole, cornerSize: CGSize(width: 8, height: 8), style: .continuous)
            return p
        }
        // the band, interrupted by the disc's arcs above and below it
        let rad: CGFloat = d.width / 2, c = CGPoint(x: d.midX, y: d.midY)
        let up: CGFloat = c.y - hole.minY, down: CGFloat = hole.maxY - c.y
        let a1: CGFloat = asin(min(1, up / rad)), a2: CGFloat = asin(min(1, down / rad))
        p.move(to: CGPoint(x: hole.minX, y: hole.minY))
        p.addLine(to: CGPoint(x: c.x - rad * cos(a1), y: hole.minY))
        p.addArc(center: c, radius: rad, startAngle: .radians(Double.pi + Double(a1)), endAngle: .radians(-Double(a1)), clockwise: false)
        p.addLine(to: CGPoint(x: hole.maxX, y: hole.minY))
        p.addLine(to: CGPoint(x: hole.maxX, y: hole.maxY))
        p.addLine(to: CGPoint(x: c.x + rad * cos(a2), y: hole.maxY))
        p.addArc(center: c, radius: rad, startAngle: .radians(Double(a2)), endAngle: .radians(Double.pi - Double(a2)), clockwise: false)
        p.addLine(to: CGPoint(x: hole.minX, y: hole.maxY))
        p.closeSubpath()
        return p
    }
}

struct StarAnchorKey: FirstAnchorKey {}

/// The little triangle under the AI callout, pointing down at the ✦ button.
/// A callout's chrome (APP-B-4): the bubble (padding, material, hairline, shadow) and its arrow, at the top pointing up
/// or at the bottom pointing down, centred on `arrowX` within a bubble of `width` (the frame the caller gives it:
/// the arrow's offset is derived from it, never a literal). `expand`: the content takes the bubble's whole width.
struct Callout<Content: View>: View {
    enum Edge { case top, bottom }
    let arrow: Edge
    let arrowX: CGFloat
    let width: CGFloat
    var expand = false
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(spacing: 0) {
            if arrow == .top { tip.rotationEffect(.degrees(180)).offset(x: arrowX - width / 2) }
            content()
                .padding(12)
                .frame(maxWidth: expand ? .infinity : nil, alignment: .leading)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
            if arrow == .bottom { tip.offset(x: arrowX - width / 2) }
        }
        .shadow(color: .black.opacity(0.22), radius: 12, y: 4)
    }

    var tip: some View {
        CalloutArrow()
            .fill(.regularMaterial)
            .overlay(CalloutArrow().stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
            .frame(width: 16, height: 8)
    }
}

struct CalloutArrow: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: r.minX, y: r.minY))
        p.addLine(to: CGPoint(x: r.midX, y: r.maxY))
        p.addLine(to: CGPoint(x: r.maxX, y: r.minY))
        return p
    }
}

// MARK: - Connecting and sharing (roadmap 01 §3.7–§3.10, R1b)

/// The AI connect callout (APP-B-2): its draft fields are its own state, so typing a token, choosing a model or the
/// Ollama models arriving re-evaluates this callout alone, not the popup and its chart.
struct AIConnectCallout: View {
    @ObservedObject var store: Store
    @Binding var showAI: Bool
    let arrowX: CGFloat
    let width: CGFloat
    @State private var draftProvider: AIProvider = .claude
    @State private var draftToken = ""
    @State private var draftModel = ""
    @State private var draftURL = ""
    @State private var ollamaModels: [String] = []
    @State private var started = false

    var body: some View {
        aiCallout(arrowX: arrowX, width: width)
            .onAppear {   // as the callout opens: the provider in use, its model and address
                guard !started else { return }
                started = true
                draftProvider = store.aiProvider
                loadDraft(for: draftProvider, clearError: false)   // (the click that opened it cleared it)
            }
    }

    func loadDraft(for p: AIProvider, clearError: Bool = true) {
        // never from the keychain (reading it asks for access): pasted on each connect
        draftToken = ""
        if clearError { store.aiConnectError = nil }
        draftModel = store.aiModel(p)
        draftURL = store.ollamaURL
        if p == .ollama { fetchOllamaModels() }
    }

    func fetchOllamaModels() {
        ollamaModels = []
        guard let url = URL(string: (draftURL.isEmpty ? "http://localhost:11434" : draftURL) + "/api/tags") else { return }
        URLSession.shared.dataTask(with: url) { data, _, _ in
            let names = ((try? JSONSerialization.jsonObject(with: data ?? Data())) as? [String: Any])
                .flatMap { $0["models"] as? [[String: Any]] }?.compactMap { $0["name"] as? String } ?? []
            DispatchQueue.main.async {
                ollamaModels = names
                if draftModel.isEmpty, let first = names.first { draftModel = first }
            }
        }.resume()
    }

    var canConnect: Bool { !draftProvider.needsToken || !draftToken.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    func connectAI() {
        let p = draftProvider
        store.connectAI(p, token: p.needsToken ? draftToken.trimmingCharacters(in: .whitespacesAndNewlines) : "",
                        model: draftModel.trimmingCharacters(in: .whitespaces),
                        url: draftURL.isEmpty ? "http://localhost:11434" : draftURL) { ok in
            if ok { withAnimation(.easeOut(duration: 0.15)) { showAI = false } }
        }
    }

    func aiCalloutHeader(connected: Bool, busy: Bool) -> some View {
        HStack(spacing: 6) {
            if connected { AIProviderMark(provider: store.aiProvider) } else {
                Image(systemName: "sparkles").foregroundStyle(.purple)
            }
            Text("AI analysis in reports").font(.system(size: 13, weight: .semibold))
            Spacer()
            if connected {
                HStack(spacing: 4) {
                    Circle().fill(Color.green).frame(width: 6, height: 6)
                    Text("Connected").font(.system(size: 10, weight: .medium)).foregroundStyle(.secondary)
                }
            } else if busy {
                Text("Connecting…").font(.system(size: 10, weight: .medium)).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder func aiCalloutFields(connected: Bool, busy: Bool) -> some View {
        if draftProvider.needsToken {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    // connected: dots in place of the key, which is not read just to fill the field
                    SecureField("Paste access token", text: connected ? .constant(String(repeating: "•", count: 24)) : $draftToken)
                        .textFieldStyle(.roundedBorder)
                        .onSubmit { if canConnect && !connected && !busy { connectAI() } }
                    Button("Paste") { draftToken = NSPasteboard.general.string(forType: .string) ?? "" }
                }
                Text(draftProvider.keyHint).font(.system(size: 10)).foregroundStyle(.secondary)
            }
        } else {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    TextField("http://localhost:11434", text: $draftURL).textFieldStyle(.roundedBorder)
                        .onSubmit { fetchOllamaModels() }
                    Button { fetchOllamaModels() } label: { Image(systemName: "arrow.clockwise") }
                        .help("Look for local models")
                }
                Text(ollamaModels.isEmpty ? "No Ollama models found at this address yet — is `ollama serve` running?"
                     : "\(ollamaModels.count) local model\(ollamaModels.count == 1 ? "" : "s") found")
                    .font(.system(size: 10)).foregroundStyle(.secondary)
            }
        }
        HStack(spacing: 6) {
            Text("Model").font(.system(size: 11)).foregroundStyle(.secondary)
            if draftProvider == .ollama && !ollamaModels.isEmpty {
                Picker("", selection: $draftModel) { ForEach(ollamaModels, id: \.self) { Text($0).tag($0) } }
                    .labelsHidden()
            } else {
                TextField(draftProvider.defaultModel, text: $draftModel).textFieldStyle(.roundedBorder)
            }
        }
    }

    @ViewBuilder func aiCalloutNote(connected: Bool) -> some View {
        if let e = store.aiConnectError {
            SwiftUI.Label(e, systemImage: "exclamationmark.triangle.fill")
                .font(.system(size: 10)).foregroundStyle(.red)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        } else if connected {
            Text("Reports include an analysis by \(store.aiSummary). Disconnect to switch provider or key.")
                .font(.system(size: 10)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        } else {
            Text(draftProvider == .ollama
                 ? "Reports are analysed on this Mac; nothing leaves it."
                 : "AI reports send memory figures, process names and project paths from \(brand)'s logs to \(draftProvider == .claude ? "Anthropic" : "OpenAI"). The key stays in your keychain.")
                .font(.system(size: 10)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    func aiCalloutButtons(connected: Bool, busy: Bool) -> some View {
        HStack {
            Button(connected ? "Close" : "Cancel") { withAnimation(.easeOut(duration: 0.15)) { showAI = false } }
                .keyboardShortcut(.cancelAction)
            Spacer()
            Button("Disconnect") { withAnimation(.easeOut(duration: 0.15)) { store.disconnectAI() } }
                .disabled(!connected)
                .help(connected ? "Stop adding an AI analysis to reports, and forget the key. A key an earlier version of "
                      + "\(brand) saved can stay in your keychain (“\(Keychain.service)” in Keychain Access) until you delete it there."
                      : "Not connected")
            Button { connectAI() } label: { Text(busy ? "Connecting…" : "Connect") }
                .keyboardShortcut(.defaultAction)
                .disabled(connected || busy || !canConnect)
                .help("Check that \(draftProvider.title) accepts the key and knows the model (no tokens spent), then use it for reports")
        }
    }

    func aiCallout(arrowX: CGFloat, width: CGFloat) -> some View {
        // connected: the provider's tab is fixed, the fields are read-only, only Disconnect works
        let connected = store.aiConnected
        let busy = store.aiConnecting
        return Callout(arrow: .bottom, arrowX: arrowX, width: width) {
            VStack(alignment: .leading, spacing: 10) {
                aiCalloutHeader(connected: connected, busy: busy)
                Picker("", selection: $draftProvider) {
                    ForEach(AIProvider.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented).labelsHidden()
                .disabled(connected || busy)
                .onChange(of: draftProvider) { _, p in loadDraft(for: p) }
                aiCalloutFields(connected: connected, busy: busy)
                    .disabled(connected || busy)
                aiCalloutNote(connected: connected)
                aiCalloutButtons(connected: connected, busy: busy)
            }

        }
        .controlSize(.small)
    }

}

/// The build drawer's step and log (APP-A-6): it observes the build's own BuildLog, so a line redraws this alone.
/// The Report button's tooltip (APP-A-6): while a report runs, its progress line, observed here alone.
struct AIRunHelp: ViewModifier {
    @ObservedObject var run: AIRun
    let running: Bool
    let store: Store
    let idle: String
    func body(content: Content) -> some View { content.help(running ? store.aiTooltip(run.progress) : idle) }
}

struct BuildOutput: View {
    @ObservedObject var log: BuildLog
    let failed: Bool

    var body: some View {
        if !failed {
            ProgressView(value: nil as Double?).progressViewStyle(.linear)
            Text(log.progress).font(.system(size: 11)).foregroundStyle(.secondary)
        }
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 1) {
                    ForEach(Array(log.lines.enumerated()), id: \.offset) { i, l in
                        Text(l).font(.system(size: 9.5, design: .monospaced)).foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading).id(i)
                    }
                }.padding(6)
            }
            .frame(height: 110)
            .background(Color(nsColor: .textBackgroundColor).opacity(0.5), in: RoundedRectangle(cornerRadius: 5))
            .onChange(of: log.lines.count) { _, n in if n > 0 { proxy.scrollTo(n - 1, anchor: .bottom) } }
        }
    }
}
