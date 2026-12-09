"""Draw the README capability map as two SVG files, one per GitHub theme.

Usage:
    uv run python scripts/capability_map_svg.py

Writes docs/assets/capability-map-light.svg and capability-map-dark.svg. Edit the
content tables below and re-run; do not edit the SVG files by hand.

SVG has no text layout, so widths are estimated from character counts. Keep cell
text short enough to fit its column and check the rendered file after a change.
"""

# ruff: noqa: PLR0913 — the drawing primitives take a position plus optional style arguments

import textwrap
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "assets"
WIDTH = 940
PAD = 24  # background margin around the content
GAP = 40
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#f5f6f8",
        "panel": "#ffffff",
        "ink": "#151a22",
        "muted": "#5b6573",
        "line": "#d0d6de",
        "accent": "#1f5fd1",
        "soft": "#e6eefc",
        "code": "#eef1f5",
        "fut": "#1f5fd1",
        "fop": "#7a3fc4",
        "opt": "#0f8a6a",
        "stk": "#b26a00",
        "good": "#1a8a4a",
        "crit": "#c2362b",
    },
    "dark": {
        "bg": "#0f1318",
        "panel": "#171c23",
        "ink": "#e7ebf0",
        "muted": "#98a2b1",
        "line": "#2f3742",
        "accent": "#6b9cff",
        "soft": "#1c2a44",
        "code": "#1f252e",
        "fut": "#6b9cff",
        "fop": "#b48cf0",
        "opt": "#3fc79f",
        "stk": "#e0a040",
        "good": "#4cc47e",
        "crit": "#f06a5e",
    },
}

# -- Content ------------------------------------------------------------------

# (x, width, eyebrow, title, lines, highlighted)
FLOW_NODES: list[tuple[int, int, str, str, list[str], bool]] = [
    (0, 180, "YOU ASK", "Claude", ["Claude Code or", "Claude Desktop"], False),
    (240, 220, "READ-ONLY", "ngv-tws-mcp", ["Python, ib_async, 10 tools"], True),
    (520, 180, "ALREADY RUNNING", "TWS desktop", ["Logged in, port 7497,", "Read-Only API on"], False),
    (760, 180, "YOUR ACCOUNT", "IBKR", ["Subscriptions decide", "live or delayed data"], False),
]
FLOW_ARROWS: list[tuple[int, str]] = [(180, "stdio"), (460, "socket"), (700, "as today")]
FLOW_MODULES: list[list[str]] = [["contracts", "marketdata"], ["greeks", "connection"]]

# (color key, tag, title, symbols, [(label, value)])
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
        [("Chain", "per future month"), ("Series", "quarterly · weekly · daily"), ("Greeks", "TWS model, else Black-76")],
    ),
    (
        "opt",
        "OPT",
        "Stock options",
        ["AAPL", "MSFT", "GOOGL", "SPY", "QQQ"],
        [("Routing", "SMART"), ("Multiplier", "100"), ("Greeks", "TWS model, else Black-Scholes")],
    ),
    (
        "stk",
        "STK · IND",
        "Stocks and indexes",
        ["AAPL", "MSFT", "SPY", "SPX", "VIX"],
        [("Use", "quotes, bars, positions"), ("Delta", "1 per share"), ("Index options", "later")],
    ),
]

# (tool, what it does, example question, same name as the IBKR connector)
TOOLS: list[tuple[str, str, str, bool]] = [
    ("get_connection_status", "Is TWS reachable, which account, live or delayed", "Are you connected to TWS?", False),
    ("get_account_summary", "Net liquidation, margin, excess liquidity, P&L", "How much margin am I using?", True),
    ("get_account_balances", "Cash by currency, settled cash, accrued interest", "How much cash do I have?", True),
    ("search_contracts", "Find a contract; every month for a futures root", "What CL months are listed?", True),
    ("get_price_snapshot", "Bid, ask, last and change, live or delayed", "Where is MES March trading?", True),
    ("get_price_history", "OHLCV bars, or implied-volatility history", "Daily NQ bars for the last month", True),
    ("get_account_positions", "Every position with P&L and Greeks", "Show my positions with Greeks", True),
    ("get_option_chain", "Expirations by series, strikes near the money", "Show the ES expirations for March", False),
    ("get_option_quotes", "Prices, IV and Greeks for chosen strikes", "Quote the AAPL Jan 230 calls", False),
    ("get_portfolio_risk", "Net Greeks per underlying and in total", "What is my net delta by underlying?", False),
]

