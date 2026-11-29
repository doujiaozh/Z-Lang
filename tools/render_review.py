"""Render the refactored driver source into a syntax highlighted PNG."""
import io
import os

from PIL import Image, ImageDraw, ImageFont
from pygments import lex
from pygments.lexers import PythonLexer
from pygments.token import Token

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "zlang", "driver.py")
OUTPUT = os.path.join(ROOT, "build", "review", "driver_review.png")

START = 1
END = 178

FONT_PATH = os.path.join(os.environ["WINDIR"], "Fonts", "consola.ttf")
TITLE_FONT_PATH = os.path.join(os.environ["WINDIR"], "Fonts", "msyh.ttc")
SIZE = 15
LINE_HEIGHT = 24
PAD = 26
GUTTER = 58
HEADER = 92

BACKGROUND = (253, 253, 255)
CARD = (255, 255, 255)
BORDER = (226, 230, 238)
GUTTER_BG = (248, 249, 252)
GUTTER_FG = (155, 163, 178)
CODE_FG = (36, 41, 54)

COLORS = {
    Token.Keyword: (168, 60, 145),
    Token.Keyword.Namespace: (168, 60, 145),
    Token.Name.Function: (45, 110, 190),
    Token.Name.Class: (45, 110, 190),
    Token.Name.Builtin: (0, 130, 140),
    Token.Name.Decorator: (140, 90, 40),
    Token.Literal.String: (163, 84, 32),
    Token.Literal.String.Doc: (108, 128, 112),
    Token.Literal.Number: (150, 100, 20),
    Token.Comment: (126, 138, 152),
    Token.Operator: (110, 118, 132),
    Token.Operator.Word: (168, 60, 145),
}

with io.open(TARGET, "r", encoding="utf-8") as handle:
    lines = handle.read().splitlines()
snippet = lines[START - 1:END]
text = "\n".join(snippet) + "\n"

# Build styled runs per line.
rows = [[]]
for token_type, value in lex(text, PythonLexer()):
    parts = value.split("\n")
    for index, part in enumerate(parts):
        if index:
            rows.append([])
        if not part:
            continue
        color = CODE_FG
        probe = token_type
        while probe is not None:
            if probe in COLORS:
                color = COLORS[probe]
                break
            probe = probe.parent
        bold = token_type in Token.Keyword or token_type in Token.Keyword.Namespace
        rows[-1].append((part, color, bold))

rows = rows[:-1]

def has_cjk(text):
    return any("\u4e00" <= char <= "\u9fff" or "\u3000" <= char <= "\u303f"
               or "\uff00" <= char <= "\uffef" for char in text)


def advance(char, font, cjk_font):
    chosen = cjk_font if has_cjk(char) else font
    return chosen.getlength(char)


def run_width(text, font, cjk_font):
    return sum(advance(char, font, cjk_font) for char in text)


def draw_run(draw, x, y, text, color, font, cjk_font):
    for char in text:
        if has_cjk(char):
            draw.text((x, y), char, font=cjk_font, fill=color)
        else:
            draw.text((x, y), char, font=font, fill=color)
        x += advance(char, font, cjk_font)
    return x


font = ImageFont.truetype(FONT_PATH, SIZE)
bold_font = ImageFont.truetype(FONT_PATH, SIZE)
cjk_font = ImageFont.truetype(TITLE_FONT_PATH, SIZE)
cjk_bold_font = ImageFont.truetype(TITLE_FONT_PATH, SIZE)
title_font = ImageFont.truetype(TITLE_FONT_PATH, 19)
sub_font = ImageFont.truetype(TITLE_FONT_PATH, 13)

code_width = max(run_width("".join(part for part, _, _ in row) or " ",
                           font, cjk_font)
                 for row in rows)

width = int(GUTTER + code_width + PAD * 2)

per_page = 52
pages = [rows[index:index + per_page] for index in range(0, len(rows), per_page)]


def render_page(page_rows, first_number, page_index, total_pages):
    height = HEADER + len(page_rows) * LINE_HEIGHT + PAD * 2
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle([PAD // 2, PAD // 2, width - PAD // 2, height - PAD // 2],
                           radius=12, fill=CARD, outline=BORDER, width=1)
    draw.rectangle([PAD // 2 + 1, HEADER, width - PAD // 2 - 1, height - PAD // 2 - 1],
                   fill=CARD)

    draw.text((PAD, 24),
              "zlang/driver.py   ·   第 %d–%d 行（重构后）  %d/%d"
              % (first_number, first_number + len(page_rows) - 1,
                 page_index, total_pages),
              font=title_font, fill=(31, 36, 48))
    draw.text((PAD, 54),
              "消除硬编码路径  ·  RISCV_TOOLCHAIN_PATH 环境变量覆盖  ·  shutil.which() 动态查找  ·  全量 Type Hints",
              font=sub_font, fill=(107, 114, 128))
    draw.line([(PAD // 2, HEADER - 10), (width - PAD // 2, HEADER - 10)], fill=BORDER)

    draw.rectangle([PAD // 2 + 1, HEADER, PAD // 2 + GUTTER, height - PAD // 2 - 1],
                   fill=GUTTER_BG)

    y = HEADER + PAD - 8
    for number, row in enumerate(page_rows, start=first_number):
        label = "%d" % number
        label_width = font.getbbox(label)[2]
        draw.text((PAD // 2 + GUTTER - 12 - label_width, y), label,
                  font=font, fill=GUTTER_FG)
        x = PAD + GUTTER
        for part, color, bold in row:
            x = draw_run(draw, x, y, part, color,
                         bold_font if bold else font,
                         cjk_bold_font if bold else cjk_font)
        y += LINE_HEIGHT
    return image


os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
outputs = []
for page_index, page_rows in enumerate(pages, start=1):
    first = START + (page_index - 1) * per_page
    image = render_page(page_rows, first, page_index, len(pages))
    path = OUTPUT.replace(".png", "_p%d.png" % page_index)
    image.save(path)
    outputs.append((path, image.size))

for path, size in outputs:
    print(path, size)
