// oomph — menu bar front-end for the oomph daemon (see ../DESIGN.md).
// Build: ../build-app.sh
import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// A render's own flags (`--fixture DIR`, `--now T`): their value, honoured only with `--render-popup`, so
/// that the running app never draws anything but this Mac. Nil without them.
func renderFlag(_ name: String) -> String? {
    let a = CommandLine.arguments
    guard a.contains("--render-popup"), let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }
    return a[i + 1]
}
/// `--fixture DIR` (renders): one directory instead of this Mac's: DIR/log, DIR/ledger and DIR/machines,
/// as tools/renderfixture.py writes it. It wins over OOMPH_DIR, OOMPH_LEDGER_DIR and OOMPH_MACHINES_DIR, so
/// that nothing of the Mac that renders reaches the picture.
let fixtureDir = renderFlag("--fixture")
/// `--now T` (renders): the clock stands at T (seconds since 1970), so that two renders of one fixture
/// are byte-identical (roadmap 02 §8). Every "now" that decides what is drawn reads wallNow().
let frozenNow: Double? = renderFlag("--now").flatMap { Double($0) }.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
/// `--no-liveness` (renders): a lease's state and a mirror's link come from the files alone; no process
/// is asked whether it lives (kill(pid, 0)), so a fixture's holders need no live process.
let noLiveness = CommandLine.arguments.contains("--render-popup") && CommandLine.arguments.contains("--no-liveness")
/// Now, as the popup draws it: the wall clock, or the clock of `--now`.
func wallNow() -> Double { frozenNow ?? Date().timeIntervalSince1970 }
func wallDate() -> Date { Date(timeIntervalSince1970: wallNow()) }
/// Whether `d` falls on the day of wallNow() (Calendar's isDateInToday asks the wall clock).
func isWallToday(_ d: Date) -> Bool { Calendar.current.isDate(d, inSameDayAs: wallDate()) }

let logDir = fixtureDir.map { $0 + "/log" } ?? ProcessInfo.processInfo.environment["OOMPH_DIR"] ?? "/Library/Logs/oomph"
/// The agents' coordination ledger (ledger.json) and its history log (reservations.jsonl).
let ledgerDir = fixtureDir.map { $0 + "/ledger" } ?? ProcessInfo.processInfo.environment["OOMPH_LEDGER_DIR"] ?? "/Users/Shared/oomph"
/// Where `oomph remote` keeps the machines this Mac watches: machines.json and one mirror per machine.
let machinesDir = fixtureDir.map { $0 + "/machines" } ?? ProcessInfo.processInfo.environment["OOMPH_MACHINES_DIR"]
    ?? (NSHomeDirectory() + "/Library/Application Support/oomph/machines")
let brand = "oomph"  // the product's name in prose and titles (oomph.py's BRAND; tools/brandlint.py)
let descriptor = ": memory monitor"  // what the header says after the name
/// … and with the four resources (decided 2026-11-23: the brand stays, the header reads "oomph: resource monitor").
let resourceDescriptor = ": resource monitor"
let agentLabel = "local.oomph.menubar"
let popupWidth: CGFloat = 576  // 480 until 1.15.1; wider for the fifth tile (1.15.2)
let statColumn: CGFloat = 96
var renderHoverX: CGFloat?  // --ai hover:X / hoverlog:X renders the hover tooltip at x = X pt
var renderBlend: Double?  // --ai blend:0.5 renders the 24h → ∞ morph halfway
var renderMode = false  // --render-popup: static renders don't draw scroll-view contents
var renderStripHover: CGPoint?  // --ai rhover:X:Y renders the reservation strip's tooltip at (X, Y) pt
var renderResRowHover: Int?     // --ai rowhover:N renders the pointer on row N of "Reserved by agents" (with the resources on)
let skillURL = "https://raw.githubusercontent.com/kleinzeug/oomph/main/skills/oomph/SKILL.md"

// MARK: - AI analysis settings

enum AIProvider: String, CaseIterable, Identifiable {
    case claude, openai, ollama
    var id: String { rawValue }
    var title: String { ["claude": "Claude", "openai": "OpenAI Codex", "ollama": "Ollama"][rawValue]! }
    var defaultModel: String { ["claude": "claude-opus-5-5", "openai": "gpt-5-codex", "ollama": ""][rawValue]! }
    var needsToken: Bool { self != .ollama }
    var keyHint: String {
        switch self {
        case .claude: return "API key from platform.claude.com → API keys (sk-ant-…)"
        case .openai: return "API key from platform.openai.com → API keys (sk-…)"
        case .ollama: return "Runs on this Mac — no key needed (optional for a proxied server)"
        }
    }
}

