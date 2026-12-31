"""Draw the capability map as two SVG files, one per GitHub theme.

Usage:
    uv run python scripts/capability_map_svg.py

Writes docs/assets/capability-map-light.svg and capability-map-dark.svg, laid out
like docs/specs/ngv-tws-mcp-capability-map.html. Edit the content tables below and
re-run; do not edit the SVG files by hand. When a tool lands, add its name to BUILT.

SVG has no text layout, so line breaks come from estimated character widths. Check
the rendered files after a change.
"""

# ruff: noqa: PLR0913 — the drawing primitives take a position plus optional style arguments

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "assets"
WIDTH = 1180
PAD = 50  # background margin left and right of the content
INNER = WIDTH - 2 * PAD
GAP = 44  # between sections
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#f5f6f8",
        "panel": "#ffffff",
        "ink": "#151a22",
        "muted": "#5b6573",
        "line": "#dde1e7",
        "accent": "#1f5fd1",
        "soft": "#e6eefc",
        "code": "#eef1f5",
        "fut": "#1f5fd1",
        "fop": "#7a3fc4",
        "opt": "#0f8a6a",
        "stk": "#b26a00",
        "good": "#1a8a4a",
        "crit": "#c2362b",
        "tick": "#ffffff",
    },
    "dark": {
        "bg": "#0f1318",
        "panel": "#171c23",
        "ink": "#e7ebf0",
        "muted": "#98a2b1",
        "line": "#2a313b",
        "accent": "#6b9cff",
        "soft": "#1c2a44",
        "code": "#1f252e",
        "fut": "#6b9cff",
        "fop": "#b48cf0",
        "opt": "#3fc79f",
        "stk": "#e0a040",
        "good": "#4cc47e",
        "crit": "#f06a5e",
        "tick": "#0f1318",
    },
}

# ---------------------------------------------------------------- content

# Tools that are merged and checked against paper TWS. Keep in step with docs/status.md.
BUILT = {
    "get_connection_status",
    "get_account_summary",
    "get_account_balances",
    "search_contracts",
    "get_price_snapshot",
    "get_price_history",
    "get_option_chain",
    "get_option_quotes",
}

TITLE = "What Claude can see through TWS"
LEAD = (
    "A small server on your Mac connects Claude to the TWS desktop app. It reads quotes, option chains, Greeks, positions and account risk "
    "for any future, futures option, stock or stock option. It cannot place, change or cancel an order."
)

# (eyebrow, title, small text, module chips)
NODES: list[tuple[str, str, str, list[str]]] = [
    ("You ask", "Claude", "Claude Code or Claude Desktop on the Mac", []),
    ("New, read-only", "ngv-tws-mcp server", "Python, ib_async, 10 tools", ["contracts", "marketdata", "greeks", "connection"]),
    ("Already running", "TWS desktop", "Logged in, Read-Only API on", []),
    ("Your account", "IBKR", "Market data subscriptions decide live or delayed", []),
]
ARROWS = ["stdio", "127.0.0.1:7496", "as today"]

# (colour, tag, title, symbol chips, rows of label and value)
INSTRUMENTS: list[tuple[str, str, str, list[str], list[tuple[str, str]]]] = [
    (
        "fut",
        "FUT",
        "Futures",
        ["ES", "MES", "NQ", "MNQ", "CL", "MCL", "GC", "ZN", "RTY", "M2K"],
        [("Exchange", "CME · CBOT · NYMEX · COMEX"), ("Months", "front · 202603 · H6 · Mar26"), ("Multiplier", "from TWS (MES 5, CL 1000)")],
    ),
    (
        "fop",
        "FOP",
        "Futures options",
        ["ES · E1A–E5D", "MES", "NQ · Q1A…", "CL · LO", "MCL"],
        [("Chain", "per future month"), ("Series", "quarterly · weekly · daily"), ("Greeks", "TWS model, Black-76 fallback")],
    ),
    (
        "opt",
        "OPT",
        "Stock options",
        ["AAPL", "MSFT", "GOOGL", "SPY", "QQQ"],
        [("Routing", "SMART"), ("Multiplier", "100"), ("Greeks", "TWS model, Black-Scholes fallback")],
    ),
    (
        "stk",
        "STK · IND",
        "Stocks and indexes",
        ["AAPL", "MSFT", "SPY", "SPX", "VIX"],
        [("Use", "quotes, bars, positions"), ("Delta", "1 per share"), ("Index options", "later")],
    ),
]

