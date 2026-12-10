// The in-app upgrade's safety: the upgrade folder, upgrade.json, the signing certificate kept, the swap
// that waits for busy moments, the watchdog that puts this app back when the new one doesn't start, and
// `oomph upgrade install` requests (DESIGN.md, Upgrades). The build itself is daemon/oomph_upgrade.py's.
import AppKit
import CryptoKit
import Security

/// The upgrade folder (oomph_upgrade.BASE): src/ (the clone), staging/, previous/ (the app the last
/// upgrade replaced), upgrade.json (what an upgrade is doing), request.json (`oomph upgrade install`).
/// `.noindex` keeps Spotlight out of it, and every bundle moved in is taken out of LaunchServices, so
/// Open With and `open -b` never pick a staged or replaced copy.
let upgradeDir = ProcessInfo.processInfo.environment["OOMPH_UPGRADE_DIR"].flatMap { $0.isEmpty ? nil : $0 }
    ?? (NSHomeDirectory() + "/Library/Application Support/oomph/upgrade.noindex")
/// Where up to 1.16.6 kept the clone, staging and previous.app (the CLI moves them into upgradeDir once).
let oldUpgradeDir = NSHomeDirectory() + "/Library/Application Support/oomph"
/// `oomph upgrade install` posts this (and writes request.json, which the 10 s tick also looks for).
let upgradeInstallNote = Notification.Name("local.oomph.upgrade.install")
/// A new copy posts this once it is up (and writes it into upgrade.json) for the old one watching it.
let upgradeLaunchedNote = Notification.Name("local.oomph.upgrade.launched")

/// upgrade.json: one object, rewritten whole at each step; `oomph upgrade install --wait` follows it.
enum UpgradeStatus {
    static var path: String { upgradeDir + "/upgrade.json" }
    static func read() -> [String: Any] {
        guard let d = FileManager.default.contents(atPath: path),
              let o = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else { return [:] }
        return o
    }
    /// A new state. The request it serves carries over from the last one unless `request` names one.
    static func set(_ state: String, _ extra: [String: Any] = [:], request: String? = nil) {
        var o: [String: Any] = ["state": state, "t": Date().timeIntervalSince1970,
                                "request": request ?? (read()["request"] as? String ?? "")]
        for (k, v) in extra { o[k] = v }
        try? FileManager.default.createDirectory(atPath: upgradeDir, withIntermediateDirectories: true)
        if let d = try? JSONSerialization.data(withJSONObject: o) { try? d.write(to: URL(fileURLWithPath: path), options: .atomic) }
    }
}

/// Takes bundles out of LaunchServices (`-u`), or registers one again (`-f`), in this order, off the main thread.
func lsregister(_ steps: [(String, Bool)]) {
    DispatchQueue.global().async {
        for (path, unregister) in steps {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister")
            p.arguments = [unregister ? "-u" : "-f", path]
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            if (try? p.run()) != nil { p.waitUntilExit() }
        }
    }
}

/// `oomph --version [--json]`: answered before anything else in main (an upgrade asks a staged build this
/// while the running copy is still there, so it must never reach the instance cleanup). Part of the
/// upgrade contract (build-app.sh).
func printVersion(json: Bool) -> Never {
    let i = Bundle.main.infoDictionary ?? [:]
    let o: [String: Any] = ["version": i["CFBundleShortVersionString"] ?? "", "build": i["CFBundleVersion"] ?? "",
                            "commit": i["OOMPHCommit"] ?? "", "contract": i["OOMPHUpgradeContract"] ?? 0,
                            "bundle": Bundle.main.bundleIdentifier ?? ""]
    if json, let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys, .withoutEscapingSlashes]) {
        print(String(decoding: d, as: UTF8.self))
    } else {
        print(i["CFBundleShortVersionString"] as? String ?? "?")
    }
    exit(0)
}