// MARK: - Upgrades from GitHub

enum UpgradeButton: Equatable { case hidden, check, checking, upgrade, upToDate }

struct UpgradeCheck: Decodable {
    var current: String
    var current_commit: String?
    var available: String
    var commit: String
    var newer: Bool
    var behind: Int?
}

struct ChangelogEntry: Decodable, Identifiable {
    var commit, version, date, subject, body, status: String
    var id: String { commit }
}

/// Access tokens live in the login keychain, one item per provider, and are read only when a
/// connection needs one (a report): never when the app starts or the dialog opens.
///
/// Why macOS asks: a keychain item's access list trusts the app that made it by its designated
/// requirement, and an ad hoc signed app's is `cdhash H"…"`, the hash of that very build. Every
/// rebuild (every upgrade) is a different app to the keychain, so reading the token asks once per
/// build ("Always Allow" lasts until the next upgrade). Up to 1.9.8 the popup read it on every
/// launch just to know that one existed, so every first launch after an upgrade asked. Without a
/// developer certificate no build can be trusted ahead of time, so the read waits until it is needed.
/// An earlier build's item can't be deleted or replaced by this one either (errSecInvalidOwnerEdit,
/// no prompt): a new token then goes into an item of its own, and the provider's account name in
/// the defaults says which item is current.
enum Keychain {
    static let service = "local.oomph.ai"
    static func base(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }
    /// The item that holds a provider's token: `claude`, or `claude.<8 hex>` once a later build saved one.
    static func account(_ provider: String) -> String {
        UserDefaults.standard.string(forKey: "aiTokenAccount." + provider) ?? provider
    }
    /// The token, or the keychain's status: errSecItemNotFound (none saved), errSecUserCanceled or
    /// errSecAuthFailed (the prompt was declined). The one call that may ask for access.
    static func get(_ provider: String) -> (String?, OSStatus) {
        var q = base(account(provider))
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        let st = SecItemCopyMatching(q as CFDictionary, &out)
        guard st == errSecSuccess, let d = out as? Data else { return (nil, st == errSecSuccess ? errSecDecode : st) }
        return (String(data: d, encoding: .utf8), st)
    }
    /// Saves a token as this build's item, which this build then reads without asking.
    static func set(_ value: String, _ provider: String) {
        forget(provider)
        guard !value.isEmpty else { return }
        var acct = account(provider)
        var add = base(acct)
        add[kSecValueData as String] = Data(value.utf8)
        if SecItemAdd(add as CFDictionary, nil) == errSecDuplicateItem {   // an earlier build's, kept from this one
            acct = provider + "." + String(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(8)).lowercased()
            add = base(acct)
            add[kSecValueData as String] = Data(value.utf8)
            guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { return }
        }
        UserDefaults.standard.set(acct, forKey: "aiTokenAccount." + provider)
    }
    /// Deletes the current item, never asking: an earlier build's item stays (the keychain allows
    /// that only to a build the user trusted with "Always Allow").
    static func forget(_ provider: String) {
        quietly { SecItemDelete(base(account(provider)) as CFDictionary) }
    }
    /// `body` with the keychain's prompts off: what would ask fails instead. The switch is the old
    /// keychain's own (SecKeychainSetUserInteractionAllowed), looked up by name: it has no successor
    /// for this keychain, and its deprecation would be the build's only warning.
    @discardableResult static func quietly(_ body: () -> OSStatus) -> OSStatus {
        typealias Get = @convention(c) (UnsafeMutablePointer<UInt8>) -> OSStatus
        typealias Set = @convention(c) (UInt8) -> OSStatus
        let h = dlopen(nil, RTLD_NOW)
        guard let g = dlsym(h, "SecKeychainGetUserInteractionAllowed"),
              let s = dlsym(h, "SecKeychainSetUserInteractionAllowed") else { return errSecUnimplemented }
        let get = unsafeBitCast(g, to: Get.self), set = unsafeBitCast(s, to: Set.self)
        var was: UInt8 = 1
        _ = get(&was)
        guard set(0) == errSecSuccess else { return errSecInteractionRequired }  // never delete where it could ask
        defer { _ = set(was) }
        return body()
    }
}

/// The skill installed with the logger and the `oomph` command (install.sh puts it there).
let installedSkill = "/usr/local/libexec/oomph/skills/oomph/SKILL.md"