GREEKS_NOTE = "TWS model Greeks first. If TWS has none (delayed data, closed market), they are computed locally from the mid price and labelled as such."
GREEKS: list[tuple[str, str]] = [
    ("Δ delta", "underlying-equivalent contracts or shares, and dollar delta"),
    ("Γ gamma", "change in position delta per 1-point move"),
    ("Θ theta", "dollars per calendar day"),
    ("ν vega", "dollars per 1 point of implied volatility"),
    ("IV", "implied volatility per option, and IV history for the underlying"),
]
GREEKS_FOOT = "Totals group by underlying, so MES futures, MES quarterlies and MES weeklies add up together."

LOCKS: list[tuple[str, str]] = [
    ('TWS "Read-Only API" setting.', "TWS itself rejects orders from API clients."),
    ("Read-only API session.", "The server connects in read-only mode."),
    ("Order methods removed in code.", "They raise an error, a test checks it, and no order tool exists."),
]
BLOCKED: list[str] = ["place order", "modify", "cancel", "what-if", "exercise"]

# A one-item tuple is a group heading. Otherwise: (capability, ours, IBKR), where a
# cell is "badge|text" and the badge is one of yes, no, partly, drafts, not listed.
COMPARISON: list[tuple[str, ...]] = [
    ("Setup",),
    ("Where it runs", "|Your machine, with TWS open and logged in", "|IBKR's servers; web, phone or desktop"),
    ("Sign-in", "|None; uses the TWS session", "|OAuth through IBKR"),
    ("Paper account", "yes|point it at port 7497", "no|reported as live accounts only"),
    ("Can you change it", "yes|your code, add tools any time", "no|tool set fixed by IBKR"),
    ("Account",),
    ("Balances and margin", "yes|", "yes|"),
    ("Positions and P&L", "yes|with Greeks per position", "yes|Greeks not documented"),
    ("Allocation breakdown", "partly|risk grouped by underlying", "yes|"),
    ("Open orders and fills", "no|not in the first version", "yes|"),
    ("Order tickets", "no|locked read-only", "drafts|you approve it before it is sent"),
    ("Market data",),
    ("Contract lookup", "yes|resolves futures roots and months", "yes|"),
    ("Quotes", "yes|labelled live or delayed", "yes|"),
    ("Historical bars", "yes|including IV history", "yes|"),
    ("Options and risk",),
    ("Option chains", "yes|futures and stock options by series", "not listed|"),
    ("Option quotes with Greeks", "yes|IV and Greeks per strike", "not listed|"),
    ("Net Greeks for the book", "yes|in contracts and dollars", "no|"),
    ("Greeks when data is delayed", "yes|computed locally", "no|"),
]
BADGE_COLORS: dict[str, str] = {"yes": "good", "partly": "stk", "drafts": "stk", "no": "muted", "not listed": "muted"}
COMPARISON_NOTE = '"Not listed" means IBKR does not document it, not that it was tested and found missing. Sources are linked below the image.'

