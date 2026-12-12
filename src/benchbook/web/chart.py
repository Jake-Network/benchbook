"""The results chart as inline SVG: drawn on the server, so the viewer and the offline HTML report show the same picture
without a script. Every kind of point has its own shape and a text legend, not only a colour."""
from __future__ import annotations

from datetime import datetime
from html import escape
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..core.results import Chart

W, H = 900, 260
PAD_L, PAD_R, PAD_T, PAD_B = 56, 16, 14, 30


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if hi == lo:
        return [lo]
    step = (hi - lo) / n
    return [lo + i * step for i in range(n + 1)]


def svg(chart: Chart | None, direction: str | None, metric: str | None) -> str:
    """The chart, or an empty string when there is nothing to draw."""
    if chart is None or not chart.runs:
        return ""
    maximize = direction != "min"
    values = [p.value for p in chart.runs] + [m.value for m in chart.verified] + [m.value for m in chart.judged]
    times = [p.t for p in chart.runs] + [m.t for m in chart.verified] + [m.t for m in chart.judged]
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.08 or abs(hi) * 0.05 or 1.0
    lo, hi = lo - pad, hi + pad
    t0, t1 = min(times).timestamp(), max(times).timestamp()
    span = (t1 - t0) or 1.0

    def x(t: datetime) -> float:
        return PAD_L + (t.timestamp() - t0) / span * (W - PAD_L - PAD_R)

    def y(v: float) -> float:
        return PAD_T + (hi - v) / (hi - lo) * (H - PAD_T - PAD_B)

    out = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" xmlns="http://www.w3.org/2000/svg" '
           f'aria-label="{escape(metric or "value")} of each run, the verified improvements and the refused ones">']
    for v in _ticks(lo + pad, hi - pad):
        out.append(f'<line x1="{PAD_L}" x2="{W - PAD_R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#eee"/>'
                   f'<text x="{PAD_L - 6}" y="{y(v) + 4:.1f}" text-anchor="end" font-size="11" fill="#666">'
                   f'{v:.4g}</text>')
    for t, anchor in ((min(times), "start"), (max(times), "end")):
        out.append(f'<text x="{x(t):.1f}" y="{H - 8}" text-anchor="{anchor}" font-size="11" fill="#666">'
                   f'{t.strftime("%Y-%m-%d %H:%M")}</text>')
    for p in chart.runs:  # hollow circles
        out.append(f'<circle cx="{x(p.t):.1f}" cy="{y(p.value):.1f}" r="3.5" fill="#fff" stroke="#5b7fd6" '
                   f'stroke-width="1.4"><title>run {escape(p.id)}: {p.value:.6g}</title></circle>')
    if chart.verified:  # the best verified mean so far, from each decision on: a solid step line with diamonds
        best: float | None = None
        pts: list[tuple[float, float]] = []
        for m in chart.verified:
            if best is None or (m.value > best if maximize else m.value < best):
                if pts:
                    pts.append((x(m.t), pts[-1][1]))
                best = m.value
                pts.append((x(m.t), y(best)))
        pts.append((x(max(times)), pts[-1][1]))
        out.append('<polyline fill="none" stroke="#1a7f37" stroke-width="2" points="'
                   + " ".join(f"{a:.1f},{b:.1f}" for a, b in pts) + '"/>')
        for m in chart.verified:
            cx, cy = x(m.t), y(m.value)
            out.append(f'<path d="M{cx:.1f},{cy - 6:.1f} L{cx + 6:.1f},{cy:.1f} L{cx:.1f},{cy + 6:.1f} '
                       f'L{cx - 6:.1f},{cy:.1f} Z" fill="#1a7f37"><title>verified {escape(m.claim)}: evidence mean '
                       f'{m.value:.6g}</title></path>')
    for m in chart.judged:  # crosses
        cx, cy = x(m.t), y(m.value)
        out.append(f'<path d="M{cx - 5:.1f},{cy - 5:.1f} L{cx + 5:.1f},{cy + 5:.1f} M{cx - 5:.1f},{cy + 5:.1f} '
                   f'L{cx + 5:.1f},{cy - 5:.1f}" stroke="#c33" stroke-width="2.2"><title>{escape(m.status)} '
                   f'{escape(m.claim)}: evidence mean {m.value:.6g}</title></path>')
    out.append("</svg>")
    return "".join(out)


LEGEND = ("○ one run · ◆ and line: verified improvement (evidence mean), drawn from the time it was decided · "
          "✕ refused or refuted claim (evidence mean)")