# (IBKR tool, our tool, in v1, what ours does, comment)
INDEX: list[tuple[str, str, bool, str, str]] = [
    ("get_account_balances", "get_account_balances", True, "Cash by currency, settled cash, accrued interest", ""),
    ("get_account_positions", "get_account_positions", True, "Positions with P&L, plus Greeks per contract and per position", "Adds Greeks."),
    ("get_account_summary", "get_account_summary", True, "Net liquidation, margin, excess liquidity, buying power, P&L", ""),
    ("get_order_instructions", "", False, "", "Skipped. It drafts orders, and this server is read-only."),
    ("get_orders", "get_orders", False, "Open orders, view only", "Not in v1. Reading orders places nothing, so it can be added later."),
    (
        "get_portfolio_allocation",
        "get_portfolio_allocation",
        False,
        "Exposure by asset class and underlying",
        "Not in v1. get_portfolio_risk already groups by underlying.",
    ),
    ("get_price_history", "get_price_history", True, "OHLCV bars, or IV history for the underlying", "Adds IV history."),
    ("get_price_snapshot", "get_price_snapshot", True, "Bid, ask, last, change, labelled live or delayed", ""),
    ("get_trades", "get_trades", False, "Fills and executions, view only", "Not in v1. Read-only, so it can be added later."),
    ("search_contracts", "search_contracts", True, "Find contracts; every listed month for a futures root", "Adds futures month listing."),
    ("", "get_connection_status", True, "Is TWS reachable, which account, live or delayed data", "New. No IBKR equivalent."),
    ("", "get_option_chain", True, "Expirations by series, strikes around the money, for futures and stock options", "New. No IBKR equivalent."),
    ("", "get_option_quotes", True, "Prices, IV, delta, gamma, theta, vega for chosen strikes", "New. No IBKR equivalent."),
    ("", "get_portfolio_risk", True, "Net Greeks per underlying and in total, in contracts and dollars", "New. No IBKR equivalent."),
]

# (tool, description, instrument colours)
TOOLS: list[tuple[str, str, list[str]]] = [
    ("get_connection_status", "Is TWS reachable, which account, live or delayed data", ["fut", "fop", "opt", "stk"]),
    ("get_account_summary", "Net liq, margin, excess liquidity, P&L", ["stk"]),
    ("get_account_balances", "Cash by currency, settled cash, accrued interest", ["stk"]),
    ("search_contracts", "Find a contract; every listed month for a futures root", ["fut", "opt", "stk"]),
    ("get_price_snapshot", "Bid, ask, last, change for a future, stock or index", ["fut", "stk"]),
    ("get_option_chain", "Expirations by series, strikes around the money", ["fop", "opt"]),
    ("get_option_quotes", "Prices, IV and Greeks for chosen strikes", ["fop", "opt"]),
    ("get_account_positions", "Every position with P&L and Greeks", ["fut", "fop", "opt", "stk"]),
    ("get_portfolio_risk", "Net Greeks per underlying and in total", ["fut", "fop", "opt", "stk"]),
    ("get_price_history", "OHLCV bars or IV history", ["fut", "stk"]),
]

# The one tool whose sample output is drawn. Numbers are made up.
SAMPLE_TOOL = "get_account_positions"
SAMPLE_ASK = "Show my positions with Greeks"
SAMPLE_INPUTS = ["symbol"]
SAMPLE_COLS = ["Position", "Qty", "Mkt value", "Unreal P&L", "Δ pos", "Θ $/day"]
SAMPLE_ROWS = [
    ["MESH7 future", "2", "61,025", "+640", "+2.00", "0"],
    ["MES 6000P Dec 18", "-3", "-1,860", "+525", "+0.36", "+96"],
    ["AAPL 230C Jan 15", "3", "2,760", "+210", "+165 sh", "-27"],
    ["AAPL stock", "100", "23,410", "+940", "+100 sh", "0"],
]

GREEKS_NOTE = "TWS model Greeks first. If TWS has none (delayed data, closed market), they are computed locally from the mid price and labelled as such."
GREEKS = [
    ("Δ delta", "underlying-equivalent contracts or shares, and dollar delta"),
    ("Γ gamma", "change in position delta per 1-point move"),
    ("Θ theta", "dollars per calendar day"),
    ("ν vega", "dollars per 1 point of implied volatility"),
    ("IV", "implied volatility per option, and IV history for the underlying"),
]
GREEKS_FOOT = "Totals group by underlying root, so MES futures, MES quarterlies and MES weeklies add up together."
LOCKS = [
    ('TWS "Read-Only API" setting.', "TWS itself rejects orders from API clients."),
    ("Read-only API session.", "The server connects with readonly on."),
    ("Order methods removed in code.", "They raise an error, a test checks it, and no order tool exists."),
]
BLOCKED = ["place order", "modify", "cancel", "what-if", "exercise"]

