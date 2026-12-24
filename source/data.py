"""Cut the recorded data the figures draw: python3 source/data.py -> source/data/

Everything comes from the public files vaquum.fi serves to its own pages. Each one is pinned by its SHA-256, and the
program stops if a file is not the one the figures were drawn from. It keeps what the figures need and drops the rest.
"""
import hashlib
import json
import urllib.request
from pathlib import Path

SITE = 'https://vaquum.fi/assets/'
OUT = Path(__file__).parent / 'data'
PINS = {
    'record.js': '4e1e3ef4309ce86ecca4f92bcf8eaf812b41fccbd9cca9066ed4dd6e0c3a8df3',
    'cube-record.js': '0866a654ca9d9abc11f43e6353fd6f00abdbe276d49356bb818d3c04dcfcbe37',
    'praxis-record.js': '9fe5678a7bbd4fbb65a5d55c866a86f86542180a683b88e4a9a9a8726ec0ae4a',
    'limen-record.js': 'b3752bc0b62eab20959defcea98a40ba4b32457006be04359e6e50f2416cc8bf',
    'nexus-record.js': '269888ac9d3c151a27bafa9b077085c4fb9aa44c1f17c8f24fb1b7f0087d9381',
    'grid-record.js': 'f88b063426a1e5de72ebc46c6e320271424efd01b93712f3ad0164737d938a9a',
    'composer-record.js': '4330f789c2824c8ed69fe9e466beaa3bcd4542e033ba31a5c0e6353d0c44d4c0',
    'composer/15m.cbar': 'e85446a8b8f040b20d357e58943f7def57f574b48c89afb0fbd1db095acdbf55',
    'composer/30m.cbar': 'da635643916262cb702ebcac656f9641b0e41dfb29db031b478d9ee9fc4e0f34',
    'composer/1h.cbar': 'b0c8fbf5a90a4cdf8f9e7870d2bf56595839d39c59eff8d7e0c7f7317ecf599f',
    'composer/2h.cbar': 'a85386890ae348535f18ef01dcc1e172abf960a6c2405104494cb0a296472074',
    'composer/4h.cbar': '6861a3283831bf6d5f9ce02c9eec702cfbe07032a28ab659c9c68106aa98ff63',
    # Binance's own archive of the first day, with the checksum Binance publishes beside it
    'origo/BTCUSDT-trades-2017-08-17.zip': 'a23fe0dae54b7143d5cffb42184e1a05afe7124aaca641cd438297ce83c9f9ec',
    'origo/BTCUSDT-trades-2017-08-17.zip.CHECKSUM': '4490f7611ac8bf91f2fbe17edce135f6f739159fe06d35483828ba2ac218d854',
}


def fetch(name):
    request = urllib.request.Request(SITE + name, headers={'User-Agent': 'figures'})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read()
    digest = hashlib.sha256(body).hexdigest()
    if digest != PINS[name]:
        raise SystemExit(f'{name} is not the file the figures were drawn from: {digest}')
    return body


def record(name):
    """The object in a file that reads `window.NAME = {...};`"""
    text = fetch(name).decode()
    start = text.index('{', text.index('window.VQ_'))
    return json.JSONDecoder().raw_decode(text, start)[0]


def write(name, value):
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n'
    (OUT / name).write_text(text)
    print(f'{name:18}{len(text):>9,} bytes')


def bars(body):
    """CBAR1, Composer's packed bars in whole cents, as its bars.py writes them, and the time slot each one stands in."""
    at = 5
    assert body[:5] == b'CBAR1'

    def u32():
        nonlocal at
        at += 4
        return int.from_bytes(body[at - 4:at], 'little')

    def varint():
        nonlocal at
        x = shift = 0
        while True:
            b = body[at]
            at += 1
            x |= (b & 127) << shift
            shift += 7
            if not b & 128:
                return x

    def zigzag():
        x = varint()
        return -(x + 1) // 2 if x % 2 else x // 2

    assert body[at] == 1
    at += 1
    at += 1 + body[at]
    u32()
    count = u32()
    u32()
    gaps = {}
    for _ in range(u32()):
        index = u32()
        gaps[index] = u32()
    out, slot, run, close = [], {}, 0, 0
    for i in range(count):
        run = 1 if i in gaps else run + 1
        slot[i + sum(missing for index, missing in gaps.items() if index <= i)] = i
        o = close + zigzag()
        close = o + zigzag()
        out.append((o, max(o, close) + varint(), min(o, close) - varint(), close, run))
    assert at == len(body)
    return out, slot


if __name__ == '__main__':
    OUT.mkdir(exist_ok=True)

    r = record('record.js')
    cells, flat = r['cells'], r['cells']['flat']
    write('record.json', {
        **{k: cells[k] for k in ('source', 'start', 'cutoff', 'colSeconds', 'rowUSDT', 'rowBase', 'cols', 'rows')},
        'usdt': r['totals']['volume'], 'trades': r['totals']['trades'],
        'klines': r['candles']['source'], 'tradesByColumn': r['candles']['flat'][6::7],
        'cells': [x for i in range(0, len(flat), 4) for x in flat[i:i + 3]],
    })

    c = record('cube-record.js')
    day = c['tiers']['day']
    write('cube.json', {**{k: day[k] for k in ('from', 'to', 'colSeconds', 'rowUSDT', 'rowBase', 'cols', 'rows', 'flat')},
                        'totals': c['totals']['day'], 'profile': c['profile']})

    p = record('praxis-record.js')
    write('praxis.json', {'commit': p['commit'], 'genesis': p['spine']['genesis'], 'rows': p['spine']['rows']})

    b = record('limen-record.js')
    write('limen.json', {'limen': b['limen'], **{k: b['book'][k] for k in ('file', 'sha256', 'start', 'step', 'open', 'close', 'record')}})

    x = record('nexus-record.js')
    write('nexus.json', {k: x[k] for k in ('nexus', 'pool', 'size', 'reference', 'book', 'limits', 'healthy', 'example', 'variants')})

    g = record('grid-record.js')
    needle = g['needles'][0]
    write('grid.json', {'grid': g['grid'], 'sweep': g['sweep'], 'rows': g['rows'],
                        'needle': {k: needle[k] for k in ('id', 'label', 'unit', 'values')},
                        'parameters': [{'id': d['id'], 'values': len(d['levels']), 'codes': d['codes']} for d in g['dims']]})

    m = record('composer-record.js')
    opening = m['queries'][0]
    windows = []
    for table, twins in zip(m['tables'], m['twins']):
        series, slot = bars(fetch(f'composer/{table["name"]}.cbar'))
        for s in (slot[t] for t in twins):
            low = min(series[s][2], series[s + 1][2])
            two = [v - low for bar in series[s:s + 2] for v in bar[:4]]
            after = series[s + 2:s + 8]
            whole = len(after) == 6 and after[-1][4] >= 7
            windows.append(two + [bar[3] - low for bar in after] if whole else two)
    write('composer.json', {'composer': m['composer'], 'code': opening['code'], 'drawn': opening['drawn'],
                            'twins': opening['panes']['n'], 'followed': opening['cont']['n'], 'fan': opening['cont']['fan'],
                            'windows': windows})

    for name in ('BTCUSDT-trades-2017-08-17.zip', 'BTCUSDT-trades-2017-08-17.zip.CHECKSUM'):
        body = fetch('origo/' + name)
        (OUT / name).write_bytes(body)
        print(f'{name}  {len(body):,} bytes')
