import AppKit
import Charts
import Combine
import Network
import Security
import SwiftUI

/// What the popover's field holds, and the words it says (roadmap 01 §3.7). Pure, so that
/// tools/vectors/connect.json can hold it to the CLI's reading of the same text
/// (oomph_sync.parse_link, parse_target, oomph_net.norm_code) and to fixed words.
enum ConnectInput {
    static let alphabet = Set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
    /// The pairing link's scheme (an identifier, like the command).
    static let scheme = "oomph://"

    static func groups(_ pattern: String, _ s: String) -> [String]? {
        guard let re = try? NSRegularExpression(pattern: pattern),
              let m = re.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) else { return nil }
        return (0..<m.numberOfRanges).map { i in Range(m.range(at: i), in: s).map { String(s[$0]) } ?? "" }
    }

    /// A code as someone typed it (any case, dashes and spaces, O for 0, I or L for 1): its 12 characters.
    static func normCode(_ s: String) -> String? {
        guard s.count <= 64 else { return nil }
        let c = String(s.uppercased().filter { $0 != "-" && !$0.isWhitespace }
            .map { $0 == "O" ? "0" : $0 == "I" || $0 == "L" ? "1" : $0 })
        return c.count == 12 && c.allSatisfy({ alphabet.contains($0) }) ? c : nil
    }

    static func showCode(_ c: String) -> String {
        let a = Array(c)
        return a.count == 12 ? String(a[0..<4]) + "-" + String(a[4..<8]) + "-" + String(a[8..<12]) : c
    }

    /// HOST[:PORT] or [IPv6]:PORT as a shared Mac's address (no user, no options): the CLI checks it again.
    static func tcpTarget(_ s: String) -> Bool {
        func port(_ p: String) -> Bool { p.isEmpty || (Int(p).map { $0 > 0 && $0 < 65536 } ?? false) && p.count <= 5 }
        func v6(_ a: String) -> Bool {
            let parts = a.split(separator: "%", maxSplits: 1).map(String.init)
            guard let addr = parts.first, addr.count <= 45 else { return false }
            if parts.count == 2, groups(#"^[A-Za-z0-9._-]{1,16}$"#, parts[1]) == nil { return false }
            var buf = in6_addr()
            return inet_pton(AF_INET6, addr, &buf) == 1
        }
        if let g = groups(#"^\[([^\]]+)\](?::(\d{1,5}))?$"#, s) { return v6(g[1]) && port(g[2]) }
        if s.filter({ $0 == ":" }).count >= 2 { return v6(s) }
        let hp = s.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
        guard groups(#"^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$"#, hp[0]) != nil, !hp[0].hasSuffix("..") else { return false }
        return hp.count == 1 || port(hp[1])  // "studio:" is the default port, as the CLI reads it
    }

    /// A pairing link, `oomph://K7QF-2M9X-D4TR@studio.local:6674`: (the target HOST[:PORT], the code's
    /// 12 characters), or nil. A link only fills the popover in: Pair still has to be clicked.
    static func link(_ raw: String) -> (target: String, code: String)? {
        let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard s.hasPrefix(scheme), let g = groups(#"^([A-Za-z0-9 -]{12,24})@([^/@\s]{1,300})/?$"#, String(s.dropFirst(scheme.count))),
              let code = normCode(g[1]), tcpTarget(g[2]) else { return nil }
        return (g[2], code)
    }

    /// Which way the text goes: "link", "ssh" (user@host, ssh://…), "tcp" (a shared Mac), "" (nothing).
    static func kind(_ raw: String) -> String {
        let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return "" }
        if s.hasPrefix(scheme) { return "link" }
        return s.hasPrefix("ssh://") || s.contains("@") ? "ssh" : "tcp"
    }

    /// (user, host, port) of an ssh target; the user is this account's when none is given.
    static func sshParts(_ raw: String) -> (user: String, host: String, port: String) {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("ssh://") { s = String(s.dropFirst(6)); while s.hasSuffix("/") { s.removeLast() } }
        var user = NSUserName()
        if let at = s.lastIndex(of: "@") { user = String(s[..<at]); s = String(s[s.index(after: at)...]) }
        if let g = groups(#"^\[([^\]]+)\](?::(\d{1,5}))?$"#, s) { return (user, g[1], g[2]) }
        if s.filter({ $0 == ":" }).count == 1, let c = s.firstIndex(of: ":") {
            return (user, String(s[..<c]), String(s[s.index(after: c)...]))
        }
        return (user, s, "")
    }

    /// The command the SSH step shows before Connect (roadmap 01 §8: the consent is seeing it).
    static func sshCommand(_ target: String) -> String {
        let p = sshParts(target)
        return "ssh -l \(p.user)" + (p.port.isEmpty ? "" : " -p \(p.port)") + " -- \(p.host) oomph serve --stdio"
    }

    /// The host as the popover names it: no user, port or brackets.
    static func host(_ target: String) -> String {
        if kind(target) == "ssh" { return sshParts(target).host }
        if let g = groups(#"^\[([^\]]+)\](?::\d{1,5})?$"#, target) { return g[1] }
        if target.filter({ $0 == ":" }).count == 1, let c = target.firstIndex(of: ":") { return String(target[..<c]) }
        return target
    }

    /// The port named in a shared Mac's target, 6674 without one.
    static func port(_ target: String) -> Int {
        if let g = groups(#"^\[[^\]]+\]:(\d{1,5})$"#, target) { return Int(g[1]) ?? 6674 }
        if target.filter({ $0 == ":" }).count == 1, let c = target.firstIndex(of: ":") {
            return Int(target[target.index(after: c)...]) ?? 6674
        }
        return 6674
    }

    /// When a machine was last connected, as a row says it: "just now", "12 min ago", "3 h ago", "2 days ago".
    static func ago(_ t: Double, now: Double) -> String {
        let s: Double = max(0, now - t)
        if s < 120 { return "just now" }
        if s < 3600 { return "\(Int(s / 60)) min ago" }
        if s < 86400 { return "\(Int(s / 3600)) h ago" }
        let d = Int(s / 86400)
        return d == 1 ? "yesterday" : "\(d) days ago"
    }

    /// Words that came from elsewhere (a machine's name, label, version or address, an address typed or pasted)
    /// inside a note's Markdown: every ASCII punctuation mark behind a backslash, so they read as they came and
    /// are never emphasis, code or a link (1.14.1).
    static func md(_ s: String) -> String {
        var out = ""
        for c in s.unicodeScalars {
            let v: UInt32 = c.value   // CommonMark's ASCII punctuation: ! to /, : to @, [ to `, { to ~
            if (33...47).contains(v) || (58...64).contains(v) || (91...96).contains(v) || (123...126).contains(v) {
                out.unicodeScalars.append("\\")
            }
            out.unicodeScalars.append(c)
        }
        return out
    }

    /// A note or an error of the popover: its Markdown (bold, code) with no link in it. The notes have none of
    /// their own, and an address such as sam@atlas or a name such as www.x.io is linked by the parser even
    /// escaped (1.14.1).
    static func noteText(_ s: String) -> AttributedString {
        var a = (try? AttributedString(markdown: s)) ?? AttributedString(s)
        a.link = nil
        return a
    }

    /// A machine's short name: a host name without .local, an address as it is.
    static func shortName(_ host: String) -> String {
        host.hasSuffix(".local") ? String(host.dropLast(6)) : host
    }

    /// Completion (roadmap 01 §3.7): the known machines whose name, host name or any remembered
    /// address starts with the text (ignoring case), each with what matched, in the order given.
    static func matches(_ raw: String, _ known: [(mid: String, names: [String])]) -> [(mid: String, matched: String)] {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !t.isEmpty else { return [] }
        return known.compactMap { k in
            k.names.first { $0.lowercased().hasPrefix(t) }.map { (k.mid, $0) }
        }
    }

    /// The popover's words for what `oomph remote add --json` answered (roadmap 01 §3.7's table): the copy of
    /// oomph_machines.connect_message's "app" texts for a CLI that sends no `message` and for the codes the app decides
    /// itself (bad_address, local_network_denied); tools/vectors/connect.json holds the two to each other (PARITY-3). No
    /// message names a release: too old or too new is what the two ends negotiated.
    /// The host, the short name and a detail that is shown are words from elsewhere (typed, pasted, or a server's
    /// own error message), escaped like a note's (md): they read as they came, never as emphasis or code (1.14.1).
    static func message(_ code: String, target: String, detail: String = "", side: String? = nil) -> String {
        let h = md(host(target)), n = md(shortName(host(target)))
        switch code {
        case "refused":
            return "\(h) answered, but sharing is off there. On \(n): + › Share this Mac, or `sudo oomph share on`. This step is kept while you do that."
        case "turned_away":
            return "\(h) closed the connection right away. Sharing there is limited to the networks it was turned on for: if \(n) moved, run `sudo oomph share on` there. (It also does this when too many machines knock at once.)"
        case "local_network_denied":
            return "macOS is not letting \(brand) reach your local network. Turn \(brand) on in System Settings › Privacy & Security › Local Network, then try again."
        case "timeout":
            return "No answer from \(h). Is it awake and on this network?"
        case "dns":
            return "Can't find “\(h)”."
        case "not_oomph":
            if kind(target) == "ssh" {
                return detail.contains("not installed") ? "\(brand) is not installed on \(h). Install it there, then try again."
                    : "The \(brand) on \(h) is too old for remote access. Update it there."
            }
            return "Something answers on port \(port(target)) there, but it isn't \(brand)."
        case "pair_failed":
            return "That code wasn't accepted. Codes work once, for 10 minutes, and five wrong tries void them. Get a new one there."
        case "incompatible":
            return side == "old" ? "\(n)'s \(brand) is too old for remote access. Update it there."
                : side == "new" ? "\(n)'s \(brand) is newer than this app understands. Upgrade \(brand) on this Mac."
                : "\(n)'s \(brand) and this app can't talk to each other. Update the older one."
        case "too_many":
            return "Twelve machines are connected. Disconnect one to add another."
        case "busy":
            return "\(n) has as many viewers as it serves at once. Try again in a minute."
        case "ssh":
            return "ssh could not sign in to \(h) without asking for something, and \(brand) never types a password. Try it in a terminal: ssh \(md(target))"
        case "identity_changed":
            return "\(h) answered with another key than the one shown: nothing was sent. Try again, and compare the key with `oomph share status` there."
        case "revoked":
            return "\(n) no longer knows this Mac: its access was revoked, or sharing was reset there. Pair again with a new code."
        case "bad_address":
            return "That isn't an address. Type a host name, host:port or user@host, or paste a pairing link."
        case "ask":
            return "Nothing was added. The pairing made just now was given back there and its code is used up: get a new one there to try again."
        default:
            return detail.isEmpty ? "Connecting to \(h) failed." : md(detail)
        }
    }
}

/// The connect popover's state (roadmap 01 §3.8 rule 2): in the app's memory only, never on disk,
/// kept for 15 minutes after the last edit; Cancel, success and time discard it.
@dynamicMemberLookup
final class ConnectDraft: ObservableObject {
    enum Step: String {
        case start, connecting, code, ssh, ask, paired, share
        /// What "Try again" runs from this step (APP-B-7): Pair again from the code step, the ssh connection again
        /// from its step, else the typed text again.
        enum Retry { case pair, ssh, typed }
        var retry: Retry { self == .code ? .pair : self == .ssh ? .ssh : .typed }
    }
    /// Everything one pairing fills in (APP-B-7): reset() starts it over as a whole, so a field added later cannot
    /// leak into the next pairing as a hand-kept list let it. Read and set by name (draft.text, $draft.code).
    struct Fields {
        var step: Step = .start
        var text = ""
        var code = ""
        /// What Connect and Pair run: HOST[:PORT], USER@HOST or ssh://…
        var target = ""
        /// The step an error goes back to.
        var from: Step = .start
        /// The key the code step showed (sha256:…): Pair binds the pairing to it (`--fp`).
        var fp: String?
        var fpShort = ""
        var error: String?
        var errorCode: String?
        /// macOS denies the local network (the app's own probe): the error offers the settings.
        var blocked = false
        /// The pairing there was revoked, or sharing reset: a new code is needed.
        var revoked = false
        var askMid = ""
        var askLabel = ""
        var pairedMid = ""
        var pairedName = ""
        var pairedAbout = ""
        /// Added, but not a Mac (Linux over ssh): no tab until 1.13, the terminal watches it.
        var pairedOther = false
        var tabName = ""
        var started: Date?
        /// A Recents row asking "Forget …?".
        var forgetting: String?
    }
    @Published var f = Fields() {
        didSet {   // what someone does keeps the draft alive (`alive`): the step, the text, the code, the tab's name
            if f.step != oldValue.step || f.text != oldValue.text || f.code != oldValue.code || f.tabName != oldValue.tabName {
                touch()
            }
        }
    }
    var edited = Date.distantPast

    subscript<T>(dynamicMember k: WritableKeyPath<Fields, T>) -> T {
        get { f[keyPath: k] }
        set { f[keyPath: k] = newValue }
    }

    func touch() { edited = Date() }
    var alive: Bool { Date().timeIntervalSince(edited) < 15 * 60 }
    var host: String { ConnectInput.host(f.target) }

    func reset() {
        f = Fields()
        edited = .distantPast
    }
}

/// A line of `oomph remote add --json --ask` (APP-B-6: read as [String: Any] with some twenty casts before): the
/// identity question ({"ev": "ask", "known": {mid, label}}), or the result. Every field soft: a field of another shape
/// is absent, as a failed cast was.
struct AddReply: Decodable {
    struct Known: Decodable { var mid: Soft<String>?; var label: Soft<String>? }
    struct Machine: Decodable {
        var mid: Soft<String>?; var os: Soft<String>?; var name: Soft<String>?; var os_version: Soft<String>?
        var ram_gb: Soft<Double>?; var version: Soft<String>?
    }
    var ev: Soft<String>?; var known: Soft<Known>?
    var ok: Soft<Bool>?; var new: Soft<Bool>?; var machine: Soft<Machine>?
    var error: Soft<String>?; var detail: Soft<String>?; var side: Soft<String>?; var fast: Soft<Bool>?
    var fp: Soft<String>?; var fp_short: Soft<String>?; var revoked: Soft<Bool>?
    /// The CLI's words for the error, as the popover shows them (PARITY-3, 1.16: oomph_machines.connect_message,
    /// Markdown with the words from elsewhere escaped); without it (an older CLI) ConnectInput.message says it.
    var message: Soft<String>?
}

/// `oomph share status --json`, read as this user (public files; roadmap 01 §5.9).
struct ShareStatus: Decodable {
    struct Net: Decodable {
        var iface: String?
        var net: String?
        var router: String?
        enum CodingKeys: String, CodingKey { case iface = "if", net, router }
    }
    struct Client: Decodable, Identifiable {
        var id: String
        var name: String?
        var paired: Double?
        var last_seen: Double?
        var last_addr: String?
    }
    struct Reading: Decodable { var client: String; var peer: String?; var since: Double? }
    struct Pairing: Decodable { var active: Bool?; var expires: Double?; var left: Int? }
    var on: Bool
    var port: Int?
    var networks: [Net]?
    var any_network: Bool?
    var clients: [Client]?
    var reading: [Reading]?
    var pairing: Pairing?
    var fp: String?
    var host: String?
    var service: Bool?
    var more: Int?
    var shared: Bool { on && service != false }
}

/// A pairing code made in this session (§3.8 rule 6): shown until it is spent or expires.
struct ShareCode {
    var code: String
    var link: String
    var expires: Double
    /// The viewers paired before it was made, and when it was made: a viewer paired since used it.
    var before: Set<String>
    var made: Double = wallNow()
}

/// What the app asks root to do for sharing: a closed set, run by the installed, root-owned CLI
/// (roadmap 01 §4.4); an id only after it matched its pattern, and then quoted.
enum ShareAction {
    case on, off, pair, revoke(String, String)
    var args: [String]? {
        switch self {
        case .on: return ["share", "on", "--pair", "--json"]
        case .off: return ["share", "off"]
        case .pair: return ["share", "pair", "--json"]
        case .revoke(let id, _):
            return id.range(of: #"^c-[0-9a-f]{8}$"#, options: .regularExpression) != nil ? ["share", "revoke", id] : nil
        }
    }
    var prompt: String {
        switch self {
        case .on: return "\(brand) needs administrator rights to share this Mac with other machines and make a pairing code."
        case .off: return "\(brand) needs administrator rights to stop sharing this Mac."
        case .pair: return "\(brand) needs administrator rights to make a pairing code for another machine."
        case .revoke(_, let name):
            // the name goes into AppleScript's source: letters, digits and . _ - only
            let safe = String(name.filter { $0.isASCII && ($0.isLetter || $0.isNumber || "._- ".contains($0)) }.prefix(40))
            return "\(brand) needs administrator rights to end the access of \(safe.isEmpty ? "a viewer" : safe) to this Mac."
        }
    }
}

extension Store {
    /// The share switch and its codes run the installed CLI as root: never the bundle's copy.
    static let installedCLI = "/usr/local/libexec/oomph/oomph.py"

    /// An `oomph://` link opened from elsewhere (the URL scheme, R2): it only fills the popover in, at the
    /// code step, with the host shown; nothing is sent until Pair (roadmap 01 §7.3). Without machinesUI
    /// it is ignored. A draft being typed, or at a step past the start, is not replaced: the popover
    /// shows it and the link goes unused. Returns whether the popover is to be shown.
    @discardableResult
    func openLink(_ raw: String) -> Bool {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let n = ConnectInput.scheme.count
        // the scheme in any case (a URL's scheme is case-insensitive); ConnectInput reads it in lower case
        guard t.count <= 400, t.count > n, t.prefix(n).lowercased() == ConnectInput.scheme else { return false }
        if busy || addProcess != nil { return false }  // an admin prompt or a pairing under way is not replaced
        let link = ConnectInput.scheme + String(t.dropFirst(n))
        if draft.step == .share { shareDone() }  // a link is for connecting: Share this Mac steps back first
        let typed = draft.step == .start ? !draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            : draft.step != .paired
        if draft.alive && typed && draft.text != link { return true }
        draft.reset()
        draft.text = link
        connectTyped()
        return true
    }

    /// The + (and ⌘N): the popover, at the step the draft is at, but never at Share this Mac: that is the second
    /// step, reached from the first (its row), so the + always opens on connecting another machine. `share` opens
    /// Share this Mac (the popup reopening while a code it made is still good).
    func openConnect(share: Bool = false) {
        if !draft.alive { endAdd(); draft.reset() }
        known = MachineEntry.loadAll(machinesDir)
        if share { showShare() } else if draft.step == .share { shareDone() }
        connectShown = true
    }

    /// Share this Mac: a code that is still good is shown again, and waited for again (§3.8 rule 6).
    func showShare() {
        draft.step = .share
        if shareCodeValid, !renderMode { shareWaiting = true }
        refreshShare { [weak self] in self?.pollShare() }
    }

    /// The code this app made is still good (not used, not expired).
    var shareCodeValid: Bool { shareCode.map { wallNow() < $0.expires } ?? false }

    func toggleConnect() {
        if connectShown { connectShown = false } else { openConnect() }
    }

    /// Cancel, Esc, success: the draft goes (and a connection still under way is ended).
    func closeConnect(discard: Bool) {
        if discard {
            endAdd()
            shareWaiting = false
            draft.reset()
        }
        connectShown = false
    }

    /// A `remote add` still under way is ended and let go of at once, so a retry starts straight
    /// away (its late end is not read). At the question the pairing is made already: "no" gives it
    /// back there; anywhere else the attempt stops.
    func endAdd() {
        guard let p = addProcess else { return }
        logConnect("add_cancel")
        if draft.step == .ask { try? addIn?.write(contentsOf: Data("\n".utf8)) } else { p.terminate() }
        try? addIn?.close()
        addProcess = nil; addIn = nil; addBuf = Data(); addResult = nil; addOpen = 0
    }

    /// A `remote add` lives no longer than its draft (§3.8 rule 4): one still waiting (at the
    /// question, the popup closed and nobody back) when the draft expires is ended.
    private func expireAdd(_ id: ObjectIdentifier) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 60) { [weak self] in
            guard let self, self.addProcess.map(ObjectIdentifier.init) == id else { return }
            if self.draft.alive { self.expireAdd(id); return }
            self.endAdd()
            self.draft.reset()
            self.connectShown = false
        }
    }

    /// The machines of machines.json the field can complete to: their names and addresses.
    var completions: [(mid: String, names: [String])] {
        known.map { e in (e.mid, [e.label, e.name, e.host].compactMap { $0 } + (e.addrs ?? [])) }
    }

    /// ↵, "Connect to … as typed", a link pasted: what the text names. A machine this Mac knows by that
    /// name or address is its tab, or comes back from Recents; a link and an address are reached
    /// (nothing is paired yet); user@host shows the SSH step first.
    func connectTyped() {
        let t = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        draft.error = nil; draft.errorCode = nil; draft.blocked = false
        guard !t.isEmpty else { return }
        if let e = known.first(where: { e in
            [e.label, e.name, e.host].compactMap { $0?.lowercased() }.contains(t.lowercased()) || (e.addrs ?? []).contains(t)
        }) {
            useKnown(e)
            return
        }
        switch ConnectInput.kind(t) {
        case "link":
            // a link only fills in the code step: nothing is sent until Pair (01 §3.7, §7.3), whose
            // proof over the key presented keeps a machine in between out
            guard let l = ConnectInput.link(t) else { fail("bad_address"); return }
            draft.target = l.target
            draft.code = ConnectInput.showCode(l.code)
            draft.fp = nil; draft.fpShort = ""; draft.revoked = false
            draft.from = .start
            draft.step = .code
        case "ssh":
            draft.target = t
            draft.step = .ssh
        default:
            guard ConnectInput.tcpTarget(t) else { fail("bad_address"); return }
            draft.target = t
            draft.code = ""
            runAdd(code: nil)
        }
    }

    private func fail(_ code: String, detail: String = "", side: String? = nil, shown: String? = nil) {
        draft.errorCode = code
        draft.error = shown.flatMap { $0.isEmpty ? nil : $0 }
            ?? ConnectInput.message(code, target: draft.target.isEmpty ? draft.text : draft.target, detail: detail, side: side)
    }

    /// A remembered machine always becomes a tab, reachable or not (§3.7); a tab is just selected.
    func useKnown(_ e: MachineEntry) {
        if e.pinned == true, let i = machines.firstIndex(where: { $0.mid == e.mid }) {
            select(i)
        } else {
            pendingSelect = e.mid
            engineCommand(["cmd": "pin", "id": e.mid])
        }
        closeConnect(discard: true)
    }

    /// Forget (the trash of a Recents row, after its question): mirror, key and token go, and the
    /// machine is told to drop this viewer when it can be reached.
    func forget(_ mid: String) {
        engineCommand(["cmd": "forget", "id": mid])
        known.removeAll { $0.mid == mid }
        draft.forgetting = nil
    }

    /// `oomph remote add TARGET --json --no-mirror --ask`, the bundled CLI as this user: reaches the
    /// machine, and pairs with the code (on stdin, never in an argument other users could read) bound
    /// to the key the code step showed. The tab fills live afterwards (no first sync here). The
    /// identity question comes as a line and is answered on stdin.
    func runAdd(code: String?) {
        guard addProcess == nil else { return }
        draft.from = draft.step == .connecting ? draft.from : (draft.step == .ask ? .code : draft.step)
        var args = ["-I", "-B", cliPath, "remote", "add", draft.target, "--json", "--no-mirror", "--ask"]
        if code != nil { args += ["--code", "-"] }
        if code != nil, let fp = draft.fp { args += ["--fp", fp] }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = args
        let inp = Pipe(), out = Pipe()
        p.standardInput = inp
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        addBuf = Data()
        addResult = nil
        addOpen = 2  // its output and the process: the answer is read when both have ended
        let id = ObjectIdentifier(p)  // a run let go of (Cancel, a retry) is no longer listened to
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; DispatchQueue.main.async { self?.addEnded(id) }; return }
            DispatchQueue.main.async { self?.addData(d, id) }
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.addEnded(id) }
        }
        draft.error = nil; draft.errorCode = nil; draft.blocked = false
        draft.step = .connecting
        draft.started = Date()
        logConnect("add_start", ["pairing": code != nil])
        do { try p.run() } catch {
            draft.step = draft.from; fail("", detail: "can't start the `oomph` command")
            logConnect("add_end", ["ok": false, "error": "no_cli"])
            return
        }
        addProcess = p
        addIn = inp.fileHandleForWriting
        if let c = code { try? addIn?.write(contentsOf: Data((c + "\n").utf8)) }
        expireAdd(id)
    }

    /// The identity question answered: "new", "replace:MID", or "" (cancel).
    func answerAsk(_ a: String) {
        logConnect("answer", ["answer": a.isEmpty ? "cancel" : a.hasPrefix("replace:") ? "replace" : a])
        if a.isEmpty { closeConnect(discard: true); return }
        try? addIn?.write(contentsOf: Data((a + "\n").utf8))
        draft.step = .connecting
    }

    private func addData(_ d: Data, _ id: ObjectIdentifier) {
        guard addProcess.map(ObjectIdentifier.init) == id else { return }
        addBuf.append(d)
        if addBuf.count > 1 << 20 { addBuf.removeAll() }
        while let i = addBuf.firstIndex(of: 0x0A) {
            let line = addBuf.subdata(in: addBuf.startIndex..<i)
            addBuf.removeSubrange(addBuf.startIndex...i)
            guard let o = try? JSONDecoder().decode(AddReply.self, from: line) else { continue }
            if o.ev?.v == "ask", let mid = o.known?.v?.mid?.v {
                draft.askMid = mid
                draft.askLabel = o.known?.v?.label?.v ?? mid
                draft.step = .ask
                logConnect("ask")
            } else {
                addResult = o
            }
        }
    }

    private func addEnded(_ id: ObjectIdentifier) {
        guard addProcess.map(ObjectIdentifier.init) == id else { return }
        addOpen -= 1
        guard addOpen <= 0 else { return }
        addProcess = nil
        try? addIn?.close()
        addIn = nil
        let o = addResult ?? AddReply()
        addResult = nil
        guard draft.step == .connecting else { return }
        var end: [String: Any] = ["ok": o.ok?.v == true, "error": o.error?.v ?? (o.ok?.v == true ? "" : "no_answer"),
                                  "detail": o.detail?.v ?? "", "fast": o.fast?.v == true]
        if let s = o.side?.v { end["side"] = s }
        if let n = o.new?.v { end["new"] = n }
        if let t = draft.started { end["elapsed_s"] = (Date().timeIntervalSince(t) * 10).rounded() / 10 }
        logConnect("add_end", end)
        if o.ok?.v == true, let m = o.machine?.v, let mid = m.mid?.v {
            // a machine that is not a Mac (Linux over ssh) is watched from the terminal until 1.13: no tab yet
            let other = m.os?.v.map { $0 != "macos" } ?? false
            if !other { machineAdded(mid) }
            if o.new?.v == true || other {
                let name = m.name?.v ?? draft.host
                draft.pairedOther = other
                draft.pairedMid = mid
                draft.pairedName = name
                var about: [String] = []
                if let v = m.os_version?.v { about.append(v) }
                if let r = m.ram_gb?.v { about.append(String(format: "%.0f GB", r)) }
                if let v = m.version?.v { about.append(brand + " " + v) }
                draft.pairedAbout = about.joined(separator: " · ")
                draft.tabName = ConnectInput.shortName(name)
                draft.step = .paired
            } else {
                closeConnect(discard: true)
            }
            return
        }
        let code = o.error?.v ?? "", detail = o.detail?.v ?? ""
        /// the key the other end presented, for the code step (the same assignments in three cases before)
        func showKey(revoked: Bool? = nil) {
            draft.fp = o.fp?.v
            draft.fpShort = o.fp_short?.v ?? ""
            if let revoked { draft.revoked = revoked }
            draft.step = .code
        }
        switch code {
        case "needs_code":
            showKey(revoked: o.revoked?.v == true)
        case "revoked":
            showKey(revoked: true)
        case "identity_changed" where draft.from == .code && o.fp?.v != nil:
            // Pair met another key than the one shown: the key it presented now is shown, and the
            // next Pair binds to that one (not again to the stale one)
            showKey()
            fail(code, detail: detail, shown: o.message?.v)
        default:
            draft.step = draft.from
            fail(code, detail: detail, side: o.side?.v, shown: o.message?.v)
            if o.fast?.v == true, ConnectInput.kind(draft.target) != "ssh" { probeLocalNetwork() }
        }
    }

    /// A connection that failed at once: is it macOS (Local Network privacy)? The app's own probe,
    /// as for a tab (roadmap 01 §7.6): only `localNetworkDenied` says so.
    private func probeLocalNetwork() {
        guard !renderMode, let port = NWEndpoint.Port(rawValue: UInt16(clamping: ConnectInput.port(draft.target))) else { return }
        let c = NWConnection(host: NWEndpoint.Host(draft.host), port: port, using: .tcp)
        let target = draft.target
        // its verdict goes to connect.log once: denied, reachable, not denied (waiting or failed otherwise), none in 5 s
        let verdict = ProbeVerdict()
        func say(_ v: String) {
            guard !verdict.said else { return }
            verdict.said = true
            ConnectLog.record(["ev": "probe", "host": ConnectInput.host(target), "port": Int(port.rawValue),
                               "transport": "tls", "local_network": v])
        }
        c.stateUpdateHandler = { [weak self] st in
            DispatchQueue.main.async {
                guard let self else { c.cancel(); return }
                switch st {
                case .waiting, .failed:
                    let denied = c.currentPath?.unsatisfiedReason == .localNetworkDenied
                    say(denied ? "denied" : "not_denied")
                    if denied, self.draft.target == target {
                        self.draft.blocked = true
                        self.fail("local_network_denied")
                    }
                    c.stateUpdateHandler = nil; c.cancel()
                case .ready:
                    say("reachable")
                    c.stateUpdateHandler = nil; c.cancel()
                default: break
                }
            }
        }
        c.start(queue: .main)
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { say("no_verdict"); c.cancel() }
    }

    /// What the add flow did, in connect.log: the step, the other machine's host, port and transport (from the
    /// target, never the text typed), and `more` (the outcome). Never in a render.
    func logConnect(_ ev: String, _ more: [String: Any] = [:]) {
        guard !renderMode else { return }
        var f: [String: Any] = ["ev": ev, "step": draft.step.rawValue, "from": draft.from.rawValue]
        let t = draft.target
        if !t.isEmpty {
            let ssh = ConnectInput.kind(t) == "ssh"
            f["host"] = ConnectInput.host(t)
            f["port"] = ssh ? Int(ConnectInput.sshParts(t).port) ?? 22 : ConnectInput.port(t)
            f["transport"] = ssh ? "ssh" : "tls"
        }
        ConnectLog.record(f.merging(more) { $1 })
    }

    /// Pair (the code step): the code typed or from the link, bound to the key shown.
    func pair() {
        guard let c = ConnectInput.normCode(draft.code) else { return }
        draft.step = .code
        runAdd(code: c)
    }

    /// The last step of pairing: the tab's name (a label of its own only when it differs).
    func addTab() {
        let name = draft.tabName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !name.isEmpty, name != ConnectInput.shortName(draft.pairedName), name != draft.pairedName {
            engineCommand(["cmd": "rename", "id": draft.pairedMid, "label": String(name.prefix(64))])
        }
        closeConnect(discard: true)
    }

    /// A machine was added from the popover: it becomes a tab, selected, and the engine connects it.
    func machineAdded(_ mid: String) {
        pendingSelect = mid
        reloadMachines()
        if machines.count > 1 { ensureEngine() }
    }

    // MARK: Share this Mac

    /// `share status --json` as this user, in the background (no prompt).
    func refreshShare(then: (() -> Void)? = nil) {
        guard !renderMode else { return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-B", cliPath, "share", "status", "--json"]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard (try? p.run()) != nil else { return }
            let d = out.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            let st = try? JSONDecoder().decode(ShareStatus.self, from: d)
            DispatchQueue.main.async {
                guard let self else { return }
                self.share = st
                self.checkCode()
                then?()
            }
        }
    }

    /// Whether the code on screen was used (a viewer that was not there when it was made) or expired.
    private func checkCode() {
        guard let c = shareCode else { return }
        if let new = (share?.clients ?? []).first(where: { !c.before.contains($0.id) && ($0.paired ?? 0) >= c.made - 60 }) {
            sharePaired = (new.name?.isEmpty == false ? new.name! : "a viewer")
            shareCode = nil
            shareWaiting = false
        } else if wallNow() > c.expires {
            shareCode = nil
            shareWaiting = false
        }
    }

    /// The switch, a new code, a revoke: one administrator prompt each (01 §14.5), through the
    /// installed CLI. The popup stays under the prompt (§3.8 rule 3), and a code is shown until it is
    /// spent: while it waits, the panel stays where it is.
    func shareRun(_ a: ShareAction) {
        guard let args = a.args, !busy else { return }
        let before = Set((share?.clients ?? []).map(\.id))
        shareError = nil
        sharePaired = nil
        busy = true
        if case .on = a { shareSwitchPending = true } else if case .off = a { shareSwitchPending = false }
        // connect.log: the action and how it ended, never what it printed (the code and its link)
        if !renderMode { ConnectLog.record(["ev": "share_start", "action": a.name]) }
        // (a word of another shape is left out, as joining them into a command line did)
        let words = args.filter { w in w.range(of: #"^[a-z0-9-]+$"#, options: .regularExpression) != nil }
        DispatchQueue.global().async {
            let r = Admin.run(["/usr/bin/python3", "-I", "-B", Store.installedCLI] + words, prompt: a.prompt)
            let text = r.out ?? ""
            DispatchQueue.main.async {
                self.busy = false
                // the switch keeps the position it was flipped to until the status read after it says what is (at
                // most 5 s): on success it would show the old one for a moment; at once when the action failed
                if r.error != nil { self.shareSwitchPending = nil } else if self.shareSwitchPending != nil {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 5) { if !self.busy { self.shareSwitchPending = nil } }
                }
                if !renderMode {
                    ConnectLog.record(["ev": "share_end", "action": a.name, "ok": r.error == nil, "cancelled": r.cancelled,
                                       "error": r.error ?? ""])
                }
                if let e = r.error {
                    if !r.cancelled { self.shareError = e }
                } else if case .on = a, let c = Store.parseCode(text, before: before) {
                    // (a code waits, and holds the panel, only while Share this Mac is still the step on screen;
                    // left by Back or the + meanwhile, it is shown again when Share this Mac is)
                    self.shareCode = c; self.shareWaiting = self.draft.step == .share; self.draft.touch()
                } else if case .pair = a, let c = Store.parseCode(text, before: before) {
                    self.shareCode = c; self.shareWaiting = self.draft.step == .share; self.draft.touch()
                } else if case .off = a {
                    self.shareCode = nil; self.shareWaiting = false
                }
                self.refreshShare { if !self.busy { self.shareSwitchPending = nil } }  // (not a newer flip's)
                if self.popupOpen { self.connectShown = true }
                self.pollShare()
            }
        }
    }

    /// The code's line of `share on --pair --json` / `share pair --json` (the last line of the output).
    static func parseCode(_ text: String, before: Set<String>) -> ShareCode? {
        guard let last = text.split(whereSeparator: \.isNewline).last,
              let o = (try? JSONSerialization.jsonObject(with: Data(last.utf8))) as? [String: Any],
              let code = o["code"] as? String, ConnectInput.normCode(code) != nil,
              let link = o["link"] as? String, let exp = (o["expires"] as? NSNumber)?.doubleValue else { return nil }
        return ShareCode(code: code, link: link, expires: exp, before: before)
    }

    /// While a code waits, Share this Mac looks every 2 s whether it was used.
    func pollShare() {
        guard shareWaiting, !renderMode else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            guard let self, self.shareWaiting else { return }
            self.refreshShare { self.pollShare() }
        }
    }

    /// Done, Back, Esc: the code stays known (and is shown again when Share this Mac is), the panel
    /// goes back to its own rule, and the popover no longer comes back by itself at this step.
    func shareDone() {
        shareWaiting = false
        sharePaired = nil
        if draft.step == .share { draft.step = .start }
    }
}

extension ShareAction {
    var isRevoke: Bool { if case .revoke = self { return true } else { return false } }
    /// The action's name in connect.log.
    var name: String {
        switch self { case .on: return "on"; case .off: return "off"; case .pair: return "pair"; case .revoke: return "revoke" }
    }
}

/// The Local Network probe's verdict is logged once (its handler and its deadline both may say it).
final class ProbeVerdict { var said = false }

/// The + of roadmap 01 §3.1: on the hairline under the header (one machine) or at the end of the
/// tab strip; it opens the connect popover, and Share this Mac is in it.
struct PlusButton: View {
    @ObservedObject var store: Store
    @State private var hover = false

    var body: some View {
        let lit = hover || store.connectShown
        Button { store.toggleConnect() } label: {
            Image(systemName: "plus").font(.system(size: 10, weight: .semibold))
                .foregroundStyle(lit ? Color.accentColor : Color.secondary)
                .frame(width: 20, height: 20)
                .background(Circle().fill(Color(nsColor: .windowBackgroundColor)))
                .overlay(Circle().stroke(lit ? Color.accentColor : Color.primary.opacity(0.2), lineWidth: 0.75))
                .contentShape(Circle())
        }
        .buttonStyle(.plain).focusable(false)
        .background {
            if !renderMode {
                GeometryReader { g in
                    Color.clear
                        .onAppear { store.plusRect = g.frame(in: .global) }
                        .onChange(of: g.frame(in: .global)) { _, f in store.plusRect = f }
                }
            }
        }
        .onHover { h in withAnimation(.easeOut(duration: 0.12)) { hover = h } }
        .help("Connect to another machine, or share this Mac")
        .tourAnchor("plus")
        .anchorPreference(key: PlusAnchorKey.self, value: .bounds) { $0 }
    }
}

struct PlusAnchorKey: FirstAnchorKey {}

/// A text field, or in a render its look (a static render draws no AppKit field).
struct ConnectField: View {
    let placeholder: String
    @Binding var text: String
    var mono = false
    var size: CGFloat = 12
    var onSubmit: () -> Void = {}

    var body: some View {
        if renderMode {
            Text(text.isEmpty ? placeholder : text)
                .font(mono ? .system(size: size, design: .monospaced) : .system(size: size))
                .foregroundStyle(text.isEmpty ? Color.secondary.opacity(0.7) : Color.primary)
                .lineLimit(1)
                .padding(.horizontal, 6).padding(.vertical, 4)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 5))
                .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.primary.opacity(0.2), lineWidth: 0.5))
        } else {
            TextField(placeholder, text: $text)
                .textFieldStyle(.roundedBorder)
                .font(mono ? .system(size: size, design: .monospaced) : .system(size: size))
                .onSubmit(onSubmit)
        }
    }
}

