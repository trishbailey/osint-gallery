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
  window.__cfEls = [];
  // Normalise any CSS colour (rgb(), rgba(), color(srgb ...), oklch(), ...) to 0..255 sRGB via canvas.
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const ctx = cv.getContext('2d', {willReadFrequently: true});
  const parse = c => {
    if (!c || c === 'none' || /url\(/.test(c)) return null;  // unsupported paint (gradient/pattern): fall back to rendered pixels
    if (!(window.CSS && CSS.supports && CSS.supports('color', c))) return null;
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = c;
    ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return {r: d[0], g: d[1], b: d[2], a: d[3] / 255};
  };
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
    if (op < 0.05) return;  // fully transparent (e.g. chart layers faded in later on scroll)
    if (el.checkVisibility && !el.checkVisibility({contentVisibilityAuto: true, visibilityProperty: true, opacityProperty: true})) return;  // closed <details>, hidden panels
    if (!/[\p{L}\p{N}]/u.test(text)) return;  // legend swatches and symbols (■ ● ▲) are graphics, not text
    if (rect.left + scrollX >= document.documentElement.scrollWidth || rect.top + scrollY >= document.documentElement.scrollHeight) return;
    if (rect.left + rect.width + scrollX <= 0 || rect.top + rect.height + scrollY <= 0) return;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {  // clipped or parked off-canvas (screen-reader text)
      const c = getComputedStyle(e);
      if ((c.clip && c.clip !== 'auto') || (c.clipPath && c.clipPath !== 'none' && e !== document.body)) { const q = e.getBoundingClientRect(); if (q.width <= 1 || q.height <= 1) return; }
    }
    const px = parseFloat(cs.fontSize) * scale;
    const bold = weightOf(cs) >= 700;
    const large = px >= 24 || (bold && px >= 18.66);
    (window.__cfEls = window.__cfEls || []).push(el);
    const stickyIds = [];
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      if (['sticky', 'fixed'].includes(getComputedStyle(e).position)) {
        if (!e.__cfStickyId) e.__cfStickyId = ++window.__cfStickySeq || (window.__cfStickySeq = 1);
        stickyIds.push(e.__cfStickyId);
      }
    }
    out.push({id: ++id, tag: el.tagName.toLowerCase(), cls: (el.getAttribute('class') || '').slice(0, 40),
      text: text.replace(/\s+/g, ' ').trim().slice(0, 60),
      x: rect.left + scrollX, y: rect.top + scrollY, w: rect.width, h: rect.height,
      stickyIds, color: col, opacity: op, px: Math.round(px * 10) / 10, bold, large, need: large ? 3 : 4.5});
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
  *:not(svg):not(svg *) { -webkit-text-fill-color: transparent !important; text-decoration-color: transparent !important; }
  svg text, svg text *, svg tspan { fill: transparent !important; }
  *::before, *::after { -webkit-text-fill-color: transparent !important; }
  * { caret-color: transparent !important; }
