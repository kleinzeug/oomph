"""The terminal's own layer for oomph top (VIEW-1, 1.16): the themes and the colour rule, the capabilities (Caps), text
that cannot hurt a terminal (cells_of, fit, tw), the frame of cells (Frame) and the writer that turns two frames into
bytes (diff_ansi). No oomph knowledge, no I/O, no clock; oomph_view draws with it and re-exports its names.
Standard library only."""
import unicodedata

BOLD, REV, UL, DIM = 1, 2, 4, 8

KEEP = object()          # Frame.put(..., bg=KEEP): leave the cell's background as it is

SERIES = ("wired", "app", "comp", "swap")             # stacked bottom to top

RES_ROLES = ("r0", "r1", "r2", "r3", "r4", "r5", "r6")  # teal purple pink indigo gold brown green

FULL = "█"               # a fully covered cell; colour terminals get a space on a coloured background

# `fg` and `bg` are what the terminal shows for "default" (SGR 39 / 49); they are never painted.
# `ink` is primary text on a background the program painted (bar, selection, capsule).
THEMES = {
    "dark": {
        "fg": "#DDDDDD", "bg": "#1E1E1E", "ink": "#DADADA", "dim": "#949494", "faint": "#6C6C6C", "line": "#4E4E4E",
        "grid": "#3A3A3A", "bar": "#262626", "wired": "#98989D", "app": "#0091FF", "comp": "#FF9230", "swap": "#FF4245",
        "incident": "#FF4245", "ok": "#30D158", "warn": "#FFD60A", "warntx": "#D78700", "crit": "#FF4245",
        "away": "#303031", "hatch": "#6C6C6C", "sel": "#5F5F5F", "selfg": "#FFFFFF", "trough": "#2B2B2B",
        "accent": "#0091FF", "onblock": "#111111", "rowsel": "#3A3A3A",
        "r0": "#06AEB9", "r1": "#BF5AF2", "r2": "#E8507A", "r3": "#7A78F5", "r4": "#D69E00", "r5": "#AC8E68",
        "r6": "#4CB85C", "r7": "#2D6BAB", "g0": "#7E9A2E", "g1": "#9C4B36", "g2": "#9580C4", "g3": "#B5CF70", "g4": "#D99A82",
        "g5": "#CBB0F5", "gx": "#6E6E73",
    },
    "light": {
        "fg": "#262626", "bg": "#FFFFFF", "ink": "#262626", "dim": "#767676", "faint": "#9E9E9E", "line": "#C4C4C4",
        "grid": "#E2E2E2", "bar": "#EEEEEE", "wired": "#8E8E93", "app": "#0088FF", "comp": "#FF8D28", "swap": "#FF383C",
        "incident": "#FF383C", "ok": "#1F8A3B", "warn": "#8A6A00", "warntx": "#8A6A00", "crit": "#C4262A",
        "away": "#EEEEEF", "hatch": "#A8A8A8", "sel": "#FFFFFF", "selfg": "#000000", "trough": "#E4E4E4",
        "accent": "#0088FF", "onblock": "#FFFFFF", "rowsel": "#DCDCDC",
        "r0": "#12A5B0", "r1": "#A550E0", "r2": "#F04F78", "r3": "#5E5CE6", "r4": "#C89400", "r5": "#A2845E",
        "r6": "#34A853", "r7": "#2B48A9", "g0": "#0E9021", "g1": "#8A3D24", "g2": "#986AC5", "g3": "#7BC98A", "g4": "#D08A5E",
        "g5": "#CDA0EE", "gx": "#A3A3A8",
    },
}

ON_PAINT = ("ink", "selfg", "onblock")      # text colours that only make sense on a painted background

# One stable character per role for the golden format: a new style never renames the others.
ROLE_CODE = {None: ".", "fg": ".", "ink": "I", "dim": "d", "faint": "f", "line": "l", "grid": "g", "bar": "B",
             "trough": "T", "sel": "S", "selfg": "s", "wired": "w", "app": "a", "comp": "c", "swap": "p",
             "incident": "i", "ok": "o", "warn": "W", "warntx": "x", "crit": "C", "away": "y", "hatch": "h",
             "accent": "A", "onblock": "k", "rowsel": "R", "r0": "0", "r1": "1", "r2": "2", "r3": "3", "r4": "4", "r5": "5", "r6": "6", "r7": "7",
             "g0": "u", "g1": "v", "g2": "z", "g3": "q", "g4": "j", "g5": "e", "gx": "n"}