/// A spinner, or in a render a static mark (Reduce Motion's "…" of roadmap 01 §3.13).
struct ConnectSpinner: View {
    var body: some View {
        if renderMode { Image(systemName: "ellipsis").font(.system(size: 11, weight: .bold)).foregroundStyle(.secondary) }
        else { ProgressView().controlSize(.small).scaleEffect(0.7).frame(width: 16, height: 16) }
    }
}

/// The connect popover's content (roadmap 01 §3.7): connecting, pairing and sharing alike. 304 pt
/// wide (316 for sharing). Errors stay in it, in plain words, and are kept with the draft.
struct ConnectView: View {
    @ObservedObject var store: Store
    @ObservedObject var draft: ConnectDraft
    @State private var hoverRow: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            switch draft.step {
            case .start: start
            case .connecting: connecting
            case .code: codeStep
            case .ssh: sshStep
            case .ask: askStep
            case .paired: paired
            case .share: ShareView(store: store, draft: draft)
            }
        }
        .padding(14)
        .frame(width: draft.step == .share ? 316 : 304, alignment: .leading)
        .onExitCommand {
            // at Share this Mac, Esc is Done: a fresh code is kept, the panel no longer held
            if draft.step == .share { store.shareDone(); store.closeConnect(discard: false) } else { store.closeConnect(discard: true) }
        }
    }

    func title(_ s: String) -> some View {
        Text(s).font(.system(size: 13, weight: .semibold)).lineLimit(1).truncationMode(.middle)
    }

    /// A note in Markdown: what came from elsewhere goes in through ConnectInput.md, and no link survives (1.14.1).
    func note(_ s: String) -> some View {
        Text(ConnectInput.noteText(s))
            .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder var errorBox: some View {
        if let e = draft.error {
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .top, spacing: 6) {
                    Image(systemName: draft.blocked ? "hand.raised.fill" : "exclamationmark.triangle.fill")
                        .font(.system(size: 11)).foregroundStyle(.orange)
                    Text(ConnectInput.noteText(e))
                        .font(.system(size: 11)).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    if draft.blocked { Button("Open Local Network settings") { Store.openLocalNetworkSettings() } }
                    Spacer()
                    Button("Try again") {
                        switch draft.step.retry {
                        case .pair: store.pair()
                        case .ssh: store.runAdd(code: nil)
                        case .typed: store.connectTyped()
                        }
                    }
                }
                .controlSize(.small)
            }
            .padding(8)
            .background(Color.orange.opacity(0.1), in: RoundedRectangle(cornerRadius: 6))
        }
    }

    // the first step: the field, Recents or the matches, Share this Mac
    var start: some View {
        let recents = store.known.filter { $0.pinned != true }.sorted { ($0.last_connected ?? 0) > ($1.last_connected ?? 0) }
        let typed = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        let found = ConnectInput.matches(typed, store.completions)
        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                ConnectField(placeholder: "Address, name or oomph:// link", text: $draft.text) { store.connectTyped() }
                    .onChange(of: draft.text) { old, new in
                        // a link pasted (⌘V) goes straight on to its confirmation
                        if ConnectInput.link(new) != nil, ConnectInput.link(old) == nil, new.count - old.count > 12 { store.connectTyped() }
                    }
                    .onKeyPress(.tab) {
                        guard let f = found.first else { return .ignored }
                        draft.text = f.matched
                        return .handled
                    }
                Button("Paste") {
                    if let s = NSPasteboard.general.string(forType: .string) {
                        draft.text = String(s.trimmingCharacters(in: .whitespacesAndNewlines).prefix(400))
                        if ConnectInput.link(draft.text) != nil { store.connectTyped() }
                    }
                }
                .controlSize(.small)
            }
            errorBox
            if !typed.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(found.prefix(5), id: \.mid) { f in
                        if let e = store.known.first(where: { $0.mid == f.mid }) { matchRow(e, matched: f.matched, typed: typed) }
                    }
                    Button { store.connectTyped() } label: {
                        HStack(spacing: 8) {
                            Image(systemName: "arrow.right.circle").foregroundStyle(.secondary).frame(width: 18)
                            Text("Connect to “\(typed)” as typed").font(.system(size: 12)).lineLimit(1).truncationMode(.middle)
                            Spacer()
                        }
                        .padding(.vertical, 5).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            } else if recents.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    note("**On the other machine:** open \(brand), click + › Share this Mac and turn sharing on. It shows a pairing code. (Terminal: `sudo oomph share on --pair`.)")
                    note("**Here:** paste the link it shows, or type its address.")
                    note("The first time, macOS asks whether \(brand) may find devices on your local network. Choose Allow: that is how the dashboard reaches the machine.")
                        .foregroundStyle(.tertiary)
                }
            } else {
                Text("Recents").font(.caption).foregroundStyle(.secondary)
                let rows = VStack(alignment: .leading, spacing: 0) { ForEach(recents, id: \.mid) { recentRow($0) } }
                if recents.count > 5 && !renderMode { ScrollView { rows }.frame(height: 5 * 38) } else { rows }
            }
            NearbyMacs(store: store, draft: draft)  // "On this network" (Discovery.swift), then the divider
            Button { store.showShare() } label: {
                HStack(spacing: 8) {
                    Image(systemName: "dot.radiowaves.left.and.right").foregroundStyle(.secondary).frame(width: 18)
                    Text("Share this Mac…").font(.system(size: 12))
                    Spacer()
                    if store.share?.shared == true {
                        Text("on · \(store.share?.clients?.count ?? 0) paired").font(.system(size: 10)).foregroundStyle(.secondary)
                    }
                    Image(systemName: "chevron.right").font(.system(size: 10)).foregroundStyle(.tertiary)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
    }

    func entryLine(_ e: MachineEntry) -> String {
        var bits = [e.transport == "ssh" ? (e.user.map { $0 + "@" } ?? "") + (e.host ?? "") : e.address]
        if let v = e.os_version { bits.append(v) }
        if let r = e.ram_gb { bits.append(String(format: "%.0f GB", r)) }
        if let t = e.last_connected { bits.append(ConnectInput.ago(t, now: wallNow())) }
        return bits.joined(separator: " · ")
    }

    func recentRow(_ e: MachineEntry) -> some View {
        let hover = hoverRow == e.mid || (renderMode && e.mid == store.known.first(where: { $0.pinned != true })?.mid && renderRowHover)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Image(systemName: e.transport == "ssh" ? "terminal" : "desktopcomputer").foregroundStyle(.secondary).frame(width: 18)
                VStack(alignment: .leading, spacing: 1) {
                    Text(e.title).font(.system(size: 12, weight: .medium)).lineLimit(1).truncationMode(.middle)
                    Text(entryLine(e)).font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.tail)
                }
                Spacer(minLength: 4)
                if hover {
                    Button { draft.forgetting = e.mid } label: { Image(systemName: "trash").font(.system(size: 11)).foregroundStyle(.secondary) }
                        .buttonStyle(.plain).help("Forget \(e.title)…")
                }
            }
            if draft.forgetting == e.mid {
                VStack(alignment: .leading, spacing: 6) {
                    note("Forget \(ConnectInput.md(e.title))? Its history on this Mac is deleted and you'll need a new pairing code to connect again.")
                    HStack {
                        Spacer()
                        Button("Cancel") { draft.forgetting = nil }
                        Button("Forget") { store.forget(e.mid) }
                    }
                    .controlSize(.small)
                }
                .padding(8).background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 6))
            }
        }
        .padding(.vertical, 4).padding(.horizontal, 4)
        .background(hover ? Color.primary.opacity(0.06) : Color.clear, in: RoundedRectangle(cornerRadius: 5))
        .contentShape(Rectangle())
        .onTapGesture { if draft.forgetting == nil { store.useKnown(e) } }
        .onHover { hoverRow = $0 ? e.mid : (hoverRow == e.mid ? nil : hoverRow) }
        .contextMenu { Button("Forget…") { draft.forgetting = e.mid } }
    }

    func matchRow(_ e: MachineEntry, matched: String, typed: String) -> some View {
        let tab = e.pinned == true
        // the address that matched, its matching part bold; a match on the name shows the address plainly
        var shown = AttributedString(matched == e.title ? entryLine(e) : matched)
        if matched != e.title, let r = shown.range(of: String(matched.prefix(typed.count))) {
            shown[r].inlinePresentationIntent = .stronglyEmphasized
        }
        return Button { store.useKnown(e) } label: {
            HStack(spacing: 8) {
                Image(systemName: "desktopcomputer").foregroundStyle(.secondary).frame(width: 18)
                VStack(alignment: .leading, spacing: 1) {
                    Text(e.title).font(.system(size: 12, weight: .medium)).lineLimit(1)
                    Text(shown).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                Text(tab ? "connected" : "recent").font(.system(size: 10)).foregroundStyle(.tertiary)
            }
            .padding(.vertical, 4).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    var connecting: some View {
        VStack(alignment: .leading, spacing: 10) {
            title("Connecting to \(draft.host)")
            HStack(spacing: 8) {
                ConnectSpinner()
                if renderMode {
                    Text("\(draft.target) · 3 s").font(.system(size: 11)).foregroundStyle(.secondary)
                } else {
                    TimelineView(.periodic(from: .now, by: 1)) { _ in
                        Text("\(draft.target) · \(Int(Date().timeIntervalSince(draft.started ?? Date()))) s")
                            .font(.system(size: 11)).foregroundStyle(.secondary).monospacedDigit()
                    }
                }
            }
            HStack { Spacer(); Button("Cancel") { store.closeConnect(discard: true) }.keyboardShortcut(.cancelAction) }
        }
    }

    var codeStep: some View {
        let n = ConnectInput.shortName(draft.host), nm = ConnectInput.md(n)
        return VStack(alignment: .leading, spacing: 10) {
            title(draft.host)
            if draft.revoked {
                note("\(nm) no longer knows this Mac: its access was revoked, or sharing was reset there. Pair again with a new code.")
            }
            note("Paste the link that Share this Mac, or `sudo oomph share pair`, shows on \(nm), or type its pairing code.")
            ConnectField(placeholder: "XXXX-XXXX-XXXX", text: $draft.code, mono: true, size: 17) { store.pair() }
                .onChange(of: draft.code) { _, new in
                    if let l = ConnectInput.link(new) { draft.code = ConnectInput.showCode(l.code) }
                }
            if !draft.fpShort.isEmpty {
                HStack(spacing: 6) {
                    Text("Key").font(.system(size: 10)).foregroundStyle(.secondary)
                    Text(draft.fpShort).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
                }
                .help("Compare with `oomph share status` on \(n): the pairing is bound to this key")
            }
            Text("This step is kept while you fetch it: if the popup closes, the menu-bar icon brings it back as you left it.")
                .font(.system(size: 10)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
            errorBox
            HStack {
                Spacer()
                Button("Cancel") { store.closeConnect(discard: true) }.keyboardShortcut(.cancelAction)
                Button("Pair") { store.pair() }.keyboardShortcut(.defaultAction)
                    .disabled(ConnectInput.normCode(draft.code) == nil)
            }
        }
    }

    var sshStep: some View {
        let p = ConnectInput.sshParts(draft.target)
        return VStack(alignment: .leading, spacing: 10) {
            title("\(p.host) over SSH")
            Text(verbatim: ConnectInput.sshCommand(draft.target))
                .font(.system(size: 11, design: .monospaced)).textSelection(.enabled)
                .padding(6).frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 5))
            note("Whoever can sign in to \(ConnectInput.md(p.host)) as \(ConnectInput.md(p.user)) can read what \(brand) logs there; no pairing code is asked.")
            note("It uses your SSH keys or agent and never asks for a password; \(brand) must be installed there.")
            errorBox
            HStack {
                Spacer()
                Button("Cancel") { store.closeConnect(discard: true) }.keyboardShortcut(.cancelAction)
                Button("Connect") { store.runAdd(code: nil) }.keyboardShortcut(.defaultAction)
            }
        }
    }

    var askStep: some View {
        VStack(alignment: .leading, spacing: 10) {
            title("Is this \(draft.askLabel)?")
            note("\(ConnectInput.md(draft.host)) reports the same machine id as \(ConnectInput.md(draft.askLabel)), but has a different key or address. That is normal after reinstalling \(brand) or resetting sharing there, and for cloned systems.")
            HStack {
                Button("Cancel") { store.answerAsk("") }.keyboardShortcut(.cancelAction)
                Spacer()
                // nothing is merged without a click: Return keeps both (01 §4.5, §7.3)
                Button("Replace") { store.answerAsk("replace:" + draft.askMid) }
                    .help("Replace \(draft.askLabel): keep its history and trust the new key")
                Button("Add separately") { store.answerAsk("new") }.keyboardShortcut(.defaultAction)
                    .help("A tab and a history of its own; \(draft.askLabel) stays as it is")
            }
        }
    }

    var paired: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                title("Paired with \(ConnectInput.shortName(draft.pairedName))")
            }
            if !draft.pairedAbout.isEmpty { note(ConnectInput.md(draft.pairedAbout)) }
            if draft.pairedOther {
                note("It is watched from the terminal for now (`oomph remote sync`, `oomph top`); the app gives it a tab in a later release.")
                HStack { Spacer(); Button("Done") { store.closeConnect(discard: true) }.keyboardShortcut(.defaultAction) }
            } else {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Tab name").font(.caption).foregroundStyle(.secondary)
                    ConnectField(placeholder: ConnectInput.shortName(draft.pairedName), text: $draft.tabName) { store.addTab() }
                }
                HStack { Spacer(); Button("Add tab") { store.addTab() }.keyboardShortcut(.defaultAction) }
            }
        }
    }
}