/// The certificate this app is signed with, and what an upgrade signs with: a build signed by the same
/// certificate is the same app to the keychain (the AI token isn't asked for again); an ad hoc build
/// is known only by its hash, so every build is a new app.
enum Signing {
    /// This app's leaf certificate as (SHA-1, common name); nil when it is signed ad hoc.
    static func own() -> (sha1: String, name: String)? {
        var code: SecCode?
        guard SecCodeCopySelf(SecCSFlags(), &code) == errSecSuccess, let code else { return nil }
        var sc: SecStaticCode?
        guard SecCodeCopyStaticCode(code, SecCSFlags(), &sc) == errSecSuccess, let sc else { return nil }
        var info: CFDictionary?
        guard SecCodeCopySigningInformation(sc, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let d = info as? [String: Any], let certs = d[kSecCodeInfoCertificates as String] as? [SecCertificate],
              let leaf = certs.first else { return nil }
        let sha = Insecure.SHA1.hash(data: SecCertificateCopyData(leaf) as Data).map { String(format: "%02X", $0) }.joined()
        var cn: CFString?
        _ = SecCertificateCopyCommonName(leaf, &cn)
        return (sha, (cn as String?) ?? "")
    }

    /// The keychain's code-signing identities as (SHA-1, name), from `security find-identity` (which never asks).
    static func identities() -> [(sha1: String, name: String)] {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/security")
        p.arguments = ["find-identity", "-v", "-p", "codesigning"]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return [] }
        let s = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        p.waitUntilExit()
        guard let re = try? NSRegularExpression(pattern: #"^\s*\d+\) ([0-9A-F]{40}) "(.*)"$"#, options: .anchorsMatchLines) else { return [] }
        return re.matches(in: s, range: NSRange(s.startIndex..., in: s)).compactMap { m in
            guard let a = Range(m.range(at: 1), in: s), let b = Range(m.range(at: 2), in: s) else { return nil }
            return (String(s[a]), String(s[b]))
        }
    }

    /// The identity an upgrade signs with (CODESIGN_IDENTITY for build-app.sh): this app's certificate
    /// while the keychain has it, else one with the same name (a renewed certificate); nil = ad hoc.
    /// And a line for the build log saying which.
    static func forUpgrade() -> (identity: String?, note: String) {
        guard let me = own() else { return (nil, "This \(brand) is signed ad hoc, and so is the new one.") }
        let ids = identities()
        if let m = ids.first(where: { $0.sha1 == me.sha1 }) ?? ids.first(where: { $0.name == me.name }) {
            return (m.sha1, "Signing with \(m.name), as this \(brand) is.")
        }
        return (nil, "This \(brand) was signed by \(me.name), which this Mac's keychain no longer has: the new one is "
                + "signed ad hoc, and the first AI report asks for the keychain once.")
    }

    /// nil when the staged app may replace this one: the same bundle identifier and, when it was signed
    /// with a certificate, this app's own designated requirement accepts it, so the keychain (and any
    /// other grant) takes it for the same app. Otherwise why not.
    static func accepts(_ staged: String, signedWith identity: String?) -> String? {
        guard Bundle(path: staged)?.bundleIdentifier == Bundle.main.bundleIdentifier else {
            return "the new build has another bundle identifier"
        }
        guard identity != nil else { return nil }  // ad hoc: no requirement an ad hoc build could meet
        var code: SecCode?, mine: SecStaticCode?, req: SecRequirement?, text: CFString?, parsed: SecRequirement?, sc: SecStaticCode?
        guard SecCodeCopySelf(SecCSFlags(), &code) == errSecSuccess, let code,
              SecCodeCopyStaticCode(code, SecCSFlags(), &mine) == errSecSuccess, let mine,
              SecCodeCopyDesignatedRequirement(mine, SecCSFlags(), &req) == errSecSuccess, let req,
              SecRequirementCopyString(req, SecCSFlags(), &text) == errSecSuccess, let text,
              SecRequirementCreateWithString(text, SecCSFlags(), &parsed) == errSecSuccess, let parsed else {
            return "this app's own signature can't be read"
        }
        guard SecStaticCodeCreateWithPath(URL(fileURLWithPath: staged) as CFURL, SecCSFlags(), &sc) == errSecSuccess, let sc else {
            return "the new build's signature can't be read"
        }
        let flags = SecCSFlags(rawValue: kSecCSCheckAllArchitectures | kSecCSStrictValidate | kSecCSCheckNestedCode)
        let st = SecStaticCodeCheckValidity(sc, flags, parsed)
        return st == errSecSuccess ? nil
            : "the new build doesn't meet this app's designated requirement (\(text as String), OSStatus \(st)), so the keychain would take it for another app"
    }
}

extension Store {
    /// What a swap would cut short: it waits for these (a report's analysis, a pairing, a password prompt).
    var upgradeBlockers: [String] {
        var r: [String] = []
        if aiRunning { r.append("the AI report") }
        if aiConnecting { r.append("the AI connection check") }
        if busy { r.append("the administrator prompt") }
        if shareWaiting { r.append("the pairing code to be used") }
        if addProcess != nil { r.append("the connection to another Mac") }
        return r
    }

