"""A tela da janela do YABook (#1125): só desenho e cliques. Os dados e as ações são do `yabook_launcher.py`.

Tudo é desenhado num Canvas, para sair igual no Windows e no Linux. Precisa do Tk, que no Linux é o pacote `python3-tk`.
"""
import contextlib
import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont

import yabook_launcher as data

ICONS = Path(__file__).resolve().parents[1] / "assets/janela"
FUNDO, CARTAO, HOVER, LINHA = "#131520", "#191b26", "#232631", "#282b37"
BORDA, BORDA_CARTAO = "#666a7c", "#2e313e"  # a do botão tem contraste de 3:1 com o cartão
TEXTO, TEXTO2, ACENTO, ACENTO_HOVER, SOBRE_ACENTO = "#eaebf0", "#a9acb8", "#9a9ed8", "#adb1e4", "#0d0f12"
VERMELHO, ERRO_FUNDO = "#f08a9c", "#241b27"
TILES = dict(plugin="#342c3b", memoria="#1f3234", tasks="#232d43", docs="#2a2942")
WIDTH, HEIGHT, ROW, TOP, FOOT = 560, 464, 68, 84, 52


def background(done, kind, action, *args):
    """Fora da classe de propósito: se a linha de execução guardasse a janela, fechá-la no meio derrubaria o programa no Linux."""
    try:
        done.put((kind, action(*args), None))
    except Exception as error:  # noqa: BLE001
        done.put((kind, None, error))


def joined(names):
    return " e ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


def headline(plugin, items, busy, ready):
    """(título, apoio) do alto da tela. O erro vem antes da versão nova."""
    if not ready:
        return "YABook", "Lendo a situação deste PC."
    bad = [item["nome"] for item in items if item["estado"] == "aviso"]
    good = [item["nome"] for item in items if item["estado"] == "em_dia"]
    fine = "%s %s em dia." % (joined(good), "está" if len(good) == 1 else "estão") if good else "Nenhuma parte sincronizou ainda."
    if busy:
        return "Sincronizando", "Pode fechar a janela: a sincronização termina sozinha."
    if len(bad) == 1:
        title = {"Memória": "A Memória não sincronizou", "Tasks": "O Tasks não sincronizou", "Docs": "O Docs não sincronizou"}
        return title.get(bad[0], "Algo precisa de atenção"), fine if good else "O motivo está abaixo."
    if bad:
        return "%d partes precisam de atenção" % len(bad), joined(bad) + "."
    if plugin["estado"] == "novidade":
        return "Há uma versão nova do Plugin", fine
    if items and len(good) == len(items):
        return "Tudo em dia", fine
    return "YABook neste PC", fine


