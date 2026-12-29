"""As Configurações da janela do YABook (#1181): só desenho e cliques, desenhados pela `Window` do `yabook_janela.py`.

O que ainda não funciona aparece como "em breve", sem chave.
"""
import os

import yabook_launcher as data

TABS = dict(partes="Partes", sincronizacao="Sincronização", atualizacao="Atualização", cargos="Cargos")
PARTS = (("plugin", "Plugin", "Base das outras partes, por isso não desliga."),
         ("memoria", "Memória", "Lembra do seu jeito entre conversas."),
         ("tasks", "Tasks", "Quadro e cards do seu trabalho."),
         ("docs", "Docs", "Documentos do seu trabalho."),
         ("vscode", "Extensão do VS Code", "Sincronizar e quadro dentro do editor."),
         ("design", "Design", "Ajuda a desenhar telas."),
         ("agentes", "Agentes", "Ajudantes com cargo, como o revisor."))
ROLES = (("desenvolvedor", "Desenvolvedor", "Escreve e corrige o código."),
         ("desenhista", "Desenhista", "Desenha a tela e mostra antes."),
         ("pesquisador", "Pesquisador", "Acha um fato no código ou na internet."),
         ("revisor", "Revisor", "Revisa a entrega sem saber quem fez."),
         ("critico", "Crítico", "Aponta falhas antes da decisão."),
         ("provador", "Provador real", "Testa na sua máquina, com seus dados."),
         ("conferente", "Conferente de docs", "Confere na documentação oficial."),
         ("analista", "Analista", "Conta quantas vezes algo aconteceu."),
         ("coordenador", "Coordenador", "Divide o trabalho e acompanha."),
         ("orquestrador", "Orquestrador", "Cuida de vários coordenadores."))
NEED_TASKS = ("coordenador", "orquestrador")
SOON = "em breve"
WAIT = "Um instante."


