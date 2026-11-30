import Foundation

/// How times and scales are said, for the model and the views alike (APP-B-1: the model's texts called into the
/// view type MemoryChart for these before). Foundation only, but for `when`'s clock format (TimeAxis.timeFmt).
enum Fmt {
    /// The strip's scale: the first round figure at or above the tallest stack in view. Shared with
    /// `oomph top` (tools/vectors/chart.json).
    static func stripTop(_ vis: Double) -> Double {
        [2.0, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256].first { $0 >= vis } ?? vis
    }

    static func shortDuration(_ s: Double) -> String {
        let m = max(Int((s / 60).rounded()), 0)
        return m < 60 ? "\(m)m" : (m % 60 == 0 || m >= 600 ? "\(m / 60)h" : "\(m / 60)h\(String(format: "%02d", m % 60))")
    }

    static func duration(_ s: Double) -> String {
        let s = Int(s.rounded())
        if s < 90 { return "\(s) s" }
        if s < 3600 { return "\(s / 60) min" }
        if s < 86400 { return s % 3600 / 60 == 0 || s >= 36000 ? "\(s / 3600) h" : "\(s / 3600) h \(s % 3600 / 60) min" }
        let d = s / 86400, h = s % 86400 / 3600
        return h == 0 ? "\(d) d" : "\(d) d \(h) h"
    }

    /// "06:36" today, "Tue 4 Nov 06:36" before.
    static func when(_ t: Double) -> String {
        let d = Date(timeIntervalSince1970: t)
        if isWallToday(d) { return TimeAxis.timeFmt.string(from: d) }
        return dayTime.string(from: d)
    }

    // the formatters, made once (APP-A-10: built per call before); each keeps the locale it had
    static let dayTime: DateFormatter = { let f = DateFormatter(); f.dateFormat = "EEE d MMM HH:mm"; return f }()
    static let isoDay: DateFormatter = { let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"; return f }()
    static let dayMonthPOSIX: DateFormatter = {   // "14 Dec", as the hook and `oomph net` say it
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "d MMM"; return f
    }()
}