VERDICTS: list[tuple[str, list[str]]] = [
    (
        "Use the IBKR connector for",
        ["Balances, allocation, open orders and fills", "Drafting a trade ticket to approve in TWS", "Checking the account from a phone or the web"],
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

# -- Drawing ------------------------------------------------------------------


@dataclass
class Canvas:
    """Collects SVG elements and tracks the vertical cursor."""

    theme: dict[str, str]
    y: float = 0
    parts: list[str] = field(default_factory=list)

    def rect(self, x: float, y: float, w: float, h: float, fill: str = "panel", stroke: str = "line", rx: float = 10, stroke_width: float = 1) -> None:
        fill_value = "none" if fill == "none" else self.theme[fill]
        stroke_attr = "" if stroke == "none" else f' stroke="{self.theme[stroke]}" stroke-width="{stroke_width}"'
        self.parts.append(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" fill="{fill_value}"{stroke_attr}/>')

    def text(self, x: float, y: float, value: str, size: float = 12.5, color: str = "ink", font: str = SANS, extra: str = "") -> None:
        self.parts.append(f'<text x="{x:g}" y="{y:g}" font-family="{font}" font-size="{size:g}" fill="{self.theme[color]}"{extra}>{escape(value)}</text>')

    def mono(self, x: float, y: float, value: str, size: float = 11, color: str = "ink", extra: str = "") -> None:
        self.text(x, y, value, size, color, MONO, extra)

    def bold(self, x: float, y: float, value: str, size: float = 15, color: str = "ink") -> None:
        self.text(x, y, value, size, color, SANS, ' font-weight="600"')

    def lines(self, x: float, y: float, value: str, chars: int, size: float = 12.5, color: str = "muted", leading: float = 17) -> float:
        """Wrap text at a character count and return the y below the last line."""
        for line in textwrap.wrap(value, chars):
            self.text(x, y, line, size, color)
            y += leading
        return y

    def path(self, d: str, color: str = "muted", width: float = 1.5) -> None:
        self.parts.append(f'<path d="{d}" fill="none" stroke="{self.theme[color]}" stroke-width="{width:g}" stroke-linecap="round" stroke-linejoin="round"/>')

    def chip(self, x: float, y: float, label: str, fill: str = "code", stroke: str = "none", color: str = "ink", extra: str = "") -> float:
        """Draw a small monospace label box and return its width."""
        w = len(label) * 6.7 + 12
        self.rect(x, y, w, 18, fill=fill, stroke=stroke, rx=4)
        self.mono(x + w / 2, y + 12.5, label, 10.5, color, ' text-anchor="middle"' + extra)
        return w

    def heading(self, title: str, sub: str = "") -> None:
        self.bold(0, self.y + 16, title, 18)
        self.y += 28
        if sub:
            self.y = self.lines(0, self.y + 12, sub, 140, 13) - 4
        self.y += 6


def draw_flow(c: Canvas) -> None:
    c.heading("How the data flows", "Everything stays on your machine. Nothing reaches IBKR except through TWS, as it does today.")
    top, height = c.y, 134
    for x, w, eyebrow, title, lines, main in FLOW_NODES:
        c.rect(x + 1, top, w - 2, height, fill="soft" if main else "panel", stroke="accent" if main else "line", stroke_width=2 if main else 1)
        c.mono(x + 16, top + 26, eyebrow, 10.5, "muted", ' letter-spacing="0.8"')
        c.bold(x + 16, top + 50, title, 16)
        for i, line in enumerate(lines):
            c.text(x + 16, top + 71 + i * 16, line, 12.5, "muted")
        if main:
            for row_index, row in enumerate(FLOW_MODULES):
                cx = x + 16
                for label in row:
                    cx += c.chip(cx, top + 82 + row_index * 23, label, fill="panel", stroke="line") + 6
    mid = top + height / 2
    for x, label in FLOW_ARROWS:
        c.path(f"M{x + 10} {mid}H{x + 48}M{x + 42} {mid - 5}L{x + 49} {mid}L{x + 42} {mid + 5}")
        c.mono(x + 30, mid + 20, label, 10.5, "muted", ' text-anchor="middle"')
    c.y = top + height + GAP


def draw_instrument(c: Canvas, x: float, top: float, w: float, h: float, item: tuple[str, str, str, list[str], list[tuple[str, str]]]) -> None:
    color, tag, title, symbols, facts = item
    c.rect(x, top, w, h)
    c.rect(x + 1, top + 1, w - 2, 3, fill=color, stroke="none", rx=1.5)
    c.chip(x + 14, top + 16, tag, fill="none", stroke=color, color=color, extra=' font-weight="600"')
    c.bold(x + 14, top + 58, title)
    cx, cy = x + 14, top + 70
    for symbol in symbols:
        chip_width = len(symbol) * 6.7 + 12
        if cx + chip_width > x + w - 12:
            cx, cy = x + 14, cy + 23
        cx += c.chip(cx, cy, symbol) + 4
    fy = top + 134
    for label, value in facts:
        c.text(x + 14, fy, label, 11.5, "muted")
        c.mono(x + 14, fy + 15, value, 10.5)
        fy += 37


def draw_instruments(c: Canvas) -> None:
    c.heading("Instruments it understands", "Name a symbol. A known futures root resolves as a future; anything else resolves as a stock or ETF.")
    w, h = 226, 240
    for i, item in enumerate(INSTRUMENTS):
        draw_instrument(c, i * (w + 12), c.y, w, h, item)
    c.y += h + GAP


def draw_table_frame(c: Canvas, top: float, height: float, headers: list[tuple[float, str]]) -> None:
    c.rect(0.5, top, WIDTH - 1, height)
    c.parts.append(f'<path d="M1 {top + 28}V{top + 10}a9 9 0 0 1 9 -9H{WIDTH - 10}a9 9 0 0 1 9 9V{top + 28}Z" fill="{c.theme["code"]}"/>')
    for x, label in headers:
        c.text(x, top + 19, label, 11.5, "muted", SANS, ' font-weight="500"')


def draw_tools(c: Canvas) -> None:
    c.heading("The ten tools", "All read-only. A tick means the tool has the same name as one in Interactive Brokers' own hosted connector for Claude.")
    top, row = c.y, 30
    draw_table_frame(c, top, 28 + row * len(TOOLS), [(16, "Tool"), (212, "What it returns"), (540, "You could ask"), (832, "IBKR's name")])
    for i, (name, does, ask, same) in enumerate(TOOLS):
        y = top + 28 + i * row
        c.path(f"M1 {y}H{WIDTH - 1}", "line", 1)
        c.mono(16, y + 19, name, 11.5, "ink", ' font-weight="600"')
        c.text(212, y + 19, does, 12.5)
        c.text(540, y + 19, f"“{ask}”", 12.5, "muted")
        if same:
            c.path(f"M862 {y + 15}l4 4l8 -9", "good", 2)
    c.y = top + 28 + row * len(TOOLS) + GAP


def draw_greeks(c: Canvas, x: float, top: float) -> float:
    c.bold(x + 20, top + 32, "Greeks, per contract and per book", 16)
    y = c.lines(x + 20, top + 56, GREEKS_NOTE, 70, 12) + 8
    for symbol, meaning in GREEKS:
        c.mono(x + 20, y, symbol, 12.5, "ink", ' font-weight="600"')
        y = c.lines(x + 104, y, meaning, 54, 12.5) + 6
    return c.lines(x + 20, y + 6, GREEKS_FOOT, 70, 12)


def draw_locks(c: Canvas, x: float, top: float) -> float:
    c.bold(x + 20, top + 32, "Three locks keep it read-only", 16)
    y = top + 62
    for number, (title, detail) in enumerate(LOCKS, start=1):
        c.parts.append(f'<circle cx="{x + 32}" cy="{y - 4}" r="11" fill="none" stroke="{c.theme["good"]}" stroke-width="1.5"/>')
        c.mono(x + 32, y, str(number), 11.5, "good", ' text-anchor="middle" font-weight="600"')
        c.bold(x + 56, y, title, 13)
        y = c.lines(x + 56, y + 18, detail, 58, 12.5) + 12
    cx = x + 20
    for label in BLOCKED:
        cx += c.chip(cx, y, label, fill="none", stroke="crit", color="crit", extra=' text-decoration="line-through"') + 6
    return y + 18 + 14


def draw_risk_and_locks(c: Canvas) -> None:
    w, top = 464, c.y
    frame_at = len(c.parts)
    bottom = max(draw_greeks(c, 0, top), draw_locks(c, w + 12, top)) + 4
    frames = Canvas(c.theme)
    frames.rect(0.5, top, w - 1, bottom - top)
    frames.rect(w + 12.5, top, w - 1, bottom - top)
    c.parts[frame_at:frame_at] = frames.parts
    c.y = bottom + GAP


def draw_cell(c: Canvas, x: float, y: float, cell: str) -> None:
    badge, _, detail = cell.partition("|")
    if badge:
        color = BADGE_COLORS[badge]
        x += c.chip(x, y - 13, badge, fill="none", stroke="line" if color == "muted" else color, color=color, extra=' font-weight="600"') + 8
    c.text(x, y, detail, 12.5)


def draw_comparison(c: Canvas) -> None:
    c.heading(
        "Compared with the hosted IBKR connector",
        "Interactive Brokers publishes its own connector for Claude, which runs on IBKR's servers. The two overlap on quotes, positions and balances, and work side by side.",
    )
    top = c.y
    heights = [24 if len(row) == 1 else 29 for row in COMPARISON]
    draw_table_frame(c, top, 28 + sum(heights), [(16, "Capability"), (236, "ngv-tws-mcp"), (590, "IBKR connector (hosted)")])
    y = top + 28
    for row, height in zip(COMPARISON, heights, strict=True):
        c.path(f"M1 {y}H{WIDTH - 1}", "line", 1)
        if len(row) == 1:
            c.rect(1, y + 0.5, WIDTH - 2, height - 1, fill="code", stroke="none", rx=0)
            c.mono(16, y + 16, row[0].upper(), 10.5, "muted", ' letter-spacing="0.6"')
        else:
            c.text(16, y + 19, row[0], 12.5, "ink", SANS, ' font-weight="500"')
            draw_cell(c, 236, y + 19, row[1])
            draw_cell(c, 590, y + 19, row[2])
        y += height
    c.y = c.lines(0, y + 20, COMPARISON_NOTE, 160, 11.5) + 12


def draw_verdicts(c: Canvas) -> None:
    w, h, top = 464, 118, c.y
    for i, (title, items) in enumerate(VERDICTS):
        x = i * (w + 12)
        c.rect(x + 0.5, top, w - 1, h)
        c.bold(x + 20, top + 30, title, 14)
        for j, item in enumerate(items):
            c.parts.append(f'<circle cx="{x + 25}" cy="{top + 52 + j * 21}" r="2" fill="{c.theme["muted"]}"/>')
            c.text(x + 36, top + 56 + j * 21, item, 12.5)
    c.y = top + h


def build(theme: dict[str, str]) -> str:
    c = Canvas(theme, y=2)
    for section in (draw_flow, draw_instruments, draw_tools, draw_risk_and_locks, draw_comparison, draw_verdicts):
        section(c)
    height = round(c.y + 4)
    full_width, full_height = WIDTH + 2 * PAD, height + 2 * PAD
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full_width} {full_height}" width="{full_width}" height="{full_height}" role="img" aria-labelledby="t d">',
        '<title id="t">ngv-tws-mcp capability map</title>',
        '<desc id="d">How data flows from Claude through the ngv-tws-mcp server to TWS and IBKR, the instruments it understands, '
        "its ten read-only tools, how Greeks are reported, the three locks that keep it read-only, and a comparison with the hosted IBKR connector.</desc>",
    ]
    # Each file paints its own background, so it stays readable wherever it is shown,
    # including viewers that ignore the README's light/dark switch.
    head.append(f'<rect width="{full_width}" height="{full_height}" rx="12" fill="{theme["bg"]}"/>')
    return "\n".join([*head, f'<g transform="translate({PAD} {PAD})">', *c.parts, "</g>", "</svg>"]) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, theme in THEMES.items():
        path = OUT_DIR / f"capability-map-{name}.svg"
        path.write_text(build(theme))
        print(f"wrote {path.relative_to(OUT_DIR.parents[1])}")


if __name__ == "__main__":
    main()
