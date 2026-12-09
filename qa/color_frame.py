#!/usr/bin/env python3
"""Colour-frame QA: measured text contrast and the greyscale test (theme.md section 21, Dec 9, 2026).

Shared helper for the label contrast checks (africa-brief/_src/check_labels.py and
china-diplomats/_src/check_labels.py) and a command-line runner for any page. It lives in a new
top-level qa/ folder, not in scripts/, and the per-dashboard copies are not edited, so a pull
request that adds it touches no dashboard folder and no shared CI file. To use it from a
per-dashboard check_labels.py later, add before its final PASS/FAIL line:

    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "qa"))
    import color_frame
    cf = color_frame.check_page(pg, strict="--strict-colour" in sys.argv, slug="<slug>")
    print(color_frame.fmt(cf)); ok = ok and not cf["exit"]


(a) Measured WCAG contrast. Every visible text run (HTML text and SVG <text>) is compared with
    its real rendered background. The background is read from a screenshot of the page with the
    text made transparent, so panels, gradients, map fills and images behind the text all count.
    Body text needs 4.5:1; large text (>= 24px) or bold text >= 18.66px needs 3:1.
(b) Greyscale test. The page is rendered with a CSS grayscale(1) filter and screenshotted. The key
    item is the headline number in the page's "Headline numbers" block (.kpis / [aria-label*=
    "Headline numbers"]) or an element marked data-key-item. Its rendered grey is compared with
    the grey of its surroundings (a ring just outside it, and the gaps between its glyphs) and
    must keep at least 3:1. If no key item can be identified, the result is a warning.

Going forward only: by default a finding on an existing page is a WARNING and the exit code is 0.
--strict turns findings into failures (exit 1), for new pages.

Usage:
  python qa/color_frame.py URL [URL ...] [--strict] [--json OUT] [--width 1440]
"""
import argparse, io, json, re, sys
from playwright.sync_api import sync_playwright

COLLECT_JS = r"""() => {
  const out = [];
  const parse = c => { const m = (c || '').match(/[\d.]+/g); if (!m) return null;
    return {r: +m[0], g: +m[1], b: +m[2], a: m.length > 3 ? +m[3] : 1}; };
  const visibleChain = el => {
    let o = 1;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.display === 'none' || cs.visibility === 'hidden') return 0;
      o *= parseFloat(cs.opacity || '1');
    }
    return o;
  };
  const weightOf = cs => { const w = cs.fontWeight; return w === 'bold' ? 700 : w === 'normal' ? 400 : (parseInt(w) || 400); };
  // Visible part of a rect after clipping by ancestors with overflow hidden/auto/scroll, and by the page.
  const clippedRect = (el, r) => {
    let L = r.left, T = r.top, R = r.left + r.width, B = r.top + r.height;
    for (let e = el.parentElement; e && e.nodeType === 1; e = e.parentElement) {
      const c = getComputedStyle(e);
      const clipX = c.overflowX !== 'visible', clipY = c.overflowY !== 'visible';
      if (!clipX && !clipY) continue;
      const q = e.getBoundingClientRect();
      if (clipX) { L = Math.max(L, q.left + e.clientLeft); R = Math.min(R, q.left + e.clientLeft + e.clientWidth); }
      if (clipY) { T = Math.max(T, q.top + e.clientTop); B = Math.min(B, q.top + e.clientTop + e.clientHeight); }
    }
    if (R - L < 1 || B - T < 1) return null;
    return {left: L, top: T, width: R - L, height: B - T};
  };
  let id = 0;
  const push = (el, rect, text, col, cs, scale) => {
    rect = clippedRect(el, rect);
    if (!rect) return;
    if (!rect.width || !rect.height) return;
    const op = visibleChain(el);
    if (!op) return;
    if (el.checkVisibility && !el.checkVisibility({contentVisibilityAuto: true, visibilityProperty: true, opacityProperty: true})) return;  // closed <details>, hidden panels
    if (!/[\p{L}\p{N}]/u.test(text)) return;  // legend swatches and symbols (■ ● ▲) are graphics, not text
    const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    if (rect.left + scrollX >= document.documentElement.scrollWidth || rect.top + scrollY >= document.documentElement.scrollHeight) return;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {  // clipped or parked off-canvas (screen-reader text)
      const c = getComputedStyle(e);
      if ((c.clip && c.clip !== 'auto') || (c.clipPath && c.clipPath !== 'none' && e !== document.body)) { const q = e.getBoundingClientRect(); if (q.width <= 1 || q.height <= 1) return; }
    }
    const px = parseFloat(cs.fontSize) * scale;
    const bold = weightOf(cs) >= 700;
    const large = px >= 24 || (bold && px >= 18.66);
    out.push({id: ++id, tag: el.tagName.toLowerCase(), cls: (el.getAttribute('class') || '').slice(0, 40),
      text: text.replace(/\s+/g, ' ').trim().slice(0, 60),
      x: rect.left + scrollX, y: rect.top + scrollY, w: rect.width, h: rect.height,
      color: col, opacity: op, px: Math.round(px * 10) / 10, bold, large, need: large ? 3 : 4.5});
  };
  // HTML text: one entry per element that holds its own text, using the union of its text-node rects
  for (const el of document.body.querySelectorAll('*')) {
    if (el.closest('svg') || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'OPTION'].includes(el.tagName)) continue;
    const nodes = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim());
    if (!nodes.length) continue;
    let L = Infinity, T = Infinity, R = -Infinity, B = -Infinity;
    for (const n of nodes) { const rg = document.createRange(); rg.selectNodeContents(n); const r = rg.getBoundingClientRect();
      if (!r.width || !r.height) continue; L = Math.min(L, r.left); T = Math.min(T, r.top); R = Math.max(R, r.right); B = Math.max(B, r.bottom); }
    if (L === Infinity) continue;
    const cs = getComputedStyle(el);
    push(el, {left: L, top: T, width: R - L, height: B - T}, nodes.map(n => n.textContent).join(' '), parse(cs.color), cs, 1);
  }
  // SVG text
  for (const t of document.querySelectorAll('svg text')) {
    const r = t.getBoundingClientRect();
    const cs = getComputedStyle(t);
    let scale = 1; try { scale = Math.abs(t.getScreenCTM().a) || 1; } catch (e) {}
    const fill = parse(cs.fill);
    const txt = [...t.childNodes].filter(n => n.nodeType === 3 || (n.nodeType === 1 && n.tagName.toLowerCase() === 'tspan')).map(n => n.textContent).join(' ');
    push(t, r, txt, fill && fill.a > 0 ? fill : parse(cs.color), cs, scale);
  }
  return out;
}"""