# A row is (capability, ours, IBKR's); a one-item row is a group heading.
# In a cell, [y:text] [n:text] [p:text] draw a green, grey or amber pill and `text` a code chip.
COMPARE: list[tuple[str, ...]] = [
    ("Setup",),
    ("Where it runs", "Your Mac, with TWS open and logged in", "IBKR's servers; works from Claude on web, phone or desktop"),
    ("Sign-in", "None; uses the TWS session", "OAuth through IBKR, one account per connection"),
    ("Paper account", "[y:yes] point it at port 7497", "[n:no] reported as live accounts only"),
    ("Can you change it", "[y:yes] your code, add tools any time", "[n:no] tool set fixed by IBKR"),
    ("Account",),
    ("Balances and margin", "[y:yes] `get_account_summary` `get_account_balances`", "[y:yes] `get_account_summary` `get_account_balances`"),
    ("Positions and P&L", "[y:yes] `get_account_positions` , with Greeks per position", "[y:yes] `get_account_positions` , Greeks not documented"),
    ("Allocation breakdown", "[p:partly] risk grouped by underlying", "[y:yes] `get_portfolio_allocation`"),
    ("Open orders and fills", "[n:no] not in v1", "[y:yes] `get_orders` `get_trades`"),
    ("Order tickets", "[n:no] locked read-only", "[p:drafts] Claude drafts an instruction; you approve it in TWS or IBKR apps before it is sent"),
    ("Market data",),
    ("Contract lookup", "[y:yes] `search_contracts` , auto-resolves roots and months", "[y:yes] `search_contracts`"),
    ("Quotes", "[y:yes] `get_price_snapshot` , labelled live or delayed", "[y:yes] `get_price_snapshot`"),
    ("Historical bars", "[y:yes] `get_price_history` , including IV history", "[y:yes] `get_price_history`"),
    ("Options and risk",),
    ("Option chains", "[y:yes] `get_option_chain` , futures and stock options by series", "[n:not listed] no chain tool"),
    ("Option quotes with Greeks", "[y:yes] `get_option_quotes` , IV and Greeks per strike", "[n:not listed] IBKR examples mention IV only"),
    ("Net Greeks for the book", "[y:yes] `get_portfolio_risk` , in contracts and dollars", "[n:no]"),
    ("Greeks when data is delayed", "[y:yes] computed locally, Black-76 or Black-Scholes", "[n:no]"),
]
VERDICT = [
    (
        "Use the IBKR connector for",
        ["Balances, allocation, open orders and fills", "Drafting a trade ticket to approve in TWS", "Checking the account from your phone or the web"],
    ),
    (
        "Use ngv-tws-mcp for",
        [
            "Futures and stock option chains and strikes",
            "Greeks per contract and net risk across the book",
            "Paper-account testing and tools you shape yourself",
        ],
    ),
]
FOOTNOTE = (
    "IBKR connector tool names are from its Claude marketplace listing and IBKR's July 28, 2026 announcement. IBKR doesn't publish its tool inputs, "
    'so anything marked "not listed" means it isn\'t documented, not that it has been tested and found missing. '
    "The paper-account limit comes from a third-party write-up."
)

# ---------------------------------------------------------------- text measuring

NARROW = set("iIl.,:;'|!j ")
SLIM = set('frt()[]-"·')
WIDE = set("mwMW@%")
PILLS = {"pill-good": "good", "pill-muted": "muted", "pill-warn": "stk"}
MARK = re.compile(r"\[(y|n|p):([^\]]+)\]|`([^`]+)`")
Run = tuple[str, str]  # (style, text): style is t, m (muted), b (bold), code or a PILLS key


def char_width(ch: str) -> float:
    for group, width in ((NARROW, 0.29), (SLIM, 0.37), (WIDE, 0.88)):
        if ch in group:
            return width
    return 0.68 if ch.isupper() else (0.58 if ch.isdigit() else 0.55)


def text_width(s: str, size: float, mono: bool = False, bold: bool = False) -> float:
    if mono:
        return len(s) * size * 0.61
    return sum(char_width(ch) for ch in s) * size * (1.06 if bold else 1.0)


def wrap(s: str, width: float, size: float, mono: bool = False, bold: bool = False) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in s.split():
        trial = f"{line} {word}" if line else word
        if line and text_width(trial, size, mono, bold) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return [*lines, line] if line else lines


def baseline(size: float, line_h: float) -> float:
    return (line_h + size * 0.72) / 2


def marked(s: str) -> list[Run]:
    """Turn the COMPARE cell markup into runs."""
    runs: list[Run] = []
    pos = 0
    for m in MARK.finditer(s):
        if s[pos : m.start()].strip():
            runs.append(("t", s[pos : m.start()].strip()))
        if m.group(1):
            runs.append(({"y": "pill-good", "n": "pill-muted", "p": "pill-warn"}[m.group(1)], m.group(2)))
        else:
            runs.append(("code", m.group(3)))
        pos = m.end()
    if s[pos:].strip():
        runs.append(("t", s[pos:].strip()))
    return runs


# ---------------------------------------------------------------- drawing primitives


