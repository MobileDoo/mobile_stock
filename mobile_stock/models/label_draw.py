"""Draws a label as a black and white picture and wraps it in ZPL, the language of label printers.

Drawn here and not by the printer: every printer then shows Vietnamese accents, whatever fonts it has, and the preview of
the app is the very picture that is printed. No Odoo record in this file, only sizes and texts.

Only what Odoo already ships is used: Pillow, reportlab (QR matrix, Code 128 patterns) and the Roboto font of `web`. Letters
Roboto lacks (Japanese, Korean, Chinese, Thai...) are written with a font installed on the server, found by fontconfig.
"""
import base64
import io
import math
import re
import subprocess
import unicodedata
from functools import lru_cache
from itertools import groupby

from PIL import Image, ImageDraw, ImageFont
from reportlab.graphics.barcode.code128 import Code128
from reportlab.graphics.barcode.qr import QrCodeWidget

from odoo.tools import file_path

DOTS_PER_MM = {'203': 8, '300': 12}
MARGIN_MM = 1.5
# Smallest square of a QR code and thinnest bar that phones and handheld scanners read on thermal paper.
QR_MIN_MM, BAR_MIN_MM = 0.33, 0.25
TEXT_MM = {'small': 2.6, 'medium': 3.2, 'large': 4.0}
TEXT_MIN_MM = 1.8

_EAN_L = ['0001101', '0011001', '0010011', '0111101', '0100011', '0110001', '0101111', '0111011', '0110111', '0001011']
_EAN_FIRST = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG', 'LGGLLG', 'LGGGLL', 'LGLGLG', 'LGLGGL', 'LGGLGL']


class LabelTooSmall(Exception):
    """`args[0]`: 'code' (it could not be scanned), 'charset' (no barcode for it) or 'text' (it does not fit)."""


class NoFont(Exception):
    """`args[0]`: a text whose letters no font of the server has."""


def ean13_check_digit(digits):
    return str(-sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits[:12])) % 10)


def is_ean13(code):
    return bool(re.fullmatch(r'[0-9]{13}', code)) and code[12] == ean13_check_digit(code)


def _ean13(code):
    def right(digit):
        return ''.join('1' if c == '0' else '0' for c in _EAN_L[digit])
    digits = [int(d) for d in code]
    left = ''.join(_EAN_L[d] if side == 'L' else right(d)[::-1] for d, side in zip(digits[1:7], _EAN_FIRST[digits[0]]))
    return '101' + left + '01010' + ''.join(right(d) for d in digits[7:]) + '101'


def _code128(code):
    if not code.isascii() or not code.isprintable():
        raise LabelTooSmall('charset')
    bars = Code128(code)
    bars.validate()
    bars.encode()
    bars.decompose()
    # 'Ba' = a bar of 2, a space of 1: capitals are bars.
    return ''.join(('1' if c.isupper() else '0') * (ord(c.lower()) - 96) for c in bars.decomposed)


def _qr(code):
    widget = QrCodeWidget(code, barLevel='M')
    widget.qr.make()
    return widget.qr.modules


@lru_cache(maxsize=64)
def _roboto(size, bold):
    name = 'Bold' if bold else 'Regular'
    return ImageFont.truetype(file_path(f'web/static/fonts/google/Roboto/Roboto-{name}.ttf'), size)


@lru_cache(maxsize=4096)
def _in_roboto(char):
    font = _roboto(40, False)
    # A letter the font lacks is drawn as the same empty box as a code point that never is a letter.
    return char.isspace() or bytes(font.getmask(char)) != bytes(font.getmask('\U0010ffff'))


