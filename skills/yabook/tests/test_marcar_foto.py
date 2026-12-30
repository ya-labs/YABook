"""A foto marcada contorna o lugar que mudou e deixa o resto igual (#1262)."""
import contextlib
import io
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_marcar as marcar  # noqa: E402

GRAY = (40, 41, 42)


def photo(width=120, height=80, step=3):
    pixel = bytes(GRAY) + (b"\xff" if step == 4 else b"")
    return marcar.write_png(width, height, step, [bytearray(pixel * width) for _ in range(height)])


def pixel(data, x, y):
    _, _, step, rows = marcar.read_png(data)
    return tuple(rows[y][x * step:x * step + 3])


class MarcarFotoTest(unittest.TestCase):
    def test_contorna_o_lugar_e_nao_muda_o_resto(self):
        for step in (3, 4):
            with self.subTest(canais=step):
                marked = marcar.mark(photo(step=step), [(40, 30, 40, 16)])
                self.assertEqual(pixel(marked, 60, 38), GRAY)  # dentro, o que mudou continua legível
                self.assertEqual(pixel(marked, 5, 5), GRAY)  # longe, nada escurece
                red, green, blue = pixel(marked, 60, 24)
                self.assertTrue(blue > red > green and blue > 200, (red, green, blue))

    def test_mais_de_um_lugar_e_corte(self):
        marked = marcar.mark(photo(), [(20, 20, 10, 10), (80, 50, 10, 10)], (10, 10, 100, 60))
        self.assertEqual(marcar.read_png(marked)[:2], (100, 60))
        for x, y in ((15, 4), (75, 34)):
            self.assertGreater(pixel(marked, x, y)[2], 200)

    def test_le_todos_os_filtros_do_png(self):
        rows = [bytearray((x * 7 + y * 31 + c * 50) % 256 for x in range(9) for c in range(3)) for y in range(5)]

        def packed(kind, row, above):
            out = bytearray()
            for i, value in enumerate(row):
                left, up, corner = (row[i - 3], above[i], above[i - 3]) if i >= 3 else (0, above[i], 0)
                guess = left + up - corner
                near = min((left, up, corner), key=lambda one: abs(guess - one))
                out.append((value - (0, left, up, (left + up) // 2, near)[kind]) & 255)
            return bytes([kind]) + bytes(out)
        raw = b"".join(packed(n, row, rows[n - 1] if n else bytes(27)) for n, row in enumerate(rows))
        plain = marcar.write_png(9, 5, 3, rows)
        start = plain.index(b"IDAT") - 4
        body = zlib.compress(raw)
        data = plain[:start] + struct.pack(">I", len(body)) + b"IDAT" + body + struct.pack(">I", zlib.crc32(b"IDAT" + body)) + plain[-12:]
        self.assertEqual(marcar.read_png(data)[3], rows)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = marcar.main([str(arg) for arg in args])
        return code, out.getvalue().strip(), err.getvalue()

    def test_comando_grava_copia_e_recusa_o_que_nao_serve(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tela.png"
            path.write_bytes(photo())
            code, out, _ = self.run_main(path, "--lugar", "40,30,40,16")
            self.assertEqual((code, Path(out)), (0, (Path(tmp) / "tela-marcada.png").resolve()))
            self.assertEqual(path.read_bytes(), photo())
            for args, text in ((("--lugar", "100,30,40,16"), "Lugar fora da foto"), (("--lugar", "1,1,5,5", "--saida", path), "outro arquivo")):
                code, _, err = self.run_main(path, *args)
                self.assertEqual(code, 1)
                self.assertIn(text, err)
            (Path(tmp) / "foto.jpg").write_bytes(b"\xff\xd8\xff")
            self.assertIn("precisa ser PNG", self.run_main(Path(tmp) / "foto.jpg", "--lugar", "1,1,5,5")[2])
            path.write_bytes(photo()[:60])
            self.assertIn("estragado", self.run_main(path, "--lugar", "1,1,5,5")[2])


if __name__ == "__main__":
    unittest.main()
