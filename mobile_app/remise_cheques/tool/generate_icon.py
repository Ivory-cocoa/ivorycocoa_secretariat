#!/usr/bin/env python3
"""Génère l'icône de l'application « Remise des chèques ».

Motif : un chèque crème, légèrement incliné, signé, marqué d'une pastille
verte cochée (« remis »), sur le bleu de l'application (#305496).

Sorties (assets/icon/) :
- app_icon.png             1024 px, icône complète (Android < 8, web) ;
- app_icon_foreground.png  1024 px, premier plan transparent de l'icône adaptative
                           (Android 8+) ;
- app_icon_monochrome.png  1024 px, silhouette blanche (icônes thématiques Android 13+).

Puis : ``dart run flutter_launcher_icons`` (configuration dans pubspec.yaml).
Dépendance : Pillow. Rendu en 4096 px puis réduit (anticrénelage).
"""

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / 'assets' / 'icon'
SIZE = 1024
K = 4  # suréchantillonnage
S = SIZE * K

BG_TOP = (61, 102, 176)     # #3D66B0
BG_BOTTOM = (31, 61, 115)   # #1F3D73 — aussi fond de l'icône adaptative
PAPER = (255, 248, 231)     # #FFF8E7 crème
BAND = (214, 226, 245)      # bande du haut du chèque
INK = (48, 84, 150)         # #305496, traits imprimés
PEN = (20, 40, 90)          # encre de la signature
OK = (46, 158, 91)          # #2E9E5B
OK_DARK = (27, 110, 60)


def _gradient(size, top, bottom):
    grad = Image.new('RGB', (1, 256))
    for i in range(256):
        t = i / 255
        grad.putpixel((0, i), tuple(round(a + (b - a) * t)
                                    for a, b in zip(top, bottom)))
    return grad.resize(size, Image.BICUBIC)


def _xy(x, y):
    return x * K, y * K


def _cheque(mono=False):
    """Chèque droit (avant rotation), en unités 1024, sur calque transparent."""
    layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = 196, 330, 828, 666
    if mono:
        d.rounded_rectangle((*_xy(x0, y0), *_xy(x1, y1)), radius=34 * K,
                            fill=(255, 255, 255, 255))
        return layer
    d.rounded_rectangle((*_xy(x0, y0), *_xy(x1, y1)), radius=34 * K,
                        fill=PAPER + (255,))
    # Bande du haut (banque) : coins hauts arrondis seulement.
    band = Image.new('L', (S, S), 0)
    ImageDraw.Draw(band).rectangle((*_xy(x0, y0), *_xy(x1, y0 + 74)), fill=255)
    paper = Image.new('L', (S, S), 0)
    ImageDraw.Draw(paper).rounded_rectangle((*_xy(x0, y0), *_xy(x1, y1)),
                                            radius=34 * K, fill=255)
    layer.paste(BAND + (255,), (0, 0), ImageChops.multiply(band, paper))
    d = ImageDraw.Draw(layer)
    # Nom de la banque (trait) et case du montant.
    d.rounded_rectangle((*_xy(236, 352), *_xy(420, 374)), radius=11 * K,
                        fill=INK + (255,))
    d.rounded_rectangle((*_xy(600, 430), *_xy(786, 488)), radius=12 * K,
                        outline=INK + (255,), width=10 * K)
    d.rounded_rectangle((*_xy(628, 452), *_xy(758, 466)), radius=7 * K,
                        fill=INK + (200,))
    # Lignes « payez contre ce chèque » et « à l'ordre de ».
    for y, x_end in ((446, 560), (512, 786)):
        d.rounded_rectangle((*_xy(236, y), *_xy(x_end, y + 14)),
                            radius=7 * K, fill=INK + (120,))
    # Ligne de signature puis signature manuscrite.
    d.rounded_rectangle((*_xy(236, 618), *_xy(560, 628)), radius=5 * K,
                        fill=INK + (110,))
    pts = []
    for i in range(121):
        t = i / 120
        x = 262 + 270 * t
        y = 588 - 28 * math.sin(t * math.pi * 3.2) * (1 - 0.35 * t) \
            - 10 * math.sin(t * math.pi * 9)
        pts.append(_xy(x, y))
    d.line(pts, fill=PEN + (255,), width=11 * K, joint='curve')
    return layer


