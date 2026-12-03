# -*- coding: utf-8 -*-
"""Generate the Windows application icon without external design assets."""
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
OUT = ROOT / "AutoSegment.ico"


def main():
    size = 256
    image = Image.new("RGBA", (size, size), (37, 99, 235, 255))
    draw = ImageDraw.Draw(image)

    # White rounded CT section.
    draw.rounded_rectangle((35, 35, 221, 221), radius=72, outline="white", width=13)
    draw.ellipse((82, 92, 174, 174), fill=(226, 244, 255, 255))
    draw.ellipse((105, 112, 151, 154), fill=(37, 99, 235, 255))
    draw.rectangle((121, 48, 135, 86), fill="white")
    draw.rectangle((170, 121, 208, 135), fill="white")
    draw.rectangle((121, 170, 135, 208), fill="white")
    draw.rectangle((48, 121, 86, 135), fill="white")

    image.save(
        OUT,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(OUT)


if __name__ == "__main__":
    main()
