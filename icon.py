"""Draws AppLock's blue padlock icon (used for windows, the tray and the .exe)."""
from PIL import Image, ImageDraw

_BLUE = (37, 99, 235, 255)
_WHITE = (255, 255, 255, 255)


def _draw():
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Shackle: a half circle with two short legs.
    d.arc((68, 20, 188, 140), start=180, end=360, fill=_BLUE, width=26)
    d.line((81, 78, 81, 125), fill=_BLUE, width=26)
    d.line((175, 78, 175, 125), fill=_BLUE, width=26)
    # Body with a keyhole.
    d.rounded_rectangle((40, 110, 216, 236), radius=28, fill=_BLUE)
    d.ellipse((110, 142, 146, 178), fill=_WHITE)
    d.rounded_rectangle((120, 165, 136, 208), radius=6, fill=_WHITE)
    return img


def make_icon(size=64):
    return _draw().resize((size, size), Image.LANCZOS)


def make_badge(size=24):
    """A small padlock on a white circle, shown on the corner of locked apps' icons."""
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 252, 252), fill=_WHITE, outline=(203, 213, 225, 255), width=10)
    lock = _draw().resize((150, 150), Image.LANCZOS)
    img.alpha_composite(lock, (53, 48))
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path):
    _draw().save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