@lru_cache(maxsize=256)
def _server_font(chars, bold, lang):
    """(file, index) of an installed font that has all of `chars`, or None."""
    try:
        found = subprocess.run(
            ['fc-list', ':charset=' + ' '.join(f'{ord(c):x}' for c in sorted(chars)), '-f', '%{file}|%{index}|%{family}|%{style}|%{lang}\n'],
            capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    fonts = [line.split('|') for line in found.splitlines() if re.search(r'\.(ttf|ttc|otf)\|', line, re.I) and line.count('|') >= 4]
    # The same Chinese character is not drawn alike in Japan, Korea and China: the reader's language first.
    wanted = {'zh_CN': 'zh-cn', 'zh_TW': 'zh-tw', 'zh_HK': 'zh-hk'}.get(lang, (lang or '').split('_')[0])
    fonts.sort(key=lambda f: ('Mono' in f[2], 'Serif' in f[2], ('Bold' if bold else 'Regular') not in f[3].split(','),
                              wanted not in f[4:], f[0], int(f[1])))
    return (fonts[0][0], int(fonts[0][1])) if fonts else None


class _Font:
    """Roboto, with another font for the letters of `text` it lacks."""

    def __init__(self, text, size, bold, lang):
        self.main, self.other = _roboto(size, bold), None
        missing = frozenset(c for c in text if not _in_roboto(c))
        if missing:
            found = _server_font(missing, bold, lang)
            self.other = ImageFont.truetype(found[0], size, index=found[1]) if found else None

    def _runs(self, text):
        for main, run in groupby(text, _in_roboto):
            yield self.main if main else self.other, ''.join(run)

    def getlength(self, text):
        return sum(font.getlength(run) for font, run in self._runs(text))

    def write(self, draw, x, y, text):
        baseline = y + self.main.getmetrics()[0]
        for font, run in self._runs(text):
            draw.text((x, baseline), run, font=font, fill=0, anchor='ls')
            x += font.getlength(run)


def _writable(text, lang):
    """The text without the signs no font has (emoji); letters are never left out silently."""
    missing = {c for c in text if not _in_roboto(c)}
    if not missing or _server_font(frozenset(missing), False, lang):
        return text
    letters = frozenset(c for c in missing if unicodedata.category(c)[0] in 'LMN')
    if letters and not _server_font(letters, False, lang):
        raise NoFont(text)
    return ''.join(c for c in text if c not in missing or c in letters)


def _shorten(text, font, width):
    while text and font.getlength(text + '…') > width:
        text = text[:-1]
    return text.rstrip() + '…'


def _wrap(text, font, width, max_lines):
    """Lines of at most `width`; what does not fit in `max_lines` ends in '…'."""
    lines, line = [], ''
    words = text.split()
    while words:
        word = words.pop(0)
        candidate = f'{line} {word}'.strip()
        if font.getlength(candidate) <= width:
            line = candidate
        elif line:
            lines.append(line)
            line = ''
            words.insert(0, word)
        else:  # one word wider than the label: cut it
            cut = len(word)
            # Not between a letter and its accent (Thai vowels and tones).
            while cut > 1 and (font.getlength(word[:cut]) > width or unicodedata.category(word[cut:cut + 1] or 'a')[0] == 'M'):
                cut -= 1
            if cut == len(word):
                line = word  # a single character: nothing more to cut
            else:
                lines.append(word[:cut])
                words.insert(0, word[cut:])
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        rest = ' '.join(lines[max_lines - 1:])
        lines = lines[:max_lines - 1] + [_shorten(rest, font, width)]
    return lines


def _draw_texts(draw, box, texts, size_mm, dots, centered, lang):
    """Writes the texts in the box, smaller when they do not fit."""
    left, top, width, height = box
    texts = [(_writable(text, lang), *rest) for text, *rest in texts]
    if not texts:
        return
    scale = 1.0
    while True:
        blocks, total = [], 0
        for text, factor, bold, max_lines in texts:
            size = max(int(size_mm * factor * scale * dots), 1)
            font = _Font(text, size, bold, lang)
            lines = _wrap(text, font, width, max_lines)
            step = int(size * 1.2)
            blocks.append((font, lines, step))
            total += step * len(lines)
        if total <= height:
            break
        scale *= 0.92
        if size_mm * scale < TEXT_MIN_MM:
            raise LabelTooSmall('text')
    y = top + (0 if centered else (height - total) // 2)
    for font, lines, step in blocks:
        for line in lines:
            x = left + (int(width - font.getlength(line)) // 2 if centered else 0)
            font.write(draw, x, y, line)
            y += step


def draw_label(width_mm, height_mm, dpi, code, code_type, layout, texts, text_size='medium', lang=None):
    """The label as a 1-bit picture (0 = black). `texts`: [(text, size factor, bold, max lines)], from top to bottom."""
    dots = DOTS_PER_MM[dpi]
    width, height, margin = round(width_mm * dots), round(height_mm * dots), int(MARGIN_MM * dots)
    # Drawn in grey first: turning it into black and white at the end keeps small letters clean.
    image = Image.new('L', (width, height), 255)
    draw = ImageDraw.Draw(image)
    size_mm = TEXT_MM[text_size]
    if code_type == 'qr':
        matrix = _qr(code)
        modules = len(matrix)
        smallest = math.ceil(QR_MIN_MM * dots)
        # The white border of 4 modules a QR code needs, less the margin around it, is kept on every side.
        across = height if layout == 'left' else width
        room = min(across, int(width * 0.5) if layout == 'left' else int(height * (0.6 if texts else 1)))
        module = room // (modules + 8)
        if module < smallest:
            # Less text rather than a code nobody can read.
            module = smallest
            if (modules + 8) * module > min(width, height):
                raise LabelTooSmall('code')
        module = min(module, max(smallest, int(0.75 * dots)))
        side, quiet = modules * module, 4 * module
        x = quiet if layout == 'left' and texts else (width - side) // 2
        y = (height - side) // 2 if layout == 'left' or not texts else quiet
        for r, row in enumerate(matrix):
            for c, black in enumerate(row):
                if black:
                    draw.rectangle([x + c * module, y + r * module, x + (c + 1) * module - 1, y + (r + 1) * module - 1], fill=0)
        if layout == 'left':
            start = x + side + quiet
            box = (start, margin, width - start - margin, height - 2 * margin)
        else:
            start = y + side + quiet
            box = (margin, start, width - 2 * margin, height - start - margin)
        if texts and (box[2] < 8 * dots or box[3] < TEXT_MIN_MM * dots):
            raise LabelTooSmall('text')
        _draw_texts(draw, box, texts, size_mm, dots, layout != 'left', lang)
    else:
        bars = _ean13(code) if is_ean13(code) else _code128(code)
        module = min(width // (len(bars) + 20), max(math.ceil(BAR_MIN_MM * dots), int(0.4 * dots)))
        if module < math.ceil(BAR_MIN_MM * dots):
            raise LabelTooSmall('code')
        bar_height = int((height - 2 * margin) * (0.42 if texts else 0.75))
        if bar_height < 5 * dots:
            raise LabelTooSmall('code')
        x = (width - len(bars) * module) // 2
        for i, bar in enumerate(bars):
            if bar == '1':
                draw.rectangle([x + i * module, margin, x + (i + 1) * module - 1, margin + bar_height - 1], fill=0)
        # The code in figures under its bars, to type it when the label is damaged.
        texts = [(code, 0.85, False, 1)] + texts
        start = margin + bar_height + dots // 2
        _draw_texts(draw, (margin, start, width - 2 * margin, height - start - margin // 2), texts, size_mm, dots, True, lang)
    return image.point(lambda v: 0 if v < 128 else 255).convert('1', dither=Image.NONE if hasattr(Image, 'NONE') else 0)


def to_png(image):
    out = io.BytesIO()
    image.save(out, 'PNG')
    return base64.b64encode(out.getvalue()).decode()


def _zpl_page(image, copies):
    row = (image.width + 7) // 8
    # PIL packs white as 1 and pads the last byte with 0; ZPL prints the ones.
    raw = image.tobytes()
    unused = row * 8 - image.width
    data = bytearray(255 - b for b in raw)
    if unused:
        for end in range(row - 1, len(data), row):
            data[end] &= 0xFF << unused & 0xFF
    return (f'^XA^PW{image.width}^LL{image.height}^LH0,0^FO0,0^GFA,{len(data)},{len(data)},{row},'
            f'{data.hex().upper()}^FS^PQ{copies}^XZ')


def to_zpl(image, copies, columns=1, gap=0):
    """`copies` labels; a roll with several labels side by side gets full rows, then the rest."""
    def row_of(count):
        if columns == 1:
            return image
        page = Image.new('1', (columns * image.width + (columns - 1) * gap, image.height), 1)
        for i in range(count):
            page.paste(image, (i * (image.width + gap), 0))
        return page
    full, rest = divmod(copies, columns)
    return ''.join(([_zpl_page(row_of(columns), full)] if full else []) + ([_zpl_page(row_of(rest), 1)] if rest else []))
