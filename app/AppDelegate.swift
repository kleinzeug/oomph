import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// The popup's SwiftUI content, which tells the panel when its ideal size changes (a click on a tile, the
/// history arriving, a reservation coming or going), so the panel follows it at once and in step with the
/// content's own animation, instead of at the next open, click or tick.
final class PopupHostingView: NSHostingView<PopoverView> {
    var onSizeChange: (() -> Void)?
    override func invalidateIntrinsicContentSize() {
        super.invalidateIntrinsicContentSize()
        onSizeChange?()
    }
}

/// Borderless panel used instead of NSPopover, positioned explicitly below the status item.
final class PopupPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    /// The tabs' keys (Store.machineKey), seen before any view: a ⌃⇥ never reaches the key-view loop.
    var onKey: ((NSEvent) -> Bool)?
    override func sendEvent(_ e: NSEvent) {
        if e.type == .keyDown, attachedSheet == nil, onKey?(e) == true { return }
        super.sendEvent(e)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSPopoverDelegate {
    let store = Store()
    var item: NSStatusItem!
    var panel: PopupPanel!
    var hosting: PopupHostingView!
    /// A size change waits for the end of SwiftUI's pass (coalesced); the frame the panel is moving to;
    /// the compact level being searched (each step changes the size: only its end places the panel).
    var sizePending = false
    var frameTarget: NSRect?
    /// The panel's own frame animation (position): from where, since when, stepped once a display frame.
    var frameFrom = NSRect.zero
    var frameStart: CFTimeInterval = 0
    var frameLink: CADisplayLink?
    var choosingLevel = false
    /// When the tab on show last changed: a size change that follows within `snapWindow` places the panel in one step.
    var switchedAt: CFTimeInterval = 0
    static let snapWindow: CFTimeInterval = 0.4
    var timer: Timer?
    var clickMonitor: Any?
    var lastClose = Date.distantPast
    /// The connect popover (roadmap 01 §3.7): an NSPopover anchored to the +, a window of its own, so
    /// it is not clipped by the panel. Built and shown only with machinesUI.
    var popover: NSPopover?
    var watchers: [AnyCancellable] = []

    var isShown: Bool { panel?.isVisible ?? false }

    func applicationDidFinishLaunching(_ n: Notification) {
        signal(SIGPIPE, SIG_IGN)  // a child that ended (the engine, a report) must not take the app with it
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        store.machine.reloadPoints()  // in the background: the first popup then opens with its chart ready
        store.watchPath()             // the Network tile's "metered?"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        item.button?.imageScaling = .scaleNone

        panel = PopupPanel(contentRect: NSRect(x: 0, y: 0, width: popupWidth, height: 400),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.level = .popUpMenu
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        panel.delegate = self
        panel.onKey = { [weak self] e in (self?.store.machineKey(e) ?? false) || (self?.store.resourceKey(e) ?? false) }
        let fx = NSVisualEffectView()
        fx.material = .popover
        fx.blendingMode = .behindWindow
        fx.state = .active
        fx.wantsLayer = true
        fx.layer?.cornerRadius = 10
        fx.layer?.masksToBounds = true
        hosting = PopupHostingView(rootView: PopoverView(store: store))
        hosting.onSizeChange = { [weak self] in self?.sizeChanged() }
        hosting.translatesAutoresizingMaskIntoConstraints = false
        fx.addSubview(hosting)
        NSLayoutConstraint.activate([
            hosting.leadingAnchor.constraint(equalTo: fx.leadingAnchor), hosting.trailingAnchor.constraint(equalTo: fx.trailingAnchor),
            hosting.topAnchor.constraint(equalTo: fx.topAnchor), hosting.bottomAnchor.constraint(equalTo: fx.bottomAnchor)])
        panel.contentView = fx

        store.local.refreshCurrent()
        store.local.loadIncidents()
        updateIcon()
        timer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in self?.tick() }
        store.onResize = { [weak self] in DispatchQueue.main.async { if self?.isShown == true { self?.position(animated: true) } } }
        // the size follows by itself (sizeChanged); a compact popup searches its level again, as a smaller
        // selection may fit a roomier level
        store.onSelectionChanged = { [weak self] in
            DispatchQueue.main.async { if let self, self.isShown, self.store.compactLevel > 0 { self.chooseLevel(animated: true) } }
        }
        store.onPlusMoved = { [weak self] in
            guard let self, let p = self.popover, p.isShown else { return }
            DispatchQueue.main.async { p.positioningRect = self.plusAnchorRect }
        }
        // the popover's own window giving up the keyboard (to another app) closes the popup as well
        NotificationCenter.default.addObserver(forName: NSWindow.didResignKeyNotification, object: nil, queue: .main) { [weak self] n in
            guard let self, let w = n.object as? NSWindow, w === self.popover?.contentViewController?.view.window else { return }
            self.keyMoved()
        }
        watchers = [
            // another tab: its pane replaces the last one in one step, and so does the panel (no animation): a pane of
            // another height followed by a 0.2 s animation (and the reload select() starts, which can change the
            // height again a moment later and restarted it) left the panel lagging and bouncing behind its content
            store.$selected.removeDuplicates().dropFirst().sink { [weak self] _ in self?.switchedAt = CACurrentMediaTime() },
            store.$connectShown.removeDuplicates().sink { [weak self] on in DispatchQueue.main.async { self?.showConnect(on) } },
            // under the administrator prompt and while a fresh code waits, the panel stays and sits
            // below menus and system dialogs (roadmap 01 §3.8 rule 3)
            store.$busy.combineLatest(store.$shareWaiting).sink { [weak self] _ in
                DispatchQueue.main.async { self?.panel.level = self?.store.holdsPanel == true ? .floating : .popUpMenu }
            },
        ]

        store.onStepDown = { [weak self] down in
            guard let self else { return }
            if down { self.close() }
            self.item.isVisible = !down  // one icon while the new copy starts; back after a rollback, with the drawer
            if !down && !self.isShown { self.toggle() }
        }
        // `oomph upgrade install`: a notification now, the request file at the latest on the next tick
        DistributedNotificationCenter.default().addObserver(forName: upgradeInstallNote, object: nil, queue: .main) { [weak self] _ in
            self?.store.takeInstallRequest()
        }
        store.takeInstallRequest()
        // up to 1.16.6 the clone, staging and previous.app lay beside the other state: the CLI moves them once
        if ProcessInfo.processInfo.environment["OOMPH_UPGRADE_DIR"] == nil,
           ["src", "staging", "previous.app"].contains(where: { FileManager.default.fileExists(atPath: oldUpgradeDir + "/" + $0) }) {
            store.runUpgradeCLI(["status", "--json"]) { _, _ in }
        }

        // Relaunched by an upgrade: tell the old copy (it waits as a watchdog; 1.16.6 and older don't, and
        // pass no --watchdog), show the popup and go straight on to the logger update.
        if CommandLine.arguments.contains("--after-upgrade") {
            let args = CommandLine.arguments
            let watchdog = args.firstIndex(of: "--watchdog").flatMap { args.count > $0 + 1 ? pid_t(args[$0 + 1]) : nil }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.store.reportLaunched(watchdog: watchdog) }
            store.upgradeButton = .upToDate
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) { [weak self] in
                guard let self else { return }
                if !self.isShown { self.toggle() }
                self.store.upgradeButton = .upToDate
                if self.store.installed && self.store.needsUpdate {
                    self.store.runPrivileged("install.sh") { [weak self] e in
                        if let e { self?.store.alertText = "Upgraded to \(self?.store.bundledVersion ?? "the new version"), but the logger update failed: \(e)" }
                    }
                }
            }
        }
    }

    /// `oomph://CODE@HOST` from a browser, a message or `open` (the app's URL scheme, R2): the popup opens
    /// on the + with the link filled in; nothing is sent until Pair. Without machinesUI nothing happens.
    func application(_ application: NSApplication, open urls: [URL]) {
        guard let u = urls.first(where: { $0.absoluteString.lowercased().hasPrefix(ConnectInput.scheme) }) else { return }
        guard store.openLink(u.absoluteString) else { return }
        if !isShown { toggle() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in self?.store.openConnect() }
    }

    func tick() {
        if FileManager.default.fileExists(atPath: upgradeDir + "/request.json") { store.takeInstallRequest() }
        store.local.refreshCurrent()
        // while the popup is closed, This Mac's incidents are read again only when their folder changed (a new
        // incident) or the logger names another open one (APP-B-11: listed and decoded every 10 s before); the
        // opening rule still sees a new one, as the folder's stamp moves with it
        let a = try? FileManager.default.attributesOfItem(atPath: logDir + "/incidents")
        let stamp = "\((a?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0)/\(store.local.current?.daemon?.incident ?? "")"
        if isShown || stamp != incidentsStamp {
            incidentsStamp = stamp
            store.local.loadIncidents()
        }
        if isShown { store.machine.reloadPoints(); DispatchQueue.main.async { self.position(animated: true) } }
        updateIcon()
    }
    private var incidentsStamp = ""
    private var chipKey = ""

    @objc func toggle() {
        if isShown { close(); return }
        // clicking the icon first makes the panel resign key (which closes it); don't reopen on that same click
        if Date().timeIntervalSince(lastClose) < 0.35 { return }
        store.applyOpeningRule()
        store.machine.refreshAll()
        store.resourcesOpened()
        store.popupOpened()
        store.machinesOpened()
        chooseLevel()
        position()
        panel.makeKeyAndOrderFront(nil)
        // nothing focused on open: a focus ring is drawn above everything, callouts included
        DispatchQueue.main.async { self.panel.makeFirstResponder(nil) }
        DispatchQueue.main.async { self.position() }  // SwiftUI may settle its size one pass later
        clickMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            if self?.store.holdsPanel != true { self?.close() }
        }
        // a draft outlives a close: the popover comes back at its step (roadmap 01 §3.8 rule 2)
        // (Share this Mac only while a code it made is still good: after Done it no longer comes back)
        // (the + itself always opens on connecting; this reopening alone goes back to a code that waits)
        let d = store.draft
        let sharing = store.shareWaiting || d.step == .share && store.shareCodeValid
        if sharing || d.alive && (d.step != .start && d.step != .share || !d.text.isEmpty) {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in self?.store.openConnect(share: sharing) }
        }
    }

    /// The popover on the +, or away. With `connectSheet` the popup shows a sheet instead (PopoverView).
    func showConnect(_ on: Bool) {
        guard !connectAsSheet else { return }
        if !on || !isShown {
            if popover?.isShown == true { popover?.performClose(nil) }
            return
        }
        guard store.plusRect.width > 0, hosting.window != nil else { store.connectShown = false; return }
        if popover == nil {
            let p = NSPopover()
            p.behavior = .applicationDefined
            p.animates = !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
            let host = NSHostingController(rootView: ConnectView(store: store, draft: store.draft))
            host.sizingOptions = .preferredContentSize
            p.contentViewController = host
            p.delegate = self
            popover = p
        }
        if popover?.isShown != true {
            popover?.show(relativeTo: plusAnchorRect, of: hosting, preferredEdge: hosting.isFlipped ? .maxY : .minY)
        }
    }

    /// The + in the hosting view's own coordinates (SwiftUI measures from the top left).
    var plusAnchorRect: NSRect {
        let r = store.plusRect
        return hosting.isFlipped ? r : NSRect(x: r.minX, y: hosting.bounds.height - r.maxY, width: r.width, height: r.height)
    }

    func popoverDidClose(_ n: Notification) {
        if store.connectShown { store.connectShown = false }
    }

    /// The panel or the popover lost the keyboard: it closes, unless the keyboard went from one to the
    /// other, or the panel is held (the administrator prompt, a code that waits).
    func keyMoved() {
        DispatchQueue.main.async { [weak self] in
            guard let self, self.isShown else { return }
            let key = NSApp.keyWindow
            if key === self.panel || (key != nil && key === self.popover?.contentViewController?.view.window) { return }
            if self.panel.attachedSheet != nil || self.store.holdsPanel { return }
            self.close()
        }
    }

    /// The content's ideal size changed: once SwiftUI has finished this pass, the panel takes the new size,
    /// animated like the content (a click on a tile animates both for 0.2 s, its top edge staying put); right after
    /// a switch of tabs in one step, as the pane itself changed in one. Too tall for the screen, a popup with the
    /// resources on goes to its next compact level instead.
    func sizeChanged() {
        guard !sizePending else { return }
        sizePending = true
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.sizePending = false
            guard self.isShown, !self.choosingLevel else { return }
            let animated = CACurrentMediaTime() - self.switchedAt > AppDelegate.snapWindow
            if self.store.compactLevel < 5, let room = self.room(),
               self.hosting.fittingSize.height > room {
                self.chooseLevel(from: self.store.compactLevel + 1, animated: animated)
            } else {
                self.position(animated: animated)
            }
        }
    }

    /// The height the popup may take on the screen of the status item: from just below the menu bar down.
    func room() -> CGFloat? {
        guard let button = item.button, let win = button.window else { return nil }
        let screen = win.screen ?? NSScreen.main!
        let r = win.convertToScreen(button.convert(button.bounds, to: nil))
        return PopupFrame.room(icon: r, visible: screen.visibleFrame)
    }

    /// Place the panel directly under the status item, top edge just below the menu bar,
    /// clamped to the visible area of the screen the icon is on (PopupFrame.target). Animated: a panel on screen
    /// moves to the new frame in 0.2 s (none with reduced motion); the frame it is already moving to is left alone.
    /// Not animated: one setFrame, and an animation under way ends there.
    /// The panel steps its frame itself, once a display frame, with the top edge fixed and only the
    /// bottom edge moving (`animator().setFrame` was seen to set the final frame in one step); the content does not
    /// size the window (PopoverView lays itself out at its full height, pinned to the top; the hosting view's
    /// intrinsic size constraints are weaker than the window's own, so AppKit never resizes the panel by itself).
    func position(animated: Bool = false) {
        guard let button = item.button, let win = button.window else { return }
        let r = win.convertToScreen(button.convert(button.bounds, to: nil))
        let screen = win.screen ?? NSScreen.main!
        hosting.layoutSubtreeIfNeeded()
        let (frame, clamped) = PopupFrame.target(icon: r, visible: screen.visibleFrame, content: hosting.fittingSize)
        if store.popupClamped != clamped { store.popupClamped = clamped }
        let smooth = animated && isShown && !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        if smooth && frame == frameTarget { return }
        frameTarget = frame
        frameLink?.invalidate(); frameLink = nil
        guard smooth, panel.frame != frame, let view = panel.contentView else {
            if panel.frame != frame { panel.setFrame(frame, display: true) }   // one step: the only frame set
            return
        }
        frameFrom = panel.frame
        frameStart = CACurrentMediaTime()
        let link = view.displayLink(target: self, selector: #selector(frameStep))
        link.add(to: .main, forMode: .common)
        frameLink = link
    }

    /// One display frame of the panel's animation: SwiftUI's easeInOut over 0.2 s, like the content's own
    /// (PopupFrame.step). The top edge is the target's from the first frame on (an animation that starts from a
    /// frame whose top moved, the menu bar's or an earlier one's, does not slide it back); the height grows or
    /// shrinks at the bottom, in whole points.
    @objc func frameStep(_ link: CADisplayLink) {
        guard let to = frameTarget else { link.invalidate(); frameLink = nil; return }
        let p = (link.targetTimestamp - frameStart) / PopupFrame.duration
        let f = PopupFrame.step(from: frameFrom, to: to, progress: p)
        if f != panel.frame { panel.setFrame(f, display: true) }
        if p >= 1 { link.invalidate(); frameLink = nil }
    }

    /// The compact level (roadmap 02 §3.7.5): the first whose popup fits the screen's visible height, chosen
    /// when the popup opens and when the selection changes. Only with the resources on.
    /// SwiftUI takes a state change into its layout on a later pass, so each level is measured a moment after
    /// it is set; a screen too small for the full popup sees it shrink once.
    /// The panel keeps its frame while the levels are tried; the one chosen is placed at the end.
    func chooseLevel(from lv: Int = 0, animated: Bool = false) {
        guard let room = room() else { choosingLevel = false; return }
        choosingLevel = true
        store.compactLevel = lv
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.03) { [weak self] in
            guard let self else { return }
            guard self.isShown else { self.choosingLevel = false; return }
            guard self.store.compactLevel == lv else { return }  // a newer search runs
            self.hosting.layoutSubtreeIfNeeded()
            if self.hosting.fittingSize.height > room && lv < 5 { self.chooseLevel(from: lv + 1, animated: animated) } else {
                self.choosingLevel = false
                self.position(animated: animated)
            }
        }
    }

    func close() {
        guard isShown else { return }
        if popover?.isShown == true { popover?.close() }
        store.connectShown = false
        store.shareWaiting = false  // the menu-bar icon puts a waiting code away; it is shown again
        panel.orderOut(nil)
        frameLink?.invalidate(); frameLink = nil
        lastClose = Date()
        if let m = clickMonitor { NSEvent.removeMonitor(m); clickMonitor = nil }
        store.machinesClosed()
        updateIcon()
    }

    func windowDidResignKey(_ n: Notification) {
        // the keyboard may move to the +'s popover, and the panel may be held (§3.8 rule 3): keyMoved decides
        keyMoved()
    }

    func updateIcon() {
        let running = store.local.daemonRunning
        let c = store.local.current
        let p = Pressure(rawValue: c?.pressure ?? 0) ?? .unknown
        // free physical memory as Activity Monitor shows it: Physical Memory - Memory Used,
        // where Memory Used = App Memory + Wired + Compressed
        let availGB = c.map { max(0, $0.ram_gb - $0.app_gb - $0.wired_gb - $0.compressed_gb) }
        let label = availGB.map { $0 < 9.95 ? String(format: "%.1fG", $0) : String(format: "%.0fG", $0) }
        if running, let c {
            // the chip's body is the verdict's memory level (02 §3.5, §15.13); a mark only for a critical disk:
            // a standing low disk stays on the capsule and the tile (D9)
            let cap = Verdict.capsule(c)
            let body: Pressure = cap.memory == 2 ? .critical : cap.memory == 1 ? .warn : .normal
            // the chip is drawn again only when what it shows changed (APP-B-11), the appearance included
            let key = "r/\(body.rawValue)/\(label ?? "")/\(cap.disk == 2 ? 2 : 0)/\(item.button?.effectiveAppearance.name.rawValue ?? "")"
            if key != chipKey || item.button?.image == nil {
                chipKey = key
                item.button?.image = ChipIcon.make(running: true, pressure: body, label: label, mark: cap.disk == 2 ? 2 : 0)
            }
            let t = Tile.facts(c, cap)
            item.button?.toolTip = "\(brand) — \(cap.text)\n\(label ?? "?") memory free · pressure \(p.label.lowercased())"
                + "\nCPU \(t[.cpu]!.reading) · GPU \(t[.gpu]!.reading) · Disk \(t[.disk]!.reading)"
                + (t[.net]!.reading.hasPrefix("↓") ? " · Network \(t[.net]!.reading) Mbit/s" : "")   // a 1.15 logger's
            return
        }
        let key = "\(running)/\(p.rawValue)/\(label ?? "")/\(item.button?.effectiveAppearance.name.rawValue ?? "")"
        if key != chipKey || item.button?.image == nil {
            chipKey = key
            item.button?.image = ChipIcon.make(running: running, pressure: p, label: label)
        }
        item.button?.toolTip = running
            ? "\(brand) — \(label ?? "?") physical memory free · pressure \(p.label)"
            : "\(brand) — logging is OFF (click to activate)"
    }
}

