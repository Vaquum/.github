# /// script
# requires-python = ">=3.11"
# dependencies = ["fonttools==4.69.1", "brotli==1.2.1"]
# ///
"""Draw the figures of the landing page: uv run source/figures.py -> profile/figures/

Nothing is placed by eye and nothing is taken on trust. Each figure is computed from the recorded data in source/data/,
checks what it claims, and stops the program if a claim is false. Colour, type and motion are the tokens of the Vaquum
experience style guide.

Motion. A picture cannot answer a reader, so the page keeps one clock of 2,400 ms beats. In beat 0 the record prints, once.
In beats 1 to 7 the print head passes over the seven products in the order data flows through them, one at a time, and the
system drawing names the one being read. There are four rounds with a rest between them, and after a minute and a half
the page is still. A drawing is complete before and after its pass, values are never animated, and reduced motion settles
everything directly.
"""
import csv
import functools
import hashlib
import io
import json
import math
import struct
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fontTools.misc.transform import Transform
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

HERE = Path(__file__).parent
DATA, FONTS = HERE / 'data', HERE / 'fonts'
OUT = HERE.parent / 'profile' / 'figures'


def load(name):
    return json.loads((DATA / name).read_text())


# ---------------------------------------------------------------- colour: the two grounds of the style guide
NAVY, STOCK, SHEET = '#142038', '#F4F2EC', '#FBFAF6'
WHITE, INK, MUTED, SILVER = '#F7F6F2', '#0E1A2B', '#5E6977', '#AAB3BD'

GROUNDS = {
    'navy': {
        'field': NAVY, 'plot': NAVY, 'ink': WHITE, 'soft': SILVER, 'rule': WHITE, 'rule_opacity': .22, 'edge_opacity': .5,
        'gold': '#DFB967', 'fall': '#D89777', 'active': WHITE, 'on_active': INK,
        # Cube's unsigned magnitude on navy, nine stops from least to most
        'ramp': ['#26313A', '#364552', '#495D70', '#5F7A90', '#7897AF', '#96B2C8', '#B4CADB', '#D3E2EE', '#F1F6FA'],
    },
    'stock': {
        'field': STOCK, 'plot': SHEET, 'ink': INK, 'soft': MUTED, 'rule': INK, 'rule_opacity': .2, 'edge_opacity': .46,
        'gold': '#805A1B', 'fall': '#B3624B', 'active': NAVY, 'on_active': WHITE,
        'ramp': ['#E2E8EE', '#C9D3DD', '#A8B8C8', '#8299B0', '#5F7A95', '#435B76', '#2C4059', '#1A2B40', '#0E1A2B'],
    },
}


def to_lab(colour):
    def linear(v):
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    r, g, b = (linear(int(colour[i:i + 2], 16) / 255) for i in (1, 3, 5))
    # sRGB to XYZ, adapted to D50
    xyz = (.4360747 * r + .3850649 * g + .1430804 * b, .2225045 * r + .7168786 * g + .0606169 * b, .0139322 * r + .0971045 * g + .7141733 * b)
    fx, fy, fz = (t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116 for t in (v / w for v, w in zip(xyz, (.96422, 1, .82521))))
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def from_lab(L, a, b):
    fy = (L + 16) / 116
    x, y, z = ((t ** 3 if t ** 3 > 216 / 24389 else (116 * t - 16) * 27 / 24389) * w for t, w in zip((fy + a / 500, fy, fy - b / 200), (.96422, 1, .82521)))
    rgb = (3.1338561 * x - 1.6168667 * y - .4906146 * z, -.9787684 * x + 1.9161415 * y + .0334540 * z, .0719453 * x - .2289914 * y + 1.4052427 * z)

    def encode(v):
        v = min(1, max(0, v))
        return round(255 * (12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055))
    return '#%02X%02X%02X' % tuple(encode(v) for v in rgb)


def shade(ground, t):
    """The ramp's colour at t from 0 to 1, interpolated in CIE Lab as Cube does."""
    stops = GROUNDS[ground]['ramp']
    at = min(max(t, 0), 1) * (len(stops) - 1)
    k = min(int(at), len(stops) - 2)
    return from_lab(*(p + (q - p) * (at - k) for p, q in zip(to_lab(stops[k]), to_lab(stops[k + 1]))))


# ---------------------------------------------------------------- numbers and marks
def n(x, places=2):
    s = f'{x:.{places}f}'
    s = s.rstrip('0').rstrip('.') if '.' in s else s
    s = s.replace('0.', '.', 1) if s.startswith(('0.', '-0.')) else s
    return '0' if s in ('', '-0', '-') else s


def rect(x, y, w, h, fill='none', extra=''):
    return f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" fill="{fill}"{extra}/>'


def path(d, stroke='none', width=1., fill='none', extra=''):
    line = f' stroke="{stroke}" stroke-width="{n(width)}"' if stroke != 'none' else ''
    return f'<path d="{d}" fill="{fill}"{line}{extra}/>'


def polyline(points):
    """A path in relative steps of a tenth of a unit, which keeps a line of two thousand points small."""
    grid = [(round(x * 10), round(y * 10)) for x, y in points]
    d, (px, py) = f'M{n(grid[0][0] / 10, 1)} {n(grid[0][1] / 10, 1)}l', grid[0]
    for x, y in grid[1:]:
        if (x, y) != (px, py):
            d += f'{n((x - px) / 10, 1)} {n((y - py) / 10, 1)} '
            px, py = x, y
    return d.strip().replace(' -', '-')


# ---------------------------------------------------------------- type: outlines, because GitHub loads no font for a picture
FILES = {'archivo': 'archivo-latin-wdth-normal.woff2', 'mono': 'ibm-plex-mono-latin-500-normal.woff2'}
MONO = ('mono', None, None)
DISPLAY = ('archivo', 200, 125)
TITLE = ('archivo', 300, 125)
PROSE = ('archivo', 400, 100)


@functools.cache
def face(name, weight, width):
    font = TTFont(FONTS / FILES[name])
    if weight:
        font = instancer.instantiateVariableFont(font, {'wght': weight, 'wdth': width})
    tables = []
    if 'GPOS' in font:
        gpos = font['GPOS'].table
        wanted = {i for f in gpos.FeatureList.FeatureRecord if f.FeatureTag == 'kern' for i in f.Feature.LookupListIndex}
        for i in sorted(wanted):
            tables.append([getattr(s, 'ExtSubTable', s) for s in gpos.LookupList.Lookup[i].SubTable])
    return font.getGlyphSet(), font.getBestCmap(), font['head'].unitsPerEm, tables