@dataclass
class Canvas:
    theme: str
    parts: list[str] = field(default_factory=list)
    clips: int = 0

    def col(self, name: str) -> str:
        return THEMES[self.theme].get(name, name)

    def rect(self, x: float, y: float, w: float, h: float, fill: str = "panel", stroke: str = "line", r: float = 10, sw: float = 1, dash: str = "") -> None:
        extra = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r}" fill="{self.col(fill)}" '
            f'stroke="{self.col(stroke)}" stroke-width="{sw}"{extra}/>'
        )

    def text(
        self,
        x: float,
        y: float,
        s: str,
        size: float = 15,
        fill: str = "ink",
        weight: int = 400,
        mono: bool = False,
        anchor: str = "start",
        length: float | None = None,
        spacing: float = 0,
        strike: bool = False,
    ) -> None:
        extra = ""
        if anchor != "start":
            extra += f' text-anchor="{anchor}"'
        if length:
            extra += f' textLength="{length:.1f}" lengthAdjust="spacingAndGlyphs"'
        if spacing:
            extra += f' letter-spacing="{spacing}"'
        if strike:
            extra += ' text-decoration="line-through"'
        self.parts.append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{MONO if mono else SANS}" font-size="{size}" font-weight="{weight}" '
            f'fill="{self.col(fill)}"{extra}>{escape(s)}</text>'
        )

    def line(self, x1: float, y1: float, x2: float, y2: float, stroke: str = "line", sw: float = 1) -> None:
        self.parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{self.col(stroke)}" stroke-width="{sw}"/>')

    def path(self, d: str, stroke: str = "muted", sw: float = 1.5) -> None:
        self.parts.append(f'<path d="{d}" fill="none" stroke="{self.col(stroke)}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>')

    def circle(self, x: float, y: float, r: float, fill: str = "none", stroke: str = "none", sw: float = 1.5) -> None:
        self.parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{self.col(fill)}" stroke="{self.col(stroke)}" stroke-width="{sw}"/>')

    def clip(self, x: float, y: float, w: float, h: float, r: float) -> None:
        """Open a group clipped to a rounded box. Close it with end()."""
        self.clips += 1
        name = f"c{self.clips}"
        self.parts.append(
            f'<clipPath id="{name}"><rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r}"/></clipPath><g clip-path="url(#{name})">'
        )

    def group(self, opacity: float) -> None:
        self.parts.append(f'<g opacity="{opacity}">')

    def end(self) -> None:
        self.parts.append("</g>")

    def card(self, x: float, y: float, w: float, h: float, fill: str = "panel", stroke: str = "line", top: str = "", sw: float = 1, r: float = 10) -> None:
        """A rounded panel, with an optional 3px coloured strip along the top."""
        self.rect(x, y, w, h, fill=fill, stroke=stroke, r=r, sw=sw)
        if top:
            self.clip(x, y, w, h, r)
            self.rect(x, y, w, 3, fill=top, stroke="none", r=0, sw=0)
            self.end()

    def svg(self, height: float) -> str:
        head = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height:.0f}" width="{WIDTH}" height="{height:.0f}" role="img" '
            f'aria-label="ngv-tws-mcp capability map">'
        )
        back = f'<rect width="{WIDTH}" height="{height:.0f}" fill="{self.col("bg")}"/>'
        return "\n".join([head, back, *self.parts, "</svg>", ""])


def para(cv: Canvas, x: float, y: float, s: str, width: float, size: float = 15, fill: str = "ink", weight: int = 400, mono: bool = False) -> float:
    """Wrapped text starting at the top edge y. Returns the height used."""
    line_h = round(size * 1.5)
    for i, line in enumerate(wrap(s, width, size, mono, weight >= 600)):
        cv.text(x, y + i * line_h + baseline(size, line_h), line, size=size, fill=fill, weight=weight, mono=mono)
    return len(wrap(s, width, size, mono, weight >= 600)) * line_h


def chips(
    cv: Canvas, x: float, y: float, items: list[str], width: float, size: float = 12.5, bg: str = "code", stroke: str = "none", fill: str = "ink"
) -> float:
    """A wrapping row of small mono labels. Returns the height used."""
    h, gap = size + 8, 5
    cx, cy = x, y
    for item in items:
        w = text_width(item, size, mono=True) + 12
        if cx > x and cx + w > x + width:
            cx, cy = x, cy + h + gap
        cv.rect(cx, cy, w, h, fill=bg, stroke=stroke, r=4)
        cv.text(cx + 6, cy + baseline(size, h), item, size=size, fill=fill, mono=True, strike=stroke == "crit")
        cx += w + gap
    return cy + h - y


Placed = tuple[float, str, str, float]  # (x offset, style, text, width)


def is_chip(style: str) -> bool:
    return style == "code" or style in PILLS


def flow(runs: list[Run], width: float, size: float) -> list[list[Placed]]:
    """Break runs into lines of placed words, chips and pills."""
    lines: list[list[Placed]] = [[]]
    cx = 0.0
    for style, s in runs:
        if style == "code":
            pieces = [(s, text_width(s, 11.5, mono=True) + 8)]
        elif style in PILLS:
            pieces = [(s, text_width(s, 11, mono=True) + 12)]
        else:
            pieces = [(word, text_width(word, size, bold=style == "b")) for word in s.split()]
        for word, w in pieces:
            beside_chip = is_chip(style) or (bool(lines[-1]) and is_chip(lines[-1][-1][1]))
            gap = 0.0 if not lines[-1] or word[0] in ",.;:" else (6.0 if beside_chip else size * 0.29)
            if lines[-1] and cx + gap + w > width:
                lines.append([])
                cx, gap = 0.0, 0.0
            lines[-1].append((cx + gap, style, word, w))
            cx += gap + w
    return lines


