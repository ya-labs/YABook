#!/usr/bin/env python3
"""Marca de roxo, numa cópia da foto, o lugar da tela que mudou. Só PNG, sem biblioteca de imagem."""
import argparse
import math
import struct
import sys
import zlib
from pathlib import Path

SIGNATURE = b"\x89PNG\r\n\x1a\n"
START, END = (147, 92, 246), (200, 120, 250)  # o roxo vai de um tom ao outro na diagonal
LINE, GLOW, GAP, RADIUS = 2.0, 9.0, 5, 16
CHANNELS = {2: 3, 6: 4}


def read_png(data):
    """(largura, altura, canais, linhas) de um PNG de 8 bits, colorido, sem entrelaçar."""
    if not data.startswith(SIGNATURE):
        raise ValueError("A foto precisa ser PNG")
    place, packed, head = len(SIGNATURE), b"", None
    while place + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[place:place + 8])
        body = data[place + 8:place + 8 + size]
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            packed += body
        place += size + 12
    if not head or head[2] != 8 or head[3] not in CHANNELS or head[6]:
        raise ValueError("PNG não aceito: use o de 8 bits, colorido e sem entrelaçamento, como o do navegador")
    width, height, step = head[0], head[1], CHANNELS[head[3]]
    try:
        raw = zlib.decompress(packed)
    except zlib.error as error:
        raise ValueError("PNG incompleto ou estragado") from error
    stride = width * step
    if len(raw) != height * (stride + 1):
        raise ValueError("PNG incompleto ou estragado")
    rows, above = [], bytearray(stride)
    for number in range(height):
        start = number * (stride + 1)
        above = _unfilter(raw[start], bytearray(raw[start + 1:start + 1 + stride]), above, step)
        rows.append(above)
    return width, height, step, rows


def _unfilter(kind, row, above, step):
    if kind == 1:
        for i in range(step, len(row)):
            row[i] = (row[i] + row[i - step]) & 255
    elif kind == 2:
        for i, up in enumerate(above):
            row[i] = (row[i] + up) & 255
    elif kind == 3:
        for i, up in enumerate(above):
            row[i] = (row[i] + ((row[i - step] if i >= step else 0) + up) // 2) & 255
    elif kind == 4:
        for i, up in enumerate(above):
            left, corner = (row[i - step], above[i - step]) if i >= step else (0, 0)
            guess = left + up - corner
            a, b, c = abs(guess - left), abs(guess - up), abs(guess - corner)
            row[i] = (row[i] + (left if a <= b and a <= c else up if b <= c else corner)) & 255
    elif kind:
        raise ValueError("PNG incompleto ou estragado")
    return row


def write_png(width, height, step, rows):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    head = struct.pack(">IIBBBBB", width, height, 8, 2 if step == 3 else 6, 0, 0, 0)
    return SIGNATURE + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + bytes(row) for row in rows), 6)) + chunk(b"IEND", b"")


def outline(width, height, step, rows, area):
    """Contorno arredondado em volta de `area` (x, y, largura, altura), com um brilho que some para fora."""
    x, y, wide, tall = area
    left, top, right, bottom = x - GAP, y - GAP, x + wide + GAP, y + tall + GAP
    middle_x, middle_y, half_x, half_y = (left + right) / 2, (top + bottom) / 2, (right - left) / 2, (bottom - top) / 2
    radius, reach = min(half_x, half_y, RADIUS), math.ceil(LINE + GLOW)
    for row in range(max(0, math.floor(top) - reach), min(height, math.ceil(bottom) + reach)):
        line = rows[row]
        for column in range(max(0, math.floor(left) - reach), min(width, math.ceil(right) + reach)):
            dx, dy = abs(column + .5 - middle_x) - half_x + radius, abs(row + .5 - middle_y) - half_y + radius
            far = math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - radius  # negativo dentro, positivo fora
            ink = min(1, max(0, LINE / 2 + .5 - abs(far - LINE / 2)))
            if far > LINE / 2:
                ink = max(ink, .38 * max(0, 1 - (far - LINE) / GLOW) ** 2)
            if ink <= 0:
                continue
            tone = min(1, max(0, ((column - left) / (right - left) + (row - top) / (bottom - top)) / 2))
            at = column * step
            for i in range(3):
                color = START[i] + (END[i] - START[i]) * tone
                line[at + i] = round(line[at + i] + (color - line[at + i]) * ink)
            if step == 4:
                line[at + 3] = max(line[at + 3], round(255 * ink))


def mark(data, areas, crop=None):
    width, height, step, rows = read_png(data)
    for x, y, wide, tall in [*areas, *([crop] if crop else [])]:
        if wide <= 0 or tall <= 0 or x < 0 or y < 0 or x + wide > width or y + tall > height:
            raise ValueError("Lugar fora da foto: %g,%g,%g,%g; ela tem %d por %d" % (x, y, wide, tall, width, height))
    for area in areas:
        outline(width, height, step, rows, area)
    if crop:
        x, y, width, height = map(int, crop)
        rows = [row[x * step:(x + width) * step] for row in rows[y:y + height]]
    return write_png(width, height, step, rows)


def place(text):
    try:
        numbers = tuple(float(part) for part in text.split(","))
    except ValueError:
        numbers = ()
    if len(numbers) != 4 or not all(map(math.isfinite, numbers)):
        raise argparse.ArgumentTypeError("use x,y,largura,altura")
    return numbers


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("foto", type=Path)
    parser.add_argument("--lugar", type=place, action="append", required=True, metavar="X,Y,LARGURA,ALTURA",
                        help="o que mudou, em pixels da foto; pode repetir")
    parser.add_argument("--corte", type=place, metavar="X,Y,LARGURA,ALTURA", help="deixa só esta parte da foto")
    parser.add_argument("--saida", type=Path, help="padrão: a foto com -marcada no nome")
    args = parser.parse_args(argv)
    target = args.saida or args.foto.with_name(args.foto.stem + "-marcada.png")
    try:
        if target.resolve() == args.foto.resolve():
            raise ValueError("A saída precisa ser outro arquivo: a foto original não muda")
        target.write_bytes(mark(args.foto.read_bytes(), args.lugar, args.corte))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(target.resolve())
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    raise SystemExit(main())