def kern(tables, left, right):
    for lookup in tables:
        for s in lookup:
            if getattr(s, 'LookupType', 2) != 2 or left not in s.Coverage.glyphs:
                continue
            if s.Format == 1:
                for pair in s.PairSet[s.Coverage.glyphs.index(left)].PairValueRecord:
                    if pair.SecondGlyph == right:
                        return getattr(pair.Value1, 'XAdvance', 0) or 0
            else:
                record = s.Class1Record[s.ClassDef1.classDefs.get(left, 0)].Class2Record[s.ClassDef2.classDefs.get(right, 0)]
                return getattr(record.Value1, 'XAdvance', 0) or 0
    return 0


def width_of(s, size, style=MONO, track=.14):
    glyphs, cmap, upem, tables = face(*style)
    names = [cmap[ord(c)] for c in s.replace('→', '↑')]
    units = sum(glyphs[g].width for g in names) + sum(kern(tables, a, b) for a, b in zip(names, names[1:]))
    return units * size / upem + track * size * (len(s) - 1)


def text(x, y, s, size, fill, style=MONO, track=.14, anchor='start', extra=''):
    """Outlines on the baseline y. The anchor 'ink' puts the first letter's own edge on x, not its side bearing."""
    glyphs, cmap, upem, tables = face(*style)
    if anchor == 'ink':
        glyphs[cmap[ord(s[0])]].draw(box := BoundsPen(glyphs))
        x -= box.bounds[0] * size / upem
    elif anchor != 'start':
        x -= {'middle': .5, 'end': 1}[anchor] * width_of(s, size, style, track)
    d, scale, last = '', size / upem, None
    for c in s:
        g = cmap[ord('↑' if c == '→' else c)]
        x += kern(tables, last, g) * scale if last else 0
        place = Transform(scale, 0, 0, -scale, x, y)
        if c == '→':  # the Latin subset has no right arrow, so the up arrow takes a quarter turn about its centre
            glyphs[g].draw(box := BoundsPen(glyphs))
            cx, cy = (box.bounds[0] + box.bounds[2]) / 2, (box.bounds[1] + box.bounds[3]) / 2
            place = place.translate(cx, cy).rotate(-math.pi / 2).translate(-cx, -cy)
        pen = SVGPathPen(glyphs, ntos=lambda v: n(v, 1 if size > 60 else 2))
        glyphs[g].draw(TransformPen(pen, place))
        d += pen.getCommands()
        x += glyphs[g].width * scale + track * size
        last = g
    return f'<path d="{d}" fill="{fill}"{extra}/>'


# the Vaquum emblem on its own 1,024 grid
EMBLEM = ('M525 488A178 178 0 1 1 599 517L669 301H582.5ZM220.5 316H310L371 511L402.5 638H404.5L437 504Q473 526 511 532.5'
          'L450 721.5H381L399.5 779H512.5L572.5 595L636.5 615L575.5 804L519 786A94 94 0 1 1 348.5 712.5ZM262 386.5H291V625H262Z')


def emblem(x, y, height, fill):
    s = height / 697
    return f'<path transform="translate({n(x - 220 * s)} {n(y - 163 * s)}) scale({n(s, 4)})" fill-rule="evenodd" d="{EMBLEM}" fill="{fill}"/>'


# ---------------------------------------------------------------- motion: one clock, one sweep, one spring
BEAT, LEAD, ROUND, ROUNDS = 2.4, .22, 10, 4
SMOOTHSTEP = 'cubic-bezier(.33333,0,.66667,1)'  # exactly p² × (3 − 2p)
MOVING = '@media (prefers-reduced-motion:no-preference){%s}'


def spring(steps=32, seconds=.72):
    """The guide's spring, stiffness 180, damping 20, mass 1, as a CSS easing."""
    w, z = math.sqrt(180), 20 / (2 * math.sqrt(180))
    d = w * math.sqrt(1 - z * z)
    at = [1 - math.exp(-z * w * t) * (math.cos(d * t) + z * w / d * math.sin(d * t)) for t in (seconds * i / steps for i in range(steps + 1))]
    assert abs(at[-1] - 1) < .002
    return f'linear({",".join(n(v, 3) for v in at[:-1])},1)', seconds


def starts(beat, early=0.):
    return [BEAT * (beat + ROUND * k) - early for k in range(ROUNDS)]


def every(name, seconds, beat, early=0., timing='linear'):
    """One short animation for each round, so nothing runs, and nothing is repainted, between passes."""
    return ','.join(f'{name} {n(seconds)}s {timing} {n(t)}s' for t in starts(beat, early))


def sweep_css(beat, distance, axis='X'):
    whole = LEAD + BEAT + LEAD
    a, b = 100 * LEAD / whole, 100 * (LEAD + BEAT) / whole
    return '.pass{opacity:0}' + MOVING % (
        f'.pass{{animation:{every("pass", whole, beat, LEAD)}}}'
        f'@keyframes pass{{0%{{opacity:0;transform:none}}{n(a, 3)}%{{opacity:1;transform:none;animation-timing-function:{SMOOTHSTEP}}}'
        f'{n(b, 3)}%{{opacity:1;transform:translate{axis}({n(distance)}px)}}100%{{opacity:0;transform:translate{axis}({n(distance)}px)}}}}')


def swap(width):
    """Show the group .s in place of .w up to a width. Safari starts no animation in a group that began as display:none."""
    return f'.s{{visibility:hidden}}@media (max-width:{width}px){{.w{{visibility:hidden}}.s{{visibility:visible}}}}'


def svg(size, title, body, css=''):
    style = f'<style>{css}</style>' if css else ''
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size[0]} {size[1]}" role="img"><title>{title}</title>'
            f'{style}{"".join(body)}</svg>\n')


# ---------------------------------------------------------------- the record, under the dictum
LEVELS = (130000, 90000, 50000, 10000)
WORDS = ('DON’T', 'TRUST.', 'VERIFY.')
WAKE = 48  # columns the light trails behind the head


