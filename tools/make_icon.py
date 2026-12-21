"""Генерирует assets/icon.png и assets/icon.ico (пульс на скруглённом квадрате)."""
import os

from PIL import Image, ImageDraw

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")
os.makedirs(ROOT, exist_ok=True)


def draw(size):
    k = 4  # суперсэмплинг для сглаживания
    S = size * k
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # вертикальный градиент
    top, bot = (124, 140, 255), (92, 104, 230)
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        gd.line([(0, y), (S, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.24), fill=255)
    img.paste(grad, (0, 0), mask)
    pts = [(0.16, 0.53), (0.34, 0.53), (0.42, 0.29), (0.55, 0.74), (0.65, 0.40), (0.72, 0.53), (0.84, 0.53)]
    d.line([(x * S, y * S) for x, y in pts], fill=(255, 255, 255, 255), width=int(S * 0.075), joint="curve")
    r = S * 0.0375
    for x, y in (pts[0], pts[-1]):
        d.ellipse([x * S - r, y * S - r, x * S + r, y * S + r], fill=(255, 255, 255, 255))
    return img.resize((size, size), Image.LANCZOS)


big = draw(256)
big.save(os.path.join(ROOT, "icon.png"))
draw(64).save(os.path.join(ROOT, "icon64.png"))
big.save(os.path.join(ROOT, "icon.ico"), sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48),
                                                (64, 64), (128, 128), (256, 256)])
print("ok")