"""
MARK_JS = r"""() => {
  // Pin each element's own colour so hiding the text fill (and currentColor paints that follow a
  // parent's colour) cannot change anything but the glyphs.
  const props = ['color', 'background-color', 'border-top-color', 'border-right-color', 'border-bottom-color',
                 'border-left-color', 'fill', 'stroke', 'outline-color'];
  const saved = [];
  for (const el of document.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    const isText = el.namespaceURI && el.namespaceURI.includes('svg') && ['text', 'tspan'].includes(el.tagName.toLowerCase());
    for (const p of props) {
      if (isText && p === 'fill') continue;  // the glyph fill itself is what we hide
      const v = cs.getPropertyValue(p);
      if (!v) continue;
      saved.push([el, p, el.style.getPropertyValue(p), el.style.getPropertyPriority(p)]);
      el.style.setProperty(p, v, 'important');
    }
  }
  window.__cfSaved = saved;
  return saved.length;
}"""
UNMARK_JS = r"""() => {
  for (const [el, p, v, prio] of (window.__cfSaved || [])) {
    if (v) el.style.setProperty(p, v, prio); else el.style.removeProperty(p);
  }
  window.__cfSaved = null;
}"""

GREY_CSS = "html { filter: grayscale(1) !important; }"

SETTLE_JS = r"""async () => {
  // Load lazy images and let late layout settle before positions are recorded, so the four
  // screenshots and the recorded boxes describe the same layout.
  const lazy = [...document.images].filter(img => img.loading === 'lazy');
  for (const img of lazy) { img.loading = 'eager'; }
  const total = Math.max(document.documentElement.scrollHeight, document.body.scrollHeight);
  for (let y = 0; y < total; y += 800) { window.scrollTo(0, y); await new Promise(r => setTimeout(r, 60)); }
  window.scrollTo(0, 0);
  await Promise.all([...document.images].map(img => img.complete ? null : new Promise(r => {
    img.addEventListener('load', r, {once: true}); img.addEventListener('error', r, {once: true}); setTimeout(r, 5000); })));
  for (const img of lazy) { img.loading = 'lazy'; }
  if (document.fonts && document.fonts.ready) { try { await document.fonts.ready; } catch (e) {} }
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
}"""
GONE_JS = r"""() => {
  // Text that appeared or disappeared during the captures (timed hints, animated panels) cannot be
  // measured reliably, because the four screenshots then show different content.
  const els = window.__cfEls || [];
  return els.map(el => !el.isConnected || (el.checkVisibility && !el.checkVisibility({contentVisibilityAuto: true, visibilityProperty: true, opacityProperty: true})));
}"""

KEY_JS = r"""() => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const ctx = cv.getContext('2d', {willReadFrequently: true});
  const parse = c => {
    if (!c || c === 'none' || /url\(/.test(c)) return null;  // unsupported paint (gradient/pattern): fall back to rendered pixels
    if (!(window.CSS && CSS.supports && CSS.supports('color', c))) return null;
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = c;
    ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return {r: d[0], g: d[1], b: d[2], a: d[3] / 255};
  };
  const blocks = ['[data-key-item]', '[aria-label*="Headline numbers" i]', '[aria-label*="in numbers" i]', '.kpis'];
  const numberish = e => /\d/.test(e.textContent);
  const visible = e => { const r = e.getBoundingClientRect();
    return r.width && r.height && (!e.checkVisibility || e.checkVisibility({contentVisibilityAuto: true, visibilityProperty: true, opacityProperty: true})); };
  const describe = (e, s) => { const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    let op = 1; for (let a = e; a && a.nodeType === 1; a = a.parentElement) op *= parseFloat(getComputedStyle(a).opacity || '1');
    // document coords from the layout box; sticky/fixed elements are handled by tiled screenshots
    const stickyIds = [];
    for (let a = e; a && a.nodeType === 1; a = a.parentElement) {
      if (['sticky', 'fixed'].includes(getComputedStyle(a).position)) {
        if (!a.__cfStickyId) a.__cfStickyId = ++window.__cfStickySeq || (window.__cfStickySeq = 1);
        stickyIds.push(a.__cfStickyId);
      }
    }
    return {sel: s, stickyIds, text: e.textContent.replace(/\s+/g, ' ').trim().slice(0, 40), x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height,
            vx: r.left, vy: r.top, color: parse(cs.color), fill: cs.fill, opacity: op}; };
  for (const b of blocks) {
    const roots = [...document.querySelectorAll(b)];
    if (!roots.length) continue;
    let found = [];
    if (b === '[data-key-item]') found = roots.filter(visible);
    else {
      for (const root of roots) {
        let c = [...root.querySelectorAll('.kpi-n, .kpi > b, .kpi b, b, strong')].filter(e => numberish(e) && visible(e));
        // keep the outermost number element only
        c = c.filter(e => !c.some(o => o !== e && o.contains(e)));
        found.push(...c);
      }
    }
    if (found.length) return found.map(e => describe(e, b));
  }
  return [];
}"""


def _lum(rgb):
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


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


FREEZE_CSS = """
  *, *::before, *::after { animation-play-state: paused !important; transition: none !important; }
  html { scroll-behavior: auto !important; }
