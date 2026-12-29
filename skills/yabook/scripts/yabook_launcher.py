#!/usr/bin/env python3
"""Janela do YABook (#1115): a situação de cada parte, sincronizar a pedido e as mudanças da versão nova.

Só abre quando a pessoa pede; nada roda sozinho nem fica na memória depois de fechada. Quem sincroniza é o
`yabook_pcs.py`, em outro processo e com a trava dele. Precisa do Tk, que no Linux é o pacote `python3-tk`.
"""
import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stdio_utf8 import utf8_stdio  # noqa: E402
from tasks_runtime import processes  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
NAMES = dict(memoria="Memória", tasks="Tasks", docs="Docs")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ROUND_LIMIT = 15 * 60
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
BUSY = "Outra rodada está em andamento."
# Avisos que não impedem a sincronização: a parte continua em dia, com a ressalva.
NOTES = {"sem_termos"}


# Dados -----------------------------------------------------------------------
def default_config():
    return Path(os.environ.get("YABOOK_CONFIG") or "~/.config/yabook/config.json").expanduser()


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def number(value):
    found = VERSION.fullmatch(value or "")
    return tuple(map(int, found.groups())) if found else None


def installed_version():
    return _read(SCRIPTS.parents[2] / ".claude-plugin/plugin.json").get("version", "")


def when(value, now=None):
    """Horário curto: "às 14h05", "ontem às 14h05" ou "em 12/03 às 14h05"."""
    moment, now = datetime.fromisoformat(value).astimezone(), (now or datetime.now()).astimezone()
    days = (now.date() - moment.date()).days
    return {0: "", 1: "ontem "}.get(days, moment.strftime("em %d/%m ")) + moment.strftime("às %Hh%M")


def _remote(root):
    """Se a base tem para onde enviar; sem remoto, ou sem Git, ela fica só neste PC por escolha da pessoa."""
    result = subprocess.run(["git", "-C", str(root), "remote"], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW)
    if result.returncode and (Path(root) / ".git").exists():
        raise ValueError((result.stderr.strip().splitlines() or ["sem motivo informado"])[-1])
    return bool(result.stdout.strip())


def parts(config):
    """[{id, nome, estado, texto}] do que sincroniza. Estados: em_dia, espera, aviso, nunca, so_neste_pc e desligada."""
    from tasks_runtime.pc_situation import describe
    import yabook_pcs
    cfg = _read(config)
    active, known = yabook_pcs.folders(cfg), yabook_pcs.folders(dict(cfg, pcs_iguais={}))
    state = _read(Path(config).parent / "pcs-iguais/estado.json")
    now, found = datetime.now().astimezone(), []
    for key, name in NAMES.items():
        item, last = dict(id=key, nome=name), (state.get("partes") or {}).get(key)
        remote = failure = None
        if key in active and active[key].is_dir():
            try:
                remote = _remote(active[key])
            except (OSError, ValueError) as error:
                failure = "O Git não abriu a pasta: %s" % error
        if key not in active:
            item.update(estado="desligada", texto="Fora da sincronização neste PC" if key in known else "Não configurado neste PC")
        elif not active[key].is_dir():
            item.update(estado="aviso", texto="A pasta não existe: %s" % active[key])
        elif failure:
            item.update(estado="aviso", texto=failure)
        elif not remote and not (last and set(last["codigos"]) - NOTES):  # com erro na última rodada, o erro aparece
            item.update(estado="so_neste_pc", texto="Só neste PC, sem envio")
        elif not last:
            item.update(estado="nunca", texto="Ainda não sincronizou por aqui")
        elif last.get("pulou"):
            item.update(estado="espera", texto="Não sincronizou: " + last["pulou"])
        else:
            problems = [code for code in last["codigos"] if code not in NOTES]
            since = lambda code: (state.get("desde") or {}).get(key + ":" + code, last["em"])
            late = [code for code in problems if now - datetime.fromisoformat(since(code)) >= yabook_pcs.WAIT.get(code, timedelta())]
            lines = [line[:1].upper() + line[1:] for line in last["linhas"]]
            texts = [describe(dict(repositorio=key, codigo=code, desde=since(code)), now) for code in last["codigos"]]
            if problems:
                item.update(estado="aviso" if late else "espera", texto=". ".join([*texts, *lines]))
            else:
                item.update(estado="em_dia", texto=". ".join(["Em dia, " + when(last["em"], now), *lines]), nota=". ".join(texts))
        found.append(item)
    return found


