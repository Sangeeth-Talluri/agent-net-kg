#!/usr/bin/env python3
"""Render docs/assets/demo.gif from REAL CLI output.

The load counts and the agent report come from running the actual
pipeline against the memory backend (same code path as the tests);
the script only types the commands and draws the terminal. No output
text is hand-written — if the demo data changes, the GIF changes.

One rendering choice: the GIF demonstrates the FalkorDB quickstart,
so the load line is formatted the way the FalkorDB CLI prints it
("into falkor"). The counts in it are the real counts from this run;
they are backend-independent because the loader counts the topology,
not the store.

Run: python scripts/make_demo_gif.py
Needs: pillow.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from agent.troubleshoot import troubleshoot
from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets" / "demo.gif"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"

WIDTH, HEIGHT = 960, 540
PAD = 28
FONT_SIZE = 19
LINE_H = 27
BG = (13, 17, 23)
PROMPT = (126, 231, 135)
COMMAND = (230, 237, 243)
OUTPUT = (201, 209, 217)
HIGHLIGHT = (126, 231, 135)
CURSOR = (230, 237, 243)
FRAME_MS = 80
TYPE_CHARS_PER_FRAME = 2
OUTPUT_FRAMES_PER_LINE = 4
PAUSE_FRAMES = 8
HOLD_FRAMES = 40


def real_output() -> tuple[str, list[str]]:
    """Run the pipeline for real; return the load line and agent lines."""
    cfg = Config(backend="memory", connectors=["demo"])
    store = MemoryStore(cfg)
    counts = load_topology(store, run_discovery(cfg))
    load_line = (
        f"loaded {counts['nodes']} nodes, "
        f"{counts['relationships']} relationships "
        f"({counts['skipped_relationships']} skipped) "
        f"into falkor from: demo"
    )
    report = troubleshoot(store, "checkout latency")
    lines = [
        f"Symptom: {report['symptom']}",
        f"Service: {report.get('service') or 'not found'}",
        *[f"  - hypothesis: {h}" for h in report["hypotheses"]],
        f"Recommended: {report['recommended_action']}",
    ]
    return load_line, lines


def wrap(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    words, lines, cur = text.split(), [], ""
    for word in words:
        if len(cur) + len(word) + 1 > max_chars and cur:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    return lines


def render(lines: list[tuple[str, str]], cursor_at: tuple[int, int] | None) -> Image.Image:
    """lines: (kind, text) where kind is prompt/command/output/highlight."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, FONT_SIZE)
    char_w = font.getbbox("M")[2]
    max_chars = (WIDTH - 2 * PAD) // char_w
    y = PAD
    for kind, text in lines:
        if kind == "command" and text.startswith("$ "):
            draw.text((PAD, y), "$ ", font=font, fill=PROMPT)
            rest = text[2:]
            for i, part in enumerate(wrap(rest, max_chars - 2)):
                draw.text((PAD + 2 * char_w, y), part, font=font, fill=COMMAND)
                y += LINE_H
            continue
        color = {"prompt": PROMPT, "command": COMMAND,
                 "output": OUTPUT, "highlight": HIGHLIGHT}[kind]
        for i, part in enumerate(wrap(text, max_chars)):
            draw.text((PAD, y), part, font=font, fill=color)
            y += LINE_H
            if y > HEIGHT - PAD:
                return img
    if cursor_at is not None:
        row, col = cursor_at
        x = PAD + col * char_w
        cy = PAD + row * LINE_H
        draw.rectangle([x, cy, x + char_w - 2, cy + FONT_SIZE + 4], fill=CURSOR)
    return img


def main() -> None:
    load_line, agent_lines = real_output()
    # The script: (kind, text, output lines that follow it).
    script = [
        ("command", "docker compose up -d falkordb", []),
        ("command", 'pip install -e ".[falkor]"', []),
        ("command", "python -m kg_builder.cli load --connectors demo",
         [("output", load_line)]),
        ("command", 'python -m agent.troubleshoot "checkout latency"',
         [("highlight" if line.startswith("Recommended") else "output", line)
          for line in agent_lines]),
    ]

    frames: list[Image.Image] = []
    shown: list[tuple[str, str]] = []

    def snapshot(cursor=None):
        frames.append(render(shown, cursor))

    for command, text, outputs in script:
        shown.append(("prompt", "$ "))
        # Type the command character by character.
        for i in range(1, len(text) + 1, TYPE_CHARS_PER_FRAME):
            shown[-1] = ("command", "$ " + text[:i])
            snapshot(cursor=(len(shown) - 1, 2 + i))
        shown[-1] = ("command", "$ " + text)
        for _ in range(PAUSE_FRAMES):
            snapshot()
        for kind, line in outputs:
            shown.append((kind, line))
            for _ in range(OUTPUT_FRAMES_PER_LINE):
                snapshot()
        for _ in range(PAUSE_FRAMES):
            snapshot()

    for i in range(HOLD_FRAMES):  # blinking cursor on the final prompt
        shown.append(("prompt", "$ "))
        snapshot(cursor=(len(shown) - 1, 2) if i % 10 < 5 else None)
        shown.pop()

    frames[0].save(OUT, save_all=True, append_images=frames[1:],
                   duration=FRAME_MS, loop=0, optimize=True)
    print(f"wrote {OUT} ({len(frames)} frames, "
          f"{len(frames) * FRAME_MS / 1000:.1f}s, {OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