MOD_CODE = {"": ".", "off": "o"}

# 16 colours: the index (0-7 normal, 8-15 bright) or None for the terminal's default. Whatever is a
# block or a background is one of the eight base colours, so it works as SGR 40-47 too.
ROLE16 = {"fg": None, "ink": None, "selfg": None, "dim": 8, "faint": 8, "line": 8, "grid": 8, "hatch": 8,
          "wired": 7, "app": 4, "comp": 3, "swap": 1, "incident": 9, "crit": 1, "ok": 2, "warn": 3, "warntx": 3,
          "accent": 12, "onblock": 0, "r0": 6, "r1": 5, "r2": 1, "r3": 4, "r4": 3, "r5": 7, "r6": 2, "r7": 4,
          "g0": None, "g1": None, "g2": None, "g3": None, "g4": None, "g5": None, "gx": 8}

# With 16 colours an agent is the text colour, neighbouring slots alternating full and medium (dim) shade:
# every free index is a state's or a resource's hue (02 §3.8.3, §16 "04 Terminal dashboard").
AGENT16_DIM = ("g1", "g3", "g5")

# The reference theme: hand-picked xterm-256 indexes where the nearest one loses the hue.
# "name@off" is the muted palette of what is no longer live.
AGENT256 = {"g0": 28, "g1": 94, "g2": 140, "g3": 114, "g4": 173, "g5": 183, "gx": 248}   # 02 §3.8.3, both themes

PICK256 = {"dark": {"comp": 208, "ok": 41, "warn": 220, "warntx": 172, "swap": 203, "incident": 203, "r4": 178,
                    "ink": 253, "dim": 246, "faint": 242, "hatch": 242, "bar": 235, "trough": 236, "sel": 59,
                    "rowsel": 237, "wired@off": 243, "app@off": 67, "comp@off": 137, "swap@off": 131},
           "light": {"comp": 208, "ok": 28, "warn": 94, "warntx": 94, "swap": 203, "incident": 203, "away": 254,
                     "bar": 255, "trough": 253, "sel": 231, "ink": 235, "dim": 243, "faint": 247, "hatch": 248, "rowsel": 253,
                     "wired@off": 247, "app@off": 110, "comp@off": 180, "swap@off": 174}}

_CUBE = (0, 95, 135, 175, 215, 255)

def _rgb(h):
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)

def _hex(r, g, b):
    return "#%02X%02X%02X" % (int(round(r)), int(round(g)), int(round(b)))

def _blend(a, b, k):
    """k of the way from colour a to colour b."""
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    return _hex(ra + (rb - ra) * k, ga + (gb - ga) * k, ba + (bb - ba) * k)

def _muted(h, keep=0.38):
    """Desaturated to about a third: the hue stays readable, the colour stops shouting."""
    r, g, b = _rgb(h)
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return _hex(y + (r - y) * keep, y + (g - y) * keep, y + (b - y) * keep)