def _badge(mono=False):
    """Pastille cochée, en bas à droite du chèque."""
    layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy, r = 742, 694, 128
    ring = 22
    if mono:
        # Silhouette : anneau évidé autour d'une coche pleine.
        d.ellipse((*_xy(cx - r - ring, cy - r - ring),
                   *_xy(cx + r + ring, cy + r + ring)), fill=(0, 0, 0, 0))
        d.ellipse((*_xy(cx - r, cy - r), *_xy(cx + r, cy + r)),
                  fill=(255, 255, 255, 255))
        tick = (0, 0, 0, 0)
    else:
        d.ellipse((*_xy(cx - r - ring, cy - r - ring),
                   *_xy(cx + r + ring, cy + r + ring)), fill=(255, 255, 255, 255))
        grad = _gradient((2 * r * K, 2 * r * K), OK, OK_DARK)
        mask = Image.new('L', (2 * r * K, 2 * r * K), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 2 * r * K - 1, 2 * r * K - 1),
                                     fill=255)
        layer.paste(grad, ((cx - r) * K, (cy - r) * K), mask)
        d = ImageDraw.Draw(layer)
        tick = (255, 255, 255, 255)
    w = 34 * K
    pts = [_xy(cx - 62, cy + 4), _xy(cx - 16, cy + 50), _xy(cx + 66, cy - 44)]
    d.line(pts, fill=tick, width=w, joint='curve')
    for p in (pts[0], pts[-1]):
        d.ellipse((p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2),
                  fill=tick)
    return layer


def _motif(mono=False):
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    cheque = _cheque(mono).rotate(8, resample=Image.BICUBIC,
                                  center=(S / 2, S / 2))
    if not mono:
        shadow = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 120), (0, 0), cheque.split()[3])
        shadow = shadow.filter(ImageFilter.GaussianBlur(20 * K))
        img = Image.alpha_composite(img, shadow.transform(
            (S, S), Image.AFFINE, (1, 0, 0, 0, 1, -18 * K)))
    img = Image.alpha_composite(img, cheque)
    badge = _badge(mono)
    if mono:
        # L'anneau vide découpe le chèque autour de la pastille.
        cx, cy, r = 742 * K, 694 * K, (128 + 22) * K
        hole = Image.new('L', (S, S), 255)
        ImageDraw.Draw(hole).ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
        img.putalpha(ImageChops.multiply(img.split()[3], hole))
    else:
        shadow = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 90), (0, 0), badge.split()[3])
        shadow = shadow.filter(ImageFilter.GaussianBlur(14 * K))
        img = Image.alpha_composite(img, shadow.transform(
            (S, S), Image.AFFINE, (1, 0, 0, 0, 1, -10 * K)))
    img = Image.alpha_composite(img, badge)
    # Recentrage : la pastille déporte le motif vers le bas à droite.
    k, tx, ty = 0.92, -30 * K, -34 * K
    c = S / 2
    return img.transform((S, S), Image.AFFINE,
                         (1 / k, 0, c - (c + tx) / k, 0, 1 / k, c - (c + ty) / k),
                         resample=Image.BICUBIC)


def _rounded_background():
    bg = _gradient((S, S), BG_TOP, BG_BOTTOM).convert('RGBA')
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1),
                                           radius=int(S * 0.22), fill=255)
    out = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)
    return out


def _save(img, name):
    img.resize((SIZE, SIZE), Image.LANCZOS).save(OUT / name, optimize=True)
    print('→', OUT / name)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    _save(Image.alpha_composite(_rounded_background(), _motif()),
          'app_icon.png')
    # Icône adaptative : flutter_launcher_icons ajoute un retrait de 16 % ;
    # le motif recentré (dans un cercle d'environ 0,70 du demi-côté) tient
    # alors dans la zone sûre (cercle de 66/108 = 0,61 ; 0,70 × 0,84 ≈ 0,59).
    _save(_motif(), 'app_icon_foreground.png')
    _save(_motif(mono=True), 'app_icon_monochrome.png')


if __name__ == '__main__':
    main()
