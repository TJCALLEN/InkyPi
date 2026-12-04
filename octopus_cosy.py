"""
Octopus Cosy day timeline for InkyPi.

Draws today's half-hourly unit rates as a bar chart, with a strip underneath
showing each price period (Cosy / Standard / Peak), a "now" marker and a
summary of the current rate and the next change.

Rates come from the public Octopus Energy API (no API key needed for tariff
prices). Copy this folder to InkyPi's src/plugins/ and restart InkyPi.
"""

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

from plugins.base_plugin.base_plugin import BasePlugin

try:
    from utils.app_utils import get_font
except Exception:  # pragma: no cover - only used outside InkyPi
    get_font = None

logger = logging.getLogger(__name__)

API = "https://api.octopus.energy/v1/products/{product}/electricity-tariffs/{tariff}/{kind}/"

DEFAULT_PRODUCT = "COSY-FIX-12M-26-10-30"
DEFAULT_TARIFF = "E-1R-COSY-FIX-12M-26-10-30-L"

# Colours matched to the Octopus Today card the user likes.
# (On a Spectra 6 panel these are mixed from its six inks by dithering.)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GREEN = (130, 232, 140)   # #82E88C
ORANGE = (255, 152, 39)   # #FF9827
RED = (255, 88, 67)       # #FF5843
BAND_COLOURS = {"Cosy": GREEN, "Standard": ORANGE, "Peak": RED}

# Rates only change when Octopus changes the tariff, so one fetch per day is plenty.
_cache = {}


# --------------------------------------------------------------------------- data

def _get_all(url, params):
    results = []
    while url:
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        results.extend(data.get("results", []))
        url, params = data.get("next"), None
    return results


def _parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


def fetch_day(product, tariff, day_start_local, day_end_local):
    """Return (slots, standing_charge). slots = [(start_local, end_local, pence)]."""
    utc_from = day_start_local.astimezone(timezone.utc)
    utc_to = day_end_local.astimezone(timezone.utc)
    params = {
        "period_from": utc_from.strftime("%Y-%m-%dT%H:%MZ"),
        "period_to": utc_to.strftime("%Y-%m-%dT%H:%MZ"),
        "page_size": 1500,
    }
    rates = _get_all(API.format(product=product, tariff=tariff, kind="standard-unit-rates"), params)
    rates = [r for r in rates if r.get("payment_method") in (None, "DIRECT_DEBIT")]
    if not rates:
        raise RuntimeError("Octopus returned no rates - check the product/tariff code.")

    standing = None
    try:
        sc = _get_all(API.format(product=product, tariff=tariff, kind="standing-charges"), params)
        sc = [s for s in sc if s.get("payment_method") in (None, "DIRECT_DEBIT")]
        if sc:
            standing = sc[0]["value_inc_vat"]
    except Exception as e:
        logger.warning("Standing charge lookup failed: %s", e)

    periods = [(_parse(r["valid_from"]), _parse(r["valid_to"]), r["value_inc_vat"]) for r in rates]

    # Walk the day in 30-minute steps (UTC, so clock-change days get 46/50 slots).
    slots, t = [], utc_from
    tz = day_start_local.tzinfo
    while t < utc_to:
        price = None
        for start, end, value in periods:
            if start <= t and (end is None or t < end):
                price = value
                break
        slots.append((t.astimezone(tz), (t + timedelta(minutes=30)).astimezone(tz), price))
        t += timedelta(minutes=30)
    if all(p is None for _, _, p in slots):
        raise RuntimeError("No Octopus rates cover today.")
    return slots, standing


def band_for(price, prices):
    levels = sorted({round(p, 2) for p in prices if p is not None})
    if price is None or len(levels) < 2:
        return "Standard"
    p = round(price, 2)
    if p == levels[0]:
        return "Cosy"
    if p == levels[-1] and len(levels) > 2:
        return "Peak"
    return "Standard"


