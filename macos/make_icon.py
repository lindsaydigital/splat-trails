"""Draws macos/AppIcon.icns: three overlapping splats fading back in time, the same mark as the web app.
Needs Pillow and macOS's iconutil. The result is committed, so the app build doesn't need this."""
import subprocess, tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

S = 1024
HERE = Path(__file__).parent


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    m = 100                                                        # Apple's grid: 824 px body inside 1024
    body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((m, m + 14, S - m, S - m + 14), radius=185, fill=90)
    img.paste((0, 0, 0, 255), (0, 0), shadow.filter(ImageFilter.GaussianBlur(18)))
    grad = Image.linear_gradient("L").resize((S, S)).point(lambda v: v)
    top, bottom = (248, 248, 255), (226, 229, 250)
    bg = Image.merge("RGB", [grad.point(lambda v, a=a, b=b: a + (b - a) * v / 255) for a, b in zip(top, bottom)])
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((m, m, S - m, S - m), radius=185, fill=255)
    body.paste(bg, (0, 0), mask)
    img = Image.alpha_composite(img, body)
    r = 150
    for (cx, cy, a) in [(650, 395, 0.22), (512, 512, 0.52), (374, 629, 1.0)]:     # oldest to newest
        alpha = Image.new("L", (S, S), 0)
        ImageDraw.Draw(alpha).ellipse((cx - r, cy - r, cx + r, cy + r), fill=int(255 * a))
        dot = Image.new("RGBA", (S, S), (58, 79, 214, 255))
        dot.putalpha(alpha.filter(ImageFilter.GaussianBlur(5)))
        img = Image.alpha_composite(img, dot)
    return img


if __name__ == "__main__":
    icon = draw()
    icon.save(HERE / "AppIcon.png")
    with tempfile.TemporaryDirectory() as t:
        d = Path(t) / "AppIcon.iconset"
        d.mkdir()
        for size in (16, 32, 128, 256, 512):
            icon.resize((size, size), Image.LANCZOS).save(d / f"icon_{size}x{size}.png")
            icon.resize((size * 2, size * 2), Image.LANCZOS).save(d / f"icon_{size}x{size}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(d), "-o", str(HERE / "AppIcon.icns")], check=True)
    print("wrote", HERE / "AppIcon.icns")