"""
STICKY_JS = r"""(withIds) => {
  // Viewport rectangles of visible sticky/fixed elements (they are painted at a fixed viewport
  // position, so in a scrolled tile they cover content that sits elsewhere in the document).
  const out = [];
  for (const e of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(e);
    if (!['sticky', 'fixed'].includes(cs.position)) continue;
    if (cs.visibility === 'hidden' || cs.display === 'none' || parseFloat(cs.opacity || '1') === 0) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    if (r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) continue;
    if (withIds) {
      if (!e.__cfStickyId) e.__cfStickyId = ++window.__cfStickySeq || (window.__cfStickySeq = 1);
      out.push([r.left, r.top, r.right, r.bottom, e.__cfStickyId]);
    } else out.push([r.left, r.top, r.right, r.bottom]);
  }
  return out;
}"""


class Tiles:
    """Viewport screenshots taken while scrolling down the page, so sticky/fixed elements are
    captured where they are painted instead of where a full-page screenshot would put them."""

    def __init__(self, pg):
        self.pg = pg
        self.vh = (pg.viewport_size or {}).get("height") or pg.evaluate("() => window.innerHeight")
        self.overlap = 300  # overlapping tiles so content hidden under a sticky header in one tile is clear in another
        self.tiles = []

    def capture(self, hide_text=False, grey=False):
        pg = self.pg
        styles = []
        try:
            if hide_text:
                pg.evaluate(MARK_JS)
                styles.append(pg.add_style_tag(content=HIDE_TEXT_CSS))
            if grey:
                styles.append(pg.add_style_tag(content=GREY_CSS))
            pg.wait_for_timeout(250)
            total = pg.evaluate("() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
            y = 0
            prev = -1
            while True:
                pg.evaluate("y => window.scrollTo(0, y)", y)
                pg.wait_for_timeout(200)
                sy = pg.evaluate("() => window.scrollY")
                if sy <= prev:
                    break  # scroll did not advance
                prev = sy
                sticky = pg.evaluate(STICKY_JS, True)  # list of overlay rects in viewport coords, with ids
                img = _load(pg.screenshot(scale="css"))
                self.tiles.append((sy, img, sticky))
                if sy + self.vh >= total - 1:
                    break
                step = max(200, self.vh - self.overlap)
                y = sy + step
                if y + self.vh > total and total > self.vh:
                    y = total - self.vh  # last tile flush with the bottom
        finally:
            for st in styles:
                try:
                    st.evaluate("e => e.remove()")
                except Exception:
                    pass
            if hide_text:
                pg.evaluate(UNMARK_JS)
            pg.evaluate("() => window.scrollTo(0, 0)")
            pg.wait_for_timeout(150)
        return self

    def crop(self, box, pad=0, ignore_sticky=()):
        """Crop document-coordinate box (x0, y0, x1, y1) from the best tile. Returns a PIL image or None.
        Picks a tile where the padded box is fully inside the viewport and not covered by a
        sticky/fixed overlay; falls back to the tile where the box is most centred."""
        x0, y0, x1, y1 = box
        px0, py0, px1, py1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
        cands = []
        for sy, img, overlays in self.tiles:
            vy0, vy1 = py0 - sy, py1 - sy
            if vy0 < 0 or vy1 > img.height:
                continue
            vx0, vx1 = px0, px1
            # a sticky/fixed element that contains the text itself (a sticky sidebar) is not an overlay for it
            covered = any(not (vx1 <= o[0] or vx0 >= o[2] or vy1 <= o[1] or vy0 >= o[3])
                          for o in (overlays or []) if not (len(o) > 4 and o[4] in ignore_sticky))
            centre = abs((vy0 + vy1) / 2 - img.height / 2)
            cands.append((1 if covered else 0, centre, sy, img))
        if not cands:
            # element taller than a viewport: use the tile containing its top
            for sy, img, overlays in self.tiles:
                if sy <= y0 < sy + img.height:
                    cands.append((0, 0, sy, img)); break
        if not cands:
            return None
        if ignore_sticky:
            # Text inside a sticky/fixed container stays at its viewport position while the window
            # scrolls, so its recorded document coordinates only match the first (unscrolled) tile.
            cands.sort(key=lambda c: (c[2], c[0], c[1]))
        else:
            cands.sort(key=lambda c: (c[0], c[1]))
        _, _, sy, img = cands[0]
        cx0 = max(0, int(x0 - pad)); cy0 = max(0, int(y0 - sy - pad))
        cx1 = min(img.width, int(x1 + pad) + 1); cy1 = min(img.height, int(y1 - sy + pad) + 1)
        if cx1 <= cx0 or cy1 <= cy0:
            return None
        return img.crop((cx0, cy0, cx1, cy1))


def _pixels(im):
    return list(im.get_flattened_data()) if hasattr(im, 'get_flattened_data') else list(im.getdata())


def _clusters(pixels, q=8):
    from collections import Counter
    cnt, sums = Counter(), {}
    for c in pixels:
        k = _quant(c, q)
        cnt[k] += 1
        s = sums.setdefault(k, [0, 0, 0])
        for i in range(3):
            s[i] += c[i]
    return [(tuple(v / n for v in sums[k]), n) for k, n in cnt.most_common()]


def _dist(a, b):
    return sum(abs(a[i] - b[i]) for i in range(3))


def check_page(pg, strict=False, slug=""):
    """Run both checks on an already loaded Playwright page. Returns a result dict.
    Leaves the page as it found it (scroll at top, no injected styles)."""
    # Settle first (scroll through the page so lazy images load and scroll-triggered entrance
    # animations start), then finish any running animations, then freeze, so text is not frozen
    # invisible at the start of a fade-in.
    pg.evaluate(SETTLE_JS)
    pg.wait_for_timeout(500)
    try:
        pg.evaluate("() => { for (const a of document.getAnimations()) { try { a.finish(); } catch (e) {} } }")
    except Exception:
        pass
    freeze = pg.add_style_tag(content=FREEZE_CSS)
    try:
        texts = pg.evaluate(COLLECT_JS)
        plain = Tiles(pg).capture()
        hidden = Tiles(pg).capture(hide_text=True)
        grey_plain = Tiles(pg).capture(grey=True)
        grey_hidden = Tiles(pg).capture(hide_text=True, grey=True)
        keys = pg.evaluate(KEY_JS)
        gone = pg.evaluate(GONE_JS)
    finally:
        try:
            freeze.evaluate("e => e.remove()")
        except Exception:
            pass

    fails, skipped = [], []
    for t, g in zip(texts, gone):
        if g:
            skipped.append(t); continue
        box = (t["x"], t["y"], t["x"] + t["w"], t["y"] + t["h"])
        ign = tuple(t.get("stickyIds") or ())
        bg_crop = hidden.crop(box, ignore_sticky=ign)
        fg_crop = plain.crop(box, ignore_sticky=ign)
        if bg_crop is None or fg_crop is None or bg_crop.size != fg_crop.size:
            skipped.append(t); continue
        bgp, fgp = _pixels(bg_crop), _pixels(fg_crop)
        glyph_idx = [i for i in range(len(bgp)) if _dist(bgp[i], fgp[i]) > 60]
        if len(glyph_idx) < 4:
            # glyphs not separable (e.g. text same colour as background is itself a failure, or not painted)
            glyph_idx = []
        bg_clusters = _clusters(bgp)
        if not bg_clusters:
            skipped.append(t); continue
        worst = None
        fg = _parse_rgb(t.get("color"))
        alpha = t["opacity"] * (t.get("color") or {}).get("a", 1)
        if glyph_idx:
            # The background is what is painted directly behind the glyph ink: the text-hidden
            # screenshot at the glyph pixels themselves (not neighbouring pixels, which can be a
            # chip border or outline). Small text is mostly antialiased, so the ink colour is the
            # element's computed colour (composited with its opacity), not a rendered pixel cluster.
            under = _clusters([bgp[i] for i in glyph_idx])
            total_under = sum(n for _, n in under)
            for bgc, n in under:
                if n < max(3, 0.10 * total_under):
                    continue
                if fg is not None:
                    ink = _over(fg, bgc, alpha) if alpha < 1 else fg
                else:
                    # unsupported paint (gradient, pattern): use the rendered glyph pixel farthest from the background
                    ink = max((c for c, _ in _clusters([fgp[i] for i in glyph_idx])), key=lambda c: contrast(c, bgc))
                cr = contrast(ink, bgc)
                if worst is None or cr < worst[0]:
                    worst = (cr, ink, bgc)
        if worst is None:
            if fg is None:
                skipped.append(t); continue
            bgc = bg_clusters[0][0]
            f = _over(fg, bgc, alpha) if alpha < 1 else fg
            worst = (contrast(f, bgc), f, bgc)
        cr, fgc, bgc = worst
        t["bg"] = _hex(bgc); t["fg"] = _hex(fgc); t["contrast"] = round(cr, 2)
        if cr < t["need"]:
            fails.append(t)

    grey = {"status": "warning", "items": [], "note": ""}
    if not keys:
        grey["note"] = "no headline-number block found (.kpis or aria-label 'Headline numbers'); key item not identified"
    else:
        worst_key = None
        for k in keys:
            box = (k["x"], k["y"], k["x"] + k["w"], k["y"] + k["h"])
            ign = tuple(k.get("stickyIds") or ())
            g_on = grey_plain.crop(box, ignore_sticky=ign)
            g_off = grey_hidden.crop(box, ignore_sticky=ign)
            ring_on = grey_plain.crop(box, pad=6, ignore_sticky=ign)
            if g_on is None or g_off is None or g_on.size != g_off.size:
                continue
            on, off = _pixels(g_on), _pixels(g_off)
            glyph_idx = [i for i in range(len(on)) if _dist(on[i], off[i]) > 40]
            if len(glyph_idx) < 3:
                # Glyphs barely change the pixels: either the key item is low contrast in greyscale, or it is not
                # painted. Estimate from the computed colour converted the way CSS grayscale(1) does (encoded sRGB).
                surround = _clusters(off)[0][0]
                kc = _parse_rgb(k.get("color"))
                if kc is None:
                    grey["items"].append({"text": k["text"], "sel": k["sel"], "glyph": "-", "surround": _hex(surround), "contrast": None,
                                          "ok": None, "note": "key item glyphs could not be separated from their background"})
                    continue
                alpha = k.get("opacity", 1) * (k.get("color") or {}).get("a", 1)
                glyph = _css_grey(_over(kc, surround, alpha) if alpha < 1 else kc)
                cr = contrast(glyph, surround)
                grey["items"].append({"text": k["text"], "sel": k["sel"], "glyph": _hex(glyph), "surround": _hex(surround),
                                      "contrast": round(cr, 2), "ok": cr >= 3,
                                      "note": "glyphs barely changed the pixels; estimated from the computed colour"})
                if worst_key is None or cr < worst_key:
                    worst_key = cr
                continue
            glyph = _clusters([on[i] for i in glyph_idx])[0][0]
            # surroundings: background inside the key box (gaps between glyphs) plus a ring around it
            glyph_set = set(glyph_idx)
            inner_bg = [off[i] for i in range(len(off)) if i not in glyph_set]
            ring = []
            if ring_on is not None:
                rp = ring_on.load(); W, H = ring_on.size
                # inner box = the key item itself, located inside the padded crop (padding is clamped at page edges)
                ix0, iy0 = int(k["x"]) - max(0, int(k["x"] - 6)), int(k["y"]) - max(0, int(k["y"] - 6))
                ix1, iy1 = ix0 + g_on.width, iy0 + g_on.height
                for y in range(H):
                    for x in range(W):
                        if ix0 <= x < ix1 and iy0 <= y < iy1:
                            continue
                        ring.append(rp[x, y])
            surround = _clusters(inner_bg + ring)[0][0]
            cr = contrast(glyph, surround)
            grey["items"].append({"text": k["text"], "sel": k["sel"], "glyph": _hex(glyph), "surround": _hex(surround),
                                  "contrast": round(cr, 2), "ok": cr >= 3})
            if worst_key is None or cr < worst_key:
                worst_key = cr
        measured = [i for i in grey["items"] if i["contrast"] is not None]
        if not measured:
            grey["note"] = "key item found but its glyphs could not be separated from the background"
        else:
            grey["worst"] = round(worst_key, 2)
            if worst_key < 3:
                grey["status"] = "fail"
            elif len(measured) < len(grey["items"]):
                grey["status"] = "warning"  # some key items could not be measured: do not report a pass
                grey["note"] = f"{len(grey['items']) - len(measured)} key item(s) could not be measured"
            else:
                grey["status"] = "pass"
    contrast_status = "pass" if not fails else "fail"
    hard = strict and (contrast_status == "fail" or grey["status"] == "fail")
    return {"slug": slug, "strict": strict, "textRuns": len(texts), "skipped": len(skipped),
            "contrast": {"status": contrast_status, "failing": len(fails),
                         "examples": sorted(fails, key=lambda t: t["contrast"])},
            "greyscale": grey, "exit": 1 if hard else 0}


def _css_grey(rgb):
    """Grey level produced by CSS filter: grayscale(1), applied to encoded sRGB channels."""
    g = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    return (g, g, g)


def _parse_rgb(c):
    if not c:
        return None
    return (c["r"], c["g"], c["b"])


def fmt(res):
    if "error" in res:
        return f"ERROR {res['slug']}: {res['error']}"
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
            from urllib.parse import urlparse
            slug = urlparse(u).path.strip("/").split("/")[-1] or "gallery-home"
            pg = None
            try:
                pg = b.new_page(viewport={"width": width, "height": 1000}, reduced_motion="reduce")  # end states of entrance animations
                pg.set_default_timeout(60000)
                pg.goto(u, wait_until="load", timeout=60000)
                pg.wait_for_timeout(wait_ms)
                r = check_page(pg, strict=strict, slug=slug)
            except Exception as e:  # keep going and keep earlier results if one page breaks
                # a page that could not be checked is an error; under --strict it fails the run
                r = {"slug": slug, "strict": strict, "error": f"{type(e).__name__}: {str(e)[:200]}", "exit": 1 if strict else 0}
            results.append(r)
            print(fmt(r), flush=True)  # live progress: one block per page as it finishes
            if pg is not None:
                try:
                    pg.close()
                except Exception:
                    pass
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
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)
    sys.exit(1 if any(r["exit"] for r in res) else 0)


if __name__ == "__main__":
    main()