def draw_chip(cv: Canvas, x: float, base: float, style: str, word: str, w: float) -> None:
    if style == "code":
        cv.rect(x, base - 12.5, w, 17, fill="code", stroke="none", r=3)
        cv.text(x + 4, base - 0.5, word, size=11.5, mono=True)
    else:
        cv.rect(x, base - 12.5, w, 17, fill="none", stroke="line" if style == "pill-muted" else PILLS[style], r=4)
        cv.text(x + w / 2, base - 0.5, word, size=11, fill=PILLS[style], weight=600, mono=True, anchor="middle")


def rich(cv: Canvas, x: float, y: float, runs: list[Run], width: float, size: float = 13, line_h: float = 20) -> float:
    """Mixed text, code chips and pills, wrapped. Returns the height used."""
    lines = flow(runs, width, size)
    for i, line in enumerate(lines):
        base = y + i * line_h + baseline(size, line_h)
        j = 0
        while j < len(line):
            start, style, word, w = line[j]
            if is_chip(style):
                draw_chip(cv, x + start, base, style, word, w)
                j += 1
                continue
            k = j
            while k + 1 < len(line) and line[k + 1][1] == style:
                k += 1
                word += ("" if line[k][2][0] in ",.;:" else " ") + line[k][2]
            # Text followed by a chip is stretched to its estimated width, so the chip never overlaps it.
            length = line[k][0] + line[k][3] - start if k + 1 < len(line) else None
            cv.text(x + start, base, word, size=size, fill="muted" if style == "m" else "ink", weight=600 if style == "b" else 400, length=length)
            j = k + 1
    return len(lines) * line_h


def measure(draw: Callable[..., float], *args: object) -> float:
    """Run a drawing function on a throwaway canvas and return the height it reports."""
    return draw(Canvas("light"), *args)


# ---------------------------------------------------------------- tables


@dataclass
class Cell:
    text: str = ""
    runs: list[Run] | None = None
    align: str = "l"  # l, r or c
    mono: bool = False
    fill: str = "ink"
    weight: int = 400
    size: float = 13
    check: str = ""  # on, off or disabled draws a checkbox
    dim: bool = False


@dataclass
class Row:
    cells: list[Cell]
    kind: str = "row"  # row, group or total


CELL_PAD = 10
ROW_PAD = 8


def cell_height(cell: Cell, width: float) -> float:
    inner = width - 2 * CELL_PAD
    if cell.check:
        return 18
    if cell.runs is not None:
        return rich(Canvas("light"), 0, 0, cell.runs, inner, cell.size)
    if not cell.text:
        return 0
    lines = 1 if cell.align != "l" else len(wrap(cell.text, inner, cell.size, cell.mono, cell.weight >= 600))
    return lines * 20


def checkbox(cv: Canvas, cx: float, cy: float, state: str) -> None:
    x, y = cx - 8.5, cy - 8.5
    if state == "on":
        cv.rect(x, y, 17, 17, fill="accent", stroke="accent", r=3)
        cv.path(f"M{x + 4:.1f} {y + 9:.1f}l3.2 3.2l6-6.6", stroke="tick", sw=2)
    else:
        cv.rect(x, y, 17, 17, fill="code" if state == "disabled" else "panel", stroke="line" if state == "disabled" else "muted", r=3)


def draw_cell(cv: Canvas, cell: Cell, x: float, y: float, width: float, bold: bool) -> None:
    inner = width - 2 * CELL_PAD
    if cell.dim:
        cv.group(0.55)
    if cell.check:
        checkbox(cv, x + width / 2, y + 9, cell.check)
    elif cell.runs is not None:
        rich(cv, x + CELL_PAD, y, cell.runs, inner, cell.size)
    elif cell.text:
        weight = 600 if bold else cell.weight
        if cell.align == "l":
            for i, line in enumerate(wrap(cell.text, inner, cell.size, cell.mono, weight >= 600)):
                cv.text(x + CELL_PAD, y + i * 20 + baseline(cell.size, 20), line, size=cell.size, fill=cell.fill, weight=weight, mono=cell.mono)
        else:
            tx, anchor = (x + width - CELL_PAD, "end") if cell.align == "r" else (x + width / 2, "middle")
            cv.text(tx, y + baseline(cell.size, 20), cell.text, size=cell.size, fill=cell.fill, weight=weight, mono=cell.mono, anchor=anchor)
    if cell.dim:
        cv.end()


def table(cv: Canvas, x: float, y: float, widths: list[float], head: list[tuple[str, str]], rows: list[Row]) -> float:
    """A bordered table with a shaded header. Returns the height used."""
    total_w = sum(widths)
    heights = [30.0] + [max(cell_height(c, w) for c, w in zip(r.cells, widths, strict=False)) + 2 * ROW_PAD for r in rows]
    total_h = sum(heights)
    cv.rect(x, y, total_w, total_h, fill="panel", stroke="none", r=8)
    cv.clip(x, y, total_w, total_h, 8)
    cv.rect(x, y, total_w, heights[0], fill="code", stroke="none", r=0, sw=0)
    cy = y + heights[0]
    for r, h in zip(rows, heights[1:], strict=True):
        if r.kind != "row":
            cv.rect(x, cy, total_w, h, fill="code", stroke="none", r=0, sw=0)
        cy += h
    cv.end()
    cx = x
    for (label, align), w in zip(head, widths, strict=True):
        draw_cell(cv, Cell(label, align=align, fill="muted", weight=500, size=12), cx, y + 5, w, bold=False)
        cx += w
    cy = y + heights[0]
    for r, h in zip(rows, heights[1:], strict=True):
        cv.line(x, cy, x + total_w, cy)
        cx = x
        for cell, w in zip(r.cells, widths, strict=False):
            draw_cell(cv, cell, cx, cy + ROW_PAD, w, bold=r.kind == "total")
            cx += w
        cy += h
    cv.rect(x, y, total_w, total_h, fill="none", stroke="line", r=8)
    return total_h


