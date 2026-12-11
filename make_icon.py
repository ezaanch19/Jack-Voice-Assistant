"""Draws Jack's app icon (assets/jack.ico). Run once before building the .exe."""
import os

from PIL import Image, ImageDraw


def draw(size=256):
    s = size / 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    # circular gradient background (blue -> teal)
    bg = Image.new("RGBA", (size, size))
    d = ImageDraw.Draw(bg)
    for y in range(size):
        t = y / size
        d.line([(0, y), (size, y)], fill=(int(37 + (20 - 37) * t), int(99 + (184 - 99) * t), int(235 + (166 - 235) * t), 255))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([4 * s, 4 * s, 252 * s, 252 * s], fill=255)
    img.paste(bg, (0, 0), mask)

    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    w = max(2, int(14 * s))
    # microphone capsule
    d.rounded_rectangle([98 * s, 52 * s, 158 * s, 148 * s], radius=30 * s, fill=white)
    # holder arc + stand
    d.arc([74 * s, 92 * s, 182 * s, 178 * s], start=0, end=180, fill=white, width=w)
    d.line([128 * s, 178 * s, 128 * s, 206 * s], fill=white, width=w)
    d.line([98 * s, 206 * s, 158 * s, 206 * s], fill=white, width=w)
    return img


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    os.makedirs(os.path.join(here, "assets"), exist_ok=True)
    big = draw(256)
    path = os.path.join(here, "assets", "jack.ico")
    big.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(os.path.join(here, "assets", "jack.png"))
    print("Saved", path)


if __name__ == "__main__":
    main()
