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


def oklch(token, theme, palette):
    """(luz, croma, matiz) do token: o valor da própria paleta ou, se ela não redefine, o da regra geral."""
    value = palette.get(token) or re.search(r"%s: ([^;]+);" % re.escape(token), CSS).group(1)
    sides = re.fullmatch(r"light-dark\(oklch\((.+)\), oklch\((.+)\)\)", value).groups()
    light, chroma, hue = re.fullmatch(r"([\d.]+) (calc\(.+\)|\S+) (\S+)", sides[theme == "dark"]).groups()
    name, _, default = CHROMA[theme]
    if "var(" in chroma:
        chroma = float(palette.get("--tema-croma-" + name, default)) * float((re.findall(r"\* ([\d.]+)", chroma) or [1])[0])
    if hue == "var(--tema-matiz)":
        hue = palette.get("--paleta-matiz", 275)
    return float(light), float(chroma), float(hue)


def linear(token, theme, palette):
    """(vermelho, verde, azul) lineares de um token `light-dark(oklch(...), oklch(...))`."""
    light, chroma, hue = oklch(token, theme, palette)
    hue = math.radians(hue)
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)
    l = (light + .3963377774 * a + .2158037573 * b) ** 3
    m = (light - .1055613458 * a - .0638541728 * b) ** 3
    s = (light - .0894841775 * a - 1.291485548 * b) ** 3
    red = 4.0767416621 * l - 3.3077115913 * m + .2309699292 * s
    green = -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s
    blue = -.0041960863 * l - .7034186147 * m + 1.707614701 * s
    return red, green, blue


def weigh(color):
    """Luminância relativa (WCAG) de uma cor linear."""
    return .2126 * color[0] + .7152 * color[1] + .0722 * color[2]


def luminance(token, theme, palette):
    return weigh(linear(token, theme, palette))


def ratio(first, second):
    dark, light = sorted((first, second))
    return (light + .05) / (dark + .05)


def contrast(first, second, theme, palette):
    return ratio(luminance(first, theme, palette), luminance(second, theme, palette))


def mix(first, second, part):
    """`color-mix(in srgb, ...)` com `part` da primeira cor; entra e sai em sRGB."""
    return [part * a + (1 - part) * b for a, b in zip(first, second)]


def encode(color):
    return [12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055 for v in color]


def decode(color):
    return [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in color]


class CardNumberContrastTest(unittest.TestCase):
    def test_a_palette_with_its_own_surface_is_measured_by_it(self):
        yabook = palettes()["ya-labs"]
        for index, theme in enumerate(CHROMA):
            own = re.findall(r"oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)", yabook["--tema-card"])[index]
            self.assertEqual(oklch("--tema-card", theme, yabook), tuple(map(float, own)))
            self.assertNotEqual(luminance("--tema-card", theme, yabook), luminance("--tema-card", theme, {}))

    def test_docs_text_is_easy_to_read(self):
        self.assertIn("var(--tema-leitura)", declarations("doc-texto", "color"))
        for name, palette in palettes().items():
            for theme in CHROMA:
                with self.subTest(paleta=name, tema=theme):
                    self.assertGreaterEqual(contrast("--tema-leitura", "--tema-pagina", theme, palette), 7)
                    self.assertGreater(contrast("--tema-texto", "--tema-pagina", theme, palette), contrast("--tema-leitura", "--tema-pagina", theme, palette))

    def test_number_is_readable_and_stays_below_the_title(self):
        self.assertEqual(declarations("card-numero", "opacity"), [])
        color = declarations("card-numero", "color")[-1]
        self.assertEqual(color, declarations("card-situacao", "color")[0])  # o mesmo tom da linha da issue
        token = re.fullmatch(r"var\((--[\w-]+)\)", color).group(1)
        found = palettes()
        self.assertIn("ya-labs", found)
        for name, palette in found.items():
            for theme in CHROMA:
                with self.subTest(paleta=name, tema=theme):
                    number = contrast(token, "--tema-card", theme, palette)
                    self.assertGreaterEqual(number, 4.5)
                    self.assertGreater(contrast("--tema-texto", "--tema-card", theme, palette), number)


    def test_the_priority_badge_is_readable_on_an_edited_card(self):
        body = re.search(r"\.card-selos > :is\(\.prioridade-1, \.prioridade-2\) \{(.*?)\}", CSS, re.S).group(1)
        text, ground = (int(value) / 100 for value in re.findall(r"var\(--cor-selo\) (\d+)%", body))
        self.assertIn(".card.editado { background: var(--acento-suave)", CSS)
        yabook = palettes()["ya-labs"]
        dark = re.search(r'data-palette="ya-labs"\]\[data-theme="dark"\] \{(.*?)\}', CSS, re.S).group(1)
        for theme, badges in (("light", yabook), ("dark", dict(re.findall(r"(--c-\w+): ([^;]+);", dark)))):
            for name in ("--c-red", "--c-atencao"):
                with self.subTest(tema=theme, cor=name):
                    badge = [int(value) / 255 for value in badges[name].split(",")]
                    card, title = (encode(linear(token, theme, yabook)) for token in ("--acento-suave", "--tema-texto"))
                    self.assertGreaterEqual(ratio(weigh(decode(mix(badge, title, text))), weigh(decode(mix(badge, card, ground)))), 4.5)


class FrontColourTest(unittest.TestCase):
    def test_every_front_color_has_a_tone_and_never_paints_text(self):
        """A cor da frente é marca e linha; o texto fica no tom do tema, então nenhum tom precisa de contraste de letra."""
        tones = re.findall(r'^\[data-cor="(\w+)"\] \{ --frente: light-dark\(#[0-9a-f]{6}, #[0-9a-f]{6}\); \}', CSS, re.M)
        self.assertEqual(tones, list(fronts.COLORS[:len(tones)]))
        self.assertEqual(len(tones) * 2, len(fronts.COLORS))
        self.assertEqual(re.findall(r"[^-\w]color:\s*var\(--frente", CSS), [])

    def test_the_front_icon_has_one_color_rule_behind_a_support_check(self):
        """Uma regra só para todas as telas, e o navegador que não faz as contas fica com as cores de antes."""
        self.assertEqual((CSS.count("color: var(--traco)"), CSS.count("background: var(--pastilha)")), (1, 1))
        guarded = CSS.split("@supports (color: light-dark(red, red)) and (color: oklch(from red l c h)) {\n", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("color: var(--traco); background: var(--pastilha);", guarded)
        self.assertNotIn("--traco", CSS.replace(guarded, ""))


if __name__ == "__main__":
    unittest.main()