# ---------------------------------------------------------------- sections


def section_head(cv: Canvas, y: float, title: str, blurb: str = "") -> float:
    cv.text(PAD, y + 19, title, size=19, weight=600)
    y += 30
    if blurb:
        y += para(cv, PAD, y, blurb, 660, fill="muted")
    return y + 16


def header(cv: Canvas, y: float) -> float:
    built = sum(1 for name, _, _ in TOOLS if name in BUILT)
    cv.text(PAD, y + 12, f"SPEC V1 · READ-ONLY · LOCAL TO YOUR MAC · {built} OF {len(TOOLS)} TOOLS BUILT", size=12, fill="muted", mono=True, spacing=1)
    cv.text(PAD, y + 50, TITLE, size=28, weight=700)
    return y + 66 + para(cv, PAD, y + 66, LEAD, 640, fill="muted")


def data_path(cv: Canvas, y: float) -> float:
    y = section_head(
        cv,
        y,
        "How the data flows",
        "Everything stays on your Mac. Claude talks to the server over stdio, the server talks to TWS over the local API socket, and TWS talks to IBKR as it already does.",
    )
    gaps = [74.0, 128.0, 84.0]
    unit = (INNER - sum(gaps)) / 4.3
    widths = [unit, unit * 1.3, unit, unit]

    def body(c: Canvas, x: float, top: float, w: float, node: tuple[str, str, str, list[str]]) -> float:
        eyebrow, title, small, mods = node
        c.text(x + 16, top + 26, eyebrow.upper(), size=12, fill="muted", mono=True, spacing=1)
        c.text(x + 16, top + 49, title, size=15, weight=600)
        end = top + 58 + para(c, x + 16, top + 58, small, w - 32, size=13, fill="muted")
        if mods:
            end += 8 + chips(c, x + 16, end + 8, mods, w - 32, size=11.5, bg="panel", stroke="line")
        return end + 14 - top

    height = max(measure(body, 0.0, 0.0, w, node) for w, node in zip(widths, NODES, strict=True))
    x = float(PAD)
    for i, (w, node) in enumerate(zip(widths, NODES, strict=True)):
        main = i == 1
        cv.card(x, y, w, height, fill="soft" if main else "panel", stroke="accent" if main else "line", sw=2 if main else 1)
        body(cv, x, y, w, node)
        x += w
        if i < len(ARROWS):
            mid, cy = x + gaps[i] / 2, y + height / 2 - 6
            cv.path(f"M{mid - 16:.1f} {cy:.1f}H{mid + 14:.1f}M{mid + 9:.1f} {cy - 5:.1f}L{mid + 15:.1f} {cy:.1f}L{mid + 9:.1f} {cy + 5:.1f}")
            cv.text(mid, cy + 20, ARROWS[i], size=11.5, fill="muted", mono=True, anchor="middle")
            x += gaps[i]
    return y + height


def instruments(cv: Canvas, y: float) -> float:
    y = section_head(
        cv,
        y,
        "Instruments it understands",
        "Type a symbol. Roots in the futures table resolve as futures with their exchange and multiplier; everything else resolves as a stock or ETF.",
    )
    gap = 12
    w = (INNER - 3 * gap) / 4

    def body(c: Canvas, x: float, top: float, item: tuple[str, str, str, list[str], list[tuple[str, str]]]) -> float:
        colour, tag, title, symbols, rows = item
        tag_w = text_width(tag, 11.5, mono=True) + 12
        c.rect(x + 16, top + 18, tag_w, 19, fill="none", stroke=colour, r=4)
        c.text(x + 22, top + 31.5, tag, size=11.5, fill=colour, weight=600, mono=True)
        c.text(x + 16, top + 62, title, size=15, weight=600)
        cy = top + 74
        cy += chips(c, x + 16, cy, symbols, w - 32) + 10
        label_w = max(text_width(label, 13) for label, _ in rows) + 10
        for label, value in rows:
            c.text(x + 16, cy + baseline(13, 20), label, size=13, fill="muted")
            cy += para(c, x + 16 + label_w, cy, value, w - 32 - label_w, size=12.5, mono=True) + 2
        return cy + 12 - top

    height = max(measure(body, 0.0, 0.0, item) for item in INSTRUMENTS)
    for i, item in enumerate(INSTRUMENTS):
        x = PAD + i * (w + gap)
        cv.card(x, y, w, height, top=item[0])
        body(cv, x, y, item)
    return y + height