def record_marks(tones):
    """Every cell of the record as one upright tick on a grid of columns and rows, grouped by tone."""
    r = load('record.json')
    flat = r['cells']
    cells = [flat[i:i + 3] for i in range(0, len(flat), 3)]
    assert sum(r['tradesByColumn']) == r['trades'] == 6173120060
    assert abs(sum(c[2] for c in cells) - r['usdt']) < len(cells) / 2 and round(r['usdt']) == 5245163016011
    assert max(c[0] for c in cells) == r['cols'] - 1 and all(0 <= c[1] < r['rows'] for c in cells)
    usdt = sorted(c[2] for c in cells)
    median = usdt[len(usdt) // 2]
    top = math.log1p(usdt[-1] / median)
    groups = [[] for _ in range(tones)]
    for col, row, v in cells:
        groups[min(tones - 1, int(math.log1p(v / median) / top * tones))].append((col, row))
    return r, [''.join(f'M{c} {row}v.8' for c, row in sorted(g)) for g in groups]


def record(width, height, x0, x1, rules, size, base, labels, foot):
    """The dictum stands on the record. Its four rules are price levels, and each band holds exactly 40,000 USDT."""
    ink, soft, gold = WHITE, SILVER, '#DFB967'
    tones = 12
    r, marks = record_marks(tones)
    cw, band = (x1 - x0) / r['cols'], rules[1] - rules[0]
    assert all(abs(b - a - band) < 1e-9 for a, b in zip(rules, rules[1:]))
    rh = band / 40
    bottom = rules[3] + (LEVELS[3] - r['rowBase']) / 1000 * rh  # the price of row 0, on the scale the rules set
    top, tall, reach = rules[0] - 6, rules[3] - rules[0] + 12, x1 - x0
    wake = WAKE * cw

    # opacity .09 + .46 t at rest and .475 + .475 t in the wake, as on vaquum.fi
    css = ('svg{--a:.09;--b:.46}.w{--a:.475;--b:.475}' + ''.join(f'.t{k}{{stroke-opacity:calc(var(--a) + var(--b)*{n((k + .5) / tones, 3)})}}' for k in range(tones))
           + '.print{opacity:0}')
    ease, settle = spring()
    slide = f'animation-timing-function:{SMOOTHSTEP}'
    css += MOVING % (
        f'.print{{animation:print {n(BEAT + LEAD)}s linear both}}.still{{animation:still {n(BEAT + LEAD)}s linear both}}'
        f'.axis{{animation:axis {n(settle)}s {ease} {n(BEAT)}s both}}'
        f'@keyframes print{{0%{{opacity:1;transform:none;{slide}}}{n(100 * BEAT / (BEAT + LEAD), 3)}%{{opacity:1;transform:translateX({n(reach)}px)}}100%{{opacity:0;transform:translateX({n(reach)}px)}}}}'
        f'@keyframes still{{0%{{transform:none;{slide}}}{n(100 * BEAT / (BEAT + LEAD), 3)}%,100%{{transform:translateX({n(-reach)}px)}}}}'
        f'@keyframes axis{{from{{opacity:0}}}}')

    grid = f'transform="translate({n(x0 + cw / 2, 3)} {n(bottom - .1 * rh, 3)}) scale({n(cw, 5)} {n(-rh, 5)})"'
    body = [rect(0, 0, width, height, NAVY),
            f'<defs><g id="r" {grid} fill="none" stroke="{ink}" stroke-width=".62">' + ''.join(f'<path class="t{k}" d="{d}"/>' for k, d in enumerate(marks) if d) + '</g></defs>',
            '<use href="#r"/>']
    # the head: what is not printed yet is covered, and the last 48 columns stay bright
    windows = ''.join(f'<svg x="{n(x0 - wake * f)}" y="{n(top)}" width="{n(wake * f)}" height="{n(tall)}" overflow="hidden"><g class="still">'
                      f'<g transform="translate({n(wake * f - x0)} {n(-top)})"><use class="w" href="#r" opacity=".42"/></g></g></svg>' for f in (1, .62, .3))
    body.append(f'<g class="print">{rect(x0, top, width - x0, tall, NAVY)}{windows}{rect(x0 - .75, top, 1.5, tall, gold)}</g>')
    body += [rect(x0, y - .5, x1 - x0, 1, WHITE, ' fill-opacity=".22"') for y in rules]
    body += [text(x0, rules[0] + base + i * band, w, size, ink, DISPLAY, .04, 'ink') for i, w in enumerate(WORDS)]

    halo = f' stroke="{NAVY}" stroke-width="5" stroke-linejoin="round" paint-order="stroke"'
    # on a phone the words fill the width, and the prices would stand on them
    axis = [text(x1, y + labels * (1.72 if p == LEVELS[3] else 1.45), f'{p:,}' + (' USDT' if p == LEVELS[0] else ''), labels, soft, MONO, .02, 'end', halo) for p, y in zip(LEVELS, rules) if width > 800]
    body.append(f'<g class="axis">{"".join(axis)}</g>')
    t0 = datetime.fromisoformat(r['start']).replace(tzinfo=timezone.utc)
    for year in range(2021, 2027):
        x = x0 + (datetime(year, 1, 1, tzinfo=timezone.utc) - t0).total_seconds() / r['colSeconds'] * cw
        body += [rect(x, rules[3], 1.2, labels * .5, soft), text(x + labels * .42, rules[3] + labels * 1.72, str(year), labels, soft, MONO, .02)]
    return svg((width, height), 'Don’t trust. Verify. The words stand on every Binance BTCUSDT spot trade from 2021-01-01 to 2026-09-24, drawn as price over time.',
               body + foot(r, ink, soft), css)


def record_wide():
    x0, x1, rules = 20, 980, (72, 214, 356, 498)

    def foot(r, ink, soft):
        year = (x1 - x0) / r['cols'] * 365.25 * 86400 / r['colSeconds']
        y = 556
        return [emblem(x0, 18, 34, ink), text(x1, 44, 'BITCOIN RESEARCH AND TRADING · OPEN SOURCE', 14, soft, anchor='end'),
                text(x0, y, 'THE RECORD', 14, ink), text(x0 + year, y, '2021-01-01 → 2026-09-24 12:02 UTC', 14, soft, MONO, 0),
                text(x0 + 3 * year, y, f'{r["trades"]:,} trades', 14, soft, MONO, 0), text(x1, y, f'{r["usdt"]:,.0f} USDT', 14, soft, MONO, 0, 'end')]
    return record(1000, 580, x0, x1, rules, 127, 115.3, 13, foot)


def record_narrow():
    x0, x1, rules = 20, 620, (84, 224, 364, 504)

    def foot(r, ink, soft):
        lines = ('2021-01-01 → 2026-09-24 12:02 UTC', f'{r["trades"]:,} trades', f'{r["usdt"]:,.0f} USDT')
        return ([emblem(x0, 22, 42, ink), text(x1, 52, 'BITCOIN RESEARCH AND TRADING', 19, soft, track=.1, anchor='end'), text(x0, 588, 'THE RECORD', 20, ink)]
                + [text(x0, 620 + 30 * i, s, 21, soft, MONO, 0) for i, s in enumerate(lines)])
    return record(640, 706, x0, x1, rules, 126, 114, 18, foot)


# ---------------------------------------------------------------- the system, as data flows through it
PRODUCTS = ('ORIGO', 'LIMEN', 'NEXUS', 'PRAXIS', 'CUBE', 'COMPOSER', 'GRID')
FLOWS = ((0, 1), (1, 2), (2, 3), (3, 2), (0, 2), (0, 4), (0, 5), (1, 6))


def system(ground):
    """The seven products and what passes between them, from their READMEs as of 2026-10-29."""
    g = GROUNDS[ground]
    size = W, H = 1000, 384
    ink, soft, gold = g['ink'], g['soft'], g['gold']

    def layout(tag, boxes, edges, labels, name, numbered):
        defs = []
        for i, (x, y, w, h) in enumerate(boxes):
            assert width_of(PRODUCTS[i], name, TITLE, .05) < w - (54 if numbered else 20)
            word = text(x + 42 if numbered else x + w / 2, y + h / 2 + name * .355, PRODUCTS[i], name, 'inherit', TITLE, .05, 'start' if numbered else 'middle')
            number = text(x + 13, y + h / 2 + 5, f'0{i + 1}', 14, 'inherit', MONO, .1) if numbered else ''
            defs.append(f'<g id="{tag}n{i}"><g class="box">{rect(x, y, w, h, "inherit")}</g>{number}{word}</g>')
        for j, d in enumerate(edges):
            points = [tuple(map(float, p.split())) for p in d.split('L')]
            (px, py), (qx, qy) = points[-2:]
            ux, uy = (qx > px) - (qx < px), (qy > py) - (qy < py)
            head = f'M{n(qx - 7 * ux - 4.5 * uy)} {n(qy - 7 * uy - 4.5 * ux)}L{n(qx)} {n(qy)}L{n(qx - 7 * ux + 4.5 * uy)} {n(qy - 7 * uy + 4.5 * ux)}'
            line = 'L'.join(f'{n(x)} {n(y)}' for x, y in points)
            defs.append(f'<path id="{tag}e{j}" pathLength="1" d="M{line}" fill="none"/><path id="{tag}h{j}" d="{head}" fill="none"/>')
            if j in labels:
                defs.append(f'<g id="{tag}l{j}">{"".join(text(x, y, s, 14, "inherit", MONO, .1, a) for x, y, s, a in labels[j])}</g>')

        def use(kind, i, extra=''):
            return f'<use href="#{tag}{kind}{i}"{extra}/>'
        everything = (f'<g stroke="{g["rule"]}" stroke-opacity="{g["edge_opacity"]}" stroke-width="1.3">' + ''.join(use('e', j) + use('h', j) for j in range(len(edges))) + '</g>'
                      + f'<g fill="{soft}">' + ''.join(use('l', j) for j in labels) + '</g>'
                      + f'<g class="rest" fill="{ink}">' + ''.join(use('n', i) for i in range(7)) + '</g>')
        rounds = []
        for i in range(7):
            linked = [j for j, f in enumerate(FLOWS) if i in f]
            near = sorted({k for j in linked for k in FLOWS[j]} - {i})
            rounds.append(
                f'<g class="beat b{i + 1}">{rect(0, 0, W, H, g["plot"])}<use href="#{tag}all" opacity=".2"/>'
                f'<g stroke="{gold}" stroke-width="2">' + ''.join(use('e', j, ' class="flow"') + use('h', j, ' class="tip"') for j in linked) + '</g>'
                f'<g fill="{gold}">' + ''.join(use('l', j) for j in linked if j in labels) + '</g>'
                f'<g class="rest" fill="{ink}">' + ''.join(use('n', k) for k in near) + '</g>'
                f'<g class="on" fill="{g["on_active"]}">{use("n", i)}</g></g>')
        return f'<g class="{tag}"><defs>{"".join(defs)}<g id="{tag}all">{everything}</g></defs><use href="#{tag}all"/>{"".join(rounds)}</g>'

    # wide: the loop reads left to right, and each instrument stands under what it reads
    w, h, y, low, lane, arc = 160, 56, 132, 300, 250, 86
    X = [20 + i * (960 - w) / 3 for i in range(4)]
    mid = y + h / 2
    edges = (f'{X[0] + w} {mid}L{X[1]} {mid}', f'{X[1] + w} {mid}L{X[2]} {mid}', f'{X[2] + w} {mid - 10}L{X[3]} {mid - 10}', f'{X[3]} {mid + 10}L{X[2] + w} {mid + 10}',
             f'{X[0] + w / 2} {y}L{X[0] + w / 2} {arc}L{X[2] + w / 2} {arc}L{X[2] + w / 2} {y}', f'{X[0] + 32} {y + h}L{X[0] + 32} {low}',
             f'{X[0] + w - 24} {y + h}L{X[0] + w - 24} {lane}L{X[1] + 52} {lane}L{X[1] + 52} {low}', f'{X[1] + w - 24} {y + h}L{X[1] + w - 24} {lane}L{X[2] + 52} {lane}L{X[2] + 52} {low}')
    g1, g2, g3 = ((X[i] + w + X[i + 1]) / 2 for i in range(3))
    labels = {0: ((g1, mid - 11, 'MARKET', 'middle'), (g1, mid + 22, 'DATA', 'middle')), 1: ((g2, mid - 11, 'SIGNALS', 'middle'), (g2, mid + 22, 'COHORTS', 'middle')),
              2: ((g3, mid - 38, 'TRADE', 'middle'), (g3, mid - 21, 'COMMANDS', 'middle')), 3: ((g3, mid + 32, 'TRADE', 'middle'), (g3, mid + 49, 'OUTCOMES', 'middle')),
              4: ((X[1] + w / 2, arc - 11, 'MARKET DATA', 'middle'),), 5: ((X[0] + 43, 234, 'RAW', 'start'), (X[0] + 43, 251, 'TRADES', 'start')),
              6: ((X[0] + w - 12, lane - 11, 'KLINES', 'start'),), 7: ((X[1] + w - 12, lane - 11, 'SWEEP RESULTS', 'start'),)}
    wide = layout('w', [(x, y, w, h) for x in X] + [(X[0], low, w, h), (X[1], low, 206, h), (X[2], low, w, h)], edges, labels, 19, True)

    # narrow: the same drawing with larger names, for a phone
    w, h, y, low, lane, arc = 186, 84, 88, 274, 223, 42
    X = [16 + i * (968 - w) / 3 for i in range(4)]
    mid = y + h / 2
    edges = (f'{X[0] + w} {mid}L{X[1]} {mid}', f'{X[1] + w} {mid}L{X[2]} {mid}', f'{X[2] + w} {mid - 15}L{X[3]} {mid - 15}', f'{X[3]} {mid + 15}L{X[2] + w} {mid + 15}',
             f'{X[0] + w / 2} {y}L{X[0] + w / 2} {arc}L{X[2] + w / 2} {arc}L{X[2] + w / 2} {y}', f'{X[0] + 48} {y + h}L{X[0] + 48} {low}',
             f'{X[0] + w - 36} {y + h}L{X[0] + w - 36} {lane}L{X[1] + 80} {lane}L{X[1] + 80} {low}', f'{X[1] + w - 36} {y + h}L{X[1] + w - 36} {lane}L{X[2] + 112} {lane}L{X[2] + 112} {low}')
    narrow = layout('s', [(x, y, w, h) for x in X] + [(X[0], low, w, h), (X[1], low, 286, h), (X[2] + 64, low, w, h)], edges, {}, 33, False)

    hold = BEAT + LEAD
    css = (swap(520) + '.beat{opacity:0}'
           # only a custom property reaches the inside of a reused shape
           f'.box{{stroke-width:1.3;fill:var(--f);stroke:var(--s);stroke-opacity:var(--o)}}.rest{{--f:{g["plot"]};--s:{g["rule"]};--o:{g["edge_opacity"]}}}.on{{--f:{g["active"]};--s:{g["active"]};--o:1}}')
    css += MOVING % (''.join(f'.b{i}{{animation:{every("beat", hold, i)}}}.b{i} .flow{{stroke-dasharray:1;animation:{every("flow", 1.1, i, 0, SMOOTHSTEP)}}}.b{i} .tip{{animation:{every("tip", 1.1, i)}}}' for i in range(1, 8))
                     + f'@keyframes beat{{0%{{opacity:0}}{n(100 * LEAD / hold, 2)}%,{n(100 * BEAT / hold, 2)}%{{opacity:1}}100%{{opacity:0}}}}'
                     '@keyframes flow{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}@keyframes tip{0%,80%{opacity:0}100%{opacity:1}}')
    body = [rect(0, 0, W, H, g['plot']), wide, narrow,
            f'<g class="w">{text(20, 34, "THE SYSTEM · DATA FLOW", 14, soft, MONO, .1)}{text(980, 34, "SOURCE · REPOSITORY READMES · 2026-10-29", 14, soft, MONO, .1, "end")}</g>',
            rect(.5, .5, W - 1, H - 1, 'none', f' stroke="{g["rule"]}" stroke-opacity="{g["rule_opacity"]}"')]
    return svg(size, 'Market data flows from Origo through Limen and Nexus to Praxis, and trade outcomes return to Nexus. Cube and Composer read Origo. Grid reads Limen.', body, css)


# ---------------------------------------------------------------- one plate for each product
def plate(ground, number, role, caption, key, title, marks, x0, x1, size=(480, 340), foot=44, axis='X'):
    """A product's name over its own evidence. One mark in it is gold, and the end of the caption names that mark.

    The head passes from x0 to x1, or from top to bottom, in the product's beat.
    """
    g = GROUNDS[ground]
    (W, H), top = size, 92
    floor, name = H - foot, PRODUCTS[number - 1]
    assert 56 + width_of(name, 34, TITLE, .08) < W - 20 and width_of(caption, 14, MONO, .08) + width_of(key, 14, MONO, .08) < W - 40 - 24
    rule = f' fill-opacity="{g["rule_opacity"]}"'
    if axis == 'X':
        cover = rect(x0, top + 1, W - x0, floor - top - 1.5, g['plot'], ' fill-opacity=".84"') + rect(x0 - .9, top + 1, 1.8, floor - top - 1.5, g['gold'])
        css = sweep_css(number, x1 - x0)
    else:
        cover = rect(0, top + 1, W, floor - top - 1.5, g['plot'], ' fill-opacity=".84"') + rect(0, top + .1, W, 1.8, g['gold'])
        css = sweep_css(number, floor - top - 1, 'Y')
    css += swap(230 if W < 600 else 460) + f'.lit{{fill:{g["soft"]}}}'
    css += MOVING % (f'.lit{{animation:{every("lit", BEAT + LEAD, number)}}}@keyframes lit{{{n(100 * LEAD / (BEAT + LEAD), 2)}%,{n(100 * BEAT / (BEAT + LEAD), 2)}%{{fill:{g["gold"]}}}}}')
    body = [rect(0, 0, W, H, g['field']), rect(0, top, W, floor - top, g['plot']) if g['plot'] != g['field'] else '',
            f'<svg x="0" y="{top}" width="{W}" height="{floor - top}" viewBox="0 {top} {W} {floor - top}" overflow="hidden">', *marks, f'<g class="pass">{cover}</g></svg>',
            f'<g class="w"><g class="lit">{text(20, 38, f"0{number}", 14, "inherit")}{text(58, 73, role, 14, "inherit")}</g>{text(56, 46, name, 34, g["ink"], TITLE, .08)}'
            f'{text(20, H - foot / 2 + 5, caption, 14, g["soft"], MONO, .08)}{text(W - 20, H - foot / 2 + 5, key, 14, g["gold"], MONO, .08, "end")}</g>',
            f'<g class="s">{text(20, 62, name, 50 if W < 600 else 62, g["ink"], TITLE, .06)}{text(20, H - foot / 2 + 10, key, 28, g["gold"], MONO, .02)}</g>',
            rect(0, top - .5, W, 1, g['rule'], rule), rect(0, floor - .5, W, 1, g['rule'], rule)]
    return svg(size, title, body, css)


def origo(ground):
    """Every trade of the first day of BTCUSDT on Binance, and the four bars of a million USDT cut from them."""
    g = GROUNDS[ground]
    name = 'BTCUSDT-trades-2017-08-17.zip'
    body = (DATA / name).read_bytes()
    assert hashlib.sha256(body).hexdigest() == (DATA / f'{name}.CHECKSUM').read_text().split()[0]
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        rows = list(csv.reader(io.TextIOWrapper(archive.open(archive.namelist()[0]))))
    trades = [(int(r[4]), float(r[1]), float(r[2]), float(r[3])) for r in rows if r[0].isdigit()]
    day = int(datetime(2017, 8, 17, tzinfo=timezone.utc).timestamp() * 1000)
    assert len(trades) == 3427 and trades[0][:3] == (day + (4 * 3600 + 28) * 1000 + 322, 4261.48, .1)
    assert all(day <= t[0] < day + 86400000 for t in trades)
    x0, x1 = 20, 460

    def at(t, price):
        return x0 + (t - day) / 86400000 * (x1 - x0), 286 - (price - 4180) / 320 * 180
    # a dollar bar opens each time another million USDT has traded since midnight; a trade is never split
    bars, before = {}, 0
    for t in trades:
        bars.setdefault(int(before // 1e6), []).append(t)
        before += t[3]
    assert len(bars) == 4 and sum(map(len, bars.values())) == 3427
    marks = []
    for b in bars.values():
        (left, high), (right, low) = at(b[0][0], max(t[1] for t in b)), at(b[-1][0], min(t[1] for t in b))
        marks.append(rect(left, high, right - left, low - high, g['ink'], f' fill-opacity=".07" stroke="{g["rule"]}" stroke-opacity="{g["edge_opacity"]}"'))
    largest = max(t[2] for t in trades)
    dots = {}
    for t in trades:
        x, y = at(t[0], t[1])
        radius = round((.8 + 2.3 * math.sqrt(t[2] / largest)) * 2.5) / 2.5
        dots.setdefault(radius, set()).add((round(x * 2) / 2, round(y * 2) / 2))
    marks += [path(''.join(f'M{n(x)} {n(y)}h0' for x, y in sorted(p)), g['ink'], 2 * r, extra=' stroke-linecap="round" stroke-opacity=".72"') for r, p in sorted(dots.items())]
    x, y = at(*trades[0][:2])
    marks.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="7" fill="none" stroke="{g["gold"]}" stroke-width="1.6"/>')
    return plate(ground, 1, 'THE DATA LAYER', '2017-08-17 · 3,427 TRADES', 'FIRST AT 04:00:28', 'Every trade of 2017-08-17, the first day of BTCUSDT on Binance, and the four bars of a million USDT cut from them.', marks, x0, x1)


def limen(ground):
    """The research book's experiment: fit on the past, choose on what follows, forecast what research never saw."""
    g, d = GROUNDS[ground], load('limen.json')
    op, close = ([v / 100 for v in d[k]] for k in ('open', 'close'))
    assert len(close) == 1920

    def part(lo, hi, w):
        at = range(lo + 12, hi - 1)
        return [close[i] / close[i - w] - 1 for i in at], [close[i + 1] / op[i + 1] - 1 for i in at]

    def fit(x, y, alpha):
        centre = math.fsum(x) / len(x)
        scale = math.sqrt(math.fsum((v - centre) ** 2 for v in x) / len(x))
        z, mean = [(v - centre) / scale for v in x], math.fsum(y) / len(y)
        slope = math.fsum(a * (b - mean) for a, b in zip(z, y)) / (math.fsum(a * a for a in z) + alpha)
        return lambda m: (m - centre) / scale * slope + mean

    def score(model, x, y):
        side = [math.copysign(1, model(m)) if model(m) else 0 for m in x]
        return math.fsum(s * v - abs(s) * .0002 for s, v in zip(side, y)) / len(x)
    record = d['record']
    models = {(w, a): fit(*part(0, 960, w), a) for w in (4, 12) for a in (.1, 1)}
    scores = {k: score(m, *part(960, 1440, k[0])) for k, m in models.items()}
    assert all(math.isclose(scores[s['window'], s['alpha']], s['validation_net_return'], rel_tol=1e-9) for s in record['scores'])
    kept = [max((k for k in models if k[0] == w), key=lambda k: (scores[k], -k[1])) for w in (4, 12)]
    assert kept == [(s['window'], s['alpha']) for s in record['summary']['selected']]
    later = [sum(models[k](close[i] / close[i - k[0]] - 1) for k in kept) / 2 for i in range(1440, 1920)]
    assert math.isclose(later[-1], record['retained_last_prediction'], rel_tol=1e-9)

    x0, x1, gap = 20, 460, 16
    step = (x1 - x0 - 2 * gap) / 1920
    low, high = min(close), max(close)
    parts, marks = ((0, 960, 'FIT'), (960, 1440, 'CHOOSE'), (1440, 1920, 'LATER')), []
    for k, (a, b, name) in enumerate(parts):
        left, right = x0 + a * step + k * gap, x0 + b * step + k * gap
        colour = g['ink'] if k == 2 else g['soft']
        marks += [text(left, 114, name, 13, g['ink'] if k == 2 else g['soft'], MONO, .1), rect(left, 122, right - left, 1, g['rule'], f' fill-opacity="{g["rule_opacity"] * 1.6}"'),
                  path(polyline([(left + (i - a + .5) * step, 222 - (close[i] - low) / (high - low) * 88) for i in range(a, b)]), colour, 1.5, extra=' stroke-linejoin="round"')]
    left, most = x0 + 1440 * step + 2 * gap, max(map(abs, later))
    marks += [rect(left, 259.5, 480 * step, 1, g['rule'], f' fill-opacity="{g["rule_opacity"] * 1.6}"'),
              path(''.join(f'M{n(left + (i + .5) * step)} 260v{n(-v / most * 26)}' for i, v in enumerate(later)), g['gold'], .5)]
    return plate(ground, 2, 'THE RESEARCH ENGINE', '1,920 BARS · 3 PARTS', '480 FORECASTS', 'Bitcoin’s price in 1,920 quarter-hours, split in three: 960 bars to fit, 480 to choose, and 480 research never saw, with their forecasts.', marks, x0, x1)


STAGES = ('INTAKE', 'RISK', 'PRICE', 'CAPITAL', 'HEALTH', 'PLATFORM_LIMITS')


def nexus(ground):
    """One decision and six single changes to it. Each change is refused at a different one of the six checks."""
    g, d = GROUNDS[ground], load('nexus.json')
    allowed, refused = d['variants'][0], d['variants'][1:]
    assert allowed['allowed'] and [v['stage'] for v in refused] == list(STAGES) and not any(v['allowed'] for v in refused)
    limits, price, pool = d['limits'], float(d['reference']), float(d['pool'])
    assert 250 > float(limits['max_rolling_loss_24h']) and 6 > float(limits['book_staleness_max_seconds']) and 1500 > float(limits['latency_ms'][1])
    assert .02 * price / pool > .15 > .01 * price / pool and .045 + .01 > float(limits['max_position']) > .01
    x0, x1, first, pitch = 20, 460, 84, 64
    gate = [first + i * pitch for i in range(6)]
    row = [148 + i * 22 for i in range(7)]
    marks = [text(x, 113 if i % 2 == 0 else 129, s.replace('PLATFORM_', ''), 13, g['soft'], MONO, .06, 'middle') for i, (x, s) in enumerate(zip(gate, STAGES))]
    marks += [path(''.join(f'M{x} {118 if i % 2 == 0 else 134}V{row[-1] + 9}' for i, x in enumerate(gate)), g['rule'], 1, extra=f' stroke-opacity="{g["edge_opacity"]}"')]
    for y, v in zip(row, refused):
        x = gate[STAGES.index(v['stage'])]
        marks.append(path(f'M{x0} {y}H{x - 9}', g['ink'], 1.6))
        marks.append(path(f'M{x - 5.5} {y - 5.5}l11 11m0-11l-11 11', g['ink'], 1.8))
        marks += [f'<circle cx="{q}" cy="{y}" r="2.6" fill="{g["ink"]}"/>' for q in gate[:STAGES.index(v['stage'])]]
    y = row[-1]
    marks.append(path(f'M{x0} {y}H{x1 - 1}M{x1 - 9} {y - 5.5}L{x1 - 1} {y}L{x1 - 9} {y + 5.5}', g['gold'], 2.2))
    marks += [f'<circle cx="{q}" cy="{y}" r="3.6" fill="{g["gold"]}"/>' for q in gate]
    return plate(ground, 3, 'THE DECISION LAYER', '7 DECISIONS · 6 CHECKS', '1 SENT', 'Seven decisions run through six checks. Six are refused, each at a different check. One passes them all.', marks, x0, x1)


def praxis(ground):
    """The five rows one paper order wrote to the Event Spine, and the hash that ties each row to the one before it."""
    g, d = GROUNDS[ground], load('praxis.json')
    previous = hashlib.sha256(b'praxis.spine.chain.v1.genesis').hexdigest()
    assert previous == d['genesis']
    marks, top, tall, pitch = [], 101, 33, 38
    for i, r in enumerate(d['rows']):
        parts = [p.encode() for p in ('praxis.spine.chain.v1', '1', r['prev'], str(r['seq']), str(r['epoch']), r['timestamp'], r['type'], r['payload'])]
        assert r['prev'] == previous and hashlib.sha256(b''.join(struct.pack('>Q', len(p)) + p for p in parts)).hexdigest() == r['hash']
        previous, y = r['hash'], top + i * pitch
        marks += [rect(20.5, y, 439, tall, 'none', f' stroke="{g["rule"]}" stroke-opacity="{g["edge_opacity"]}"'), text(33, y + 21.5, str(r['seq']), 13, g['soft']),
                  text(54, y + 22.5, r['type'], 17, g['ink'], PROSE, 0), text(446, y + 14, f'prev {r["prev"][:12]}', 12, g['soft'], MONO, 0, 'end'), text(446, y + 28, f'hash {r["hash"][:12]}', 12, g['ink'], MONO, 0, 'end')]
        if i:
            marks.append(path(f'M449.5 {n(y - pitch + 24)}H454V{n(y + 10)}H449.5', g['gold'], 1.6))
    assert len(d['rows']) == 5
    return plate(ground, 4, 'THE EXECUTION SYSTEM', '1 ORDER · 5 ROWS', '1 CHAIN', 'The five rows one order wrote to the Event Spine. The hash of each row is the first thing the next row records.', marks, 0, 0, axis='Y')


def cube(ground):
    """One day of trades counted into cells, and the same count seen from the side and from below."""
    g, d = GROUNDS[ground], load('cube.json')
    cells = [d['flat'][i:i + 6] for i in range(0, len(d['flat']), 6)]
    assert sum(c[4] for c in cells) == d['totals']['trades'] == 3475972
    assert abs(sum(c[2] for c in cells) - d['totals']['volume']) <= len(cells) / 2  # each cell is rounded to a whole USDT
    cols, rows = d['cols'], d['rows']
    by_row, by_col = [0] * rows, [0] * cols
    for c in cells:
        by_row[c[1]] += c[2]
        by_col[c[0]] += c[2]
    seat = by_row.index(max(by_row))
    assert d['rowBase'] + (seat + .5) * d['rowUSDT'] == d['profile']['pocPrice'] and sum(by_row) == sum(by_col)
    traded = sorted(c[2] for c in cells if c[2])
    median = traded[len(traded) // 2]
    most = math.log1p(traded[-1] / median)
    x0, x1, y0, cell = 20, 820, 104, 7.2
    cw = (x1 - x0) / cols
    tones = {}
    for c in cells:
        if c[2]:
            t = round(math.log1p(c[2] / median) / most * 24) / 24
            tones.setdefault(t, []).append(f'M{n(x0 + c[0] * cw + .4)} {n(y0 + (rows - 1 - c[1]) * cell + .4)}h{n(cw - .8)}v{n(cell - .8)}h{n(.8 - cw)}z')
    marks = [path(''.join(p), fill=shade(ground, t)) for t, p in sorted(tones.items())]
    floor, plan = y0 + rows * cell, 362
    y = y0 + (rows - .5 - seat) * cell
    side = [(i, v / max(by_row) * 140) for i, v in enumerate(by_row) if v]
    under = [(i, v / max(by_col) * 50) for i, v in enumerate(by_col) if v]
    solid = shade(ground, .627)
    marks += [path(''.join(f'M840 {n(y0 + (rows - 1 - i) * cell + .5)}h{n(v)}v{n(cell - 1)}h{n(-v)}z' for i, v in side if i != seat), fill=solid),
              path(''.join(f'M{n(x0 + i * cw + .5)} {plan}h{n(cw - 1)}v{n(-v)}h{n(1 - cw)}z' for i, v in under), fill=solid),
              path(f'M{x0} {n(y)}H{x1}', g['gold'], 1.4), rect(840, y - cell / 2 + .5, 140, cell - 1, g['gold']),
              rect(x0, floor + 6, x1 - x0, 1, g['rule'], f' fill-opacity="{g["rule_opacity"]}"'), rect(830, y0, 1, floor - y0, g['rule'], f' fill-opacity="{g["rule_opacity"]}"')]
    marks += [text(840, plan - 20, 'THREE VIEWS', 14, g['soft'], MONO, .08), text(840, plan, 'ONE COUNT', 14, g['soft'], MONO, .08)]
    return plate(ground, 5, 'THE MARKET STATE CUBE', '3,475,972 TRADES · 24 HOURS TO 2026-09-24 12:00 UTC · 15 MIN × 125 USDT', f'MOST TRADED {d["profile"]["pocPrice"]:,.2f}', 'One day of BTCUSDT trades counted into cells of 15 minutes by 125 USDT. The same count, seen from the side, is the volume at each price, and from below, the volume in each quarter-hour.', marks, x0, x1, (1000, 416))


def composer(ground):
    """Two drawn bars, and what the next six did each time history drew the same two."""
    g, d = GROUNDS[ground], load('composer.json')
    windows, followed = d['windows'], []
    assert d['code'] == 'g1:o:1,3,4,5,u;0,2,4,6,d' and len(windows) == d['twins'] == 1741
    for w in windows:
        o1, h1, l1, c1, o2, h2, l2, c2 = w[:8]
        levels = sorted({o1, h1, l1, c1, o2, h2, l2, c2})
        assert [levels.index(v) for v in (l1, o1, c1, h1, l2, c2, o2, h2)] == [1, 3, 4, 5, 0, 2, 4, 6]
        if len(w) == 14:
            followed.append([v / max(h1, h2) for v in w[8:]])
    assert len(followed) == d['followed'] == 1739

    # the value at the nearest rank, halves up, as Composer takes it
    ranks = [int(q * (len(followed) - 1) + .5) for q in (.1, .25, .5, .75, .9)]
    fan = [[sorted(f[j] for f in followed)[r] for r in ranks] for j in range(6)]
    assert all(math.isclose(a, b, abs_tol=1e-6) for mine, theirs in zip(fan, d['fan']) for a, b in zip(mine, theirs))

    x0, x1 = 20, 460
    low, high = min(b['v'][0] for b in d['drawn']), max(b['v'][3] for b in d['drawn'])

    def Y(v):
        return 275 - (v + 1.5) / 3.75 * 172
    marks = [path(f'M{x0} {n(Y(v))}H{x1}', g['rule'], 1, extra=f' stroke-opacity="{g["edge_opacity"]}" stroke-dasharray="2 5"') for v in (0, 1)]
    for x, b in zip((52, 96), d['drawn']):
        a, p, q, z = (Y((v - low) / (high - low)) for v in b['v'])
        up = b['d'] == 'u'
        marks += [path(f'M{x} {n(z)}V{n(q)}M{x} {n(p)}V{n(a)}', g['ink'] if up else g['fall'], 1.8), rect(x - 13, q, 26, p - q, 'none' if up else g['fall'], f' stroke="{g["ink"] if up else g["fall"]}" stroke-width="1.8"')]
    start = (122, Y((d['drawn'][1]['v'][1] - low) / (high - low)))
    X = [start[0] + (x1 - start[0]) / 6 * (j + 1) for j in range(6)]

    def band(a, b):
        up, down = [(x, Y(f[a])) for x, f in zip(X, fan)], [(x, Y(f[b])) for x, f in zip(X, fan)]
        return 'M' + 'L'.join(f'{n(x)} {n(y)}' for x, y in [start, *up, *down[::-1]]) + 'Z'
    marks += [path(band(0, 4), fill=g['ink'], extra=' fill-opacity=".13"'), path(band(1, 3), fill=g['ink'], extra=' fill-opacity=".2"'),
              path('M' + 'L'.join(f'{n(x)} {n(y)}' for x, y in [start, *((x, Y(f[2])) for x, f in zip(X, fan))]), g['gold'], 2.2)]
    marks += [text(x, 288, f'+{j + 1}', 12, g['soft'], MONO, 0, 'middle' if j < 5 else 'end') for j, x in enumerate(X)]
    marks += [text(x0, Y(1) - 6, 'HIGH', 12, g['soft'], MONO, .08), text(x0, Y(0) + 15, 'LOW', 12, g['soft'], MONO, .08)]
    return plate(ground, 6, 'THE PATTERN COMPOSER', '1,741 TWINS · THE NEXT 6 BARS', 'MEDIAN', 'Two drawn bars, a rise and a fall that covers it, and the spread of the six closes that followed the same two bars in BTCUSDT history.', marks, x0, x1)


def beta_inc(x, a, b):
    """The regularized incomplete beta function, by Lentz's continued fraction."""
    if x <= 0 or x >= 1:
        return min(max(x, 0), 1)
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x >= (a + 1) / (a + b + 2):
        return 1 - beta_inc(1 - x, b, a)
    c, t = 1, 1 / (1 - (a + b) * x / (a + 1))
    h = t
    for m in range(1, 10000):
        for term in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)), -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            t, c = 1 / (1 + term * t), 1 + term / c
            h *= t * c
        if abs(t * c - 1) < 1e-15:
            return front * h / a
    raise ArithmeticError('the incomplete beta did not converge')


def grid(ground):
    """Thirty-seven parameters tested on one sweep, and the line a result must clear to count."""
    g, d = GROUNDS[ground], load('grid.json')
    y = d['needle']['values']
    assert d['rows'] == len(y) == 200 and len(d['parameters']) == 37
    tests = []
    for p in d['parameters']:
        groups = [[v for v, c in zip(y, p['codes']) if c == k] for k in range(p['values'])]
        groups = [q for q in groups if q]
        size, mean = sum(map(len, groups)), math.fsum(y) / len(y)
        assert size == 200
        between = math.fsum(len(q) * (math.fsum(q) / len(q) - mean) ** 2 for q in groups)
        within = math.fsum((v - math.fsum(q) / len(q)) ** 2 for q in groups for v in q)
        d1, d2 = len(groups) - 1, size - len(groups)
        f = between / d1 / (within / d2)
        tests.append((beta_inc(d2 / (d2 + d1 * f), d2 / 2, d1 / 2), p['id']))
    tests.sort()
    # Benjamini–Hochberg at .05: the largest rank whose p lies under the line, and every rank before it
    passing = max((r for r, (p, _) in enumerate(tests, 1) if p <= .05 * r / 37), default=0)
    assert [name for _, name in tests[:passing]] == ['use_calibration', 'class_weight']
    x0, x1, top = 20, 460, 6

    def at(rank, p):
        return x0 + 12 + (rank - 1) / 36 * (x1 - x0 - 24), 284 - min(-math.log10(p), top) / top * 176
    line = [at(r, .05 * r / 37) for r in range(1, 38)]
    marks = [path(f'M{x0} {n(at(1, 1)[1])}H{x1}', g['rule'], 1, extra=f' stroke-opacity="{g["edge_opacity"]}"'), path('M' + 'L'.join(f'{n(a)} {n(b)}' for a, b in line), g['gold'], 1.6)]
    for r, (p, name) in enumerate(tests, 1):
        a, b = at(r, p)
        inside = r <= passing
        marks.append(path(f'M{n(a)} {n(b)}V{n(at(1, 1)[1])}', g['gold'] if inside else g['rule'], 1.2, extra='' if inside else f' stroke-opacity="{g["edge_opacity"]}"'))
        marks.append(f'<circle cx="{n(a)}" cy="{n(b)}" r="{5 if inside else 3.2}" fill="{g["gold"] if inside else g["ink"]}"/>')
        if inside:
            marks.append(text(a + 13, b + 4.5, name, 14, g['gold'], MONO, 0))
    marks.append(text(x1, line[-1][1] - 12, 'BENJAMINI–HOCHBERG · Q 0.05', 12, g['soft'], MONO, .06, 'end'))
    return plate(ground, 7, 'THE SWEEP MONITOR', '37 PARAMETERS · 200 ROUNDS', '2 PASS', 'Thirty-seven parameters of one sweep, ordered by how strongly each moves the outcome. Two clear the Benjamini–Hochberg line. The other 35 are within noise.', marks, x0, x1)


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    drawn = {'record.svg': record_wide(), 'record-narrow.svg': record_narrow()}
    for ground in GROUNDS:
        for figure in (system, origo, limen, nexus, praxis, cube, composer, grid):
            drawn[f'{figure.__name__}-{ground}.svg'] = figure(ground)
    for name, body in drawn.items():
        (OUT / name).write_text(body)
        print(f'{name:22}{len(body.encode()):>9,} bytes')
