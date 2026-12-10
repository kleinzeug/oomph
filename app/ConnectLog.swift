// connect.log: what the + tried and how it ended, for someone who looks later (over ssh). Foundation only.
import Foundation

/// An append-only log of connecting, pairing and sharing: one JSON object per line, `~/Library/Application
/// Support/oomph/connect.log`, at most about 256 KB (then it becomes connect.log.1 and a new one starts). Each line
/// has the time, the event, the step, the other machine's host and port, the transport, the engine's error code and
/// detail, and the Local Network probe's verdict. Never a pairing code, a link with its code, a token or a password:
/// the popover never hands those to it, and every string that goes in is redacted (`redact`) all the same.
enum ConnectLog {
    /// About 256 KB per file: a line that would take it past this starts a new file (the old one is connect.log.1).
    static let limit = 256 * 1024
    /// OOMPH_CONNECT_LOG names another file (tests).
    static let path = ProcessInfo.processInfo.environment["OOMPH_CONNECT_LOG"]
        ?? (NSHomeDirectory() + "/Library/Application Support/oomph/connect.log")
    /// One writer, off the main thread: the popover never waits for the disk.
    private static let queue = DispatchQueue(label: "local.oomph.connect-log", qos: .utility)

    /// Every character a typed code may hold (ConnectInput.normCode: its alphabet, and O, I and L read as 0 and 1).
    static let codeChars = Set("0123456789ABCDEFGHJKMNPQRSTVWXYZOIL")

    /// `s` with anything that could be a pairing code taken out: a link's `oomph://CODE@` becomes `oomph://…@`, and
    /// any 12 letters and digits that read as a code (normCode: any case, O, I and L for 0 and 1) become `…`: whole
    /// runs of letters and digits, alone or joined by dashes, or joined by spaces where they hold a digit or are
    /// groups of at most four. It errs on the side of taking out (a 12-letter word goes too); only words without a
    /// digit, one of them longer than four, joined by spaces ("no answer from") stay, which a code holds once in
    /// some 4000 (no digit in 12 characters) and only when typed with spaces in uneven groups.
    /// tools/connectvectors.py holds it to that.
    static func redact(_ s: String) -> String {
        let t = s.replacingOccurrences(of: #"(?i)oomph://[^@/\n]{0,80}@"#, with: "oomph://…@", options: .regularExpression)
        let c = Array(t)
        func alnum(_ x: Character) -> Bool { x.isASCII && (x.isLetter || x.isNumber) }
        var runs: [Range<Int>] = []
        var i = 0
        while i < c.count {
            guard alnum(c[i]) else { i += 1; continue }
            let start = i
            while i < c.count && alnum(c[i]) { i += 1 }
            runs.append(start..<i)
        }
        var cut = [Bool](repeating: false, count: c.count)
        for a in runs.indices {
            var n = 0, spaced = false
            for b in a..<runs.count {
                // runs join only across dashes and whitespace (normCode drops those); across whitespace only groups of
                // at most four, so that a sentence's words do not read as a code
                if b > a {
                    let gap = c[runs[b - 1].upperBound..<runs[b].lowerBound]
                    if !gap.allSatisfy({ $0 == "-" || $0.isWhitespace }) { break }
                    if gap.contains(where: { $0.isWhitespace }) { spaced = true }
                }
                n += runs[b].count
                if n > 12 { break }
                guard n == 12 else { continue }
                if spaced, runs[a...b].contains(where: { $0.count > 4 }),
                   !c[runs[a].lowerBound..<runs[b].upperBound].contains(where: { $0.isNumber }) { break }
                let span = runs[a].lowerBound..<runs[b].upperBound
                if c[span].allSatisfy({ !alnum($0) || codeChars.contains(Character($0.uppercased())) }) {
                    for k in span { cut[k] = true }
                }
                break
            }
        }
        var out = ""
        for k in c.indices {
            if !cut[k] { out.append(c[k]) } else if k == 0 || !cut[k - 1] { out.append("…") }
        }
        return out
    }

    /// At most this many characters of one string (a server's own words in a detail): a line stays small.
    static let maxString = 1000

    /// The line for `fields` at `t`: JSON, keys sorted, every string in it redacted (nested ones too) and cut to
    /// maxString (redacted again after the cut, which could make a code of a longer run), the time as `time`
    /// (ISO 8601, local offset). Nil when `fields` can't be JSON.
    static func line(_ fields: [String: Any], at t: Date) -> String? {
        func clean(_ v: Any) -> Any {
            if let s = v as? String { return redact(String(redact(s).prefix(maxString))) }
            if let d = v as? [String: Any] { return d.mapValues(clean) }
            if let a = v as? [Any] { return a.map(clean) }
            return v
        }
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        f.timeZone = .current
        var o = fields.mapValues(clean)
        o["time"] = f.string(from: t)
        guard JSONSerialization.isValidJSONObject(o),
              let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys, .withoutEscapingSlashes]) else { return nil }
        return String(decoding: d, as: UTF8.self)
    }

    /// Appends one line to `path` (made with its folder, the file only for this user), first moving a file that
    /// the line would take past `limit` to `path`.1. Errors are dropped: the log is an aid, never in the way.
    static func append(_ line: String, to path: String, limit: Int = limit) {
        let fm = FileManager.default
        let data = Data((line + "\n").utf8)
        try? fm.createDirectory(atPath: (path as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        if let size = (try? fm.attributesOfItem(atPath: path))?[.size] as? Int, size > 0, size + data.count > limit {
            try? fm.removeItem(atPath: path + ".1")
            try? fm.moveItem(atPath: path, toPath: path + ".1")
        }
        let fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { return }
        defer { close(fd) }
        _ = data.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
    }

    /// One event, written in the background.
    static func record(_ fields: [String: Any]) {
        let t = Date()
        queue.async {
            if let l = line(fields, at: t) { append(l, to: path) }
        }
    }
}
