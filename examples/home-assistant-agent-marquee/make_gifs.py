#!/usr/bin/env python3
"""Generate the agent marquee GIFs: agent-waiting-1, -2, and -3 (128x32).

Original pixel art from a hand-drawn 5x7 font. Each GIF runs 10 s:
the count drops in while WAITING slides in from the right, a chase-light
border runs, and the count flashes twice every 2.4 s. Needs Pillow.

    python3 make_gifs.py [outdir] [--preview]

Writes agent-waiting-N.gif; --preview adds LED-style previews
(agent-waiting-N-preview.gif and agent-waiting-N-still.png).
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

W, H = 128, 32
FRAME_MS = 100
FRAMES = 100  # 10 s: 3.5 s was too short on the real marquee

FONT = {
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": [".###.", "#...#", "....#", "..##.", "....#", "#...#", ".###."],
    "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "N": ["#...#", "##..#", "#.#.#", "#.#.#", "#..##", "#...#", "#...#"],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."],
}

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
CYAN = (0, 220, 255)
BORDER_ON = (255, 0, 200)
BORDER_OFF = (60, 0, 45)
# The count's colour rises with urgency.
COUNT_COLOUR = {1: (255, 210, 0), 2: (255, 120, 0), 3: (255, 30, 30)}


def text_width(text, scale, gap):
    return len(text) * 5 * scale + (len(text) - 1) * gap


def draw_text(img, text, x, y, scale, colour, gap):
    px = img.load()
    for ch in text:
        for r, row in enumerate(FONT[ch]):
            for c, cell in enumerate(row):
                if cell != "#":
                    continue
                for dy in range(scale):
                    for dx in range(scale):
                        xx, yy = x + c * scale + dx, y + r * scale + dy
                        if 0 <= xx < W and 0 <= yy < H:
                            px[xx, yy] = colour
        x += 5 * scale + gap


def border_cells():
    """Perimeter positions, clockwise, one LED every 2 px."""
    cells = [(x, 0) for x in range(0, W, 2)]
    cells += [(W - 1, y) for y in range(2, H, 2)]
    cells += [(x, H - 1) for x in range(W - 2, -1, -2)]
    cells += [(0, y) for y in range(H - 2, 0, -2)]
    return cells


def frame(n, count):
    label = "3+" if count >= 3 else str(count)
    img = Image.new("RGB", (W, H), BLACK)
    # Chase-light border: every 4th LED lit, stepping each frame.
    for i, (x, y) in enumerate(border_cells()):
        img.putpixel((x, y), BORDER_ON if (i - n) % 4 == 0 else BORDER_OFF)
    # Count: 3x font (21 px tall), in the left panel, dropping in.
    cw = text_width(label, 3, 3)
    cx = 4 + (40 - cw) // 2
    cy_final = (H - 21) // 2
    cy = cy_final - max(0, 5 - n) * 6
    flash = n % 24 in (12, 13, 16, 17)
    colour = WHITE if flash else COUNT_COLOUR[min(count, 3)]
    draw_text(img, label, cx, cy, 3, colour, 3)
    # Divider between the panels.
    for y in range(4, H - 4):
        if y % 2 == 0:
            img.putpixel((45, y), BORDER_OFF)
    # WAITING: 2x font (14 px tall), sliding in from the right.
    ww = text_width("WAITING", 2, 1)  # 76 px
    wx_final = 46 + (W - 2 - 46 - ww) // 2 + 1
    wx = wx_final + max(0, 6 - n) * 14
    draw_text(img, "WAITING", wx, (H - 14) // 2, 2, CYAN, 1)
    return img


def led_preview(img, pitch=8):
    """Render pixels as round LEDs, like the marquee from across a room."""
    out = Image.new("RGB", (W * pitch, H * pitch), (8, 8, 8))
    d = ImageDraw.Draw(out)
    px = img.load()
    for y in range(H):
        for x in range(W):
            r, g, b = px[x, y]
            fill = (r, g, b) if (r, g, b) != BLACK else (22, 22, 22)
            x0, y0 = x * pitch + 1, y * pitch + 1
            d.ellipse([x0, y0, x0 + pitch - 2, y0 + pitch - 2], fill=fill)
    return out


def save_gif(frames, path):
    pal = [f.quantize(colors=16, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for f in frames]
    pal[0].save(path, save_all=True, append_images=pal[1:], duration=FRAME_MS, loop=0, disposal=1, optimize=False)


def main():
    args = [a for a in sys.argv[1:] if a != "--preview"]
    preview = "--preview" in sys.argv[1:]
    out = Path(args[0] if args else ".")
    out.mkdir(parents=True, exist_ok=True)
    for count in (1, 2, 3):
        frames = [frame(n, count) for n in range(FRAMES)]
        save_gif(frames, out / f"agent-waiting-{count}.gif")
        if preview:
            save_gif([led_preview(f) for f in frames], out / f"agent-waiting-{count}-preview.gif")
            led_preview(frames[-1]).save(out / f"agent-waiting-{count}-still.png")


if __name__ == "__main__":
    main()