/// Hand-drawn menu bar chip: thick body, 3 thick pins top and bottom, free-memory % on the
/// surface, filled pastel green / yellow / red by pressure; hollow + slashed when logging is off.
enum ChipIcon {
    static let green = NSColor(srgbRed: 0.56, green: 0.86, blue: 0.60, alpha: 1)
    static let yellow = NSColor(srgbRed: 0.99, green: 0.84, blue: 0.35, alpha: 1)
    static let red = NSColor(srgbRed: 0.98, green: 0.45, blue: 0.42, alpha: 1)

    /// The label with a narrow decimal point: tighten the spacing around "." so "4.2G" stays compact.
    static func tightDecimal(_ text: String, _ attrs: [NSAttributedString.Key: Any]) -> NSAttributedString {
        let s = NSMutableAttributedString(string: text, attributes: attrs)
        let ns = text as NSString
        let dot = ns.range(of: ".")
        if dot.location != NSNotFound {
            if dot.location > 0 { s.addAttribute(.kern, value: -0.9, range: NSRange(location: dot.location - 1, length: 1)) }
            s.addAttribute(.kern, value: -0.9, range: dot)
        }
        return s
    }

    /// `mark` (with the resources on, 02 §3.5): 2 a red disc with a white "!" at the top right (the disk is
    /// critical), on a halo in the bar's colour. 02's amber ring for a low disk is not drawn (D9).
    static func make(running: Bool, pressure: Pressure, label: String?, mark: Int = 0) -> NSImage {
        let mark = mark == 2 ? 2 : 0
        let size = NSSize(width: mark > 0 ? 31 : 28, height: 18)
        let img = NSImage(size: size, flipped: false) { rect in
            let fg = NSColor.labelColor
            let line: CGFloat = 1.6
            let body = NSRect(x: 2.5, y: 2.5, width: 23, height: 13)
            // feet: 4 short pins along the top and bottom edges
            let pinW: CGFloat = 2.2, pinH: CGFloat = 2.0
            for i in 0..<4 {
                let x = body.midX - (3 * 4.5 + pinW) / 2 + CGFloat(i) * 4.5
                (running ? fg : fg.withAlphaComponent(0.6)).setFill()
                NSRect(x: x, y: body.minY - pinH, width: pinW, height: pinH).fill()
                NSRect(x: x, y: body.maxY, width: pinW, height: pinH).fill()
            }
            let path = NSBezierPath(roundedRect: body.insetBy(dx: line / 2, dy: line / 2), xRadius: 1.2, yRadius: 1.2)
            path.lineWidth = line
            if running {
                let fill: NSColor = pressure == .critical ? red : (pressure == .warn ? yellow : green)
                // chip with the label punched out (transparent), so the menu bar shows through the digits
                let text = label ?? "–"
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.systemFont(ofSize: 8.5, weight: .heavy, width: .condensed),
                    .foregroundColor: NSColor.black]
                let str = tightDecimal(text, attrs)
                let ts = str.size()
                let cg = NSGraphicsContext.current!.cgContext
                cg.beginTransparencyLayer(auxiliaryInfo: nil)
                fill.setFill(); path.fill()
                fg.setStroke(); path.stroke()
                cg.setBlendMode(.destinationOut)
                str.draw(at: NSPoint(x: body.midX - ts.width / 2, y: body.midY - ts.height / 2 + 0.3))
                cg.setBlendMode(.normal)
                cg.endTransparencyLayer()
            } else {
                // deactivated: dimmed hollow chip with an "x" inside
                fg.withAlphaComponent(0.5).setStroke(); path.stroke()
                let c = NSPoint(x: body.midX, y: body.midY), h: CGFloat = 2.1
                let x = NSBezierPath()
                x.move(to: NSPoint(x: c.x - h, y: c.y - h)); x.line(to: NSPoint(x: c.x + h, y: c.y + h))
                x.move(to: NSPoint(x: c.x - h, y: c.y + h)); x.line(to: NSPoint(x: c.x + h, y: c.y - h))
                x.lineWidth = 1.6; x.lineCapStyle = .round
                fg.setStroke(); x.stroke()
            }
            if mark > 0 {
                let dark = NSApp?.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                let r: CGFloat = 4.2
                let c = NSPoint(x: size.width - r - 0.8, y: size.height - r - 0.8)
                let halo = NSBezierPath(ovalIn: NSRect(x: c.x - r - 1.2, y: c.y - r - 1.2, width: 2 * r + 2.4, height: 2 * r + 2.4))
                let cg = NSGraphicsContext.current!.cgContext
                cg.saveGState(); cg.setBlendMode(.clear); halo.fill(); cg.restoreGState()
                let dot = NSBezierPath(ovalIn: NSRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r))
                (dark ? NSColor(srgbRed: 1.0, green: 0.42, blue: 0.40, alpha: 1) : NSColor(srgbRed: 0.85, green: 0.16, blue: 0.16, alpha: 1)).setFill()
                dot.fill()
                let bang = NSAttributedString(string: "!", attributes: [.font: NSFont.systemFont(ofSize: 7, weight: .black),
                                                                       .foregroundColor: NSColor.white])
                let bs = bang.size()
                bang.draw(at: NSPoint(x: c.x - bs.width / 2, y: c.y - bs.height / 2))
            }
            return true
        }
        img.isTemplate = false
        return img
    }
}
