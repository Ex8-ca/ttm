#!/usr/bin/env python3
"""Generate original TTM brand assets, overwriting upstream Omi brand art at identical sizes/paths.
Run from app/:  python3 tools/brand/gen_assets.py
Everything here is drawn from scratch (no upstream artwork is reused)."""
import os, glob
from PIL import Image, ImageDraw, ImageFont, ImageFilter

# TTM "ink and signal": near-black ink, one lime signal colour (matches lib/ui/omi_tokens.dart dark palette).
BG = (10, 12, 15, 255)
WHITE = (230, 237, 243, 255)
LIME = (182, 242, 58, 255)
TEAL = LIME  # legacy name kept for the callers below
SS = 4  # supersample
FONT = next((f for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                         "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf") if os.path.exists(f)), None)


def _ss(w, h):
    return Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))


def _down(im, w, h):
    return im.resize((w, h), Image.LANCZOS)


def mark(w, h, fg=LIME, bar=None, bars_cut=False, scale=0.62):
    """Speech bubble with three sound bars. Centered in a w x h transparent canvas."""
    im = _ss(w, h)
    d = ImageDraw.Draw(im)
    s = min(w, h) * SS
    bw, bh = s * scale, s * scale * 0.74
    cx, cy = w * SS / 2, h * SS / 2 - s * 0.03
    x0, y0, x1, y1 = cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2
    d.rounded_rectangle((x0, y0, x1, y1), radius=bh * 0.32, fill=fg)
    d.polygon([(x0 + bw * 0.16, y1 - 2), (x0 + bw * 0.16 + bw * 0.16, y1 - 2), (x0 + bw * 0.10, y1 + bh * 0.26)], fill=fg)
    bars = (0.30, 0.52, 0.36)
    gap = bw * 0.14
    barw = bw * 0.085
    for i, f in enumerate(bars):
        bx = cx + (i - 1) * gap
        hh = bh * f
        box = (bx - barw / 2, cy - hh / 2, bx + barw / 2, cy + hh / 2)
        if bars_cut:
            d.rounded_rectangle(box, radius=barw / 2, fill=(0, 0, 0, 0))
        else:
            d.rounded_rectangle(box, radius=barw / 2, fill=BG if bar is None else bar)
    if bars_cut:  # punch real transparency
        base = _ss(w, h); b = ImageDraw.Draw(base)
        b.rounded_rectangle((x0, y0, x1, y1), radius=bh * 0.32, fill=fg)
        b.polygon([(x0 + bw * 0.16, y1 - 2), (x0 + bw * 0.32, y1 - 2), (x0 + bw * 0.10, y1 + bh * 0.26)], fill=fg)
        for i, f in enumerate(bars):
            bx = cx + (i - 1) * gap; hh = bh * f
            b.rounded_rectangle((bx - barw / 2, cy - hh / 2, bx + barw / 2, cy + hh / 2), radius=barw / 2, fill=(0, 0, 0, 0))
        im = base
    return _down(im, w, h)


def save(im, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    ext = path.lower().rsplit(".", 1)[-1]
    if ext in ("jpg", "jpeg"):
        im = im.convert("RGB")
    elif ext == "webp":
        im.save(path, "WEBP", quality=92, lossless=False); return
    im.save(path)


def size_of(path):
    return Image.open(path).size


def icon_full(w, h, rounded=True):
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=int(min(w, h) * 0.22) if rounded else 0, fill=BG)
    base.alpha_composite(mark(w, h, scale=0.56))
    return base


