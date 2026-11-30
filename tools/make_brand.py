#!/usr/bin/env python3
"""Draw the integration's brand icon.

Home Assistant shows a custom integration's icon from a ``brand`` folder beside
its manifest, and HACS's validator wants one there too.  The icon is drawn
here rather than hand-drawn in a drawing program, so it can be changed and
redrawn the same way every time.

The mark is a battery with a bolt in it: the integration's whole subject is a
battery being told when to charge and when to hold.  It is flat and in one
colour, because that is what reads at thirty-two pixels, which is where it
sits in the integration's list.

    python3 tools/make_brand.py

The picture is drawn by a headless browser, because that is what the mockups
use too, and it is the same picture every time.  If the browser is not there,
the SVG is still written, and it can be opened in anything else.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BRAND = ROOT / "custom_components" / "foxess_agile" / "brand"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

#: The colour of the mark.  Home Assistant's own blue is not used - this is
#: not a core integration - and the green is for the same reason the savings
#: are green on the card: it is about energy the house keeps.  It is deep
#: enough to hold its contrast against a white dashboard.
COLOUR = "#329B52"

#: The mark itself, on a 256 by 256 canvas.  The battery is a ring with a
#: terminal on the right, and the bolt sits in the hollow of it.
BODY = """
  <rect x="26" y="62" width="172" height="132" rx="26"
        fill="none" stroke="{colour}" stroke-width="16"/>
  <rect x="198" y="104" width="22" height="48" rx="8" fill="{colour}"/>
  <path d="M140 86 L86 134 L116 134 L98 176 L158 120 L126 120 Z"
        fill="{colour}"/>
"""


def svg(size: int = 256) -> str:
    """The mark, as an SVG document."""
    body = BODY.format(colour=COLOUR)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" '
            f'height="{size}" viewBox="0 0 256 256">\n'
            f'  <title>FoxESS Agile Scheduler</title>\n'
            f"{body}</svg>\n")


def draw(svg_path: pathlib.Path, out: pathlib.Path, scale: int) -> bool:
    """Draw the picture with a headless browser, on a transparent background."""
    if not os.path.exists(CHROME):
        print("Chrome is not at " + CHROME + " - no picture was taken.")
        return False
    command = [
        CHROME,
        "--headless",
        "--disable-gpu",
        "--hide-scrollbars",
        "--default-background-color=00000000",
        f"--force-device-scale-factor={scale}",
        f"--screenshot={out}",
        "--window-size=256,256",
        f"file://{svg_path}",
    ]
    result = subprocess.run(command, capture_output=True, text=True,
                            timeout=120)
    if not out.exists():
        print(result.stderr[-2000:])
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(BRAND),
                        help="where to put the brand folder")
    args = parser.parse_args()
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    source = out / "icon.svg"
    source.write_text(svg(), encoding="utf-8")
    print(f"Wrote {source}.")

    for name, scale in (("icon.png", 1), ("icon@2x.png", 2)):
        picture = out / name
        if draw(source, picture, scale):
            print(f"Wrote {picture}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