def _xterm(i):
    if i >= 232:
        return (8 + 10 * (i - 232),) * 3
    i -= 16
    return _CUBE[i // 36], _CUBE[(i // 6) % 6], _CUBE[i % 6]

def nearest256(h):
    """The xterm-256 index (16-255: the cube and the grey ramp, never the 16 themable ones)."""
    r, g, b = _rgb(h)
    best, bd = 16, 1e18
    for i in range(16, 256):
        x, y, z = _xterm(i)
        d = (x - r) ** 2 * 0.30 + (y - g) ** 2 * 0.59 + (z - b) ** 2 * 0.11
        if d < bd:
            best, bd = i, d
    return best

class Caps:
    """What the terminal can do. color: truecolor | 256 | 16 | none; glyphs: unicode | cells | ascii | cp437;
    theme: dark | light (a guess about the terminal's background: everything stays readable when
    it is wrong)."""

    def __init__(self, color="256", glyphs="unicode", theme="dark"):
        self.color, self.glyphs, self.theme = color, glyphs, theme

    def true_hex(self, role):
        t = THEMES[self.theme]
        name, _, mod = role.partition("@")
        h = t[name]
        if mod == "off":        # no longer live: muted, pulled toward the background
            h = _blend(_muted(h), t["bg"], 0.30 if name in SERIES or name in RES_ROLES or name == "incident" else 0.38)
        return h

    def index(self, role):
        key = (self.theme, role)
        i = _INDEX.get(key)
        if i is None:
            i = _INDEX[key] = PICK256[self.theme].get(role) or nearest256(self.true_hex(role))
        return i

_INDEX = {}         # (theme, role) → xterm-256 index: the search over 240 colours runs once per role

_PAINT = {}         # (depth, glyphs, theme, full?, fg, bg, flags) → (character for a full cell, SGR)

GLYPHS = {
    "unicode": dict(h="─", v="│", tl="╭", tr="╮", bl="╰", br="╯", lt="├", rt="┤", eighths=" ▁▂▃▄▅▆▇█",
                    hatch="╱", grid="┊", inc="┃", awaydot="·", sw="■", swq="□", dot="●", odot="○",
                    sel="›", ell="…", inf="∞", mid="·", shades="█▓▒░", queued="▒", ram=("_", "╌", "‾"),
                    meter="█", meterbg="░", arrows="←→", updown="↑↓", legend_sw="■", legend_away="░",
                    more_l="‹", more_r="›", up="▴", down="▾", dash="–", arrow="→", miss=":", close="×", queue="◻", upper="▀",
                    marks=dict(ok="●", warn="◐", crit="◆", silent="◦", busy="↻", off="⊘", att="▲")),
    "ascii": dict(h="-", v="|", tl="+", tr="+", bl="+", br="+", lt="+", rt="+", eighths=" ...::###",
                  hatch="/", grid=" ", inc="!", awaydot=".", sw="#", swq="o", dot="*", odot="o",
                  sel=">", ell="~", inf="all", mid="-", shades="#=:*", queued="?", ram=("_", "-", "-"),
                  meter="#", meterbg=".", arrows="<>", updown="^v", legend_sw="#", legend_away=".",
                  more_l="<", more_r=">", up="^", down="v", dash="-", arrow="->", miss=":", close="x", queue="#", upper="=",
                  marks=dict(ok="*", warn="w", crit="C", silent="-", busy="~", off="o", att="^")),
}

GLYPHS["cells"] = dict(GLYPHS["unicode"])      # --glyphs cells: the rasteriser differs, the characters do not

# --glyphs cp437, the Linux console (TERM=linux; 04 §3.11, T3): its font has the full and lower half block, the three
# shades, single-line boxes and a few symbols of code page 437, but no eighths, no rounded corners and no circles. The
# chart drops to half-row accuracy (a cell is empty, half or full); the marks are the ASCII set's.
GLYPHS["cp437"] = dict(GLYPHS["unicode"], tl="┌", tr="┐", bl="└", br="┘", eighths="  ▄▄▄▄███", hatch="/", grid="·",
                       inc="│", sw="■", swq="o", dot="*", odot="o", sel="►", ell="~",
                       mid="·", queued="▒", ram=("_", "─", "─"), legend_away="░", more_l="◄", more_r="►", up="▲",
                       down="▼", dash="-", arrow="→", miss=":", close="x", queue="■", arrows="←→", updown="↑↓",
                       marks=dict(GLYPHS["ascii"]["marks"]))

# The view's own words hold a few characters code page 437 does not have (an ellipsis, a dash, rounded corners, a
# circle): on the Linux console a frame puts them as these (one cell for one cell; no-data is "/", not a shade, so
# that without colour it differs from Swap's shade and from away).
CP437_WORDS = {ord(k): v for k, v in {
    "…": "~", "–": "-", "—": "-", "›": ">", "‹": "<", "×": "x", "“": '"', "”": '"', "‘": "'", "’": "'", "◻": "■",
    "●": "*", "○": "o", "◦": "o", "◐": "w", "◆": "C", "⊘": "o", "↻": "~", "╭": "┌", "╮": "┐", "╰": "└", "╯": "┘",
    "╱": "/", "┊": "│", "┃": "│", "╌": "─", "‾": "─", "▴": "▲", "▾": "▼", "▁": "_", "▂": "▄", "▃": "▄", "▅": "▄",
    "▆": "█", "▇": "█"}.items()}

def resolve(cell, caps):
    """A cell → (char, fg SGR, bg SGR, flags) as this terminal gets it (None: the terminal's own).
    The rules, in one place:
      1. Primary text on an unpainted cell is the terminal's own foreground, never a colour of ours.
      2. A painted background gets a painted foreground of the same theme ('fg' becomes 'ink').
      3. A fully covered cell is a space on a coloured background (backgrounds tile in every
         terminal; a FULL BLOCK glyph depends on the font). Without colour it stays the glyph."""
    ch, fg, bg, fl = cell
    if caps.color == "none":
        mod = (fg or "").partition("@")[2] or (bg or "").partition("@")[2]
        return ch, None, None, fl | (DIM if mod else 0)
    fg = fg or "fg"
    fname, _, fmod = fg.partition("@")
    bname, _, bmod = (bg or "").partition("@")
    if caps.color == "16":
        if bname in ("sel", "rowsel"):                       # selection is reverse video
            fl, bname = fl | REV, ""
        elif bname in ("bar", "trough", "away"):             # surfaces are not painted
            bname = ""
        if fmod or bmod or fname in AGENT16_DIM or bname in AGENT16_DIM:
            fl |= DIM
        fi = ROLE16.get(fname)
        bi = ROLE16.get(bname) if bname else None
        if ch == FULL and fi is not None and fi < 8:
            ch, bi, fi = " ", fi, None
        return (ch, None if fi is None else str(30 + fi if fi < 8 else 82 + fi),
                None if bi is None else str(40 + bi if bi < 8 else 92 + bi), fl)
    if bg is None:
        fspec = None if fg == "fg" else fg                   # rule 1
    else:
        fspec = "ink" + ("@" + fmod if fmod else "") if fname == "fg" else fg   # rule 2
    bspec = bg
    if ch == FULL and fspec is not None:                     # rule 3
        ch, bspec, fspec = " ", fspec, None

    def sgr(role, lead):
        if role is None:
            return None
        if caps.color == "truecolor":
            return "%s;2;%d;%d;%d" % ((lead,) + _rgb(caps.true_hex(role)))
        return "%s;5;%d" % (lead, caps.index(role))
    return ch, sgr(fspec, "38"), sgr(bspec, "48"), fl

def paint(cell, caps):
    """(char to write, the SGR sequence that must be in force). Remembered per style: a frame has a
    few dozen styles and thousands of cells."""
    key = (caps.color, caps.glyphs, caps.theme, cell[0] == FULL, cell[1], cell[2], cell[3])
    hit = _PAINT.get(key)
    if hit is None:
        ch, f, b, fl = resolve(cell, caps)
        codes = ["0"]
        for bit, code in ((BOLD, "1"), (DIM, "2"), (UL, "4"), (REV, "7")):
            if fl & bit:
                codes.append(code)
        codes += [c for c in (f, b) if c]
        if len(_PAINT) > 4096:
            _PAINT.clear()
        hit = _PAINT[key] = (ch if cell[0] == FULL else None, "\x1b[%sm" % ";".join(codes))
    return (cell[0] if hit[0] is None else hit[0]), hit[1]

def lint_pairing(frame):
    """The colour rule as a test: no text colour of a painted surface on an unpainted cell."""
    return [(x, y, ch) for y, row in enumerate(frame.c) for x, (ch, fg, bg, fl) in enumerate(row)
            if bg is None and (fg or "fg").partition("@")[0] in ON_PAINT and ch not in (" ", "")]

# Two cells wide: exactly these ranges (CJK, kana, Hangul, fullwidth forms). A table of our own: the
# interpreter's differs by version, and golden frames must be the same on every runner.
WIDE2 = ((0x1100, 0x115F), (0x2E80, 0x303E), (0x3041, 0x33FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xA000, 0xA4CF),
         (0xA960, 0xA97F), (0xAC00, 0xD7A3), (0xF900, 0xFAFF), (0xFE30, 0xFE6F), (0xFF01, 0xFF60), (0xFFE0, 0xFFE6),
         (0x20000, 0x2FFFD), (0x30000, 0x3FFFD))

# Never drawn: jamo that terminals join or draw zero-width, and the blocks whose width differs between
# terminals (emoji and their neighbours).
HOLES = ((0x1160, 0x11FF), (0xD7B0, 0xD7FF), (0x231A, 0x231B), (0x2329, 0x232A), (0x23E9, 0x23F3), (0x25FD, 0x25FE),
         (0x2600, 0x27BF), (0x2B1B, 0x2B1C), (0x2B50, 0x2B55), (0x1F000, 0x1FAFF), (0xE0000, 0xE0FFF))

VARIATION = ((0xFE00, 0xFE0F), (0xE0100, 0xE01EF))      # dropped: they only select a presentation

PLACEHOLDER = "·"

_CLASS = {}

def _in(cp, ranges):
    return any(a <= cp <= b for a, b in ranges)

def _classify(ch):
    """1 or 2: cells · 'm': a mark that joins the cell before it · 0: dropped · -1: replaced."""
    cp = ord(ch)
    if 0x20 <= cp < 0x7F:
        return 1
    if _in(cp, VARIATION):
        return 0
    if _in(cp, HOLES):
        return -1
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me"):
        return "m"
    if cat[0] not in "LNPS" and cat != "Zs":      # Cc Cf Cs Co Cn Zl Zp Mc
        return -1
    if unicodedata.bidirectional(ch) in ("R", "AL", "AN"):   # terminals reorder these runs themselves
        return -1
    return 2 if _in(cp, WIDE2) else 1

def cells_of(text, ascii_only=False):
    """Untrusted text → a list of cell strings: a base character with at most two marks, or "" for
    the second half of a two-cell character. Nothing that could move the cursor, change a colour,
    reorder the row or take an unknown width gets through."""
    if text.isascii() and text.isprintable():
        return list(text)
    out = []
    for ch in unicodedata.normalize("NFC", text):
        k = _CLASS.get(ch)
        if k is None:
            if len(_CLASS) > 4096:              # a day of hostile text must not grow it without end
                _CLASS.clear()
            k = _CLASS[ch] = _classify(ch)
        if k == 1:
            c = " " if unicodedata.category(ch) == "Zs" else ch
            out.append(c if (not ascii_only or ord(c) < 128) else "?")
        elif k == 2:
            out += ["?", "?"] if ascii_only else [ch, ""]
        elif k == "m":
            if out and out[-1] not in ("", PLACEHOLDER, "?") and len(out[-1]) < 3 and not ascii_only:
                out[-1] += ch
        elif k == -1:
            out.append("." if ascii_only else PLACEHOLDER)
    return out

def tw(text):
    """Display width in cells."""
    return len(cells_of(text))

def fit(text, n, g=None):
    """Cut to n cells with an ellipsis; never splits a two-cell character. Only the first 4n + 8
    characters are looked at: a longer text ends in the ellipsis wherever those end (a frame must
    not pay for megabytes of a planted purpose)."""
    cut = len(text) > 4 * n + 8
    cells = cells_of(text[:4 * n + 8] if cut else text)
    if len(cells) <= n and not cut:
        return "".join(cells)
    ell = (g or GLYPHS["unicode"])["ell"][:1]
    keep = cells[:max(n - 1, 0)]
    if len(keep) < len(cells) and cells[len(keep)] == "" and keep:      # the cut fell inside a pair
        keep[-1] = " "
    return "".join(keep) + (ell if n > 0 else "")

class Frame:
    """The whole screen as cells [char, fg role, bg role, flags]; char is "" in the second cell of a
    two-cell character. put() is the only way text gets in, and it cleans."""

    def __init__(self, w, h, ascii_only=False, cp437=False):
        self.w, self.h, self.ascii_only, self.cp437 = w, h, ascii_only, cp437   # CP437_WORDS / ASCII_WORDS on every put
        self.yhold = None           # what the plot's y axis holds for the next frame (the loop keeps it)
        self.tab_hits = []          # row 0's tabs, counters and + as drawn: (x0, x1, kind, which), for a click
        self.c = [[[" ", None, None, 0] for _ in range(w)] for _ in range(h)]

    def put(self, x, y, text, fg=None, bg=KEEP, fl=0):
        if not text.isascii():  # the glyph set's punctuation, in one place for every text (VIEW-5)
            if self.cp437:
                text = text.translate(CP437_WORDS)
            elif self.ascii_only:
                text = text.translate(ASCII_WORDS)
        cells = cells_of(text, self.ascii_only)
        if not 0 <= y < self.h:
            return x + len(cells)
        row = self.c[y]
        i = 0
        while i < len(cells):
            ch = cells[i]
            wide = i + 1 < len(cells) and cells[i + 1] == ""
            if wide and not (0 <= x and x + 1 < self.w):
                ch, wide = " ", False                  # half of it would be outside: a blank instead
                cells[i + 1] = " "
            if 0 <= x < self.w:
                self._unpair(row, x)
                cell = row[x]
                cell[0], cell[1], cell[3] = ch, fg, fl
                if bg is not KEEP:
                    cell[2] = bg
                if wide:
                    self._unpair(row, x + 1)
                    nxt = row[x + 1]
                    nxt[0], nxt[1], nxt[3] = "", fg, fl
                    if bg is not KEEP:
                        nxt[2] = bg
            x += 2 if wide else 1
            i += 2 if wide else 1
        return x

    def _unpair(self, row, x):
        """Writing over half of a two-cell character blanks the other half, as a terminal does."""
        if row[x][0] == "" and x > 0:
            row[x - 1][0] = " "
        elif x + 1 < self.w and row[x + 1][0] == "":
            row[x + 1][0] = " "

    def rput(self, x_right, y, text, fg=None, bg=KEEP, fl=0):
        """Right-aligned: the last cell lands on x_right."""
        self.put(x_right - tw(text) + 1, y, text, fg, bg, fl)

    def fill(self, x, y, w, h, ch=" ", fg=None, bg=None, fl=0):
        for yy in range(y, y + h):
            self.put(x, yy, ch * max(w, 0), fg, bg, fl)

    def hline(self, x, y, w, g, fg="line", left=None, right=None):
        self.put(x, y, g["h"] * w, fg)
        if left:
            self.put(x, y, left, fg)
        if right:
            self.put(x + w - 1, y, right, fg)

    def box(self, x, y, w, h, g, fg="line"):
        self.hline(x, y, w, g, fg, g["tl"], g["tr"])
        self.hline(x, y + h - 1, w, g, fg, g["bl"], g["br"])
        for yy in range(y + 1, y + h - 1):
            self.put(x, yy, g["v"], fg)
            self.put(x + w - 1, yy, g["v"], fg)

    def bg(self, x, y, w, h, role):
        """Paint the background of a rectangle, keeping what is drawn there."""
        for yy in range(max(y, 0), min(y + h, self.h)):
            for xx in range(max(x, 0), min(x + w, self.w)):
                self.c[yy][xx][2] = role

    def flag(self, x, y, w, h, fl):
        for yy in range(max(y, 0), min(y + h, self.h)):
            for xx in range(max(x, 0), min(x + w, self.w)):
                self.c[yy][xx][3] |= fl

    def restyle(self, x, y, w, h, mod):
        """Append a role modifier ('off') to every colour in a rectangle."""
        for yy in range(max(y, 0), min(y + h, self.h)):
            for xx in range(max(x, 0), min(x + w, self.w)):
                cell = self.c[yy][xx]
                cell[1] = (cell[1] or "fg").partition("@")[0] + "@" + mod
                if cell[2]:
                    cell[2] = cell[2].partition("@")[0] + "@" + mod

    # ---- exporters
    def text(self):
        return "\n".join("".join(cell[0] for cell in row) for row in self.c) + "\n"

    def ansi(self, caps):
        """SGR escape sequences, one line per row: `cat` it in a terminal."""
        lines = []
        for row in self.c:
            s, last = [], None
            for cell in row:
                if cell[0] == "":
                    continue
                ch, sgr = paint(cell, caps)
                if sgr != last:
                    s.append(sgr)
                    last = sgr
                s.append(ch)
            lines.append("".join(s) + "\x1b[0m")
        return "\n".join(lines) + "\n"

    def golden(self, header):
        """The snapshot-test format: the characters, then one plane each for foreground role,
        background role, attributes and (where used) the role modifier. Every role has a fixed code
        (ROLE_CODE), so a new style never renames the others; a role without one fails loudly."""
        fgp, bgp, atp, mdp, used, any_mod = [], [], [], [], set(), False
        for row in self.c:
            f, b, a, m = [], [], [], []
            for ch, fg, bg, fl in row:
                fn, _, fm = (fg or "").partition("@")
                bn, _, bm = (bg or "").partition("@")
                if (fn or None) not in ROLE_CODE or (bn or None) not in ROLE_CODE:
                    raise KeyError("no golden code for role %r / %r" % (fg, bg))
                f.append(ROLE_CODE[fn or None])
                b.append(ROLE_CODE[bn or None])
                a.append("." if not fl else "%x" % fl)
                m.append(MOD_CODE[fm or bm])
                any_mod = any_mod or bool(fm or bm)
                used.update((fn or "fg", bn or None))
            fgp.append("".join(f))
            bgp.append("".join(b))
            atp.append("".join(a))
            mdp.append("".join(m))
        legend = "  ".join("%s=%s" % (ROLE_CODE[r], r) for r in sorted(used - {None, "fg"}))
        out = ["# %s" % header, "--- text", self.text().rstrip("\n"), "--- fg", "\n".join(fgp), "--- bg",
               "\n".join(bgp), "--- attr (1 bold, 2 reverse, 4 underline, 8 dim; hex sum)", "\n".join(atp)]
        if any_mod:
            out += ["--- mod (o no longer live)", "\n".join(mdp)]
        out += ["--- roles", ". = primary text (fg plane) / not painted (bg plane)  " + legend]
        return "\n".join(out) + "\n"

# The ASCII glyph set's punctuation, applied by Frame.put to every text (VIEW-5): one cell for one cell, so widths
# measured before the put stay right. ↓ ↑: the network (12.16); the rest: every CP437_WORDS key, in plain ASCII.
ASCII_WORDS = {ord(k): v for k, v in {
    "·": "-", "…": "~", "“": '"', "”": '"', "‘": "'", "’": "'", "›": ">", "‹": "<", "–": "-", "—": "-", "×": "x",
    "↓": "v", "↑": "^", "→": ">", "←": "<", "▲": "^", "▼": "v", "▴": "^", "▾": "v", "≈": "~", "●": "*", "○": "o",
    "◦": "o", "◐": "o", "◆": "*", "◻": "#", "■": "#", "⊘": "o", "↻": "~", "╭": "+", "╮": "+", "╰": "+", "╯": "+",
    "╱": "/", "┊": "|", "┃": "|", "│": "|", "─": "-", "╌": "-", "‾": "-", "▁": "_", "▂": "_", "▃": "_", "▄": "_",
    "▅": "#", "▆": "#", "▇": "#", "█": "#", "▣": "#"}.items()}

def diff_ansi(prev, cur, caps, join=4):
    """The bytes that turn a screen showing `prev` into `cur` (prev None: clear and paint all). Changed
    cells are grouped into runs; runs fewer than `join` cells apart are written as one (moving the
    cursor costs more than repainting a few cells). A two-cell character is atomic: a run never
    starts on its second cell and never ends on its first. One synchronized update per frame; no
    change writes nothing. Only sequences built here from numbers reach the terminal."""
    full = prev is None or prev.w != cur.w or prev.h != cur.h
    out, style = ["\x1b[?2026h" + ("\x1b[0m\x1b[2J" if full else "")], None
    blank = [" ", None, None, 0]
    for y in range(cur.h):
        row = cur.c[y]
        old = None if full else prev.c[y]
        x = 0
        while x < cur.w:
            if old is not None and old[x] == row[x]:
                x += 1
                continue
            if old is None and row[x] == blank:      # after a clear, blanks are there already
                x += 1
                continue
            end, k, same = x + 1, x + 1, 0
            while k < cur.w and same < join:
                unchanged = old[k] == row[k] if old is not None else row[k] == blank
                if unchanged:
                    same += 1
                else:
                    same, end = 0, k + 1
                k += 1
            while x > 0 and (row[x][0] == "" or (old is not None and old[x][0] == "")):   # not inside a pair
                x -= 1
            while end < cur.w and (row[end][0] == "" or (old is not None and old[end][0] == "")):
                end += 1
            out.append("\x1b[%d;%dH" % (y + 1, x + 1))
            for cell in row[x:end]:
                if cell[0] == "":
                    continue
                ch, sgr = paint(cell, caps)
                if sgr != style:
                    out.append(sgr)
                    style = sgr
                out.append(ch)
            x = end
    if len(out) == 1 and not full:
        return ""
    out.append("\x1b[0m\x1b[?2026l")
    return "".join(out)
