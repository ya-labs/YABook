"""A tela da janela do YABook (#1125): só desenho e cliques. Os dados e as ações são do `yabook_launcher.py`.

Tudo é desenhado em dois Canvas, para sair igual no Windows e no Linux: um com o topo e o rodapé, que ficam parados, e o do
meio, que rola. Precisa do Tk, que no Linux é o pacote `python3-tk`.
"""
import contextlib
import os
import queue
import re
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont

import yabook_launcher as data
from yabook_janela_config import TABS, Settings

ICONS = Path(__file__).resolve().parents[1] / "assets/janela"
THEMES = dict(
    escuro=dict(fundo="#131520", cartao="#191b26", hover="#232631", linha="#282b37", borda="#666a7c", borda_cartao="#2e313e",
                texto="#eaebf0", texto2="#a9acb8", apagado="#6f7280", acento="#9a9ed8", acento_hover="#adb1e4", acento_texto="#adb1e4",
                sobre_acento="#0d0f12", erro="#f08a9c", erro_fundo="#241b27", aviso="#e8c46a", aviso_fundo="#242127",
                plugin="#342c3b", memoria="#1f3234", tasks="#232d43", docs="#2a2942", vscode="#223240", design="#342b2e", agentes="#33302e"),
    claro=dict(fundo="#f2f4fb", cartao="#fdfdff", hover="#e4e6ec", linha="#dfe1e7", borda="#84868c", borda_cartao="#cfd1d9",
               texto="#191a1e", texto2="#50525a", apagado="#8b8d95", acento="#525db8", acento_hover="#434da3", acento_texto="#434da3",
               sobre_acento="#ffffff", erro="#b4213e", erro_fundo="#fbebef", aviso="#7d5400", aviso_fundo="#f9f0db",
               plugin="#f6e6f1", memoria="#e2f2ea", tasks="#e4ecfb", docs="#ece7fa", vscode="#e0f1f3", design="#fbebdf", agentes="#f7efd9"))
WIDTH, HEIGHT, MIN_WIDTH, MIN_HEIGHT, ROW, TOP, FOOT, LINE = 560, 532, 480, 380, 68, 80, 52, 19
THE = dict(memoria="A Memória", tasks="O Tasks", docs="O Docs")
# O que aparece à direita da linha: ícone, palavra e cor.
MARKS = dict(em_dia=("ok", "em dia", "texto2"), espera=("relogio", "esperando", "aviso"), nunca=("traco", "nunca", "texto2"),
             so_neste_pc=("computador", "só neste PC", "texto2"), desligada=("desligado", "desligado", "apagado"),
             agora=("girando", "sincronizando", "texto2"), fila=("relogio", "na fila", "texto2"))
