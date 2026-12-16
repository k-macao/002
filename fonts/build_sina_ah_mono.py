#!/usr/bin/env python3
"""从仓库内 Noto 子集生成 A+H 字符表用的 CJK 等宽字体（开发工具）。"""
from pathlib import Path
import sys

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ah_pairs  # noqa: E402

SOURCE = Path(__file__).with_name('sina-ah-sc.woff2')
OUTPUT = Path(__file__).with_name('sina-ah-mono.woff2')
LABELS = '标的周价量共振同涨跌分歧持平仅缺数待行情'


def main():
    font = TTFont(SOURCE, recalcBBoxes=True)
    chars = set(''.join(item['name'] for item in ah_pairs.PAIRS) + LABELS)
    codes = {ord(char) for char in chars if 0x3400 <= ord(char) <= 0x9fff}
    missing = codes - set(font.getBestCmap() or {})
    if missing:
        raise ValueError('Noto 子集缺少：' + ''.join(chr(code) for code in sorted(missing)))
    opts = subset.Options()
    opts.layout_features = []
    opts.name_IDs = ['*']
    opts.name_legacy = True
    opts.name_languages = ['*']
    opts.recalc_timestamp = False
    sub = subset.Subsetter(options=opts)
    sub.populate(unicodes=codes)
    sub.subset(font)
    glyf = font['glyf']
    for name in set(font.getBestCmap().values()):
        glyph = glyf[name]
        _, bearing = font['hmtx'][name]
        if glyph.numberOfContours > 0:
            glyph.coordinates.translate((100, 0))
            glyph.recalcBounds(glyf)
        elif glyph.isComposite():
            for part in glyph.components:
                if hasattr(part, 'x'):
                    part.x += 100
            glyph.recalcBounds(glyf)
        font['hmtx'][name] = (1200, bearing + 100)
    for rec in font['name'].names:
        if rec.nameID in (1, 4, 6, 16, 17):
            text = {1: 'Sina AH Mono', 4: 'Sina AH Mono', 6: 'SinaAHMono',
                    16: 'Sina AH Mono', 17: 'Regular'}[rec.nameID]
            rec.string = text.encode(rec.getEncoding(), errors='replace')
    font['hhea'].advanceWidthMax = 1200
    font['OS/2'].xAvgCharWidth = 1200
    font.flavor = 'woff2'
    font.save(OUTPUT)
    print(f'{OUTPUT.name}: {len(codes)} CJK glyphs, {OUTPUT.stat().st_size} bytes')


if __name__ == '__main__':
    main()
