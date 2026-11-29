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