NEW_TALKS = "Vale para conversas novas, não para as abertas."
FEW = ("", "uma", "duas", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez")


def background(done, kind, action, *args):
    """Fora da classe de propósito: se a linha de execução guardasse a janela, fechá-la no meio derrubaria o programa no Linux."""
    try:
        done.put((kind, action(*args), None))
    except Exception as error:  # noqa: BLE001
        done.put((kind, None, error))


def joined(names):
    return " e ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


# "Darker" é claro com a barra escura; "Nokto" é o escuro do Adapta.
DARK_NAME = re.compile(r"dark(?!er)|nokto|night|noir|black|dracula|inverse", re.IGNORECASE)


def system_theme():
    """O tema do sistema; sem resposta, escuro. No Linux, sem preferência escolhida, vale o nome do tema do GTK."""
    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return "claro" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "escuro"
        ask = lambda key: subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", key], capture_output=True, text=True, timeout=5).stdout.strip(" '\n")
        if (chosen := ask("color-scheme")) in ("prefer-light", "prefer-dark"):
            return "claro" if chosen == "prefer-light" else "escuro"
        name = ask("gtk-theme")
        return "claro" if name and not DARK_NAME.search(name) else "escuro"
    except (OSError, subprocess.SubprocessError):
        return "escuro"


def count(number):
    return FEW[number] if number < len(FEW) else str(number)


def headline(plugin, items, busy, finished, ready):
    """(título, apoio) do alto da tela: o que mais precisa da pessoa vem primeiro."""
    if not ready:
        return "YABook", "Lendo a situação deste PC."
    at = {}
    for item in items:
        at.setdefault(item["estado"], []).append(item)
    fine = [item["nome"] for item in at.get("em_dia", ())]
    names = joined([*(["Plugin"] if plugin["estado"] == "em_dia" else []), *fine])
    rest = [item for item in items if item["estado"] not in ("em_dia", "so_neste_pc", "desligada")]  # as que faltam
    if busy:
        return "Sincronizando", "%s: %s." % ("Já terminou" if len(finished) == 1 else "Já terminaram", joined(finished)) if finished else "Pode fechar a janela: a sincronização termina sozinha."
    if bad := at.get("erro"):
        title = "%s não sincronizou" % THE[bad[0]["id"]] if bad[0]["id"] in THE else "Não deu para ler a situação"
        return title if len(bad) == 1 else "%s partes não sincronizaram" % count(len(bad)).capitalize(), "O resto segue: %s." % names if names else "O motivo está abaixo."
    if warned := at.get("aviso"):
        return ("%s precisa de você" % THE[warned[0]["id"]] if len(warned) == 1 else "%s partes precisam de você" % count(len(warned)).capitalize(),
                "O resto está em dia." if fine and len(rest) == len(warned) and plugin["estado"] == "em_dia" else "O que fazer está abaixo.")
    if waiting := at.get("espera"):
        if all(item.get("sozinha") for item in waiting):
            return ("%s vai tentar de novo" % THE[waiting[0]["id"]] if len(waiting) == 1 else "%s partes vão tentar de novo" % count(len(waiting)).capitalize(),
                    "Você não precisa fazer nada.")
        return ("%s ainda não sincronizou" % THE[waiting[0]["id"]] if len(waiting) == 1 else "%s partes ainda não sincronizaram" % count(len(waiting)).capitalize(),
                "Use Sincronizar agora.")
    if never := at.get("nunca"):
        title = "Ainda não sincronizou" if not fine else "%s ainda não sincronizou" % THE[never[0]["id"]] if len(never) == 1 else "%s partes ainda não sincronizaram" % count(len(never)).capitalize()
        return title, "Use Sincronizar agora para começar."
    if plugin["estado"] == "novidade":
        return "Há uma versão nova do Plugin", "%s %s em dia." % (joined(fine), "está" if len(fine) == 1 else "estão") if fine else "Veja o que muda antes de atualizar."
    if not fine:
        return "YABook neste PC", "Nada para sincronizar neste PC."
    if plugin["estado"] == "sem_consulta":
        return "Tudo em dia", "Só não deu para ver se há versão nova do Plugin."
    return "Tudo em dia", "Nada para fazer por aqui." if len(fine) == len(items) else "O que está ligado está sincronizado."


class Window(Settings):
    def __init__(self, config, check=True, scale=None, theme=None):
        if os.name == "nt":
            import ctypes
            with contextlib.suppress(AttributeError, OSError):
                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sem isto, o texto fica borrado em tela ampliada
        self.config, self.done, self.found, self.busy, self.note = config, queue.Queue(), None, (), ""
        self.ending, self.used, self.chosen, self.faces, self.drift = False, set(), None, {}, 0
        self.items, self.last, self.ready, self.screen = [], None, False, "inicio"
        self.alone, self.turning, self.refused, self.foot, self.next = {}, False, "", 0, ""
        self.saving, self.settling, self.unsaved = "", False, ("", "")  # a parte que está sendo salva; a que não deu para salvar, e o motivo
        self.updating, self.failed = False, ""  # a troca de versão em andamento; o motivo de não ter dado certo
        self.images, self.buttons, self.focus, self.at, self.span = {}, [], None, 0, (1, 1)
        self.steps, self.began, self.ticks, self.redraw = ({}, None), None, 0, None
        self.fixed, self.theme = bool(theme), theme or (system_theme() if os.name == "nt" else "escuro")
        self.colors = THEMES[self.theme]
        self.version = data.installed_version()
        self.plugin = dict(id="plugin", nome="Plugin", estado="lendo", texto=self.mine())
        if os.environ.pop("YABOOK_ATUALIZADA", "") == self.version:
            self.plugin["dica"] = "Atualizado agora. " + NEW_TALKS
        self.root = root = tk.Tk(className="YABook")
        self.scale = scale or root.winfo_fpixels("1i") / 96
        families = set(tkfont.families(root))
        base = next((name for name in ("Segoe UI", "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans") if name in families), "TkDefaultFont")
        strong = "Segoe UI Semibold" if "Segoe UI Semibold" in families else None
        self.fonts = {name: tkfont.Font(root=root, family=(strong or base) if bold else base, size=-self.px(size),
                                        weight="bold" if bold and not strong else "normal")
                      for name, size, bold in (("titulo", 19, True), ("nome", 14, True), ("botao", 13, True), ("texto", 13, False), ("apoio", 12, False))}
        root.title("YABook")
        if os.name == "nt":  # o .ico tem um desenho para cada tamanho
            root.iconbitmap(default=str(ICONS / "yabook.ico"))
        else:
            self.brand = tk.PhotoImage(master=root, file=str(ICONS / "aplicativo.png"))
            root.iconphoto(True, self.brand)
        root.minsize(self.px(MIN_WIDTH), self.px(MIN_HEIGHT))
        room = root.winfo_screenheight() - self.px(110)  # barra de título e a do sistema
        self.size = self.px(WIDTH), max(self.px(MIN_HEIGHT), min(self.px(HEIGHT), room))
        root.geometry("%dx%d" % self.size)
        self.canvas = tk.Canvas(root, highlightthickness=0, bd=0, takefocus=1)
        self.canvas.pack(fill="both", expand=True)
        self.body = tk.Canvas(root, highlightthickness=0, bd=0, takefocus=0)
        self.canvas.focus_set()
        self.canvas.bind("<Configure>", self.resized)
        root.bind("<Tab>", lambda event: self.walk(1))
        root.bind("<Shift-Tab>", lambda event: self.walk(-1))
        with contextlib.suppress(tk.TclError):
            root.bind("<ISO_Left_Tab>", lambda event: self.walk(-1))  # Shift+Tab no X11
        for key in ("<Return>", "<KP_Enter>", "<space>"):
            root.bind(key, lambda event: self.press())
        root.bind("<Escape>", lambda event: self.go("inicio"))
        for key in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Up>", "<Down>"):
            root.bind(key, self.scroll)
        with contextlib.suppress(tk.TclError):
            root.bind("<TouchpadScroll>", self.glide)  # só no Tk 9; nos outros, o touchpad já chega como roda do mouse
        root.bind("<FocusIn>", lambda event: event.widget is self.canvas and self.look_theme())
        self.show()
        self.title_bar()
        self.look_theme()
        self.read()
        if check:
            self.work("versao", data.news, self.version)
        self.timer = root.after(100, self.listen)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        """Uma rodada em andamento termina sozinha: é outro processo."""
        for timer in filter(None, (self.timer, self.redraw)):
            self.root.after_cancel(timer)
        self.root.destroy()

    # Dados -------------------------------------------------------------------
    def mine(self):
        known = data.number(self.version) not in (None, (0, 0, 0))
        return "Versão %s" % self.version if known else "Cópia de desenvolvimento, sem versão"

    def read(self):
        self.work("situacao", data.situation, self.config)

    def work(self, kind, action, *args):
        threading.Thread(target=background, args=(self.done, kind, action, *args), daemon=True).start()

    def look_theme(self):
        if not self.fixed:
            self.work("tema", system_theme)

    def active(self):
        """As partes que a rodada percorre; sem a situação lida, todas, para o pedido poder dizer o motivo."""
        known = [item for item in self.items if item["id"]]
        return tuple(item["id"] for item in known if item.get("roda") and item["estado"] != "so_neste_pc") if known else tuple(data.NAMES)

    def start(self, chosen=()):
        if self.busy or self.updating or not (chosen or self.active()):
            return
        self.busy, self.note = tuple(chosen) or self.active(), ""
        self.steps, self.began = ({}, None), datetime.now().astimezone()
        self.show()
        self.work("sincronizar", data.sync, self.config, chosen)

    def update(self):
        """Troca o plugin pela versão publicada. Enquanto isso nada mais começa: a pasta de onde esta janela roda está sendo trocada."""
        if not self.updating and not self.busy:
            self.updating, self.failed = True, ""
            self.show()
            self.work("atualizar", data.update, self.config)

    def listen(self):
        changed, self.ticks = False, self.ticks + 1
        if self.busy and not self.ending and self.ticks % 3 == 0:
            steps = data.progress(self.config, self.began)
            if steps[1] and steps != self.steps:  # sem parte atual, a rodada ainda não começou ou acabou de terminar
                self.steps, changed = steps, True
        if self.ticks % 100 == 0 and self.ready and self.alone.get("ligada") and not self.alone.get("manual") and not self.busy and not self.updating:  # a rodada automática não passa por esta janela
            changed = changed or self.next != data.next_round(self.alone["horas"])
            if data.last_round(self.config) != self.last:
                self.read()
        while not self.done.empty():
            kind, result, error = self.done.get()
            if kind == "tema":
                if result and result != self.theme:
                    self.theme, self.colors, changed = result, THEMES[result], True
                    self.title_bar()
                continue
            changed = True
            if kind == "situacao":
                self.ready = True
                if self.settling:  # só a leitura que vem depois de gravar: antes, o controle mostraria o valor antigo
                    self.saving, self.turning, self.settling = "", False, False
                if self.ending:  # só agora: antes, o erro antigo piscaria depois de uma rodada que deu certo
                    self.busy, self.ending = (), False
                if error:
                    self.items = [dict(id="", nome="Dados deste PC", estado="erro", rotulo="Não deu para ler", texto=str(error))]
                else:
                    self.items, self.last = result["partes"], result["ultima"]
                    self.alone = result.get("sozinha") or {}
            elif kind == "versao":
                self.found = result
                if error:
                    self.plugin.update(estado="sem_consulta", texto="%s. %s" % (self.mine(), error))
                elif data.number(self.version) in (None, (0, 0, 0)):
                    self.found = None  # cópia de desenvolvimento: não há com o que comparar
                elif result:
                    self.plugin.update(estado="novidade", texto="Versão %s disponível. A sua é a %s." % (result[0][0], self.version))
                else:
                    self.plugin.update(estado="em_dia", texto="%s, a mais nova" % self.mine())
            elif kind == "atualizar":
                try:
                    if error:
                        raise error
                    data.reopen(result, self.found[0][0])
                    return self.close()
                except Exception as reason:  # noqa: BLE001 - sem isto, a janela ficaria presa em "Atualizando"
                    self.updating, self.failed = False, "Não consegui atualizar. %s" % reason
            elif kind == "automatica":
                self.refused = "Não consegui %s. %s" % ("desligar" if self.alone["ligada"] else "ligar", error) if error else ""
                self.settling = True
                self.read()
            elif kind.startswith("parte:"):
                self.unsaved = (kind.partition(":")[2], str(error)) if error else ("", "")
                self.settling = True
                self.read()
            else:
                self.ending = True
                self.note = str(error) if error else "Já há uma sincronização em andamento. Tente daqui a pouco." if data.BUSY in result else ""
                self.read()
        if changed:
            self.show()
        self.timer = self.root.after(100, self.listen)

    def resized(self, event):
        size = event.width, event.height
        if size != self.size and min(size) > 1:
            self.size = size
            if not self.redraw:  # arrastar a borda manda dezenas de avisos por segundo
                self.redraw = self.root.after(30, self.show)

    # Peças -------------------------------------------------------------------
    def px(self, value):
        return int(round(value * self.scale))

    def png(self, name):
        if name == "livro":
            size = max(size for size in (32, 40, 48, 64, 80) if size == 32 or size <= self.px(32))
        else:
            size = 16 if self.scale < 1.2 else 24 if self.scale < 1.75 else 32
        key = "%s-%d%s" % (name, size, "-claro" if self.theme == "claro" else "")
        self.used.add(key)
        if key not in self.images:
            self.images[key] = tk.PhotoImage(master=self.root, file=str(ICONS / (key + ".png")))
        return self.images[key]

    @property
    def wide(self):
        return self.size[0] / self.scale

    @property
    def tall(self):
        return self.size[1] / self.scale

    def mix(self, first, second, amount):
        return "#%02x%02x%02x" % tuple(round(int(first[at:at + 2], 16) * (1 - amount) + int(second[at:at + 2], 16) * amount) for at in (1, 3, 5))

    def corner(self, radius, x, y, inside, outside, border=None):
        """A cor de um ponto do canto de cima, à esquerda, com a borda suavizada."""
        far = ((radius - x - .5) ** 2 + (radius - y - .5) ** 2) ** .5
        color = self.mix(border, inside, max(0, min(1, radius - max(1, self.px(1)) - far + .5))) if border else inside
        return self.mix(outside, color, max(0, min(1, radius - far + .5)))

    def rounded(self, width, height, radius, inside, outside, border=None):
        """Imagem de um retângulo pequeno de canto arredondado sobre a cor de trás; o Tk não tem um pronto."""
        radius = min(radius, width // 2, height // 2)  # o arredondamento da escala passaria da metade e cortaria a borda
        key = (width, height, radius, inside, outside, border)
        self.used.add(key)
        if key not in self.images:
            image, edge = tk.PhotoImage(master=self.root, width=width, height=height), max(1, self.px(1)) if border else 0
            image.put(border or inside, to=(0, 0, width, height))
            image.put(inside, to=(edge, edge, width - edge, height - edge))
            for y in range(radius):
                for x in range(radius):
                    color = self.corner(radius, x, y, inside, outside, border)
                    for at in ((x, y), (width - 1 - x, y), (x, height - 1 - y), (width - 1 - x, height - 1 - y)):
                        image.put(color, to=at)
            self.images[key] = image
        return self.images[key]

    def box(self, on, x, y, width, height, radius, inside, outside, border=None, tags=()):
        return on.create_image(self.px(x), self.px(y), anchor="nw", tags=tags,
                               image=self.rounded(self.px(width), self.px(height), self.px(radius), inside, outside, border))

    def card(self, on, x, y, width, height, radius, inside, outside, border=None):
        """O mesmo desenho para área grande: só os cantos são imagem, que em tela ampliada gastaria vários MB."""
        left, top, right, bottom, radius = self.px(x), self.px(y), self.px(x + width), self.px(y + height), self.px(radius)
        edge = max(1, self.px(1)) if border else 0
        for inset, color in ((0, border), (edge, inside)) if border else ((0, inside),):
            for dx, dy in ((radius, inset), (inset, radius)):
                on.create_rectangle(left + dx, top + dy, right - dx, bottom - dy, fill=color, width=0)
        for low in (False, True):
            for far in (False, True):
                key = ("canto", radius, inside, outside, border, low, far)
                self.used.add(key)
                if key not in self.images:
                    image = self.images[key] = tk.PhotoImage(master=self.root, width=radius, height=radius)
                    for py in range(radius):
                        for px in range(radius):
                            image.put(self.corner(radius, px, py, inside, outside, border), to=(radius - 1 - px if far else px, radius - 1 - py if low else py))
                on.create_image(right - radius if far else left, bottom - radius if low else top, anchor="nw", image=self.images[key])

    def text(self, on, x, y, value, font="texto", color="texto", anchor="w", tags=()):
        return on.create_text(self.px(x), self.px(y), text=value, font=self.fonts[font], fill=self.colors[color], anchor=anchor, tags=tags)

    def icon(self, on, x, y, name):
        on.create_image(self.px(x), self.px(y), image=self.png(name))

    def width(self, value, font="texto"):
        return self.fonts[font].measure(value) / self.scale

    def lines(self, value, width, font="texto"):
        """Quebra pela largura. Palavra maior que a linha, como um caminho, é partida."""
        found, line = [], ""
        for word in value.split():
            while self.width(word, font) > width:
                size = next(size for size in range(len(word), 0, -1) if size == 1 or self.width(word[:size], font) <= width)
                found += [line] if line else []
                found, line, word = [*found, word[:size]], "", word[size:]
            if line and self.width(line + " " + word, font) > width:
                found, line = [*found, line], word
            else:
                line = (line + " " + word).strip()
        return found + [line] if line else found

    def cut(self, value, width, font="texto"):
        if self.width(value, font) <= width:
            return value
        while value and self.width(value + "…", font) > width:
            value = value[:-1]
        return value.rstrip() + "…"

    def rule(self, on, start, end, y):
        on.create_line(self.px(start), self.px(y), self.px(end), self.px(y), fill=self.colors["linha"], width=max(1, int(self.scale)))

    def button_width(self, label, kind="comum"):
        return round(self.width(label, "botao")) + (16 if kind == "ligacao" else 28)

    def button(self, on, right, y, key, label, action, kind, behind):
        """`kind`: principal (preenchido), comum (contorno), marcado (a opção escolhida), ligacao (só texto) ou parado (sem clique).

        `key` identifica o botão: duas partes com erro têm o mesmo rótulo."""
        width, color = self.button_width(label, kind), self.colors
        x = right - width
        normal, over, border, ink = dict(principal=(color["acento"], color["acento_hover"], None, "sobre_acento"),
                                         comum=(color["cartao"], color["hover"], color["borda"], "texto"),
                                         marcado=(color["hover"], color["hover"], color["acento"], "acento_texto"),
                                         ligacao=(behind, color["hover"], None, "acento_texto"),
                                         parado=(color["cartao"], color["cartao"], color["borda_cartao"], "apagado"))[kind]
        if kind == "parado":
            tag = "parado"
            self.box(on, x, y, width, 32, 7, normal, behind, border)
        else:
            tag = self.clickable(on, x, y, width, 32, 7, (normal, over), behind, border, key, action)
        self.text(on, x + width / 2, y + 15.5, label, "botao", ink, "center", tags=(tag,))
        return x

    def clickable(self, on, x, y, width, height, radius, colors, behind, border, key, action):
        """Fundo que responde ao mouse e ao teclado, com a cor normal e a de quando o mouse está em cima. Devolve a etiqueta dele."""
        tag = "botao%d" % len(self.buttons)  # o Tk guarda os cliques pelo nome, mesmo depois de apagar
        ring = self.box(on, x - 3, y - 3, width + 6, height + 6, radius + 3, behind, behind, self.colors["acento"], tags=(tag + "-anel",))
        on.itemconfigure(ring, state="hidden")
        looks = [self.rounded(self.px(width), self.px(height), self.px(radius), look, behind, border) for look in colors]
        base = on.create_image(self.px(x), self.px(y), anchor="nw", image=looks[0], tags=(tag,))
        if (on, tag) not in self.faces:  # uma vez só: até o Python 3.14, religar deixaria o anterior na memória
            on.tag_bind(tag, "<Enter>", lambda event: self.hover(on, tag, True))
            on.tag_bind(tag, "<Leave>", lambda event: self.hover(on, tag, False))
            on.tag_bind(tag, "<ButtonRelease-1>", lambda event: self.inside(on, tag, event) and self.faces[on, tag][2]())
        self.faces[on, tag] = base, looks, action
        self.buttons.append((tag, key, action, on, y))
        return tag

    def hover(self, on, tag, over):
        base, looks, _ = self.faces[on, tag]
        on.itemconfigure(base, image=looks[over])
        on.configure(cursor="hand2" if over else "")

    def inside(self, on, tag, event):
        """Soltar o botão do mouse fora desiste do clique."""
        left, top, right, bottom = on.bbox(tag) or (0, 0, -1, -1)
        return left <= on.canvasx(event.x) <= right and top <= on.canvasy(event.y) <= bottom

    # Teclado e rolagem -------------------------------------------------------
    def walk(self, step):
        if self.buttons:
            self.focus = (0 if step > 0 else len(self.buttons) - 1) if self.focus is None else (self.focus + step) % len(self.buttons)
            self.chosen = self.buttons[self.focus][1]
            for index, (tag, _, _, on, y) in enumerate(self.buttons):
                on.itemconfigure(tag + "-anel", state="normal" if index == self.focus else "hidden")
                if index == self.focus and on is self.body:  # o botão escondido vem para a vista
                    self.move(max(self.at, self.px(y + 42) - self.span[0]) if self.px(y - 8) >= self.at else self.px(y - 8))
        return "break"

    def press(self):
        if self.focus is not None:
            self.buttons[self.focus][2]()

    def move(self, to):
        """Rola o meio até `to`, em pontos do alto dele. A conta é nossa: o Tk só sabe o tamanho depois de mostrar a janela."""
        tall, total = self.span
        self.at = int(max(0, min(to, total - tall)))
        self.body.yview_moveto(self.at / total)
        if self.body.find_withtag("barra"):
            top, right = self.at + self.at / total * tall, self.size[0] - self.px(7)
            self.body.coords("barra", right - self.px(4), top, right, top + tall / total * tall)

    def scroll(self, event):
        """Uma volta da roda anda 44 pontos; o touchpad do Windows manda frações dela, que se somam."""
        turn = -event.delta / 120 if event.delta else -1 if event.num == 4 or event.keysym == "Up" else 1
        self.drift += turn * self.px(44)
        whole = int(self.drift)
        self.drift -= whole
        self.move(self.at + whole)

    def glide(self, event):
        """Touchpad no Tk 9: o deslocamento vertical, em pontos, vem nos 16 bits de baixo."""
        down = event.delta & 0xFFFF
        self.move(self.at - (down - 0x10000 if down & 0x8000 else down))

    # Telas -------------------------------------------------------------------
    def go(self, screen):
        if screen != self.screen and not self.updating:
            self.screen, self.focus, self.chosen, self.at = screen, None, None, 0
            if screen == "inicio":  # entre as abas, o motivo da falha espera a pessoa voltar
                self.refused, self.unsaved, self.failed = "", ("", ""), ""
            self.show()

    def keep(self, key):
        """Põe o foco do teclado no botão `key`."""
        for index, button in enumerate(self.buttons):
            if button[1] == key:
                self.focus = index - 1
                self.walk(1)
                break

    def show(self):
        """Refaz a tela. O foco do teclado e a rolagem continuam onde a pessoa deixou."""
        if self.redraw:
            self.root.after_cancel(self.redraw)
        self.redraw, self.buttons, self.focus, self.used, at = None, [], None, set(), self.at
        for canvas in (self.canvas, self.body):
            canvas.delete("all")
            canvas.configure(bg=self.colors["fundo"], cursor="")
        self.root.configure(bg=self.colors["fundo"])
        changing = self.screen == "mudancas" and self.found
        if changing:
            top = self.header("Atualizando o Plugin", "Pode fechar a janela: a atualização termina sozinha.") if self.updating else self.header("O que muda no Plugin", "É uma versão desde a sua." if len(self.found) == 1 else "São %s versões desde a sua." % count(len(self.found)))
            if not self.updating:
                self.button(self.canvas, self.wide - 16, 24, "fechar", "Fechar lista", lambda: self.go("inicio"), "ligacao", self.colors["fundo"])
        elif self.screen in TABS:
            top = self.header("Configurações", "Algumas opções chegam depois.")
            self.button(self.canvas, self.wide - 16, 24, "voltar", "Voltar", lambda: self.go("inicio"), "ligacao", self.colors["fundo"])
            top = self.tabs(top - 2)
        else:
            finished = [item["nome"] for item in self.items if item["id"] in self.steps[0] and item["id"] in self.busy]
            top = self.header(*headline(self.plugin, self.items, self.busy, finished, self.ready))
            self.button(self.canvas, self.wide - 16, 24, "configurar", "Configurações", lambda: self.go("partes"), "ligacao", self.colors["fundo"])
        total = self.px((self.changes() if changing else getattr(self, self.screen)() if self.screen in TABS else self.home()) + 8)
        foot = self.footer()
        room = max(1, self.size[1] - self.px(top) - self.px(foot))
        self.body.place(x=0, y=self.px(top), width=self.size[0], height=room)
        self.span = room, max(room, total)
        self.body.configure(scrollregion=(0, 0, self.size[0], self.span[1]))
        if total > room:
            self.body.create_rectangle(0, 0, 0, 0, fill=self.colors["borda"], outline=self.colors["borda"], tags="barra")
        self.move(at)
        current = {(button[3], button[0]) for button in self.buttons}
        for key in self.faces.keys() - current:  # sem isto, um botão que saiu da tela seguraria a imagem dele
            self.faces[key] = None, (None, None), lambda: None
        for key in set(self.images) - self.used:  # sem isto, cada tela nova somaria memória até fechar
            del self.images[key]
        self.keep(self.chosen)

    def header(self, title, below):
        self.icon(self.canvas, 40, 40, "livro")
        room = self.wide - 72 - 130
        self.text(self.canvas, 72, 31, self.cut(title, room, "titulo"), "titulo")
        lines = self.lines(below, room)
        for index, line in enumerate(lines):
            self.text(self.canvas, 72, 55 + index * LINE, line, color="texto2")
        return TOP + LINE * max(0, len(lines) - 1)

    def tile(self, item, y, behind):
        if item["id"] in self.colors:
            self.box(self.body, 28, y + 14, 40, 40, 11, self.colors[item["id"]], behind)
            self.icon(self.body, 48, y + 34, item["id"])

    def looks(self, item):
        """A parte como ela aparece agora: durante a rodada, vale o andamento dela."""
        if item["id"] not in self.busy:
            return item
        finished, current = self.steps
        plain = dict(id=item["id"], nome=item["nome"])
        if item["id"] in finished:
            fine = not set(finished[item["id"]]) - data.NOTES
            return dict(plain, estado="em_dia" if fine else "terminou", texto="Já terminou" if fine else "Terminou com aviso")
        if item["id"] == current or len(self.busy) == 1:
            return dict(plain, estado="agora", texto="Buscando novidades")
        return dict(plain, estado="fila", texto="Começa em seguida")

    def home(self):
        items = [self.looks(item) for item in (self.plugin, *self.items)]
        wrong = [item["id"] for state in ("erro", "aviso") for item in items if item["estado"] == state]
        helped = [item["id"] for state in ("erro", "aviso") for item in items if item["estado"] == state and item.get("botao")]
        first = helped[0] if helped else "" if wrong else "plugin"  # um botão preenchido por tela
        heights = [self.part(item, 0, first, draw=False) for item in items]
        self.card(self.body, 16, 0, self.wide - 32, sum(heights), 14, self.colors["cartao"], self.colors["fundo"], self.colors["borda_cartao"])
        y = 0
        for index, (item, height) in enumerate(zip(items, heights)):
            if index and not {item["id"], items[index - 1]["id"]} & set(wrong):
                self.rule(self.body, 84, self.wide - 32, y)
            self.part(item, y, first)
            y += height
        return y

    def part(self, item, y, first, draw=True):
        """Desenha uma parte e devolve a altura dela; sem `draw`, só mede."""
        right, kind = self.wide - 32, "principal" if item["id"] == first else "comum"
        if item["estado"] in ("erro", "aviso"):
            return self.trouble(item, y, right, kind, draw)
        news = item["id"] == "plugin" and self.found
        mark = MARKS.get(item["estado"])
        if mark and item["estado"] == "desligada" and item["id"] == "memoria":
            mark = (mark[0], "desligada", mark[2])
        taken = self.button_width("Ver mudanças") if news else self.width(mark[1]) + 24 if mark else 0
        lines = self.lines(item["texto"], right - 84 - taken - 16) or [""]
        hint = self.lines(item.get("dica") or "", right - 106)
        if draw:
            self.tile(item, y, self.colors["cartao"])
            self.text(self.body, 84, y + 24, item["nome"], "nome", "texto2" if item["estado"] == "desligada" else "texto")
            for index, line in enumerate(lines):
                self.text(self.body, 84, y + 45 + index * LINE, line, color="aviso" if item["estado"] == "espera" else "texto2")
            if hint:
                self.icon(self.body, 92, y + 51 + len(lines) * LINE, "info")
            for index, line in enumerate(hint):
                self.text(self.body, 106, y + 51 + (len(lines) + index) * LINE, line, color="texto2")
            if news:
                self.button(self.body, right, y + 18, "mudancas", "Ver mudanças", lambda: self.go("mudancas"), kind, self.colors["cartao"])
            elif mark:
                self.text(self.body, right, y + 34, mark[1], color=mark[2], anchor="e")
                self.icon(self.body, right - taken + 10, y + 34, mark[0])
        return ROW + LINE * (len(lines) + len(hint) - 1) + (6 if hint else 0)

    def trouble(self, item, y, right, kind, draw):
        """Aviso ou erro: o que houve, o que fazer e o botão."""
        level = item["estado"]
        behind = self.colors[level + "_fundo"]
        action = dict(tentar=("Tentar de novo", lambda: self.start([item["id"]])), pasta=("Abrir pasta", lambda: self.open(item["pasta"]))).get(item.get("botao"))
        taken = self.button_width(action[0]) if action else 0
        label, lines = self.lines(item["rotulo"], right - 106 - taken - 12), self.lines(item["texto"], right - 84)
        extra = LINE * (len(label) - 1)
        height = ROW + 8 + extra + 20 * len(lines)
        if draw:
            self.card(self.body, 20, y + 2, self.wide - 40, height - 4, 11, behind, self.colors["cartao"])
            self.tile(item, y, behind)
            self.text(self.body, 84, y + 24, item["nome"], "nome")
            self.icon(self.body, 92, y + 45, "falha" if level == "erro" else "aviso")
            for index, line in enumerate(label):
                self.text(self.body, 106, y + 45 + index * LINE, line, color=level)
            for index, line in enumerate(lines):
                self.text(self.body, 84, y + 72 + extra + index * 20, line)
            if action:
                self.button(self.body, right, y + 18, "%s:%s" % (item["botao"], item["id"]), *action, "parado" if self.busy else kind, behind)
        return height

    def open(self, folder):
        try:
            data.open_folder(folder)
        except OSError as error:
            self.note = "Não deu para abrir a pasta: %s" % error
            self.show()

    def changes(self):
        """A linha do Plugin não sai do lugar: o que muda é o que vem abaixo dela."""
        label = "Atualizando" if self.updating else "Tentar de novo" if self.failed else "Atualizar"
        how = self.lines("Baixando e instalando a versão %s. No fim, a janela reabre sozinha." % self.found[0][0] if self.updating else self.failed or NEW_TALKS,
                         self.wide - 32 - 84 - self.button_width(label) - 16)
        top = ROW + LINE * (len(how) - 1)
        room, y, rows = self.wide - 32 - 92, top + 21, []
        for value, titles in self.found:
            rows.append((36, y, value, "botao", "acento_texto"))
            for title in titles or ["Sem descrição"]:
                for line in self.lines(title, room):
                    rows.append((92, y, line, "texto", "texto"))
                    y += 20
                y += 4
            y += 12
        height = y - 6
        self.card(self.body, 16, 0, self.wide - 32, height, 14, self.colors["cartao"], self.colors["fundo"], self.colors["borda_cartao"])
        self.tile(self.plugin, 0, self.colors["cartao"])
        self.text(self.body, 84, 24, "Plugin", "nome")
        for index, line in enumerate(how):
            self.text(self.body, 84, 45 + index * LINE, line, color="erro" if self.failed else "texto2")
        self.button(self.body, self.wide - 32, 18, "atualizar", label, self.update, "parado" if self.updating or self.busy else "principal", self.colors["cartao"])
        self.rule(self.body, 84, self.wide - 32, top)
        for row in rows:
            self.text(self.body, *row)
        return height

    def footer(self):
        """Desenha o rodapé e devolve a altura dele."""
        kind = "parado" if self.busy or self.updating or not self.ready or not self.active() else "comum"
        room = self.wide - 16 - self.button_width("Sincronizar agora", kind) - 40
        if self.busy:
            note = "Sincronizando: %d de %d" % (len(set(self.steps[0]) & set(self.busy)), len(self.busy))
        else:
            self.next = data.next_round(self.alone["horas"]) if self.alone.get("ligada") and not self.alone.get("manual") else ""
            last = "Última sincronização %s." % data.when(self.last) if self.last else "Ainda não houve sincronização."
            tail = " Próxima %s." % self.next if self.next else " Só quando você pedir." if self.last and self.alone.get("manual") else ""
            note = self.note or (last + tail if self.ready else "")
        lines = self.lines(note, room, "apoio")
        height = max(FOOT, len(lines) * 17 + 24)
        if self.busy:  # a altura não muda durante a rodada
            height = max(height, self.foot)
        self.foot = height
        top = self.tall - height
        self.rule(self.canvas, 0, self.wide, top)
        self.button(self.canvas, self.wide - 16, top + height / 2 - 16, "sincronizar", "Sincronizar agora", self.start, kind, self.colors["fundo"])
        first = top + height / 2 - len(lines) * 8.5 + 8 - (8 if self.busy else 0)
        for index, line in enumerate(lines):
            self.text(self.canvas, 24, first + index * 17, line, "apoio", "erro" if self.note and not self.busy else "texto2")
        if self.busy:
            long, part = min(280, room), len(set(self.steps[0]) & set(self.busy)) / len(self.busy)
            for size, color in ((long, "linha"), (long * part, "acento")):
                if size:
                    self.canvas.create_rectangle(self.px(24), self.px(first + 11), self.px(24 + size), self.px(first + 15), fill=self.colors[color], width=0)
        return height

    def title_bar(self):
        """Windows 10 e 11: barra de título na cor da janela. No Linux, quem manda é o sistema."""
        if os.name != "nt":
            return
        import ctypes
        self.root.update_idletasks()
        with contextlib.suppress(AttributeError, OSError):
            frame = ctypes.windll.user32.GetParent(self.root.winfo_id())
            for attribute, color in ((20, None), (35, "fundo"), (36, "texto"), (34, "linha")):
                shade = self.colors.get(color)
                value = ctypes.c_int(int(shade[5:7] + shade[3:5] + shade[1:3], 16) if shade else int(self.theme == "escuro"))
                ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(frame), attribute, ctypes.byref(value), 4)