def _program(name, config, *args):
    """Roda um programa do YABook em outro processo e devolve o que ele escreveu; falha vira ValueError."""
    command = [sys.executable, "-X", "utf8", str(SCRIPTS / name), "--config", str(config), *args]
    if os.name == "nt":  # o `pythonw` não tem janela, mas os `git` abertos por ele teriam
        command[0] = str(Path(command[0]).with_name("python.exe"))
    try:
        result = processes.run(command, timeout=ROUND_LIMIT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ValueError("O programa passou de %d minutos e foi encerrado" % (ROUND_LIMIT // 60)) from None
    if result.returncode:
        raise ValueError((result.stderr or result.stdout).strip()[-300:] or "O programa falhou sem dizer o motivo")
    return result.stdout


def sync(config, chosen=()):
    """Uma rodada a pedido. Devolve as linhas."""
    return _program("yabook_pcs.py", config, "rodar", "--agora", *chosen).splitlines()


def situation(config):
    """As partes, lidas em outro processo: carregar aqui o que as lê aumentaria a memória da janela enquanto ela existir."""
    return json.loads(_program("yabook_launcher.py", config, "situacao"))["partes"]


def changes(releases, current):
    """[(versão, [títulos])] das versões do plugin mais novas que `current`, da mais nova à mais antiga."""
    mine, found = number(current), []
    for release in releases:
        value = number(release.get("tag_name"))
        if mine and value and value > mine and not release.get("draft"):
            titles = re.findall(r"^\* (.+?) by @\S+ in https?://\S+$", release.get("body") or "", re.MULTILINE)
            found.append((value, titles))
    return [(".".join(map(str, value)), titles) for value, titles in sorted(found, reverse=True)]


def news(current):
    """Consulta as versões publicadas, só leitura."""
    from repo_identity import ADDRESSES
    for address in ADDRESSES:
        try:
            result = processes.run(["gh", "api", "repos/%s/releases?per_page=100" % address], timeout=60, creationflags=NO_WINDOW)
        except FileNotFoundError:
            raise ValueError("Para saber se há versão nova, falta instalar o programa gh, do GitHub") from None
        except subprocess.TimeoutExpired:
            break
        if not result.returncode:
            return changes(json.loads(result.stdout), current)
        if "404" not in result.stderr:
            break
    raise ValueError("Não deu para consultar as versões no GitHub")


# Janela ----------------------------------------------------------------------
COLORS = dict(em_dia="#1a7f4b", novidade="#1f5fbf", espera="#b54708", aviso="#b42318", nunca="#667085", so_neste_pc="#667085", desligada="#98a2b3")
MARKS = dict(em_dia="●", novidade="▲", espera="◆", aviso="■", nunca="○", so_neste_pc="●", desligada="○")


def background(done, kind, action, *args):
    """Fora da classe de propósito: se a linha de execução guardasse a janela, fechá-la no meio derrubaria o programa no Linux."""
    try:
        done.put((kind, action(*args), None))
    except Exception as error:  # noqa: BLE001
        done.put((kind, None, error))


class Window:
    def __init__(self, config, check=True):
        import tkinter as tk
        from tkinter import font, ttk
        if os.name == "nt":
            import contextlib
            import ctypes
            with contextlib.suppress(AttributeError, OSError):
                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sem isto, o texto fica borrado em tela ampliada
        self.config, self.done, self.found, self.busy = config, queue.Queue(), None, False
        self.items = [dict(id=key, nome=name, estado="nunca", texto="Lendo…") for key, name in NAMES.items()]
        self.root = root = tk.Tk()
        self.tk, self.ttk = tk, ttk
        family = font.nametofont("TkDefaultFont").actual("family")  # a do sistema; o nome vazio cai em outra letra
        self.font = lambda size, *style: (family, size, *style)
        root.title("YABook")
        scale = root.winfo_fpixels("1i") / 96
        root.geometry("%dx%d" % (620 * scale, 470 * scale))
        root.minsize(int(480 * scale), int(380 * scale))
        self.pad = pad = int(16 * scale)
        body = ttk.Frame(root, padding=pad)
        body.pack(fill="both", expand=True)
        top = ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top, text="YABook", font=self.font(18, "bold")).pack(side="left")
        self.button = ttk.Button(top, text="Sincronizar agora", command=self.start)
        self.button.pack(side="right")
        self.rows = ttk.Frame(body)
        self.rows.pack(fill="both", expand=True, pady=pad)
        self.status = ttk.Label(body, foreground="#475467", wraplength=int(580 * scale))
        self.status.pack(fill="x")
        self.version = installed_version()
        self.plugin = dict(id="plugin", nome="Plugin", estado="nunca", texto="Versão %s. Consultando se há outra…" % (self.version or "desconhecida"))
        self.show()
        self.read()
        if check:
            self.work("versao", news, self.version)
        else:
            self.plugin["texto"] = "Versão %s" % (self.version or "desconhecida")
            self.show()
        self.timer = root.after(100, self.listen)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        """Uma rodada em andamento termina sozinha: é outro processo."""
        self.root.after_cancel(self.timer)
        self.root.destroy()

    def show(self):
        for child in self.rows.winfo_children():
            child.destroy()
        for item in [self.plugin, *self.items]:
            row = self.ttk.Frame(self.rows, padding=(0, self.pad // 2))
            row.pack(fill="x")
            row.columnconfigure(2, weight=1)
            self.ttk.Label(row, text=MARKS[item["estado"]], foreground=COLORS[item["estado"]], width=2).grid(row=0, column=0, sticky="n")
            self.ttk.Label(row, text=item["nome"], font=self.font(11, "bold"), width=10).grid(row=0, column=1, sticky="nw")
            text = "\n".join(filter(None, (item["texto"], item.get("nota"))))
            label = self.ttk.Label(row, text=text, justify="left")
            label.grid(row=0, column=2, sticky="new", padx=(0, self.pad // 2))
            label.bind("<Configure>", lambda event: event.widget.configure(wraplength=event.width))
            if item["id"] in NAMES and item["estado"] in ("espera", "aviso"):
                again = self.ttk.Button(row, text="Tentar de novo", command=lambda key=item["id"]: self.start([key]))
                again.grid(row=0, column=3, sticky="ne")
                again.state(["disabled"] if self.busy else ["!disabled"])
            elif item["id"] == "plugin" and self.found:
                self.ttk.Button(row, text="Ver mudanças", command=self.details).grid(row=0, column=3, sticky="ne")

    def read(self):
        self.work("situacao", situation, self.config)

    def work(self, kind, action, *args):
        threading.Thread(target=background, args=(self.done, kind, action, *args), daemon=True).start()

    def start(self, chosen=()):
        if self.busy:
            return
        self.busy = True
        self.button.state(["disabled"])
        self.status["text"] = "Sincronizando %s…" % (", ".join(NAMES[key] for key in chosen) or "tudo")
        self.show()
        self.work("sincronizar", sync, self.config, chosen)

    def listen(self):
        while not self.done.empty():
            kind, result, error = self.done.get()
            if kind == "situacao":
                self.items = [dict(id="", nome="Dados", estado="aviso", texto=str(error))] if error else result
            elif kind == "versao":
                self.found = result
                text = "Versão %s" % (self.version or "desconhecida")
                if error:
                    self.plugin.update(estado="nunca", texto="%s. %s" % (text, error))
                elif result:
                    self.plugin.update(estado="novidade", texto="%s. Já saiu a %s" % (text, result[0][0]))
                elif number(self.version) in (None, (0, 0, 0)):
                    self.plugin.update(estado="nunca", texto="Cópia de desenvolvimento, sem versão")
                else:
                    self.plugin.update(estado="em_dia", texto=text + ", a mais nova")
            else:
                self.busy = False
                self.button.state(["!disabled"])
                self.status["text"] = (str(error) if error else "Já há uma sincronização em andamento. Tente daqui a pouco." if BUSY in result
                                       else "Terminou às %s." % datetime.now().strftime("%Hh%M"))
                self.read()
            self.show()
        self.timer = self.root.after(100, self.listen)

    def details(self):
        box = self.tk.Toplevel(self.root)
        box.title("Mudanças desde a %s" % self.version)
        text = self.tk.Text(box, wrap="word", width=70, height=22, padx=self.pad, pady=self.pad, relief="flat", font=self.font(10))
        bar = self.ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        text.tag_configure("versao", font=self.font(11, "bold"), spacing1=self.pad // 2)
        for value, titles in self.found:
            text.insert("end", value + "\n", "versao")
            text.insert("end", "".join("• %s\n" % title for title in titles) or "• Sem descrição\n")
        text.configure(state="disabled")


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=default_config())
    sub = parser.add_subparsers(dest="acao", required=True)
    sub.add_parser("janela", help="Abre a janela").add_argument("--sem-rede", action="store_true", help="Não consulta se há versão nova")
    sub.add_parser("situacao", help="A mesma situação da janela, em JSON")
    args = parser.parse_args(argv)
    if args.acao == "situacao":
        print(json.dumps(dict(versao=installed_version(), partes=parts(args.config)), ensure_ascii=False, indent=2))
        return 0
    try:
        window = Window(args.config, check=not args.sem_rede)
    except ImportError:
        print("Falta o Tk do Python para abrir a janela. No Ubuntu: sudo apt install python3-tk", file=sys.stderr)
        return 1
    except Exception as error:
        if type(error).__name__ != "TclError":  # o tkinter só é importado para abrir a janela
            raise
        print("Não há tela para abrir a janela: %s" % error, file=sys.stderr)
        return 1
    window.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