class Window:
    def __init__(self, config, check=True, scale=None):
        if os.name == "nt":
            import ctypes
            with contextlib.suppress(AttributeError, OSError):
                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sem isto, o texto fica borrado em tela ampliada
        self.config, self.done, self.found, self.busy, self.note = config, queue.Queue(), None, (), ""
        self.items, self.last, self.ready, self.screen = [], None, False, "inicio"
        self.images, self.buttons, self.focus, self.list = {}, [], None, None
        self.version = data.installed_version()
        self.plugin = dict(id="plugin", nome="Plugin", estado="nunca", texto=self.mine())
        self.root = root = tk.Tk(className="YABook")
        self.scale = scale or root.winfo_fpixels("1i") / 96
        families = set(tkfont.families(root))
        base = next((name for name in ("Segoe UI", "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans") if name in families), "TkDefaultFont")
        strong = "Segoe UI Semibold" if "Segoe UI Semibold" in families else None
        self.fonts = {name: tkfont.Font(root=root, family=(strong or base) if bold else base, size=-self.px(size),
                                        weight="bold" if bold and not strong else "normal")
                      for name, size, bold in (("titulo", 19, True), ("nome", 14, True), ("botao", 13, True), ("texto", 13, False), ("apoio", 12, False))}
        root.title("YABook")
        root.configure(bg=FUNDO)
        root.resizable(False, False)
        root.iconphoto(True, self.png("livro"))
        self.canvas = tk.Canvas(root, bg=FUNDO, highlightthickness=0, bd=0, takefocus=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.focus_set()
        root.bind("<Tab>", lambda event: self.walk(1))
        root.bind("<Shift-Tab>", lambda event: self.walk(-1))
        with contextlib.suppress(tk.TclError):
            root.bind("<ISO_Left_Tab>", lambda event: self.walk(-1))  # Shift+Tab no X11
        for key in ("<Return>", "<space>"):
            root.bind(key, lambda event: self.press())
        root.bind("<Escape>", lambda event: self.go("inicio"))
        for key in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Up>", "<Down>"):
            root.bind(key, self.scroll)
        self.show()
        self.dark_title()
        self.read()
        if check:
            self.work("versao", data.news, self.version)
        self.timer = root.after(100, self.listen)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        """Uma rodada em andamento termina sozinha: é outro processo."""
        self.root.after_cancel(self.timer)
        self.root.destroy()

    # Dados -------------------------------------------------------------------
    def mine(self):
        known = data.number(self.version) not in (None, (0, 0, 0))
        return "Versão %s" % self.version if known else "Cópia de desenvolvimento, sem versão"

    def read(self):
        self.work("situacao", data.situation, self.config)

    def work(self, kind, action, *args):
        threading.Thread(target=background, args=(self.done, kind, action, *args), daemon=True).start()

    def start(self, chosen=()):
        if self.busy:
            return
        self.busy, self.note = tuple(chosen) or tuple(data.NAMES), ""
        self.show()
        self.work("sincronizar", data.sync, self.config, chosen)

    def listen(self):
        changed = False
        while not self.done.empty():
            kind, result, error = self.done.get()
            changed = True
            if kind == "situacao":
                self.ready = True
                if error:
                    self.items = [dict(id="", nome="Dados deste PC", estado="aviso", texto=str(error))]
                else:
                    self.items, self.last = result["partes"], result["ultima"]
            elif kind == "versao":
                self.found = result
                if error:
                    self.plugin.update(estado="nunca", texto="%s. %s" % (self.mine(), error))
                elif result:
                    self.plugin.update(estado="novidade", texto="Versão %s disponível. A sua é a %s." % (result[0][0], self.version))
                elif data.number(self.version) not in (None, (0, 0, 0)):
                    self.plugin.update(estado="em_dia", texto=self.mine())
            else:
                self.busy = ()
                self.note = str(error) if error else "Já há uma sincronização em andamento. Tente daqui a pouco." if data.BUSY in result else ""
                self.read()
        if changed:
            self.show()
        self.timer = self.root.after(100, self.listen)

    # Peças -------------------------------------------------------------------
    def px(self, value):
        return int(round(value * self.scale))

    def png(self, name):
        suffix = next(text for limit, text in ((1.13, ""), (1.38, "@1.25x"), (1.75, "@1.5x"), (99, "@2x")) if self.scale < limit)
        key = name + suffix
        if key not in self.images:
            self.images[key] = tk.PhotoImage(master=self.root, file=str(ICONS / (key + ".png")))
        return self.images[key]

    def rounded(self, width, height, radius, inside, outside, border=None):
        """Retângulo de canto arredondado e suavizado sobre a cor de trás; o Tk não tem um pronto."""
        key = (width, height, radius, inside, outside, border)
        if key in self.images:
            return self.images[key]
        image, edge = tk.PhotoImage(master=self.root, width=width, height=height), max(1, self.px(1)) if border else 0
        image.put(border or inside, to=(0, 0, width, height))
        image.put(inside, to=(edge, edge, width - edge, height - edge))

        def mix(first, second, amount):
            return "#%02x%02x%02x" % tuple(round(int(first[at:at + 2], 16) * (1 - amount) + int(second[at:at + 2], 16) * amount) for at in (1, 3, 5))

        for y in range(radius):
            for x in range(radius):
                far = ((radius - x - .5) ** 2 + (radius - y - .5) ** 2) ** .5
                color = mix(border, inside, max(0, min(1, radius - edge - far + .5))) if border else inside
                color = mix(outside, color, max(0, min(1, radius - far + .5)))
                for at in ((x, y), (width - 1 - x, y), (x, height - 1 - y), (width - 1 - x, height - 1 - y)):
                    image.put(color, to=at)
        self.images[key] = image
        return image

    def box(self, x, y, width, height, radius, inside, outside, border=None, tags=()):
        return self.canvas.create_image(self.px(x), self.px(y), anchor="nw", tags=tags,
                                        image=self.rounded(self.px(width), self.px(height), self.px(radius), inside, outside, border))

    def text(self, x, y, value, font="texto", color=TEXTO, anchor="w", canvas=None, tags=()):
        return (canvas or self.canvas).create_text(self.px(x), self.px(y), text=value, font=self.fonts[font], fill=color, anchor=anchor, tags=tags)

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

    def rule(self, start, end, y):
        self.canvas.create_line(self.px(start), self.px(y), self.px(end), self.px(y), fill=LINHA, width=max(1, int(self.scale)))

    def button(self, right, y, label, action, kind, behind):
        """`kind`: principal (preenchido), comum (contorno), ligacao (só texto) ou parado (sem clique)."""
        width, tag = round(self.width(label, "botao")) + (16 if kind == "ligacao" else 28), "botao%d" % len(self.buttons)
        x = right - width
        normal, over, border, color = dict(principal=(ACENTO, ACENTO_HOVER, None, SOBRE_ACENTO), comum=(CARTAO, HOVER, BORDA, TEXTO),
                                           ligacao=(behind, HOVER, None, ACENTO), parado=(CARTAO, CARTAO, BORDA_CARTAO, TEXTO2))[kind]
        if kind != "parado":
            self.canvas.itemconfigure(self.box(x - 3, y - 3, width + 6, 38, 10, behind, behind, ACENTO, tags=(tag + "-anel",)), state="hidden")
        looks = [self.rounded(self.px(width), self.px(32), self.px(7), look, behind, border) for look in (normal, over)]
        base = self.canvas.create_image(self.px(x), self.px(y), anchor="nw", image=looks[0], tags=(tag,))
        self.text(x + width / 2, y + 15.5, label, "botao", color, "center", tags=(tag,))
        if kind != "parado":
            for event, look, cursor in (("<Enter>", looks[1], "hand2"), ("<Leave>", looks[0], "")):
                self.canvas.tag_bind(tag, event, lambda _, look=look, cursor=cursor: (
                    self.canvas.itemconfigure(base, image=look), self.canvas.configure(cursor=cursor)))
            self.canvas.tag_bind(tag, "<ButtonRelease-1>", lambda event: action())
            self.buttons.append((tag, label, action))
        return x

    # Teclado e rolagem -------------------------------------------------------
    def walk(self, step):
        if self.buttons:
            self.focus = (0 if step > 0 else len(self.buttons) - 1) if self.focus is None else (self.focus + step) % len(self.buttons)
            for index, (tag, _, _) in enumerate(self.buttons):
                self.canvas.itemconfigure(tag + "-anel", state="normal" if index == self.focus else "hidden")
        return "break"

    def press(self):
        if self.focus is not None:
            self.buttons[self.focus][2]()

    def scroll(self, event):
        if self.list:
            self.list.yview_scroll(-1 if event.num == 4 or event.delta > 0 or event.keysym == "Up" else 1, "units")
            self.bar()

    # Telas -------------------------------------------------------------------
    def go(self, screen):
        if screen != self.screen:
            self.screen, self.focus = screen, None
            self.show()

    def show(self):
        focused = self.buttons[self.focus][1] if self.focus is not None else None
        if self.list:
            self.list.destroy()
        self.list, self.buttons, self.focus = None, [], None
        self.canvas.delete("all")
        self.canvas.configure(cursor="")
        body = self.changes() if self.screen == "mudancas" and self.found else self.home()
        height = max(HEIGHT, body + 16 + FOOT)
        self.footer(height)
        self.size = self.px(WIDTH), self.px(height)
        self.root.geometry("%dx%d" % self.size)
        for index, (_, label, _) in enumerate(self.buttons):  # a tela se refaz sozinha: quem usa o teclado não perde o lugar
            if label == focused:
                self.focus = index - 1
                self.walk(1)
                break

    def header(self, title, below):
        self.canvas.create_image(self.px(20), self.px(20), anchor="nw", image=self.png("livro"))
        self.text(72, 31, self.cut(title, 400, "titulo"), "titulo")
        self.text(72, 54, self.cut(below, 400), "texto", TEXTO2)

    def row(self, item, y, below, color=TEXTO2, behind=CARTAO, x=84, right=528):
        if item["id"] in TILES:
            self.box(28, y + 14, 40, 40, 11, TILES[item["id"]], behind)
            self.canvas.create_image(self.px(48), self.px(y + 34), image=self.png(item["id"]))
        self.text(84, y + 24, item["nome"], "nome")
        self.text(x, y + 45, self.cut(below, right - x - 12), "texto", color)

    def home(self):
        items = [self.plugin, *self.items]
        helps = [self.reason(item["texto"]) if item["estado"] == "aviso" else [] for item in items]
        heights = [ROW + (8 + 20 * len(lines) if lines else 0) for lines in helps]
        self.header(*headline(self.plugin, self.items, self.busy, self.ready))
        self.box(16, TOP, 528, sum(heights), 14, CARTAO, FUNDO, BORDA_CARTAO)
        y, broken = TOP, any(helps)
        for index, (item, lines, height) in enumerate(zip(items, helps, heights)):
            if index and not lines and not helps[index - 1]:
                self.rule(84, 528, y)
            if lines:
                self.failure(item, y, lines, height)
            elif item["id"] == "plugin" and self.found:
                left = self.button(528, y + 18, "Ver mudanças", lambda: self.go("mudancas"), "comum" if broken else "principal", CARTAO)
                self.row(item, y, item["texto"], right=left)
            else:
                self.row(item, y, "Sincronizando…" if item["id"] in self.busy else item.get("resumo") or item["texto"], right=self.state(item, y))
            y += height
        return y

    def reason(self, value):
        """Até três linhas: com erro em todas as partes, a janela ainda cabe na tela de um notebook."""
        lines = self.lines(value, 440)
        return lines if len(lines) <= 3 else [*lines[:2], self.cut(lines[2] + " " + lines[3], 440)]

    def state(self, item, y):
        """O que fica à direita de uma parte sem erro. Devolve onde começa."""
        if item["estado"] == "espera":
            return self.button(528, y + 18, "Tentar de novo", lambda: self.start([item["id"]]), "parado" if self.busy else "comum", CARTAO)
        if item["estado"] != "em_dia" or item["id"] in self.busy:  # nunca rodou, só neste PC, desligada: o texto da linha já diz
            return 528
        self.text(528, y + 34, "em dia", "texto", TEXTO2, "e")
        left = 528 - self.width("em dia") - 14
        self.canvas.create_image(self.px(left), self.px(y + 34), image=self.png("ok"))
        return left - 10

    def failure(self, item, y, lines, height):
        self.box(20, y + 2, 520, height - 4, 11, ERRO_FUNDO, CARTAO)
        right = 528
        if item["id"] in data.NAMES:
            right = self.button(528, y + 18, "Tentar de novo", lambda: self.start([item["id"]]), "parado" if self.busy else "principal", ERRO_FUNDO)
        self.canvas.create_image(self.px(92), self.px(y + 45), image=self.png("falha"))
        self.row(item, y, "Sincronizando…" if item["id"] in self.busy else item.get("resumo") or "Não deu para ler", VERMELHO, ERRO_FUNDO, 106, right)
        for index, line in enumerate(lines):
            self.text(84, y + 72 + index * 20, line)

    def changes(self):
        """A linha do Plugin não sai do lugar: o que muda é o que vem abaixo dela."""
        count, height = len(self.found), 308
        self.header("O que muda no Plugin", "É uma versão desde a sua." if count == 1 else "São %d versões desde a sua." % count)
        self.button(544, 24, "Fechar lista", lambda: self.go("inicio"), "ligacao", FUNDO)
        self.box(16, TOP, 528, height, 14, CARTAO, FUNDO, BORDA_CARTAO)
        self.row(self.plugin, TOP, "Atualizar por aqui: em breve.")
        self.rule(84, 528, TOP + ROW)
        tall = height - ROW - 14
        self.list = box = tk.Canvas(self.canvas, width=self.px(500), height=self.px(tall), bg=CARTAO, highlightthickness=0, bd=0,
                                    yscrollincrement=self.px(22))
        self.canvas.create_window(self.px(30), self.px(TOP + ROW + 5), anchor="nw", window=box)
        y = 16
        for value, titles in self.found:
            self.text(6, y, value, "botao", ACENTO, canvas=box)
            for title in titles or ["Sem descrição"]:
                for line in self.lines(title, 420):
                    self.text(62, y, line, canvas=box)
                    y += 20
                y += 4
            y += 12
        box.configure(scrollregion=(0, 0, self.px(500), self.px(max(y - 16, tall))))
        if y - 16 > tall:
            box.create_rectangle(0, 0, 0, 0, fill=BORDA, outline=BORDA, tags="barra")
        self.bar()
        return TOP + height

    def bar(self):
        """A barra de rolagem, no canto direito da lista."""
        first, last = self.list.yview()
        top, tall = self.list.canvasy(0), self.list.winfo_reqheight()
        if self.list.find_withtag("barra"):
            self.list.coords("barra", self.px(494), top + first * tall, self.px(498), top + last * tall)

    def footer(self, height):
        self.rule(0, WIDTH, height - FOOT)
        label = "Sincronizando…" if self.busy else "Sincronizar agora"
        left = self.button(544, height - 42, label, self.start, "parado" if self.busy or not self.ready else "comum", FUNDO)
        note = self.note or ("Última sincronização %s." % data.when(self.last) if self.last else "Ainda não sincronizou por aqui." if self.ready else "")
        lines = self.lines(note, left - 40, "apoio")[:2]
        for index, line in enumerate(lines):
            self.text(24, height - 26 + (index - (len(lines) - 1) / 2) * 16, line, "apoio", VERMELHO if self.note else TEXTO2)

    def dark_title(self):
        """Windows 10 e 11: barra de título na cor da janela. No Linux, quem manda é o sistema."""
        if os.name != "nt":
            return
        import ctypes
        self.root.update_idletasks()
        with contextlib.suppress(AttributeError, OSError):
            frame = ctypes.windll.user32.GetParent(self.root.winfo_id())
            for attribute, color in ((20, None), (35, FUNDO), (36, TEXTO), (34, LINHA)):
                value = ctypes.c_int(int(color[5:7] + color[3:5] + color[1:3], 16) if color else 1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(frame), attribute, ctypes.byref(value), 4)