/// Share this Mac (roadmap 01 §3.10): opens without a prompt and shows what is; the switch, a new
/// code and each revoke ask for the administrator password once each.
struct ShareView: View {
    @ObservedObject var store: Store
    @ObservedObject var draft: ConnectDraft

    /// What has to happen first: "activate" (no logger), "update" (the logger is older than the app), or nil.
    var gate: String? {
        if let g = renderShareGate { return g.isEmpty ? nil : g }
        return !store.installed ? "activate" : store.needsUpdate ? "update" : nil
    }

    var body: some View {
        let st = store.share
        let on = st?.shared == true
        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                // back to the first step (connecting another machine): Share this Mac is its second step
                Button { store.shareDone() } label: {
                    HStack(spacing: 2) {
                        Image(systemName: "chevron.left").font(.system(size: 10, weight: .semibold))
                        Text("Back").font(.system(size: 12))
                    }
                    .foregroundStyle(Color.accentColor).contentShape(Rectangle())
                }
                .buttonStyle(.plain).help("Back to connecting another machine")
                Text("Share this Mac").font(.system(size: 13, weight: .semibold))
                Spacer()
                // flipped: a spinner beside the switch until its action ends (the password prompt, then the CLI)
                if store.shareSwitchPending != nil { ConnectSpinner().help("Waiting for the administrator prompt…") }
                shareSwitch(on: store.shareSwitchPending ?? on).disabled(gate != nil || store.busy || store.shareSwitchPending != nil)
            }
            if gate == "activate" {
                gateBox("Activate first. This Mac is not logging, so there is nothing to share yet.", "Activate") {
                    store.runPrivileged("install.sh") { e in if let e { store.shareError = e } }
                }
            } else if gate == "update" {
                gateBox("Update the logger first. The logger installed on this Mac is older than this app and cannot share yet.", "Update logger") {
                    store.runPrivileged("install.sh") { e in if let e { store.shareError = e } }
                }
            }
            Text("Paired machines can read this Mac's memory history, reservations and incidents, process names, project folders and purposes included. Read-only; only on the networks it is turned on for.")
                .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let e = store.shareError {
                Text(e).font(.system(size: 11)).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            if on, let st {
                VStack(alignment: .leading, spacing: 2) {
                    row("Address", (st.host ?? "this Mac") + ((st.port ?? 6674) == 6674 ? "" : ":\(st.port!)"))
                    if let fp = st.fp { row("Key", shortKey(fp), mono: true) }
                    row("Networks", st.any_network == true ? "every network this Mac is on" :
                            (st.networks ?? []).map { ($0.iface ?? "") + " " + ($0.net ?? "") }.joined(separator: ", "))
                }
                codeBlock(st)
                pairedList(st)
            }
        }
    }

    func shortKey(_ fp: String) -> String {
        let h = fp.hasPrefix("sha256:") ? String(fp.dropFirst(7)) : fp
        return stride(from: 0, to: min(16, h.count), by: 4).map { i -> String in
            let a = h.index(h.startIndex, offsetBy: i), b = h.index(a, offsetBy: min(4, h.count - i))
            return String(h[a..<b]).uppercased()
        }.joined(separator: " ")
    }

    @ViewBuilder func shareSwitch(on: Bool) -> some View {
        let binding = Binding(get: { on }, set: { v in store.shareRun(v ? .on : .off) })
        if renderMode {
            Capsule().fill(on ? Color.accentColor : Color.primary.opacity(0.15)).frame(width: 32, height: 18)
                .overlay(alignment: on ? .trailing : .leading) { Circle().fill(Color.white).frame(width: 15, height: 15).padding(1.5).shadow(radius: 0.5) }
                .opacity(gate != nil ? 0.4 : 1)
        } else {
            Toggle("", isOn: binding).toggleStyle(.switch).controlSize(.small).labelsHidden()
                .help(on ? "Stop sharing this Mac (asks for your password)" : "Share this Mac and make a pairing code (asks for your password)")
        }
    }

    func gateBox(_ text: String, _ button: String, action: @escaping () -> Void) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(text).font(.system(size: 11)).fixedSize(horizontal: false, vertical: true)
            HStack { Spacer(); Button(button, action: action).controlSize(.small).disabled(store.busy) }
        }
        .padding(8).background(Color.blue.opacity(0.08), in: RoundedRectangle(cornerRadius: 6))
    }

    func row(_ k: String, _ v: String, mono: Bool = false) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(k).font(.system(size: 10)).foregroundStyle(.secondary).frame(width: 56, alignment: .leading)
            Text(v).font(mono ? .system(size: 10, design: .monospaced) : .system(size: 11)).lineLimit(1).truncationMode(.middle)
                .textSelection(.enabled)
        }
    }

    @ViewBuilder func codeBlock(_ st: ShareStatus) -> some View {
        if let c = store.shareCode, renderMode || wallNow() < c.expires {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("Pairing code").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    if renderMode {
                        Text("9:41 left · \(st.pairing?.left ?? 5) tries").font(.system(size: 10)).foregroundStyle(.secondary)
                    } else {
                        TimelineView(.periodic(from: .now, by: 1)) { _ in
                            let left = max(0, Int(c.expires - wallNow()))
                            Text(String(format: "%d:%02d left · %d tries", left / 60, left % 60, st.pairing?.left ?? 5))
                                .font(.system(size: 10)).foregroundStyle(.secondary).monospacedDigit()
                        }
                    }
                }
                Text(c.code).font(.system(size: 22, weight: .semibold, design: .monospaced)).textSelection(.enabled)
                HStack(spacing: 6) {
                    Text(c.link).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                    Spacer(minLength: 4)
                    Button("Copy link") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(c.link, forType: .string)
                    }
                    .controlSize(.small)
                }
                HStack(spacing: 6) {
                    ConnectSpinner()
                    Text("Waiting for the other machine…").font(.system(size: 11))
                }
                Text("While this code waits, the popup stays where it is, also when you switch apps. Done or the menu-bar icon puts it away; the code is kept and shown again.")
                    .font(.system(size: 10)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
                HStack { Spacer(); Button("Done") { store.shareDone(); store.closeConnect(discard: false) }.keyboardShortcut(.defaultAction) }
            }
            .padding(10)
            .background(Color.accentColor.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
        } else {
            VStack(alignment: .leading, spacing: 6) {
                if let p = store.sharePaired {
                    HStack(spacing: 6) {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                        Text("Paired with \(p).").font(.system(size: 11))
                    }
                }
                if st.pairing?.active == true, let exp = st.pairing?.expires {
                    Text("A pairing code is active for another \(max(1, Int((exp - wallNow()) / 60))) min (it is shown only where it was made).")
                        .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Spacer()
                    Button("New pairing code") { store.shareRun(.pair) }.controlSize(.small).disabled(store.busy)
                        .help("A code for one more machine (asks for your password)")
                }
            }
        }
    }

    @ViewBuilder func pairedList(_ st: ShareStatus) -> some View {
        let clients = st.clients ?? []
        let reading = Set((st.reading ?? []).map(\.client))
        VStack(alignment: .leading, spacing: 3) {
            Text(clients.isEmpty ? "No machine is paired yet" : "Paired machines").font(.caption).foregroundStyle(.secondary)
            let rows = VStack(alignment: .leading, spacing: 2) {
                ForEach(clients) { c in
                    HStack(spacing: 8) {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(c.name?.isEmpty == false ? c.name! : "viewer").font(.system(size: 12, weight: .medium)).lineLimit(1)
                            Text([c.last_addr ?? "", reading.contains(c.id) ? "reading now" : c.last_seen.map { "last seen " + Fmt.when($0) } ?? "never seen"]
                                .filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(.system(size: 10)).foregroundStyle(reading.contains(c.id) ? Color.green : Color.secondary).lineLimit(1)
                        }
                        Spacer()
                        Button("Revoke") { store.shareRun(.revoke(c.id, c.name ?? c.id)) }.controlSize(.small).disabled(store.busy)
                            .help("End this machine's access (\(c.id); asks for your password)")
                    }
                    .padding(.vertical, 2)
                }
            }
            if clients.count > 5 && !renderMode { ScrollView { rows }.frame(height: 5 * 34) } else { rows }
            if let more = st.more, more > 0 { Text("… and \(more) more: oomph share status").font(.system(size: 10)).foregroundStyle(.tertiary) }
        }
    }
}

/// `--ai share:STATE` draws Share this Mac's gates without this Mac's own install state.
var renderShareGate: String?
/// `--ai addhover` draws the first Recents row hovered (its trash).
var renderRowHover = false
/// The fallback if the NSPopover misbehaves inside the borderless panel (roadmap 01 Appendix A: never
/// tried): `defaults write local.oomph.menubar connectSheet -bool YES` shows the same content as a sheet.
var connectAsSheet: Bool { UserDefaults.standard.bool(forKey: "connectSheet") }

// MARK: - App delegate / status item
