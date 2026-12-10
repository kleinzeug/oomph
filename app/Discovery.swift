import dnssd
import Network
import SwiftUI
import SystemConfiguration

/// A Mac on this network that shares this app (its Bonjour service `_oomph._tcp`, which launchd advertises
/// for `local.oomph.share`: daemon/oomph_share.py's share_plist). Its name is the other Mac's computer name,
/// text from the network: shown verbatim, cut short, never as Markdown.
struct NearbyMac: Identifiable, Equatable {
    var id: String { name }
    let name: String
    /// HOST.local (the resolved host target, its trailing dot dropped) and the port the share listens on.
    let host: String
    let port: Int
    /// What the field takes and `oomph remote add` accepts: HOST.local, with :PORT off the default port.
    var target: String { port == 6674 ? host : "\(host):\(port)" }
}

/// Finds the Macs that share, through Bonjour: an `NWBrowser` for `_oomph._tcp`, each result resolved
/// (DNSServiceResolve: a query, no connection to the other Mac) to its host name and port. It runs only
/// while the connect popover is at its first step, and never in the background (D8): `run(false)` and
/// deinit stop it. Pairing still needs the one-time code shown there; access stays read-only.
final class Discovery: ObservableObject {
    static let type = "_oomph._tcp"
    /// At most this many services are resolved and listed: a network full of them is not followed further.
    static let cap = 8

    @Published private(set) var found: [NearbyMac] = []
    /// macOS keeps the app off the local network (Local Network privacy): one quiet line, no error.
    @Published private(set) var denied = false
    private var browser: NWBrowser?
    private var resolving: [String: (ref: DNSServiceRef, box: Resolved)] = [:]
    private var seen: [String: NearbyMac] = [:]
    /// Resolved but not listed (this Mac, an address the field would refuse): not resolved again while it stays.
    private var skipped: Set<String> = []

    /// The context a resolve's C callback gets back: who to tell.
    private final class Resolved {
        let done: (String, Int) -> Void
        init(_ done: @escaping (String, Int) -> Void) { self.done = done }
    }

    deinit { stop() }

    func run(_ on: Bool) { if on { start() } else { stop() } }

    func start() {
        guard browser == nil, !renderMode else { return }
        let params = NWParameters()
        params.includePeerToPeer = false
        let b = NWBrowser(for: .bonjour(type: Self.type, domain: "local."), using: params)
        b.stateUpdateHandler = { [weak self] st in
            guard let self else { return }
            switch st {
            case .ready: self.denied = false
            case .waiting(let e), .failed(let e): self.denied = Self.isDenied(e)
            default: break
            }
        }
        b.browseResultsChangedHandler = { [weak self] results, _ in self?.update(results) }
        browser = b
        b.start(queue: .main)
    }

    func stop() {
        browser?.stateUpdateHandler = nil
        browser?.browseResultsChangedHandler = nil
        browser?.cancel()
        browser = nil
        for r in resolving.values { DNSServiceRefDeallocate(r.ref) }
        resolving = [:]
        seen = [:]
        skipped = []
        if !found.isEmpty { found = [] }
    }

    static func isDenied(_ e: NWError) -> Bool {
        if case .dns(let c) = e { return c == DNSServiceErrorType(kDNSServiceErr_PolicyDenied) }
        return false
    }

    /// The services now on the network, by name (one per Mac, whatever the interfaces it is seen on):
    /// the new ones resolved, the gone ones dropped.
    private func update(_ results: Set<NWBrowser.Result>) {
        var names: [String: String] = [:]  // name → domain
        for r in results {
            if case let .service(name, _, domain, _) = r.endpoint, !name.isEmpty { names[name] = domain }
        }
        for (name, r) in resolving where names[name] == nil {
            DNSServiceRefDeallocate(r.ref)
            resolving[name] = nil
        }
        seen = seen.filter { names[$0.key] != nil }
        skipped = skipped.filter { names[$0] != nil }
        for (name, domain) in names.sorted(by: { $0.key < $1.key })
        where seen[name] == nil && resolving[name] == nil && !skipped.contains(name) && seen.count + resolving.count < Self.cap {
            resolve(name, domain: domain)
        }
        publish()
    }

