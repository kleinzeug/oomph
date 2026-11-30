"""Another machine's address, its entry in machines.json and its name (roadmap 01 §5.6, §7.3, §8): the pure helpers
every reader of the machines shares, so that oomph top, which only reads them, loads neither the sync engine nor the
wire (MACHINES-5, 1.16: 2 MB and the crypto and compression modules less). oomph_sync and oomph_net re-export them.
Standard library only, and only re, os and ipaddress."""
import ipaddress
import os
import re

PORT = 6674                          # O-M-P-H on a phone's keypad
CLIENT_ID = re.compile(r"c-[0-9a-f]{8}")
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford's base32: 12 of them are 60 bits
MID = re.compile(r"m-[0-9a-f]{16}(-[0-9a-f]{8})?")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,252}")
USER = re.compile(r"[A-Za-z_][A-Za-z0-9._-]{0,31}")
FP = re.compile(r"sha256:[0-9a-f]{64}")
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f؜‎‏‪-‮⁦-⁩  ]")
BACKOFF = (1, 2, 4, 8, 15, 30, 60)   # seconds between a machine's reconnects, the attempts in turn
LINK = re.compile(r"oomph://([A-Za-z0-9 -]{12,24})@([^/@\s]{1,300})/?")


def clean(s, cut):
    """Display text from another machine: unsafe characters out, at most `cut` characters."""
    return _UNSAFE.sub("", s)[:cut]


def norm_code(s):
    """A code as someone typed it (any case, dashes and spaces, O for 0, I or L for 1) as its 12
    characters, or None."""
    if not isinstance(s, str) or len(s) > 64:
        return None
    c = re.sub(r"[\s-]", "", s).upper().translate(str.maketrans("OIL", "011"))
    return c if len(c) == 12 and all(x in CODE_ALPHABET for x in c) else None


def machines_dir():
    """The machines this account watches and their mirrors (OOMPH_MACHINES_DIR, else oomph's state folder)."""
    if os.environ.get("OOMPH_MACHINES_DIR"):
        return os.environ["OOMPH_MACHINES_DIR"]
    import oomph   # (loaded already wherever this is asked: the CLI, oomph top, the sync engine)
    return os.path.join(oomph.STATE_DIR, "machines")


def parse_target(s):
    """{"transport", "user", "host", "port"} of what someone typed: HOST[:PORT] or [IPv6]:PORT for
    a shared Mac (TCP), USER@HOST or ssh://[USER@]HOST[:PORT] for ssh. ValueError for anything
    else: host and user match strict patterns before they can become an argument (no leading dash,
    no space or control character, no option smuggled in as an address)."""
    if not isinstance(s, str) or not 0 < len(s) <= 300:
        raise ValueError("not an address")
    ssh = s.startswith("ssh://")
    if ssh:
        s = s[6:].rstrip("/")
    user = None
    if "@" in s:
        user, _, s = s.rpartition("@")
        ssh = True
        if not USER.fullmatch(user):
            raise ValueError("not a user name: use letters, digits, . _ -")
    port = None
    m = re.fullmatch(r"\[([0-9A-Fa-f:.]+(?:%[A-Za-z0-9._-]{1,16})?)\](?::(\d{1,5}))?", s)
    if m:
        host, port = m.group(1), m.group(2)
    elif s.count(":") >= 2:
        host = s
    if m or s.count(":") >= 2:
        addr, _, zone = host.partition("%")
        if "%" in host and (ssh or not re.fullmatch(r"[A-Za-z0-9._-]{1,16}", zone)):
            raise ValueError("not an address: a scope (%%en0) only for a shared Mac, of letters and digits")
        ipaddress.IPv6Address(addr)
    else:
        host, _, p = s.partition(":")
        port = p or None
        if not HOST.fullmatch(host) or host.endswith(".."):
            raise ValueError("not a host name or address")
    if port is not None:
        if not re.fullmatch(r"\d{1,5}", port) or not 0 < int(port) < 65536:
            raise ValueError("not a port")
        port = int(port)
    return {"transport": "ssh" if ssh else "tcp", "user": user, "host": host,
            "port": port if port or ssh else PORT}


def parse_link(s):
    """A pairing link (`oomph://K7QF-2M9X-D4TR@studio.local:6674`, what Share this Mac shows): (the
    target, HOST[:PORT] as parse_target takes it for a shared Mac, and the code's 12 characters).
    ValueError for anything else. A link only fills in: whoever reads it still decides to pair."""
    m = LINK.fullmatch(s.strip()) if isinstance(s, str) else None
    if not m:
        raise ValueError("not a pairing link")
    code, target = norm_code(m.group(1)), m.group(2)
    if code is None:
        raise ValueError("not a pairing code")
    if parse_target(target)["transport"] != "tcp":
        raise ValueError("a pairing link names a shared Mac, not an ssh login")
    return target, code