class Settings:
    """Parte da `Window`: cada aba desenha o meio e devolve a altura dele."""

    # Ações -------------------------------------------------------------------
    def switch(self, wanted):
        """Liga ou desliga a sincronização sozinha."""
        if not self.turning and not self.saving and not self.busy and wanted != self.alone.get("ligada"):
            self.turning, self.refused = True, ""
            self.show()
            self.work("automatica", data.switch, self.config, wanted)

    def choose(self, part, wanted):
        """Põe ou tira uma parte da sincronização desta janela."""
        if not self.saving and not self.turning:  # as duas gravam a mesma configuração: uma de cada vez
            self.saving, self.unsaved = part, ("", "")
            self.show()
            self.work("parte:" + part, data.choose, self.config, part, wanted)

    # Peças -------------------------------------------------------------------
    def tabs(self, y):
        """As abas, no Canvas do topo. Devolve onde elas terminam."""
        x, behind = 24, self.colors["fundo"]
        for key, name in TABS.items():
            width, active = self.width(name, "botao"), key == self.screen
            tag = self.clickable(self.canvas, x - 6, y + 3, round(width) + 12, 26, 7, (behind, self.colors["hover"]), behind, None,
                                 "aba:" + key, lambda key=key: self.tab(key))
            self.text(self.canvas, x, y + 16, name, "botao", "texto" if active else "texto2", tags=(tag,))
            if active:
                self.canvas.create_rectangle(self.px(x), self.px(y + 31), self.px(x + width), self.px(y + 34), fill=self.colors["acento"], width=0)
            x += width + 28
        self.rule(self.canvas, 16, self.wide - 16, y + 34)
        return y + 38

    def tab(self, key):
        self.go(key)
        self.keep("aba:" + key)

    def toggle(self, right, y, key, on, action):
        behind = self.colors["cartao"]
        inside = self.colors["acento"] if on else behind
        tag = self.clickable(self.body, right - 36, y, 36, 20, 10, (inside, inside), behind, None if on else self.colors["borda"], key, action)
        tall = self.px(20)
        size = self.px(14) - (tall - self.px(14)) % 2  # sobra igual em cima e embaixo, em qualquer escala
        gap = (tall - size) // 2
        self.body.create_image(self.px(right - 36) + (self.px(36) - size - gap if on else gap), self.px(y) + gap, anchor="nw", tags=(tag,),
                               image=self.rounded(size, size, size // 2, self.colors["sobre_acento" if on else "texto2"], inside))

    def option(self, y, title, lines, extra=6, soon=False):
        """Cartão de um ajuste. `lines` são pares (texto, cor). Devolve (onde termina, onde vai o controle)."""
        found = [(line, color) for text, color in lines for line in self.lines(text, self.wide - 64)]
        height = 46 + 19 * len(found) + extra
        self.card(self.body, 16, y, self.wide - 32, height, 14, self.colors["cartao"], self.colors["fundo"], self.colors["borda_cartao"])
        self.text(self.body, 32, y + 23, title, "nome")
        if soon:
            self.text(self.body, self.wide - 32, y + 23, SOON, "apoio", "texto2", "e")
        for index, (line, color) in enumerate(found):
            self.text(self.body, 32, y + 46 + index * 19, line, color=color)
        return y + height, y + 44 + 19 * len(found)

    def small(self, x, y, lines, step, color="texto2", font="apoio"):
        for index, line in enumerate(lines):
            self.text(self.body, x, y + index * step, line, font, color)

    # Abas --------------------------------------------------------------------
    def partes(self):
        other = self.alone.get("outra")
        hint = self.lines(self.alone["texto"] + " Quem escolhe as partes é ela." if other else
                          "Desligar vale só para esta janela: Memória e Tasks ainda podem se enviar por fora dela.", self.wide - 40, "apoio")
        self.small(20, 12, hint, 17)
        right, top, rows = self.wide - 32, 12 + 17 * len(hint), []
        known = {item["id"]: item for item in self.items}
        for key, name, about in PARTS:
            item, color = known.get(key, {}), "texto2"
            on = True if item.get("roda") else False if item.get("fora") else None  # None: não há o que ligar
            side = "" if on is not None or key in data.NAMES and key not in known else "sempre ligado" if key == "plugin" else SOON if key not in data.NAMES else "não configurad" + ("a" if key == "memoria" else "o")
            if other and on is not None:
                on, side = None, ("ligad" if on else "desligad") + ("a" if key == "memoria" else "o")
            if key == self.saving:
                about = WAIT
            elif key == self.unsaved[0]:
                about, color = "Não consegui salvar. " + self.unsaved[1], "erro"
            taken = 36 if on is not None else self.width(side, "apoio")
            rows.append((key, name, self.lines(about, right - 70 - taken - 16, "apoio"), color, on, side))
        heights = [46 + 16 * (len(row[2]) - 1) for row in rows]
        self.card(self.body, 16, top, self.wide - 32, sum(heights) + 4, 14, self.colors["cartao"], self.colors["fundo"], self.colors["borda_cartao"])
        y = top + 2
        for (key, name, lines, color, on, side), height in zip(rows, heights):
            middle = y + height / 2
            if key != "plugin":
                self.rule(self.body, 70, right, y)
            self.box(self.body, 28, middle - 15, 30, 30, 8, self.colors[key], self.colors["cartao"])
            self.icon(self.body, 43, middle, key)
            self.text(self.body, 70, y + 15, name, "nome")
            self.small(70, y + 33, lines, 16, color)
            if on is None:
                self.text(self.body, right, middle, side, "apoio", "texto2", "e")
            else:
                self.toggle(right, middle - 10, "parte:" + key, on, lambda key=key, on=on: self.choose(key, not on))
            y += height
        return y + 2

    def sincronizacao(self):
        can, lines = self.alone.get("pode"), [(WAIT if self.turning else self.alone.get("texto") or "", "texto2")]
        if can:
            lines.append(("1 e 4 horas: em breve.", "texto2"))
        if self.refused:
            lines.append((self.refused, "erro"))
        end, y = self.option(12, "Sincronizar sozinho", lines, 44 if can else 6)
        x = 32
        for name, wanted in (("%d horas" % self.alone["horas"], True), ("Só manual", False)) if can else ():
            x += self.button_width(name)
            kind = "marcado" if wanted == self.alone["ligada"] else "parado" if self.busy or self.turning or self.saving else "comum"
            self.button(self.body, x, y, "sozinha:%s" % wanted, name, lambda wanted=wanted: self.switch(wanted), kind, self.colors["cartao"])
            x += 8
        return self.option(end + 8, "Avisar quando der erro", [(
            "O aviso já aparece quando a sincronização sozinha falha. Desligar o aviso vem depois." if os.name != "nt" else
            "Por enquanto, só no Linux, junto com a sincronização sozinha.", "texto2")], soon=True)[0]

    def atualizacao(self):
        end, _ = self.option(12, "Atualizar sozinho", [("Por enquanto, peça ao agente. Quando há versão nova, a tela principal mostra o que muda.", "texto2")], soon=True)
        return self.option(end + 8, "Voltar para a anterior", [("Plugin: %s." % self.mine().lower(), "texto2")], soon=True)[0]

    def cargos(self):
        hint = self.lines("Escolher os cargos vem depois. Por enquanto, ficam todos como hoje.", self.wide - 110)
        self.small(20, 18, hint, 19, font="texto")
        self.text(self.body, self.wide - 20, 18, SOON, "apoio", "texto2", "e")
        y, width = 18 + 19 * len(hint), (self.wide - 36) / 2
        for start in range(0, len(ROLES), 2):
            pair = [(key, name, self.lines(about, width - 52, "apoio")) for key, name, about in ROLES[start:start + 2]]
            height = max(38 + 16 * len(lines) + (16 if key in NEED_TASKS else 0) for key, _, lines in pair)
            for index, (key, name, lines) in enumerate(pair):
                x = 16 + index * (width + 4)
                self.card(self.body, x, y, width, height, 10, self.colors["cartao"], self.colors["fundo"], self.colors["borda_cartao"])
                self.box(self.body, x + 8, y + 8, 28, 28, 8, self.colors["hover"], self.colors["cartao"])
                self.icon(self.body, x + 22, y + 22, "cargo-" + key)
                self.text(self.body, x + 44, y + 15, name, "botao")
                self.small(x + 44, y + 32, lines, 16)
                if key in NEED_TASKS:
                    self.text(self.body, x + 44, y + 32 + 16 * len(lines), "Precisa do Tasks.", "apoio", "aviso")
            y += height + 4
        return y - 2