/// A prompt to paste into a Claude Code session. It copies the skill that was installed with the
/// `oomph` command the session will run, so the two always match (`oomph setup-claude` does the
/// same); only where no logger is installed does it download the one on GitHub's main verbatim
/// with curl (a web fetch would hand the model a summary, not the file). Then the session follows it.
func skillPrompt(allProjects: Bool) -> String {
    let dir = allProjects ? "~/.claude/skills/oomph" : ".claude/skills/oomph"
    let scope = allProjects ? "for all my projects" : "to this project"
    let get = FileManager.default.fileExists(atPath: installedSkill)
        ? "cp \(installedSkill) \(dir)/SKILL.md" : "curl -fsSL \(skillURL) -o \(dir)/SKILL.md"
    return "Add the oomph skill \(scope): run `mkdir -p \(dir) && \(get)`, "
        + "then read \(dir)/SKILL.md and follow it for the rest of this session."
}
let agentPlist = NSHomeDirectory() + "/Library/LaunchAgents/\(agentLabel).plist"

// MARK: - Model

/// Limits for what is read from the shared ledger directory (oomph.py's LIMITS).
let ledgerCap = 4 << 20, historyCap = 8 << 20

/// Reads a file of the shared ledger directory. That directory is world-writable, so anyone can
/// plant a link, a FIFO or an endless or huge file there: this never follows a symbolic link
/// (neither the file nor the directory itself), never blocks on a FIFO, takes only a regular
/// file with a single link, and reads at most `cap` bytes — with `tail`, the last whole lines
/// within `cap` of a bigger file, else nothing.
func readShared(_ path: String, cap: Int, tail: Bool = false) -> Data? {
    let dir = (path as NSString).deletingLastPathComponent, name = (path as NSString).lastPathComponent
    let dfd = open(dir, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard dfd >= 0 else { return nil }
    defer { close(dfd) }
    let fd = openat(dfd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard fd >= 0 else { return nil }
    defer { close(fd) }
    var st = stat()
    guard fstat(fd, &st) == 0, (st.st_mode & S_IFMT) == S_IFREG, st.st_nlink == 1 else { return nil }
    let size = Int(st.st_size)
    let cut = size > cap
    if cut {
        guard tail, lseek(fd, off_t(size - cap), SEEK_SET) >= 0 else { return nil }
    }
    var data = Data(count: min(size, cap))
    var got = 0
    while got < data.count {
        let n = data.withUnsafeMutableBytes { read(fd, $0.baseAddress! + got, $0.count - got) }
        if n <= 0 { break }
        got += n
    }
    data.count = got
    if cut {  // the first line is a fragment
        data = data.firstIndex(of: 0x0A).map { data.subdata(in: ($0 + 1)..<data.count) } ?? Data()
    }
    return data
}

@main
struct Main {
    static func main() {
        // Development aid: `oomph --render-popup out.png [--dark] [--fixture DIR] [--now T] [--no-liveness]`
        // draws the popup into a PNG and exits.
        let args = CommandLine.arguments
        // `--version [--json]` before anything else (Upgrade.swift): an upgrade asks a staged build this
        // while the running copy is still there, so it must never reach the instance cleanup below
        if args.contains("--version") { printVersion(json: args.contains("--json")) }
        if let i = args.firstIndex(of: "--chart-vectors"), i + 1 < args.count {
            exit(MainActor.assumeIsolated { chartVectors(args[i + 1]) })
        }
        if let i = args.firstIndex(of: "--connect-vectors"), i + 1 < args.count {
            exit(connectVectors(args[i + 1]))
        }
        if let i = args.firstIndex(of: "--linux-vectors"), i + 1 < args.count {
            exit(MainActor.assumeIsolated { linuxVectors(args[i + 1]) })
        }
        if let i = args.firstIndex(of: "--tab-vectors"), i + 1 < args.count {
            exit(MainActor.assumeIsolated { tabVectors(args[i + 1]) })
        }
        if let i = args.firstIndex(of: "--render-chip"), i + 1 < args.count {
            MainActor.assumeIsolated { renderChip(to: args[i + 1], dark: args.contains("--dark")) }
            return
        }
        if let i = args.firstIndex(of: "--render-popup"), i + 1 < args.count {
            // `--now T`, `--no-liveness` and `--fixture DIR` make a render repeat itself (roadmap 02 §8):
            // `oomph --render-popup out.png --fixture DIR --now T --no-liveness` is byte-identical every time
            var isDir: ObjCBool = false
            if args.contains("--now") && frozenNow == nil {
                FileHandle.standardError.write("oomph: --now takes a time in seconds since 1970\n".data(using: .utf8)!)
                exit(2)
            }
            if let d = fixtureDir, !(FileManager.default.fileExists(atPath: d + "/log", isDirectory: &isDir) && isDir.boolValue) {
                FileHandle.standardError.write("oomph: --fixture \(d): no log folder in it\n".data(using: .utf8)!)
                exit(2)
            }
            let ai = args.firstIndex(of: "--ai").map { args.count > $0 + 1 ? args[$0 + 1] : "" } ?? ""
            let mirror = args.firstIndex(of: "--mirror").flatMap { args.count > $0 + 1 ? args[$0 + 1] : nil }
            MainActor.assumeIsolated { renderPopup(to: args[i + 1], dark: args.contains("--dark"), ai: ai, mirror: mirror) }
            return
        }
        // One menu-bar icon only: the newest launch wins, so a rebuilt or relaunched app
        // replaces whatever copy is already running (e.g. the one started at login). Not the copy
        // that started this one after an upgrade (--watchdog PID): it waits to hear that this one
        // started, and puts itself back if it doesn't.
        let me = ProcessInfo.processInfo.processIdentifier
        let watchdog = args.firstIndex(of: "--watchdog").flatMap { args.count > $0 + 1 ? pid_t(args[$0 + 1]) : nil }
        for other in NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            where other.processIdentifier != me && other.processIdentifier != watchdog {
            if !other.terminate() { other.forceTerminate() }
        }
        // Keep the login item pointing at this executable (it went stale after the OOMph → oomph rename).
        if let exe = Bundle.main.executablePath,
           let plist = NSMutableDictionary(contentsOfFile: agentPlist),
           (plist["ProgramArguments"] as? [String])?.first != exe {
            plist["ProgramArguments"] = [exe]
            plist.write(toFile: agentPlist, atomically: true)
        }
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.mainMenu = editMenu()
        editKeys = editKeysWhileInactive()
        app.run()
    }
}

/// The local monitor of editKeysWhileInactive (kept for the app's life).
var editKeys: Any?

/// ⌘X ⌘C ⌘V ⌘A ⌘Z ⇧⌘Z for a text field that has the keyboard while the app is not active (the panel and the +'s
/// popover take the keyboard without activating it): sent straight to the first responder, as the Edit menu's items
/// are, so they work whether or not AppKit looks in the main menu for an inactive app. While it is active, the menu.
func editKeysWhileInactive() -> Any? {
    NSEvent.addLocalMonitorForEvents(matching: .keyDown) { e in
        guard !NSApp.isActive, let w = e.window, w.isKeyWindow, w.firstResponder is NSText,
              let k = e.charactersIgnoringModifiers?.lowercased() else { return e }
        let mods = e.modifierFlags.intersection([.command, .shift, .option, .control])
        let sel: Selector?
        switch (k, mods) {
        case ("x", .command): sel = #selector(NSText.cut(_:))
        case ("c", .command): sel = #selector(NSText.copy(_:))
        case ("v", .command): sel = #selector(NSText.paste(_:))
        case ("a", .command): sel = #selector(NSText.selectAll(_:))
        case ("z", .command): sel = Selector(("undo:"))
        case ("z", [.command, .shift]): sel = Selector(("redo:"))
        default: sel = nil
        }
        guard let sel, w.firstResponder?.tryToPerform(sel, with: nil) == true else { return e }
        return nil
    }
}

/// The app's main menu: never on screen (an accessory app has no menu bar of its own), but AppKit looks for
/// ⌘X ⌘C ⌘V ⌘A ⌘Z and ⇧⌘Z in it. Without it no text field of the popup, the + or a dialog could paste, copy,
/// cut, select all or undo: a field editor has no key equivalents of its own. Each item goes to the first
/// responder, so it reaches whichever field has the keyboard, in the panel, the popover or a sheet.
func editMenu() -> NSMenu {
    let main = NSMenu()
    main.addItem(NSMenuItem(title: "", action: nil, keyEquivalent: ""))  // the first item is the app's menu
    let edit = NSMenu(title: "Edit")
    edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
    edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")  // ⇧⌘Z
    edit.addItem(.separator())
    edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
    edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
    edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    let item = NSMenuItem(title: "Edit", action: nil, keyEquivalent: "")
    item.submenu = edit
    main.addItem(item)
    return main
}