def show_target(e):
    if e.get("transport") == "ssh":
        return "%s%s%s" % (e["user"] + "@" if e.get("user") else "", e.get("host"),
                           ":%d" % e["port"] if e.get("port") else "")
    h = e.get("host") or ""
    return ("[%s]" % h if ":" in h else h) + (":%d" % e["port"] if e.get("port") not in (None, PORT) else "")


ENTRY_KEYS = ("mid", "id", "name", "label", "transport", "host", "port", "user", "addrs", "fp", "client", "os",
              "os_version", "arch", "ram_gb", "version", "caps", "added", "last_connected", "last_selected",
              "pinned", "order")


def valid_entry(e):
    """A machines.json entry as this code trusts it: a mirror name of the fixed pattern, an address
    that passes parse_target, a fingerprint and a client id of theirs; display fields cleaned."""
    if not (isinstance(e, dict) and isinstance(e.get("mid"), str) and MID.fullmatch(e["mid"]) and
            e.get("transport") in ("tcp", "ssh") and isinstance(e.get("host"), str)):
        return None
    try:
        t = parse_target(("ssh://" if e["transport"] == "ssh" else "") +
                         ("%s@" % e["user"] if e.get("user") else "") +
                         ("[%s]" % e["host"] if ":" in e["host"] else e["host"]) +
                         (":%d" % e["port"] if isinstance(e.get("port"), int) else ""))
    except (ValueError, TypeError):
        return None
    out = {k: e.get(k) for k in ENTRY_KEYS}
    out.update(host=t["host"], user=t["user"], port=t["port"])
    out["fp"] = e.get("fp") if isinstance(e.get("fp"), str) and FP.fullmatch(e["fp"]) else None
    out["client"] = e.get("client") if isinstance(e.get("client"), str) and CLIENT_ID.fullmatch(e["client"]) else None
    out["addrs"] = [a for a in (e.get("addrs") if isinstance(e.get("addrs"), list) else [])
                    if isinstance(a, str) and (HOST.fullmatch(a) or is_ip(a))][:16]
    for k in ("id", "name", "label", "os", "os_version", "arch", "version"):
        out[k] = clean(e[k], 64) if isinstance(e.get(k), str) else None
    out["caps"] = [clean(c, 32) for c in e.get("caps") or [] if isinstance(c, str)][:32]
    out["pinned"] = e.get("pinned") is True
    return out


def is_ip(a):
    try:
        ipaddress.ip_address(a)
        return True
    except ValueError:
        return False


def span(s):
    """A [from, to] span of unix times oomph could have written, from <= to (sync.json's `have` and `gone`)."""
    return isinstance(s, list) and len(s) == 2 and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1e11 for x in s) and s[0] <= s[1]


def label(e):
    return e.get("label") or e.get("name") or e.get("host") or e.get("mid")


