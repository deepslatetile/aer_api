import io
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).parent
FONT_MONO = BASE / "static" / "fonts" / "UbuntuMono-Regular.ttf"
FONT_MONO_BOLD = BASE / "static" / "fonts" / "UbuntuMono-Bold.ttf"
LOGO = BASE / "static" / "logo.png"

BG = "#0B1F3A"
ACCENT = "#96C2FF"
GREEN = "#34D399"
SEP = "#1F2A3E"
WHITE = "#FFFFFF"
MUTED = "#7F8FA4"

WIDTH = 1200
ROW_H = 120
HEADER_H = 96
PAD_X = 28


def _font(path, size):
    try:
        return ImageFont.truetype(str(path), size)
    except Exception:
        return ImageFont.load_default()


def _fmt_time(ts):
    if not ts:
        return "--.-- --:--"
    try:
        d = datetime.fromtimestamp(int(ts), tz=timezone.utc)
        return d.strftime("%d.%m %H:%M")
    except Exception:
        return "--.-- --:--"


def _route(f):
    dep = f.get("departure") or "?"
    arr = f.get("arrival") or "?"
    if (f.get("route_type") or "ptfs") == "ptfs":
        pd = f.get("ptfs_departure") or ""
        pa = f.get("ptfs_arrival") or ""
        if pd:
            dep = f"{dep} ({pd})"
        if pa:
            arr = f"{arr} ({pa})"
    return f"{dep} \u2192 {arr}"


def _parse_color(c, default=WHITE):
    if not c:
        return default
    c = c.strip()
    if not c.startswith("#"):
        c = "#" + c
    if len(c) == 7:
        try:
            int(c[1:], 16)
            return c
        except Exception:
            pass
    return default


def render_board(flights):
    n = len(flights)
    body_h = ROW_H * max(n, 1)
    height = HEADER_H + body_h + 16

    img = Image.new("RGB", (WIDTH, height), BG)
    d = ImageDraw.Draw(img)

    f_header = _font(FONT_MONO_BOLD, 44)
    f_main = _font(FONT_MONO, 26)
    f_link = _font(FONT_MONO, 18)

    x = PAD_X
    if LOGO.exists():
        try:
            logo = Image.open(LOGO).convert("RGBA")
            lh = 56
            lw = int(logo.width * lh / logo.height)
            logo = logo.resize((lw, lh))
            img.paste(logo, (x, (HEADER_H - lh) // 2), logo)
            x += lw + 18
        except Exception:
            pass
    d.text((x, (HEADER_H - 44) // 2), "AER", font=f_header, fill=ACCENT)
    d.line([(0, HEADER_H), (WIDTH, HEADER_H)], fill=SEP, width=2)

    y = HEADER_H
    if n == 0:
        d.text((PAD_X, y + 40), "No flights scheduled", font=f_main, fill=MUTED)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    for f in flights:
        line_color = _parse_color(f.get("line_color"), WHITE)

        num = (f.get("flight_number") or "N/A").upper()
        route = _route(f)
        t = _fmt_time(f.get("departure_time"))
        status = f.get("status") or "Scheduled"

        cx = PAD_X
        d.text((cx, y + 22), num, font=f_main, fill=line_color)
        cx += 190
        d.text((cx, y + 22), route, font=f_main, fill=line_color)
        d.text((WIDTH - PAD_X - 330, y + 22), t, font=f_main, fill=line_color)
        d.text((WIDTH - PAD_X - 150, y + 22), status, font=f_main, fill=line_color)

        website = (f.get("website") or "").strip()
        if website:
            d.text((PAD_X, y + 72), website, font=f_link, fill=ACCENT)

        d.line([(0, y + ROW_H - 1), (WIDTH, y + ROW_H - 1)], fill=SEP, width=1)
        y += ROW_H

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()