    /// Swap the freshly built app in for this one and start it, then watch it: this copy quits once the
    /// new one says it is up, or puts itself back if it doesn't (it quits, hangs, or never reports).
    func installUpgrade(_ staged: String, commit: String, identity: String?) {
        guard building, !buildCancelled else { return }
        let waits = upgradeBlockers
        if !waits.isEmpty {  // later, not in the middle of it: checked again every 2 s (Cancel stops it)
            let w = "Waiting for " + waits.joined(separator: " and ") + " to finish"
            if buildLog.progress != w {
                buildLog.progress = w
                UpgradeStatus.set("waiting", ["progress": w, "to": buildVersion])
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                self?.installUpgrade(staged, commit: commit, identity: identity)
            }
            return
        }
        if let why = Signing.accepts(staged, signedWith: identity) {
            buildError = "Nothing was replaced: \(why)."
            UpgradeStatus.set("failed", ["error": buildError ?? ""])
            return
        }
        buildLog.progress = "Replacing the app"
        let fm = FileManager.default
        let current = Bundle.main.bundleURL
        let backup = URL(fileURLWithPath: upgradeDir + "/previous").appendingPathComponent(current.lastPathComponent)
        let from = bundledVersion ?? "", to = buildVersion
        let me = Int(ProcessInfo.processInfo.processIdentifier)
        UpgradeStatus.set("swapping", ["from": from, "to": to, "commit": commit, "pid": me])
        try? fm.removeItem(at: backup)
        try? fm.createDirectory(at: backup.deletingLastPathComponent(), withIntermediateDirectories: true)
        do {
            try fm.moveItem(at: current, to: backup)
            do { try fm.moveItem(at: URL(fileURLWithPath: staged), to: current) } catch {
                try? fm.moveItem(at: backup, to: current)
                throw error
            }
        } catch {
            buildError = "Couldn't replace \(current.path): \(error.localizedDescription)"
            UpgradeStatus.set("failed", ["error": buildError ?? ""])
            return
        }
        lsregister([(backup.path, true)])
        buildLog.progress = "Starting \(to)"
        UpgradeStatus.set("launching", ["from": from, "to": to, "commit": commit, "pid": me])
        defaults.removeObject(forKey: "upgradeAvailable")
        defaults.removeObject(forKey: "upgradeAvailableCommit")
        onStepDown?(true)
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.arguments = ["--after-upgrade", "--watchdog", String(me)]
        cfg.createsNewApplicationInstance = true
        cfg.activates = false
        // a copy opened through LaunchServices gets launchd's environment, not this one's: the OOMPH_* settings
        // (OOMPH_UPGRADE_DIR above all, where both copies must meet) go along
        cfg.environment = ProcessInfo.processInfo.environment.filter { $0.key.hasPrefix("OOMPH_") }
        NSWorkspace.shared.openApplication(at: current, configuration: cfg) { [weak self] app, err in
            DispatchQueue.main.async {
                guard let self else { return }
                guard let app, err == nil else {
                    self.rollBack(nil, current: current, backup: backup, from: from, to: to, commit: commit,
                                  why: "it couldn't be opened (\(err?.localizedDescription ?? "no process"))")
                    return
                }
                self.watchNewCopy(app, current: current, backup: backup, from: from, to: to, commit: commit)
            }
        }
    }

    /// The watchdog: every half second (and at the new copy's notification) upgrade.json is read; it says
    /// `launched` with the new copy's pid once that copy has finished launching and shows its icon.
    private func watchNewCopy(_ app: NSRunningApplication, current: URL, backup: URL, from: String, to: String, commit: String) {
        let started = Date()
        let look: () -> Void = { [weak self] in
            guard let self, self.watchTimer != nil else { return }
            let s = UpgradeStatus.read()
            if s["state"] as? String == "launched", (s["pid"] as? NSNumber)?.int32Value == app.processIdentifier {
                self.stopWatching()
                NSApp.terminate(nil)  // the new copy is up; it goes on to the logger update
            } else if app.isTerminated {
                self.rollBack(app, current: current, backup: backup, from: from, to: to, commit: commit, why: "it quit as it started")
            } else if Date().timeIntervalSince(started) > upgradeWatchSeconds {
                self.rollBack(app, current: current, backup: backup, from: from, to: to, commit: commit,
                              why: "it didn't say it had started within \(Int(upgradeWatchSeconds)) s")
            }
        }
        watchTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in look() }
        launchedObserver = DistributedNotificationCenter.default().addObserver(forName: upgradeLaunchedNote, object: nil,
                                                                               queue: .main) { _ in look() }
    }

    private func stopWatching() {
        watchTimer?.invalidate()
        watchTimer = nil
        if let o = launchedObserver { DistributedNotificationCenter.default().removeObserver(o) }
        launchedObserver = nil
    }