HIDE_TEXT_CSS = """
  *:not(svg):not(svg *) { color: transparent !important; text-shadow: none !important;
     -webkit-text-fill-color: transparent !important; text-decoration-color: transparent !important; }
  svg text, svg text *, svg tspan { fill: transparent !important; }
  *::before, *::after { color: transparent !important; -webkit-text-fill-color: transparent !important; }
  * { caret-color: transparent !important; }
"""

GREY_CSS = "html { filter: grayscale(1) !important; }"

KEY_JS = r"""() => {
  const sels = ['[data-key-item]', '[aria-label*="Headline numbers" i] .kpi-n', '[aria-label*="Headline numbers" i] .kpi > b',
                '[aria-label*="in numbers" i] .kpi-n', '.kpis .kpi-n', '.kpis .kpi > b', '.kpis .kpi b'];
  for (const s of sels) {
    const els = [...document.querySelectorAll(s)].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height && getComputedStyle(e).visibility !== 'hidden'; });
    if (els.length) return els.map(e => { const r = e.getBoundingClientRect();
      let op = 1; for (let a = e; a && a.nodeType === 1; a = a.parentElement) op *= parseFloat(getComputedStyle(a).opacity || '1');
      const vis = !e.checkVisibility || e.checkVisibility({contentVisibilityAuto: true, visibilityProperty: true, opacityProperty: true});
      return {sel: s, text: e.textContent.replace(/\s+/g, ' ').trim().slice(0, 40), x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height,
              color: getComputedStyle(e).color, opacity: op, vis}; }).filter(k => k.vis);
  }
  return [];
}"""


def _lum(rgb):
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _lin_inv(y):
    """Inverse sRGB transfer: linear luminance -> 0..255 grey level."""
    c = 12.92 * y if y <= 0.0031308 else 1.055 * (y ** (1 / 2.4)) - 0.055
    return max(0.0, min(255.0, c * 255.0))


def contrast(a, b):
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _over(fg, bg, alpha):
    return tuple(fg[i] * alpha + bg[i] * (1 - alpha) for i in range(3))