def wordmark(w, h, with_mark=False):
    im = Image.new("RGBA", (w * 2, h * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fs = int(min(w * 2 / 3.1, h * 2 * 0.6)) if not with_mark else int(h * 2 * 0.25)
    f = ImageFont.truetype(FONT, fs) if FONT else ImageFont.load_default()
    t = "TTM"
    bb = d.textbbox((0, 0), t, font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    ty = (h * 2 - th) / 2 - bb[1] + (h * 2 * 0.17 if with_mark else 0)
    d.text(((w * 2 - tw) / 2 - bb[0], ty), t, font=f, fill=WHITE)
    out = _down(im, w, h)
    if with_mark:
        m = mark(w, h, scale=0.42)
        shifted = Image.new("RGBA", (w, h), (0, 0, 0, 0)); shifted.alpha_composite(m, (0, -int(h * 0.20)))
        out.alpha_composite(shifted)
    return out


def gradient(w, h, c1, c2):
    im = Image.new("RGB", (w, h))
    px = im.load()
    for y in range(h):
        t = y / max(h - 1, 1)
        row = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
        for x in range(w):
            px[x, y] = row
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    gd = ImageDraw.Draw(glow); gd.ellipse((w * 0.2, h * 0.55, w * 1.1, h * 1.25), fill=(20, 90, 85))
    glow = glow.filter(ImageFilter.GaussianBlur(max(w, h) // 5))
    return Image.blend(im, Image.eval(Image.merge("RGB", [ImageChops_add(im.getchannel(i), glow.getchannel(i)) for i in range(3)]), lambda v: v), 0.6)


def ImageChops_add(a, b):
    from PIL import ImageChops
    return ImageChops.add(a, b)


# ---- generic device illustrations (NOT upstream product photos) ----------------------------
def device(kind, size, led=(80, 140, 255, 255)):
    im = _ss(size, size); d = ImageDraw.Draw(im); S = size * SS; c = S / 2
    if kind in ("rope", "rope_np"):
        d.arc((c - S * 0.16, S * 0.02, c + S * 0.16, S * 0.36), 200, 340, fill=(60, 60, 66, 255), width=int(S * 0.012))
        cy = S * 0.62
    else:
        cy = c
    r = S * (0.27 if kind in ("rope", "rope_np") else 0.36)
    for rr, col in ((r, (38, 40, 46, 255)), (r * 0.93, (66, 70, 80, 255)), (r * 0.80, (30, 32, 38, 255))):
        d.ellipse((c - rr, cy - rr, c + rr, cy + rr), fill=col)
    if led:
        lr = r * 0.07
        d.ellipse((c - lr * 3, cy - lr * 3, c + lr * 3, cy + lr * 3), fill=led[:3] + (60,))
        d.ellipse((c - lr, cy - lr, c + lr, cy + lr), fill=led)
    return _down(im, size, size)


def kit(size):
    im = _ss(size, size); d = ImageDraw.Draw(im); S = size * SS
    d.rounded_rectangle((S * 0.2, S * 0.3, S * 0.8, S * 0.7), radius=S * 0.1, fill=(38, 40, 46, 255))
    d.ellipse((S * 0.47, S * 0.47, S * 0.53, S * 0.53), fill=(80, 140, 255, 255))
    return _down(im, size, size)


def glasses(size):
    im = _ss(size, size); d = ImageDraw.Draw(im); S = size * SS; w = int(S * 0.02)
    d.rounded_rectangle((S * 0.1, S * 0.38, S * 0.45, S * 0.62), radius=S * 0.06, outline=(38, 40, 46, 255), width=w)
    d.rounded_rectangle((S * 0.55, S * 0.38, S * 0.9, S * 0.62), radius=S * 0.06, outline=(38, 40, 46, 255), width=w)
    d.line((S * 0.45, S * 0.46, S * 0.55, S * 0.46), fill=(38, 40, 46, 255), width=w)
    return _down(im, size, size)


def feedback_card(w, h):
    im = _ss(w, h); d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), radius=h * SS * 0.18, fill=(32, 33, 38, 255))
    f1 = ImageFont.truetype(FONT, int(h * SS * 0.13)); f2 = ImageFont.truetype(FONT, int(h * SS * 0.11))
    d.text((w * SS * 0.1, h * SS * 0.16), "TTM", font=f1, fill=(170, 175, 185, 255))
    d.text((w * SS * 0.1, h * SS * 0.40), "You've come so far, and the journey", font=f2, fill=WHITE)
    d.text((w * SS * 0.1, h * SS * 0.60), "continues with even greater strength.", font=f2, fill=WHITE)
    return _down(im, w, h)


def main():
    A = "assets/images/"
    # ---- brand art (same filenames/sizes) ----
    for n, mk in (("app_launcher_icon.png", lambda w, h: icon_full(w, h)),
                  ("herologo.png", lambda w, h: mark(w, h, scale=0.8)),
                  ("logo_transparent.png", lambda w, h: mark(w, h, scale=0.8)),
                  ("splash_icon.png", lambda w, h: mark(w, h, scale=0.8)),
                  ("Logo Text White.png", lambda w, h: wordmark(w, h)),
                  ("logo_transparent_v2.png", lambda w, h: wordmark(w, h, with_mark=True))):
        w, h = size_of(A + n); save(mk(w, h), A + n)
    w, h = size_of(A + "splash.png"); sp = Image.new("RGBA", (w, h), BG); sp.alpha_composite(mark(w, h, scale=0.28)); save(sp, A + "splash.png")
    w, h = size_of(A + "emotional_feedback_1.png"); save(feedback_card(w, h), A + "emotional_feedback_1.png")
    # ---- onboarding backgrounds (upstream used marketing photos) ----
    pal = [((10, 14, 28), (16, 70, 74)), ((12, 12, 24), (60, 34, 90)), ((8, 18, 22), (20, 84, 70)),
           ((16, 12, 20), (90, 40, 50)), ((8, 12, 28), (24, 60, 110)), ((10, 14, 20), (30, 60, 80)), ((14, 10, 26), (70, 40, 110))]
    for i, n in enumerate(("onboarding-bg-1.webp", "onboarding-bg-2.webp", "onboarding-bg-3.webp", "onboarding-bg-4.webp",
                           "onboarding-bg-5-1.webp", "onboarding-bg-5-2.webp", "onboarding-bg-6.webp")):
        w, h = size_of(A + n); save(gradient(w, h, *pal[i]).convert("RGBA"), A + n)
    # ---- generic device illustrations in place of upstream product photos ----
    for n, fn in (("omi-with-rope.webp", lambda s: device("rope", s)), ("omi-with-rope-no-padding.webp", lambda s: device("rope_np", s)),
                  ("omi-without-rope.webp", lambda s: device("plain", s)), ("omi-without-rope-green-charging.webp", lambda s: device("plain", s, led=(60, 220, 90, 255))),
                  ("omi-without-rope-turned-off.webp", lambda s: device("plain", s, led=None)), ("friend-pendant.webp", lambda s: device("plain", s, led=(240, 240, 240, 255))),
                  ("omi-devkit-without-rope.png", kit), ("omi-glass.png", glasses)):
        s, _ = size_of(A + n); save(fn(s), A + n)
    # ---- Android launcher + splash resources (same sizes as existing files) ----
    R = "android/app/src/main/res/"
    for p in glob.glob(R + "mipmap-*/ic_launcher*.png"):
        w, h = size_of(p); b = os.path.basename(p)
        if b == "ic_launcher.png": im = icon_full(w, h)
        elif b == "ic_launcher_background.png": im = Image.new("RGBA", (w, h), BG)
        elif b == "ic_launcher_foreground.png": im = mark(w, h, scale=0.50)
        elif b == "ic_launcher_monochrome.png": im = mark(w, h, scale=0.50, bars_cut=True)
        else: continue
        save(im, p)
    for p in glob.glob(R + "drawable*/splash_icon*.png") + glob.glob(R + "drawable*/android12splash.png"):
        w, h = size_of(p); save(mark(w, h, scale=0.62), p)
    for p in glob.glob(R + "drawable*/*.png") + glob.glob(R + "mipmap-*/*.png"):
        pass
    print("brand assets generated")


if __name__ == "__main__":
    main()
