"""Draws the three charts of docs/voice-agent-latency.md from the measurements recorded in that document.

Old model: rg-gg-dev-160114fab7fb (push-to-talk Voice mode, orchestrator before the performance changes).
New model: rg-gg-dev-0dc310630c39 (Foundry voice agent, hosted engine, and all the performance changes).
All numbers were measured on 2026-12-17; see the document for how.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "img"
W = 1130
OLD, NEW = "#8a94a0", "#2f7ed8"
COLORS = {"load": "#9aa5b1", "stt": "#4f8fd6", "turn": "#e0833a", "tool": "#8c6bc2", "speech": "#4aa56b",
          "play": "#cfe8d6", "commit": "#c94f4f"}
SUBTITLE = "ILLUSTRATIVE - synthetic data. Measured 2026-12-17 on gg-dev."


def text(x, y, s, size=13, weight="normal", fill="#222", anchor="start"):
    s = s.replace("&", "&amp;").replace("<", "&lt;")
    return (f'<text x="{x}" y="{y}" font-family="Segoe UI, Arial, sans-serif" font-size="{size}" '
            f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">{s}</text>')


def frame(height, title, sub=SUBTITLE):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}">',
            f'<rect width="{W}" height="{height}" fill="#ffffff"/>', text(20, 30, title, 18, "bold"),
            text(20, 52, sub, 12, fill="#555")]


def axis(parts, x0, px, seconds, step, top, bottom):
    for s in range(0, seconds + 1, step):
        x = x0 + s * px
        parts.append(f'<line x1="{x}" y1="{top}" x2="{x}" y2="{bottom}" stroke="#e3e6ea" stroke-width="1"/>')
        parts.append(text(x, top - 6, f"{s} s", 11, fill="#777", anchor="middle"))


def legend(parts, y, items, step=170):
    for j, (kind, name) in enumerate(items):
        x = 20 + j * step
        parts.append(f'<rect x="{x}" y="{y}" width="14" height="14" rx="2" fill="{COLORS[kind]}"/>')
        parts.append(text(x + 20, y + 12, name, 11.5))


# 1. What the presenter experiences: seconds after the recording has been handed over (median of 5 runs each).
END_TO_END = [
    ("Old model: push-to-talk Voice mode", [
        (0, 1.46, "stt", ""), (1.46, 12.12, "turn", ""), (12.12, 13.41, "speech", ""), (13.41, 38.33, "play", "")],
     13.41, 38.33,
     ("speech to text 1.5 s | governed turn and the 4 s context load, about 10.7 s | first sentence spoken 1.3 s | "
      "4 sentences stream while earlier ones play")),
    ("New model: Foundry voice agent with all improvements", [
        (0, 3.5, "load", ""), (3.5, 8.71, "turn", ""), (8.71, 9.96, "speech", ""), (9.96, 32.61, "play", "")],
     9.96, 32.61,
     ("recording forwarded, end-of-speech wait and speech to text, about 3.5 s (inferred) | governed turn 4.9 s plus the engine "
      "hop | first audio 1.3 s | audio streams in 1 s pieces")),
]


def build_end_to_end() -> str:
    x0, px, lane = 40, 26, 130
    height = 130 + len(END_TO_END) * lane + 40
    parts = frame(height, "From the end of the customer's recording to the guide's voice",
                  SUBTITLE + " Same 8.7 s recording, median of 5 runs per deployment.")
    axis(parts, x0, px, 40, 5, 84, height - 90)
    for i, (title, segs, first, last, detail) in enumerate(END_TO_END):
        y0 = 100 + i * lane
        parts.append(text(20, y0 + 8, title, 14, "bold"))
        y = y0 + 22
        for start, end, kind, _ in segs:
            parts.append(f'<rect x="{x0 + start * px:.1f}" y="{y}" width="{(end - start) * px:.1f}" height="28" rx="3" '
                         f'fill="{COLORS[kind]}"/>')
        fx = x0 + first * px
        parts.append(f'<line x1="{fx:.1f}" y1="{y - 8}" x2="{fx:.1f}" y2="{y + 38}" stroke="#111" stroke-width="2"/>')
        parts.append(text(fx + 6, y + 46, f"first guide audio heard at {first:.1f} s", 12.5, "bold"))
        parts.append(text(x0 + last * px - 4, y + 20, f"done {last:.1f} s", 11, fill="#444", anchor="end"))
        parts.append(text(20, y + 70, detail, 11, fill="#444"))
    legend(parts, height - 32, [("stt", "speech to text"), ("load", "forwarding + end-of-speech wait"),
                                ("turn", "governed turn"), ("speech", "first speech out"), ("play", "rest of the speech")], 215)
    parts.append("</svg>")
    return "\n".join(parts)


# 2. One median governed turn, call by call (traced in Application Insights): (start, end, kind, label), seconds.
TURNS = [
    ("Old model, median turn 8.1 s", [
        (0, 4.28, "load", "load journey, conversation and audit history 4.3 s"),
        (4.28, 5.54, "turn", "screening 1.3 s"), (5.55, 5.69, "stt", "intent"), (5.69, 5.90, "tool", "search"),
        (6.01, 7.40, "turn", "writer call 1.4 s"), (7.53, 8.07, "commit", "audit, commit 0.5 s")]),
    ("New model, median turn 4.9 s", [
        (0, 0.26, "load", "load 0.3 s"), (0.26, 0.51, "turn", "screening 0.25 s"), (0.51, 0.64, "stt", "intent"),
        (0.65, 1.00, "tool", "search"), (1.18, 2.64, "turn", "writer call 1.5 s"),
        (2.80, 4.13, "turn", "review call 1.3 s"), (4.42, 4.92, "commit", "audit, commit 0.5 s")]),
]


def build_turns() -> str:
    x0, px, lane = 40, 130, 150
    height = 130 + len(TURNS) * lane + 70
    parts = frame(height, "One governed turn, call by call (median turn of each deployment)",
                  SUBTITLE + " From the traces in Application Insights.")
    axis(parts, x0, px, 8, 1, 84, height - 100)
    for i, (title, segs) in enumerate(TURNS):
        y0 = 100 + i * lane
        parts.append(text(20, y0 + 8, title, 14, "bold"))
        for j, (start, end, kind, label) in enumerate(segs):
            y = y0 + 20 + j * 15
            parts.append(f'<rect x="{x0 + start * px:.1f}" y="{y}" width="{max(3, (end - start) * px):.1f}" height="12" rx="2" '
                         f'fill="{COLORS[kind]}"/>')
            lx = x0 + end * px + 6
            anchor = "start"
            if lx + len(label) * 6 > W - 10:
                lx, anchor = x0 + start * px - 6, "end"
            parts.append(text(lx, y + 10, label, 11, fill="#333", anchor=anchor))
    legend(parts, height - 34, [("load", "load before the workflow"), ("turn", "screening and model calls"),
                                ("stt", "intent (decision model)"), ("tool", "lookups"), ("commit", "audit and commit")], 215)
    parts.append("</svg>")
    return "\n".join(parts)


# 3. Warm medians over 20 benchmark turns, milliseconds: (stage, old, new).
STAGES = [
    ("Whole turn in the orchestrator", 8037, 4904), ("Load journey and context", 3149, 66),
    ("Content screening", 1361, 155), ("Writer model call", 1520, 1602), ("Review model call (median of all turns)", 112, 1436),
    ("Content search", 395, 365), ("Commit", 225, 197),
]


def build_stages() -> str:
    x0, px = 300, 0.095
    height = 100 + len(STAGES) * 52 + 60
    parts = frame(height, "Governed turn by stage: old model against new model",
                  SUBTITLE + " Warm median of 20 turns per deployment; stage timers overlap, so rows do not add up.")
    for ms in range(0, 8001, 2000):
        x = x0 + ms * px
        parts.append(f'<line x1="{x}" y1="76" x2="{x}" y2="{height - 56}" stroke="#e3e6ea" stroke-width="1"/>')
        parts.append(text(x, 70, f"{ms / 1000:.0f} s", 11, fill="#777", anchor="middle"))
    for i, (name, old, new) in enumerate(STAGES):
        y = 86 + i * 52
        parts.append(text(20, y + 22, name, 13))
        for k, (value, colour) in enumerate(((old, OLD), (new, NEW))):
            parts.append(f'<rect x="{x0}" y="{y + k * 20}" width="{max(2, value * px):.1f}" height="16" rx="2" fill="{colour}"/>')
            parts.append(text(x0 + value * px + 6, y + k * 20 + 13, f"{value / 1000:.2f} s", 11.5, fill="#333"))
    for j, (name, colour) in enumerate((("old model", OLD), ("new model (voice agent, all improvements)", NEW))):
        x = 20 + j * 140
        parts.append(f'<rect x="{x}" y="{height - 34}" width="14" height="14" rx="2" fill="{colour}"/>')
        parts.append(text(x + 20, height - 22, name, 11.5))
    parts.append("</svg>")
    return "\n".join(parts)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, svg in (("voice-agent-latency.svg", build_end_to_end()), ("governed-turn-breakdown.svg", build_turns()),
                      ("governed-turn-stages.svg", build_stages())):
        (OUT / name).write_text(svg, encoding="utf-8")
        print(OUT / name)