def _hex(c):
    return "#%02x%02x%02x" % tuple(int(round(x)) for x in c[:3])


def _load(png):
    from PIL import Image
    return Image.open(io.BytesIO(png)).convert("RGB")


def _quant(c, q=8):
    return tuple(int(x // q) for x in c)


def _dominant(img, box, ignore=None, ignore_tol=40):
    """Most common colour in box (quantised), optionally ignoring pixels close to `ignore`."""
    from collections import Counter
    x0, y0, x1, y1 = box
    x0 = max(0, int(x0)); y0 = max(0, int(y0)); x1 = min(img.width, int(x1) + 1); y1 = min(img.height, int(y1) + 1)
    if x1 <= x0 or y1 <= y0:
        return None, 0, 0
    px = img.load()
    cnt, sums = Counter(), {}
    total = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = px[x, y]
            if ignore is not None and sum(abs(c[i] - ignore[i]) for i in range(3)) < ignore_tol:
                continue
            k = _quant(c)
            cnt[k] += 1
            s = sums.setdefault(k, [0, 0, 0])
            for i in range(3):
                s[i] += c[i]
            total += 1
    if not total:
        return None, 0, 0
    k, n = cnt.most_common(1)[0]
    return tuple(v / n for v in sums[k]), n, total


def check_page(pg, strict=False, slug=""):
    """Run both checks on an already loaded Playwright page. Returns a result dict."""
    texts = pg.evaluate(COLLECT_JS)
    pg.add_style_tag(content=HIDE_TEXT_CSS)
    pg.wait_for_timeout(300)
    bg_img = _load(pg.screenshot(full_page=True))
    # restore text: remove the injected style
    pg.evaluate("css => { for (const s of document.querySelectorAll('style')) if (s.textContent === css) s.remove(); }", HIDE_TEXT_CSS)
    fails = []
    for t in texts:
        bg, n, total = _dominant(bg_img, (t["x"], t["y"], t["x"] + t["w"], t["y"] + t["h"]))
        if bg is None:
            continue
        fg = (t["color"]["r"], t["color"]["g"], t["color"]["b"])
        alpha = t["opacity"] * t["color"].get("a", 1)
        if alpha < 1:
            fg = _over(fg, bg, alpha)
        cr = contrast(fg, bg)
        t["bg"] = _hex(bg); t["fg"] = _hex(fg); t["contrast"] = round(cr, 2)
        if cr < t["need"] - 0.005:
            fails.append(t)
    # (b) greyscale
    keys = pg.evaluate(KEY_JS)
    pg.add_style_tag(content=GREY_CSS)
    pg.wait_for_timeout(300)
    grey_img = _load(pg.screenshot(full_page=True))
    grey = {"status": "warning", "items": [], "note": ""}
    if not keys:
        grey["note"] = "no headline-number block found (.kpis or aria-label 'Headline numbers'); key item not identified"
    else:
        worst = None
        for k in keys:
            box = (k["x"], k["y"], k["x"] + k["w"], k["y"] + k["h"])
            inner, _, _ = _dominant(grey_img, box)
            # surroundings: ring 6px outside the key item's box
            pad = 6
            ring = []
            from collections import Counter
            px = grey_img.load()
            outer = (max(0, int(k["x"] - pad)), max(0, int(k["y"] - pad)), min(grey_img.width, int(k["x"] + k["w"] + pad)), min(grey_img.height, int(k["y"] + k["h"] + pad)))
            cnt = Counter(); sums = {}
            for y in range(outer[1], outer[3]):
                for x in range(outer[0], outer[2]):
                    if box[0] - 1 <= x <= box[2] + 1 and box[1] - 1 <= y <= box[3] + 1:
                        continue
                    c = px[x, y]; q = _quant(c); cnt[q] += 1
                    s = sums.setdefault(q, [0, 0, 0])
                    for i in range(3): s[i] += c[i]
            if inner is None or not cnt:
                continue
            q, n = cnt.most_common(1)[0]
            surround = tuple(v / n for v in sums[q])
            # the inner dominant colour may be the background between glyphs; the glyph colour is the
            # inner colour farthest (in luminance) from the surroundings
            m = re.findall(r"[\d.]+", k.get("color") or "")
            if len(m) >= 3:
                g = _lum(tuple(float(v) for v in m[:3]))  # CSS grayscale(1) maps a colour to its luminance
                glyph = (_lin_inv(g),) * 3
                alpha = k.get("opacity", 1) * (float(m[3]) if len(m) > 3 else 1)
                if alpha < 1:
                    glyph = _over(glyph, surround, alpha)
            else:
                glyph = _glyph_colour(grey_img, box, surround)
            cr = contrast(glyph, surround)
            item = {"text": k["text"], "sel": k["sel"], "glyph": _hex(glyph), "surround": _hex(surround), "contrast": round(cr, 2),
                    "ok": cr >= 3}
            grey["items"].append(item)
            if worst is None or cr < worst:
                worst = cr
        if worst is None:
            grey["note"] = "key item found but could not be sampled"
        else:
            grey["status"] = "pass" if worst >= 3 else "fail"
            grey["worst"] = round(worst, 2)
    contrast_status = "pass" if not fails else "fail"
    hard = strict and (contrast_status == "fail" or grey["status"] == "fail")
    return {"slug": slug, "strict": strict, "textRuns": len(texts), "contrast": {"status": contrast_status, "failing": len(fails),
            "examples": sorted(fails, key=lambda t: t["contrast"])}, "greyscale": grey, "exit": 1 if hard else 0}


def _glyph_colour(img, box, surround):
    """Colour inside the box that differs most in luminance from the surroundings (the glyph ink)."""
    from collections import Counter
    px = img.load()
    x0, y0, x1, y1 = (int(box[0]), int(box[1]), int(box[2]) + 1, int(box[3]) + 1)
    cnt = Counter(); sums = {}
    for y in range(max(0, y0), min(img.height, y1)):
        for x in range(max(0, x0), min(img.width, x1)):
            c = px[x, y]; q = _quant(c, 6); cnt[q] += 1
            s = sums.setdefault(q, [0, 0, 0])
            for i in range(3): s[i] += c[i]
    area = max(1, sum(cnt.values()))
    best, best_cr = surround, 1.0
    for q, n in cnt.items():
        if n < max(3, 0.04 * area):  # ignore antialiasing specks
            continue
        c = tuple(v / n for v in sums[q])
        cr = contrast(c, surround)
        if cr > best_cr:
            best, best_cr = c, cr
    return best


def fmt(res):
    lines = []
    tag = "FAIL" if res["exit"] else ("WARN" if res["contrast"]["status"] == "fail" or res["greyscale"]["status"] in ("fail", "warning") else "PASS")
    c = res["contrast"]
    lines.append(f"{tag} {res['slug']}: {res['textRuns']} text runs; measured contrast: {c['status']} ({c['failing']} below threshold)"
                 + ("" if res["strict"] else " [warning-only mode]"))
    for t in c["examples"][:12]:
        lines.append(f"    contrast {t['contrast']}:1 (needs {t['need']}:1) {t['px']}px{' bold' if t['bold'] else ''} <{t['tag']}{' .' + t['cls'] if t['cls'] else ''}> "
                     f"'{t['text']}' fg {t['fg']} on bg {t['bg']}")
    g = res["greyscale"]
    lines.append(f"    greyscale key item: {g['status']}" + (f" (worst {g['worst']}:1, needs 3:1)" if "worst" in g else "") + (f" - {g['note']}" if g["note"] else ""))
    for k in g["items"][:6]:
        lines.append(f"      '{k['text']}' [{k['sel']}] glyph {k['glyph']} vs surroundings {k['surround']}: {k['contrast']}:1 {'ok' if k['ok'] else 'LOW'}")
    return "\n".join(lines)


def run_urls(urls, strict=False, width=1440, wait_ms=4000):
    results = []
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        for u in urls:
            pg = b.new_page(viewport={"width": width, "height": 1000})
            pg.goto(u, wait_until="load", timeout=60000)
            pg.wait_for_timeout(wait_ms)
            from urllib.parse import urlparse
            slug = urlparse(u).path.strip("/").split("/")[-1] or "gallery-home"
            results.append(check_page(pg, strict=strict, slug=slug))
            pg.close()
        b.close()
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--strict", action="store_true", help="fail (exit 1) on findings; use for new pages")
    ap.add_argument("--json", default="", help="write full results to this JSON file")
    ap.add_argument("--width", type=int, default=1440)
    a = ap.parse_args()
    res = run_urls(a.urls, strict=a.strict, width=a.width)
    for r in res:
        print(fmt(r))
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)
    sys.exit(1 if any(r["exit"] for r in res) else 0)


if __name__ == "__main__":
    main()
