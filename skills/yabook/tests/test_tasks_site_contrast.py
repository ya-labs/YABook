"""Contraste do número da tarefa (`@n`) no card, calculado das cores do app.css em todas as paletas (#920)."""
import math
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import fronts

CSS = (Path(__file__).resolve().parents[1] / "scripts/tasks_runtime/site/app.css").read_text(encoding="utf-8")
CHROMA = {"light": ("claro", "--tcc", .009), "dark": ("escuro", "--tce", .022)}


def declarations(css_class, name):
    """Valores de `name` nas regras do card que citam `css_class`, na ordem do arquivo."""
    rules = re.findall(r"^([^{}@\n]*\.%s\b[^{}\n]*)\{([^}]*)\}" % css_class, CSS, re.M)
    return [value.strip() for _, body in rules for value in re.findall(r"(?:^|[;\s])%s:([^;]+)" % name, body)]


def palettes():
    """Matiz e croma de cada paleta que muda as superfícies."""
    return {name: dict(re.findall(r"(--[\w-]+):\s*([^;]+);", body)) for name, body in
            re.findall(r':root:root:root\[data-palette="([\w-]+)"\] \{(.*?)\}', CSS, re.S)}


def luminance(token, theme, palette):
    """Luminância relativa (WCAG) de um token `light-dark(oklch(...), oklch(...))`."""
    value = re.search(r"%s: light-dark\((.*)\);" % re.escape(token), CSS).group(1)
    side = re.findall(r"oklch\(([\d.]+) (?:calc\()?var\(--tc[ce]\)(?: \* ([\d.]+)\))? var\(--tema-matiz\)\)", value)
    light, factor = side[theme == "dark"]
    name, _, default = CHROMA[theme]
    chroma = float(palette.get("--tema-croma-" + name, default)) * float(factor or 1)
    hue = math.radians(float(palette.get("--paleta-matiz", 275)))
    a, b, light = chroma * math.cos(hue), chroma * math.sin(hue), float(light)
    l = (light + .3963377774 * a + .2158037573 * b) ** 3
    m = (light - .1055613458 * a - .0638541728 * b) ** 3
    s = (light - .0894841775 * a - 1.291485548 * b) ** 3
    red = 4.0767416621 * l - 3.3077115913 * m + .2309699292 * s
    green = -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s
    blue = -.0041960863 * l - .7034186147 * m + 1.707614701 * s
    return .2126 * red + .7152 * green + .0722 * blue


def contrast(first, second, theme, palette):
    dark, light = sorted((luminance(first, theme, palette), luminance(second, theme, palette)))
    return (light + .05) / (dark + .05)


class CardNumberContrastTest(unittest.TestCase):
    def test_number_is_readable_and_stays_below_the_title(self):
        self.assertEqual(declarations("card-numero", "opacity"), [])
        color = declarations("card-numero", "color")[-1]
        self.assertEqual(color, declarations("card-issue", "color")[-1])
        token = re.fullmatch(r"var\((--[\w-]+)\)", color).group(1)
        found = palettes()
        self.assertIn("ya-labs", found)
        for name, palette in found.items():
            for theme in CHROMA:
                with self.subTest(paleta=name, tema=theme):
                    number = contrast(token, "--tema-card", theme, palette)
                    self.assertGreaterEqual(number, 4.5)
                    self.assertGreater(contrast("--tema-texto", "--tema-card", theme, palette), number)


def linear(light, chroma, hue):
    """Luminância relativa (WCAG) de um oklch."""
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l = (light + .3963377774 * a + .2158037573 * b) ** 3
    m = (light - .1055613458 * a - .0638541728 * b) ** 3
    s = (light - .0894841775 * a - 1.291485548 * b) ** 3
    channels = (4.0767416621 * l - 3.3077115913 * m + .2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s,
                -.0041960863 * l - .7034186147 * m + 1.707614701 * s)
    return sum(weight * min(max(value, 0), 1) for weight, value in zip((.2126, .7152, .0722), channels))


class FrontColourContrastTest(unittest.TestCase):
    def test_front_number_is_readable_on_the_card_in_both_themes(self):
        colours = re.findall(r'^\[data-cor="(\w+)"\] \{ --frente: light-dark\(oklch\(([\d. ]+)\), oklch\(([\d. ]+)\)\); \}', CSS, re.M)
        self.assertEqual([name for name, _, _ in colours], list(fronts.COLORS[:len(colours)]))
        self.assertEqual(len(colours) * 2, len(fronts.COLORS))
        for name, *sides in colours:
            for theme, side in zip(("light", "dark"), sides):
                for palette_name, palette in palettes().items():
                    with self.subTest(cor=name, tema=theme, paleta=palette_name):
                        low, high = sorted((linear(*map(float, side.split())), luminance("--tema-card", theme, palette)))
                        self.assertGreaterEqual((high + .05) / (low + .05), 4.5)


if __name__ == "__main__":
    unittest.main()