def tool_index(cv: Canvas, y: float) -> float:
    y = section_head(
        cv,
        y,
        "Tool index: IBKR connector vs ours",
        "Every tool in the hosted IBKR connector, with what we plan for it on the right. A tick means it is in v1. "
        "Our tool column stays blank where we keep IBKR's name; a name appears there, in red, only where ours differs or is new.",
    )
    in_v1 = sum(1 for row in INDEX if row[2])
    ibkr = [row for row in INDEX if row[0]]
    covered = sum(1 for row in ibkr if row[2])
    summary: list[list[Run]] = [
        [("m", "In v1:"), ("b", f"{in_v1} tools")],
        [("m", "IBKR tools covered:"), ("b", f"{covered} of {len(ibkr)}")],
        [("m", "Red = our name differs from IBKR's (blank = same name)")],
    ]
    sx = float(PAD)
    for runs in summary:
        rich(cv, sx, y, runs, INNER)
        sx += sum(text_width(text, 13, bold=style == "b") for style, text in runs) + 34
    y += 30
    rows: list[Row] = []
    for theirs, ours, on, does, comment in INDEX:
        first = Cell(theirs, mono=True, size=12.5) if theirs else Cell("none", fill="muted")
        check = Cell(check=("on" if on else "off") if ours else "disabled")
        if not ours:
            name = Cell("not planned", fill="muted", mono=True, size=12.5, dim=True)
        elif ours == theirs:
            name = Cell()
        else:
            name = Cell(ours, fill="crit", weight=600, mono=True, size=12.5)
        rows.append(Row([first, check, name, Cell(does, dim=not on), Cell(comment, fill="muted", size=12.5, dim=not on)]))
    widths = [226.0, 70.0, 214.0, 300.0, 270.0]
    start = y
    y += table(
        cv,
        PAD,
        y,
        widths,
        [("IBKR connector tool", "l"), ("In v1", "c"), ("Our tool name, if different", "l"), ("What ours does", "l"), ("Comment", "l")],
        rows,
    )
    # The "new" tag sits after each new tool's name in the third column.
    heights = [max(cell_height(c, w) for c, w in zip(r.cells, widths, strict=False)) + 2 * ROW_PAD for r in rows]
    cy = start + 30
    for (theirs, ours, *_), h in zip(INDEX, heights, strict=True):
        if ours and not theirs:
            tx = PAD + widths[0] + widths[1] + CELL_PAD + text_width(ours, 12.5, mono=True) + 8
            cv.rect(tx, cy + ROW_PAD + 2, 30, 16, fill="none", stroke="accent", r=4)
            cv.text(tx + 15, cy + ROW_PAD + 13.5, "new", size=10.5, fill="accent", mono=True, anchor="middle")
        cy += h
    return y


def ten_tools(cv: Canvas, y: float) -> float:
    y = section_head(
        cv,
        y,
        "The ten tools",
        "Names follow the IBKR connector's where the two overlap, and the same get_ style where they don't. "
        "The panel shows one tool's sample output. Numbers below are made-up examples, not your account.",
    )
    list_w = 336.0
    cy = y
    for name, desc, kinds in TOOLS:
        lines = wrap(desc, list_w - 24, 12.5)
        h = 34 + len(lines) * 18 + 8
        if name == SAMPLE_TOOL:
            cv.rect(PAD, cy, list_w, h, fill="panel", stroke="accent", r=8)
        cv.text(PAD + 12, cy + 24, name, size=13.5, weight=600, mono=True)
        right = PAD + list_w - 12
        for kind in reversed(kinds):
            cv.circle(right - 4, cy + 19.5, 4, fill=kind)
            right -= 11
        state, colour = ("built", "good") if name in BUILT else ("planned", "muted")
        pill_w = text_width(state, 10.5, mono=True) + 10
        cv.rect(right - 4 - pill_w, cy + 11.5, pill_w, 16, fill="none", stroke=colour if state == "built" else "line", r=4)
        cv.text(right - 4 - pill_w / 2, cy + 23, state, size=10.5, fill=colour, weight=600, mono=True, anchor="middle")
        for i, line in enumerate(lines):
            cv.text(PAD + 12, cy + 44 + i * 18, line, size=12.5, fill="muted")
        cy += h + 4
    list_end = cy - 4

    px, pw = PAD + list_w + 16, INNER - list_w - 16

    def panel(c: Canvas, top: float) -> float:
        c.text(px + 20, top + 36, SAMPLE_TOOL, size=15, weight=600, mono=True)
        rich(c, px + 20, top + 46, [("m", "You could ask:"), ("t", f"“{SAMPLE_ASK}”")], pw - 40, size=14, line_h=22)
        end = top + 82
        end += chips(c, px + 20, end, SAMPLE_INPUTS, pw - 40, size=12, bg="panel", stroke="line", fill="muted") + 14
        c.rect(px + 20, end, 118, 19, fill="none", stroke="line", r=4, dash="3 3")
        c.text(px + 27, end + 13.5, "EXAMPLE OUTPUT", size=11, fill="muted", mono=True, spacing=0.6)
        end += 33
        rows = []
        for values in SAMPLE_ROWS:
            cells = [Cell(values[0], mono=True, size=12.5)]
            for value in values[1:]:
                colour = "good" if re.match(r"\+\d", value) else ("crit" if re.match(r"-\d", value) else "ink")
                cells.append(Cell(value, align="r", fill=colour))
            rows.append(Row(cells))
        widths = [pw - 40 - 5 * 98.0, *[98.0] * 5]
        end += table(c, px + 20, end, widths, [(label, "l" if i == 0 else "r") for i, label in enumerate(SAMPLE_COLS)], rows)
        return end + 20 - top

    height = measure(panel, 0.0)
    cv.card(px, y, pw, height)
    panel(cv, y)
    return max(list_end, y + height)