# ------------------------------------------------------------------ the connect dialog's words (PARITY-3, 1.16)
# One table for what `oomph remote add --json` answered, for both surfaces: the app's popover ("app": Markdown, the
# words from elsewhere escaped as ConnectInput.md does; remote add --json sends it as `message`) and oomph top's dialog
# ("terminal": plain text). A code with two texts differs by design (the terminal's "this computer", its own Local
# Network words, no code spans). ConnectInput.message is the app's copy for a CLI without `message` and for the codes it
# decides itself; tools/vectors/connect.json holds the two "app" texts to each other.
_V6_TARGET = re.compile(r"^\[([^\]]+)\](?::(\d{1,5}))?$")
CONNECT_WORDS = {
    "refused": ("{h} answered, but sharing is off there. On {n}: + › Share this Mac, or `sudo oomph share on`. This step "
                "is kept while you do that.",
                "{h} answered, but sharing is off there. On {n}: sudo oomph share on (or the app's + › Share this Mac)."),
    "turned_away": ("{h} closed the connection right away. Sharing there is limited to the networks it was turned on for: "
                    "if {n} moved, run `sudo oomph share on` there. (It also does this when too many machines knock at "
                    "once.)",
                    "{h} closed the connection right away. Sharing there is limited to the networks it was turned on for: "
                    "if {n} moved, run sudo oomph share on there."),
    "local_network_denied": ("macOS is not letting {b} reach your local network. Turn {b} on in System Settings › Privacy "
                             "& Security › Local Network, then try again.",
                             "This terminal may not reach the local network: allow it in System Settings › Privacy & "
                             "Security › Local Network."),
    "timeout": "No answer from {h}. Is it awake and on this network?",
    "dns": "Can't find “{h}”.",
    "pair_failed": "That code wasn't accepted. Codes work once, for 10 minutes, and five wrong tries void them. Get a new "
                   "one there.",
    "too_many": "Twelve machines are connected. Disconnect one to add another.",
    "busy": "{n} has as many viewers as it serves at once. Try again in a minute.",
    "ssh": "ssh could not sign in to {h} without asking for something, and {b} never types a password. Try it in a "
           "terminal: ssh {t}",
    "identity_changed": ("{h} answered with another key than the one shown: nothing was sent. Try again, and compare the "
                         "key with `oomph share status` there.",
                         "{h} answered with another key than the one shown: nothing was sent. Try again, and compare the "
                         "key with oomph share status there."),
    "revoked": ("{n} no longer knows this Mac: its access was revoked, or sharing was reset there. Pair again with a new "
                "code.",
                "{n} no longer knows this computer: its access was revoked, or sharing was reset there. Pair again with a "
                "new code."),
    "bad_address": "That isn't an address. Type a host name, host:port or user@host, or paste a pairing link.",
    "ask": "Nothing was added. The pairing made just now was given back there and its code is used up: get a new one "
           "there to try again.",
    # not_oomph and incompatible depend on the target's kind and the side: connect_message
    "not_oomph_ssh_missing": "{b} is not installed on {h}. Install it there, then try again.",
    "not_oomph_ssh_old": "The {b} on {h} is too old for remote access. Update it there.",
    "not_oomph": "Something answers on port {p} there, but it isn't {b}.",
    "incompatible_old": "{n}'s {b} is too old for remote access. Update it there.",
    "incompatible_new": ("{n}'s {b} is newer than this app understands. Upgrade {b} on this Mac.",
                         "{n}'s {b} is newer than this dashboard understands. Upgrade {b} here."),
    "incompatible": ("{n}'s {b} and this app can't talk to each other. Update the older one.",
                     "{n}'s {b} and this one can't talk to each other. Update the older one."),
}


def md(s):
    """ConnectInput.md: every ASCII punctuation mark (CommonMark's: ! to /, : to @, [ to `, { to ~) behind a
    backslash, so that words from elsewhere read as they came inside the app's Markdown."""
    return "".join("\\" + c if 33 <= ord(c) <= 47 or 58 <= ord(c) <= 64 or 91 <= ord(c) <= 96 or 123 <= ord(c) <= 126
                   else c for c in s)


def target_kind(raw):
    """ConnectInput.kind: "link", "ssh" (user@host, ssh://…), "tcp" (a shared Mac), "" (nothing)."""
    s = raw.strip()
    return "" if not s else "link" if s.startswith("oomph://") else "ssh" if s.startswith("ssh://") or "@" in s else "tcp"


def target_host(target):
    """ConnectInput.host: the host a target names, without user, port or brackets."""
    if target_kind(target) == "ssh":
        s = target.strip()
        if s.startswith("ssh://"):
            s = s[6:].rstrip("/")
        s = s.rpartition("@")[2]
    else:
        s = target
    m = _V6_TARGET.match(s)
    if m:
        return m.group(1)
    return s.split(":", 1)[0] if s.count(":") == 1 else s


def target_port(target):
    """ConnectInput.port: the port a shared Mac's target names, PORT without one (or with one that isn't a number)."""
    m = _V6_TARGET.match(target)
    p = m.group(2) if m else target.split(":", 1)[1] if target.count(":") == 1 else None
    return int(p) if p and re.fullmatch(r"[+-]?[0-9]{1,18}", p) else PORT


def short_name(host):
    """ConnectInput.shortName: a host name without .local, an address as it is."""
    return host[:-6] if host.endswith(".local") else host


def connect_message(code, target, detail="", side=None, surface="app", *, brand):
    """The connect dialog's words for what `oomph remote add --json` answered (roadmap 01 §3.7's table) on `surface`,
    "app" (Markdown: the host, the short name, the target and a detail shown are escaped) or "terminal" (plain). No
    message names a release: too old or too new is what the two ends negotiated."""
    app = surface == "app"
    esc = md if app else (lambda s: s)
    host = target_host(target)
    if code == "not_oomph":
        key = ("not_oomph_ssh_missing" if "not installed" in detail else "not_oomph_ssh_old") \
            if target_kind(target) == "ssh" else "not_oomph"
    elif code == "incompatible":
        key = {"old": "incompatible_old", "new": "incompatible_new"}.get(side, "incompatible")
    else:
        key = code
    w = CONNECT_WORDS.get(key)
    if w is None:
        return esc(detail) if detail else "Connecting to %s failed." % esc(host)
    w = w if isinstance(w, str) else w[0 if app else 1]
    return w.format(h=esc(host), n=esc(short_name(host)), t=esc(target), b=brand, p=target_port(target))