    private func resolve(_ name: String, domain: String) {
        let box = Resolved { [weak self] host, port in self?.resolved(name, host: host, port: port) }
        var ref: DNSServiceRef?
        let err = DNSServiceResolve(&ref, 0, 0, name, Self.type, domain.isEmpty ? "local." : domain, { _, _, _, err, _, target, port, _, _, ctx in
            guard err == DNSServiceErrorType(kDNSServiceErr_NoError), let ctx, let target else { return }
            Unmanaged<Resolved>.fromOpaque(ctx).takeUnretainedValue().done(String(cString: target), Int(UInt16(bigEndian: port)))
        }, Unmanaged.passUnretained(box).toOpaque())
        guard err == DNSServiceErrorType(kDNSServiceErr_NoError), let ref else { return }
        guard DNSServiceSetDispatchQueue(ref, .main) == DNSServiceErrorType(kDNSServiceErr_NoError) else {
            DNSServiceRefDeallocate(ref)
            return
        }
        resolving[name] = (ref, box)
    }

    /// One answer is enough: the resolve ends, and the Mac is listed unless it is this one or its address
    /// is not one the field would take.
    private func resolved(_ name: String, host: String, port: Int) {
        guard let r = resolving.removeValue(forKey: name) else { return }
        DNSServiceRefDeallocate(r.ref)
        var h = host
        while h.hasSuffix(".") { h.removeLast() }
        let m = NearbyMac(name: Self.shown(name), host: h, port: port)
        guard port > 0, ConnectInput.tcpTarget(m.target), h.lowercased() != Self.thisHost else { skipped.insert(name); return }
        seen[name] = m
        publish()
    }

    private func publish() {
        let list = seen.values.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        if list != found { found = list }
    }

    /// This Mac's own name on the network (LocalHostName.local): its own share is not listed.
    static var thisHost: String {
        ((SCDynamicStoreCopyLocalHostName(nil) as String?) ?? "").lowercased() + ".local"
    }

    /// A service name as a row shows it: no control or direction characters, at most 63 characters.
    static func shown(_ s: String) -> String {
        let bidi: ClosedRange<UInt32> = 0x202A...0x202E, iso: ClosedRange<UInt32> = 0x2066...0x2069
        let kept = s.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) && !bidi.contains($0.value) && !iso.contains($0.value) }
        return String(String.UnicodeScalarView(kept).prefix(63))
    }

    /// `--ai nearby` (renders): invented Macs, one of them known here by its address (render-01 of the
    /// recents fixture), one on another port.
    static var rendered: [NearbyMac] = []
}

/// "On this network" at the connect popover's first step: the Macs that share, found through Bonjour,
/// then the divider above Share this Mac. A click fills the field with the Mac's address and goes on as a
/// typed address does: a machine known here by it becomes its tab, any other is reached for its key and
/// asks for the code shown there (`remote add` answers needs_code, which also matches a known key). With
/// nothing found it is the divider alone.
struct NearbyMacs: View {
    @ObservedObject var store: Store
    @ObservedObject var draft: ConnectDraft
    @StateObject private var discovery = Discovery()

    var active: Bool { store.connectShown && draft.step == .start }

    /// The entry of machines.json a found Mac is known as: a shared Mac (TCP) at that address, or by that name.
    func known(_ m: NearbyMac) -> MachineEntry? {
        let tcp = store.known.filter { $0.transport != "ssh" }
        return tcp.first { ($0.host ?? "").lowercased() == m.host.lowercased() && ($0.port ?? 6674) == m.port }
            ?? tcp.first { $0.name == m.name }
    }

    var body: some View {
        let list = renderMode ? Discovery.rendered : discovery.found
        VStack(alignment: .leading, spacing: 10) {
            if !list.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    Text("On this network").font(.caption).foregroundStyle(.secondary).padding(.bottom, 2)
                    ForEach(list) { row($0) }
                }
            } else if discovery.denied {
                Text("macOS keeps \(brand) from looking for Macs on this network (Local Network in Privacy & Security).")
                    .font(.system(size: 10)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
            }
            Divider()
        }
        .onAppear { discovery.run(active) }
        .onDisappear { discovery.stop() }
        .onChange(of: active) { _, on in discovery.run(on) }
    }

    func row(_ m: NearbyMac) -> some View {
        let e = known(m)
        return Button {
            draft.text = m.target
            store.connectTyped()
        } label: {
            HStack(spacing: 8) {
                Image(systemName: "desktopcomputer").foregroundStyle(.secondary).frame(width: 18)
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: m.name).font(.system(size: 12, weight: .medium)).lineLimit(1).truncationMode(.middle)
                    Text(verbatim: m.target).font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                Spacer(minLength: 4)
                if let e { Text(e.pinned == true ? "connected" : "paired").font(.system(size: 10)).foregroundStyle(.tertiary) }
            }
            .padding(.vertical, 4).padding(.horizontal, 4).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(e.map { "Known here as \($0.title)" } ?? "Pair: the code comes from Share this Mac on \(m.name)")
    }
}