def greeks_and_locks(cv: Canvas, y: float) -> float:
    gap = 16
    w = (INNER - gap) / 2
    x2 = PAD + w + gap

    def greeks(c: Canvas, top: float) -> float:
        c.text(PAD + 20, top + 39, "Greeks, per contract and per book", size=19, weight=600)
        cy = top + 54 + para(c, PAD + 20, top + 54, GREEKS_NOTE, w - 40, size=12, fill="muted") + 12
        for symbol, meaning in GREEKS:
            c.text(PAD + 20, cy + baseline(14, 22), symbol, size=14, weight=600, mono=True)
            cy += para(c, PAD + 20 + 92, cy, meaning, w - 40 - 92, size=13.5, fill="muted") + 8
        cy += 4 + para(c, PAD + 20, cy + 4, GREEKS_FOOT, w - 40, size=12, fill="muted")
        return cy + 20 - top

    def locks(c: Canvas, top: float) -> float:
        c.text(x2 + 20, top + 39, "Three locks keep it read-only", size=19, weight=600)
        cy = top + 60
        for n, (bold, rest) in enumerate(LOCKS, start=1):
            c.circle(x2 + 32, cy + 12, 12, stroke="good")
            c.text(x2 + 32, cy + 16.5, str(n), size=12, fill="good", weight=600, mono=True, anchor="middle")
            cy += rich(c, x2 + 58, cy + 1, [("b", bold), ("m", rest)], w - 78, size=13.5, line_h=21) + 12
        cy += 4 + chips(c, x2 + 20, cy + 4, BLOCKED, w - 40, size=12, bg="none", stroke="crit", fill="crit")
        return cy + 22 - top

    height = max(measure(greeks, 0.0), measure(locks, 0.0))
    cv.card(PAD, y, w, height)
    cv.card(x2, y, w, height)
    greeks(cv, y)
    locks(cv, y)
    return y + height


def comparison(cv: Canvas, y: float) -> float:
    y = section_head(
        cv,
        y,
        "Compared with the hosted IBKR connector",
        "The IBKR connector in Claude is built by Interactive Brokers and runs on their servers. It is strongest on the account itself; "
        "ngv-tws-mcp is strongest on derivatives analytics. They overlap on quotes, positions and balances, and work well side by side.",
    )
    rows = []
    for entry in COMPARE:
        if len(entry) == 1:
            rows.append(Row([Cell(entry[0].upper(), fill="muted", mono=True, size=11.5, weight=500)], kind="group"))
        else:
            rows.append(Row([Cell(entry[0], weight=500), Cell(runs=marked(entry[1])), Cell(runs=marked(entry[2]))]))
    widths = [210.0, 435.0, 435.0]
    y += table(cv, PAD, y, widths, [("Capability", "l"), ("ngv-tws-mcp (planned)", "l"), ("IBKR connector (hosted)", "l")], rows) + 12

    gap = 12
    w = (INNER - gap) / 2

    def verdict(c: Canvas, x: float, top: float, item: tuple[str, list[str]]) -> float:
        title, points = item
        c.text(x + 20, top + 36, title, size=15, weight=600)
        cy = top + 48
        for point in points:
            c.circle(x + 26, cy + 11, 2.2, fill="ink")
            cy += para(c, x + 38, cy, point, w - 58, size=13.5) + 4
        return cy + 14 - top

    height = max(measure(verdict, 0.0, 0.0, item) for item in VERDICT)
    for i, item in enumerate(VERDICT):
        x = PAD + i * (w + gap)
        cv.card(x, y, w, height)
        verdict(cv, x, y, item)
    y += height + 14
    return y + para(cv, PAD, y, FOOTNOTE, INNER, size=12, fill="muted")


def build(theme: str) -> str:
    cv = Canvas(theme)
    y = 36.0
    for section in (header, data_path, instruments, tool_index, ten_tools, greeks_and_locks, comparison):
        y = section(cv, y) + GAP
    return cv.svg(y - GAP + 36)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for theme in THEMES:
        path = OUT_DIR / f"capability-map-{theme}.svg"
        path.write_text(build(theme), encoding="utf-8")
        print(f"wrote {path.relative_to(OUT_DIR.parents[1])} ({path.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