def merge_periods(slots, prices):
    out = []
    for start, end, price in slots:
        if out and out[-1][2] == price:
            out[-1][1] = end
        else:
            out.append([start, end, price])
    return [(s, e, p, band_for(p, prices)) for s, e, p in out]


# ------------------------------------------------------------------------ drawing

def _font(size, bold=False, font_path=None):
    size = max(8, int(size))
    if get_font is not None:
        f = get_font("Jost", size, "bold" if bold else "normal")
        if f is not None:
            return f
    if font_path:
        return ImageFont.truetype(font_path, size)
    return ImageFont.load_default()


def _hatch(draw, box, colour, step):
    x0, y0, x1, y1 = box
    for k in range(int(x0 - (y1 - y0)), int(x1), step):
        a = (max(x0, k), y1 - max(0, max(x0, k) - k))
        b = (min(x1, k + (y1 - y0)), y1 - (min(x1, k + (y1 - y0)) - k))
        if a[0] <= b[0]:
            draw.line([a, b], fill=colour, width=1)


def _fmt_p(p):
    return f"{p:.2f}p"


def _hhmm(dt):
    return dt.strftime("%H:%M")


def draw_timeline(slots, standing, now, size, mono=False, dim_past=True,
                  title="Cosy Octopus", font_path=None):
    W, H = size
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    s = min(W / 800, H / 480) if W >= H else min(W / 600, H / 480)  # scale from an 800x480 design
    m = int(16 * s)

    prices = [p for _, _, p in slots if p is not None]
    periods = merge_periods(slots, prices)
    day_start, day_end = slots[0][0], slots[-1][1]
    span = (day_end - day_start).total_seconds()

    def fill_for(band):
        if mono:
            return {"Cosy": WHITE, "Standard": WHITE, "Peak": BLACK}[band]
        return BAND_COLOURS[band]

    def paint(box, band, past=False):
        x0, y0, x1, y1 = box
        if past and dim_past and not mono:
            # coloured outline with a thin black edge, so pale yellow still shows on e-ink
            d.rectangle(box, fill=WHITE, outline=BLACK, width=1)
            w = max(1, int(2 * s))
            d.rectangle((x0 + 1, y0 + 1, x1 - 1, y1 - 1), outline=fill_for(band), width=w)
            return
        d.rectangle(box, fill=fill_for(band))
        if mono and band == "Standard":
            _hatch(d, box, BLACK, max(3, int(5 * s)))
        if mono or band == "Cosy":
            d.rectangle(box, outline=BLACK, width=1)

    f_title = _font(26 * s, True, font_path)
    f_big = _font(34 * s, True, font_path)
    f_med = _font(17 * s, False, font_path)
    f_medb = _font(17 * s, True, font_path)
    f_small = _font(14 * s, False, font_path)
    f_smallb = _font(14 * s, True, font_path)

    # ---- header
    d.text((m, m), title, font=f_title, fill=BLACK)
    d.text((m, m + 32 * s), now.strftime("%A %-d %B"), font=f_med, fill=BLACK)

    current = next((p for p in periods if p[0] <= now < p[1]), None)
    if current:
        cs, ce, cp, cb = current
        right = W - m
        txt = _fmt_p(cp)
        tw = d.textlength(txt, font=f_big)
        d.text((right - tw, m - 4 * s), txt, font=f_big, fill=BLACK)
        sub = f"Now: {cb} until {_hhmm(ce) if ce < day_end else '00:00'}"
        sw = d.textlength(sub, font=f_med)
        d.text((right - sw, m + 38 * s), sub, font=f_med, fill=BLACK)
        # colour chip beside the price
        chip = (right - tw - 26 * s, m + 8 * s, right - tw - 10 * s, m + 24 * s)
        paint(chip, cb)

    # ---- layout
    header_h = int(74 * s)
    axis_w = int(40 * s)
    # footer content is worked out first so it can wrap onto two lines on narrow screens
    legend = []
    for _, _, pp, pb in periods:
        if pb not in [b for b, _ in legend]:
            legend.append((pb, pp))
    legend.sort(key=lambda bp: bp[1] or 0)
    legend_w = sum(19 * s + d.textlength(f"{b} {_fmt_p(p)}", font=f_small) + 16 * s for b, p in legend)
    right_bits = []
    nxt = next((p for p in periods if p[3] == "Cosy" and p[0] > now), None)
    if current and current[3] == "Cosy":
        right_bits.append(f"Cheap now until {_hhmm(current[1]) if current[1] < day_end else '00:00'}")
    elif nxt:
        right_bits.append(f"Next cheap {nxt[0].strftime('%H:%M')}")
    if standing is not None:
        right_bits.append(f"Standing {standing:.2f}p/day")
    rtxt = "  ·  ".join(right_bits)
    two_lines = legend_w + d.textlength(rtxt, font=f_small) > W - 2 * m
    footer_h = int((52 if two_lines else 30) * s)
    strip_h = int(44 * s)
    xlab_h = int(22 * s)
    cx0, cx1 = m + axis_w, W - m
    cy0 = m + header_h
    cy1 = H - m - footer_h - strip_h - xlab_h - int(6 * s)

    def x_at(t):
        return cx0 + (cx1 - cx0) * (t - day_start).total_seconds() / span

    # y scale: round max price up to a multiple of 10p
    top = max(10, int(-(-max(prices) // 10) * 10))
    def y_at(p):
        return cy1 - (cy1 - cy0) * p / top

    for v in range(0, top + 1, 10):
        y = y_at(v)
        d.line([(cx0, y), (cx1, y)], fill=BLACK if v == 0 else (0, 0, 0), width=1 if v else 2)
        if v:  # dotted look for gridlines on e-ink
            for x in range(int(cx0), int(cx1), max(2, int(4 * s))):
                d.point((x + 1, y), fill=WHITE)
        lab = f"{v}p"
        d.text((cx0 - 6 * s - d.textlength(lab, font=f_small), y - 9 * s), lab, font=f_small, fill=BLACK)

    # ---- bars
    gap = max(1, int(2 * s))
    for start, end, price in slots:
        if price is None:
            continue
        band = band_for(price, prices)
        box = (x_at(start) + gap / 2, y_at(price), x_at(end) - gap / 2, cy1 - 1)
        paint(box, band, past=end <= now)

    # price labels on top of each period (once per period, if there's room)
    for ps, pe, pp, pb in periods:
        w = x_at(pe) - x_at(ps)
        lab = _fmt_p(pp)
        lw = d.textlength(lab, font=f_smallb)
        if pp is not None and lw + 4 <= w:
            d.text(((x_at(ps) + x_at(pe) - lw) / 2, y_at(pp) - 19 * s), lab, font=f_smallb, fill=BLACK)

    # ---- x axis labels every 3 hours
    for h in range(0, 25, 3):
        t = day_start + timedelta(hours=h)
        x = x_at(t) if h < 24 else cx1
        d.line([(x, cy1), (x, cy1 + 5 * s)], fill=BLACK, width=1)
        lab = f"{h:02d}"
        lw = d.textlength(lab, font=f_small)
        d.text((min(max(x - lw / 2, cx0), cx1 - lw), cy1 + 5 * s), lab, font=f_small, fill=BLACK)

    # ---- period strip
    sy0 = cy1 + xlab_h + int(4 * s)
    sy1 = sy0 + strip_h
    for ps, pe, pp, pb in periods:
        x0, x1 = x_at(ps), x_at(pe)
        box = (x0, sy0, x1, sy1)
        paint(box, pb, past=pe <= now)
        d.rectangle(box, outline=BLACK, width=1)
        text_fill = WHITE if (pb == "Peak" and not (pe <= now and dim_past and not mono)) else BLACK
        end_lab = "24" if pe >= day_end else pe.strftime("%H")
        rng = f"{ps.strftime('%H')}-{end_lab}"
        w = x1 - x0
        if mono and pb == "Standard":
            pad = 3 * s
            tw = max(d.textlength(pb, font=f_smallb), d.textlength(rng, font=f_small))
            if tw + 6 <= w:
                d.rectangle(((x0 + x1 - tw) / 2 - pad, sy0 + 4 * s, (x0 + x1 + tw) / 2 + pad, sy1 - 4 * s),
                            fill=WHITE)
        if d.textlength(pb, font=f_smallb) + 6 <= w:
            name_w = d.textlength(pb, font=f_smallb)
            d.text(((x0 + x1 - name_w) / 2, sy0 + 4 * s), pb, font=f_smallb, fill=text_fill,
                   stroke_width=0)
            rw = d.textlength(rng, font=f_small)
            d.text(((x0 + x1 - rw) / 2, sy0 + 22 * s), rng, font=f_small, fill=text_fill)
        elif d.textlength(rng, font=f_small) + 4 <= w:
            rw = d.textlength(rng, font=f_small)
            d.text(((x0 + x1 - rw) / 2, sy0 + 13 * s), rng, font=f_small, fill=text_fill)

    # ---- now marker (line through chart + strip, triangle on top)
    if day_start <= now < day_end:
        nx = x_at(now)
        d.line([(nx, cy0 - 4 * s), (nx, sy1)], fill=BLACK, width=max(2, int(3 * s)))
        t = 9 * s
        d.polygon([(nx - t, cy0 - 4 * s - t * 1.4), (nx + t, cy0 - 4 * s - t * 1.4), (nx, cy0 - 4 * s)],
                  fill=BLACK)

    # ---- footer: legend + next cheap period + standing charge
    fy = H - m - footer_h + int(8 * s)
    x = m
    for pb, pp in legend:
        paint((x, fy + 2 * s, x + 14 * s, fy + 16 * s), pb)
        d.rectangle((x, fy + 2 * s, x + 14 * s, fy + 16 * s), outline=BLACK, width=1)
        lab = f"{pb} {_fmt_p(pp)}"
        d.text((x + 19 * s, fy), lab, font=f_small, fill=BLACK)
        x += 19 * s + d.textlength(lab, font=f_small) + 16 * s
    ry = fy + 22 * s if two_lines else fy
    rx = m if two_lines else W - m - d.textlength(rtxt, font=f_small)
    d.text((rx, ry), rtxt, font=f_small, fill=BLACK)

    return img


# ------------------------------------------------------------------------- plugin

class OctopusCosy(BasePlugin):
    def generate_settings_template(self):
        params = super().generate_settings_template()
        params["default_product"] = DEFAULT_PRODUCT
        params["default_tariff"] = DEFAULT_TARIFF
        return params

    def generate_image(self, settings, device_config):
        product = (settings.get("productCode") or DEFAULT_PRODUCT).strip().upper()
        tariff = (settings.get("tariffCode") or DEFAULT_TARIFF).strip().upper()
        mono = settings.get("displayMode") == "mono"
        dim_past = settings.get("dimPast", "true") != "false"
        title = (settings.get("title") or "Cosy Octopus").strip()

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        tz = ZoneInfo(device_config.get_config("timezone", default="Europe/London"))
        now = datetime.now(tz)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = (day_start + timedelta(days=1, hours=2)).replace(hour=0)  # safe across DST

        key = (product, tariff, day_start.date())
        if key not in _cache:
            try:
                _cache.clear()
                _cache[key] = fetch_day(product, tariff, day_start, day_end)
            except RuntimeError:
                raise
            except Exception as e:
                logger.exception("Octopus API request failed")
                raise RuntimeError(f"Couldn't reach the Octopus API: {e}")
        slots, standing = _cache[key]

        return draw_timeline(slots, standing, now, tuple(dimensions),
                             mono=mono, dim_past=dim_past, title=title)