    /// The new copy didn't start: it goes (to staging/, out of LaunchServices), this one goes back where
    /// it was, its commit is skipped (the daily check won't offer it again; Check still does), and the
    /// drawer says what happened.
    private func rollBack(_ app: NSRunningApplication?, current: URL, backup: URL, from: String, to: String, commit: String, why: String) {
        stopWatching()
        if let app, !app.isTerminated { app.forceTerminate() }
        let fm = FileManager.default
        let failed = URL(fileURLWithPath: upgradeDir + "/staging").appendingPathComponent("failed-" + current.lastPathComponent)
        try? fm.removeItem(at: failed)
        try? fm.createDirectory(at: failed.deletingLastPathComponent(), withIntermediateDirectories: true)
        var back = false
        if (try? fm.moveItem(at: current, to: failed)) != nil {
            back = (try? fm.moveItem(at: backup, to: current)) != nil
            if !back { try? fm.moveItem(at: failed, to: current) }
        }
        lsregister([(failed.path, true), (current.path, false)])
        defaults.set(commit, forKey: "upgradeSkipped")
        upgradeButton = .check
        buildError = back
            ? "\(to) didn't start: \(why). \(brand) \(from) is back, and \(to) is skipped (Check still offers it)."
            : "\(to) didn't start: \(why), and \(brand) couldn't put \(from) back. Move \(backup.path) to \(current.path) by hand."
        UpgradeStatus.set("failed", ["error": buildError ?? "", "from": from, "to": to])
        onStepDown?(false)
    }

    /// The relaunched copy, once launched and drawn: say so to the copy watching (upgrade.json and a
    /// notification). A watchdog still there 10 s later is closed as any other copy would have been.
    func reportLaunched(watchdog: pid_t?) {
        let me = Int(ProcessInfo.processInfo.processIdentifier)
        UpgradeStatus.set("launched", ["pid": me, "commit": bundleCommit, "to": bundledVersion ?? "",
                                       "app": Bundle.main.bundlePath, "logger_update": installed && needsUpdate])
        DistributedNotificationCenter.default().postNotificationName(upgradeLaunchedNote, object: nil, userInfo: nil,
                                                                     deliverImmediately: true)
        guard let w = watchdog else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 10) {
            if let a = NSRunningApplication(processIdentifier: w), a.bundleIdentifier == Bundle.main.bundleIdentifier,
               !a.isTerminated { a.terminate() }
        }
    }

    /// `oomph upgrade install` (request.json, announced by a distributed notification; the 10 s tick
    /// looks too, for a notification that didn't arrive): Upgrade Now without the changelog, if there is
    /// something newer (or it says --force), reported in upgrade.json. One already running is joined.
    func takeInstallRequest() {
        let path = upgradeDir + "/request.json"
        guard let d = FileManager.default.contents(atPath: path) else { return }
        try? FileManager.default.removeItem(atPath: path)
        guard let o = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any], let id = o["id"] as? String,
              Date().timeIntervalSince1970 - ((o["t"] as? NSNumber)?.doubleValue ?? 0) < 600 else { return }
        let force = o["force"] as? Bool ?? false
        upgradeRequest = id
        if building && buildError == nil {  // one is under way: this request follows it
            UpgradeStatus.set("building", ["progress": buildLog.progress, "to": buildVersion], request: id)
            return
        }
        if buildError != nil { closeBuild() }  // the drawer still shows an earlier failure: start afresh
        UpgradeStatus.set("checking", ["from": bundledVersion ?? ""], request: id)
        runUpgradeCLI(["check", "--json"]) { [weak self] data, status in
            guard let self, self.upgradeRequest == id else { return }
            guard status == 0, let r = try? JSONDecoder().decode(UpgradeCheck.self, from: data) else {
                let e = ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["error"] as? String
                UpgradeStatus.set("failed", ["error": e ?? "the check failed"])
                return
            }
            if !r.newer && !force {
                UpgradeStatus.set("up_to_date", ["to": r.current])
                self.upgradeButton = .upToDate
                return
            }
            self.defaults.set(r.available, forKey: "upgradeAvailable")
            self.defaults.set(r.commit, forKey: "upgradeAvailableCommit")
            self.upgradeNow()
        }
    }

    /// Upgrade Now from the popup: no `oomph upgrade install` is waiting on this one.
    func upgradeFromPopup() {
        upgradeRequest = ""
        upgradeNow()
    }
}

/// How long the old copy waits for the new one to say it started (OOMPH_UPGRADE_WATCH_S: tests).
let upgradeWatchSeconds: TimeInterval = ProcessInfo.processInfo.environment["OOMPH_UPGRADE_WATCH_S"].flatMap(TimeInterval.init) ?? 60
