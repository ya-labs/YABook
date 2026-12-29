"""Instala e desinstala o atalho da janela do YABook no menu do Linux (#1135), chamado pelo `yabook_launcher.py`.

Tudo fica na pasta da pessoa, sem administrador e sem baixar nada. Diz o que vai mudar antes e só segue com o sim dela.
Desinstalar apaga só o que foi criado aqui; memória, cards e documentos não são tocados.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import yabook_automatic as automatic
import yabook_launcher as launcher

MARK = "X-YABook=janela"
STATE = ("estado.json", "andamento.json", "avisados.json", "registro.log", "iniciar.py", "trava")
DESKTOP = """[Desktop Entry]
Type=Application
Name=YABook
Comment=Situação e sincronização do YABook
Exec=%s
Icon=%s
Terminal=false
Categories=Utility;
%s
"""


def places():
    share = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return share / "applications/yabook.desktop", share / "yabook/janela"


def quoted(value):
    """Um argumento do `Exec`, com as regras do formato .desktop: primeiro as do argumento, depois as do texto."""
    for char in "\\\"`$":
        value = value.replace(char, "\\" + char)
    return ('"%s"' % value).replace("\\", "\\\\").replace("%", "%%")


def python():
    """O Python que abre a janela: o que está rodando ou, sem Tk nele, o do sistema."""
    if not subprocess.run([sys.executable, "-c", "import tkinter"], capture_output=True, cwd=str(launcher.SCRIPTS)).returncode:
        return sys.executable
    if other := launcher.python_with_tk():
        return other
    raise ValueError("falta o Tk do Python, que abre a janela. Nada foi mudado. No Ubuntu, quem tem administrador instala com: "
                     "sudo apt install python3-tk. O Sincronizar de sempre continua funcionando.")


def agreed(question):
    if not sys.stdin.isatty():
        raise ValueError("falta o seu sim. Para seguir sem a pergunta, repita o comando com --sim")
    return input(question + " [s/N] ").strip().lower() in ("s", "sim")


def command(config, action):
    return shlex.join(["python3", str(launcher.SCRIPTS / "yabook_launcher.py"), "--config", str(config), action])


def install(config, yes, wants_automatic):
    import yabook_pcs
    from tasks_runtime.store import atomic_write
    config, (menu, folder) = Path(config).expanduser().resolve(), places()
    if yabook_pcs._in_worktree():
        raise ValueError("este YABook está numa worktree, que pode ser apagada; instale pelo plugin")
    if menu.exists() and MARK not in menu.read_text(encoding="utf-8"):
        raise ValueError("já existe outro atalho em %s, que não é deste programa" % menu)
    runner = python()
    print("\n".join(("Vou criar, só na sua pasta e sem administrador:", "  o atalho YABook no menu: %s" % menu, "  o que ele usa: %s" % folder,
                     "A janela só abre quando você pedir. Memória, cards, documentos, Claude e VS Code não mudam.")))
    if wants_automatic:
        print("E vou ligar a sincronização a cada %d horas e ao ligar o PC, só de Memória e Tasks, no agendador da sua conta." % automatic.HOURS)
    if not yes and not agreed("Posso instalar?"):
        print("Nada foi mudado.")
        return 0
    known = launcher._read(folder / "instalado.json")
    state = config.parent / "pcs-iguais"
    atomic_write(folder / "instalado.json", json.dumps(dict(estado_existia=known.get("estado_existia", state.exists()))) + "\n")
    atomic_write(folder / "abrir.py", yabook_pcs.LAUNCHER % (os.environ.get("PATH", ""), str(launcher.SCRIPTS / "yabook_launcher.py")))
    shutil.copyfile(automatic.ICON, folder / "yabook.png")
    atomic_write(menu, DESKTOP % (" ".join(quoted(part) for part in (runner, str(folder / "abrir.py"), "--config", str(config), "janela")),
                                  folder / "yabook.png", MARK))
    print("Pronto. Procure por YABook no menu de programas.")
    if not yes and not wants_automatic and automatic.state(config)["pode"] and not automatic.state(config)["ligada"]:
        wants_automatic = agreed("Quer que Memória e Tasks sincronizem sozinhas a cada %d horas e ao ligar o PC? Dá para desligar na janela." % automatic.HOURS)
    code = 0
    if wants_automatic:
        try:
            print(automatic.on(config))
        except (OSError, ValueError) as error:
            print("O atalho ficou pronto, mas a automática não ligou. %s" % error, file=sys.stderr)
            code = 1
    print("Para desfazer: " + command(config, "desinstalar"))
    return code


def uninstall(config, yes):
    import yabook_pcs
    config, (menu, folder) = Path(config).expanduser().resolve(), places()
    known, mine = folder / "instalado.json", (yabook_pcs.task_init.read_config(config).get("pcs_iguais") or {}) if config.exists() else {}
    if not known.exists() and not mine.get("janela"):
        print("A janela não está instalada neste PC. Nada foi mudado.")
        return 0
    print("Vou tirar o atalho YABook do menu, o que ele usa e a sincronização automática, se estiver ligada.\n"
          "Memória, cards, documentos, Claude e VS Code ficam como estão.")
    if not yes and not agreed("Posso desinstalar?"):
        print("Nada foi mudado.")
        return 0
    if mine.get("janela"):
        print(automatic.off(config))
    state = config.parent / "pcs-iguais"
    if state.is_dir() and launcher._read(known).get("estado_existia") is False and not mine.get("ligado"):
        with (state / "trava").open("a+", encoding="utf-8") as stream:
            try:
                with yabook_pcs.file_lock(stream, blocking=False):
                    for name in STATE:
                        (state / name).unlink(missing_ok=True)
            except BlockingIOError:
                raise ValueError("há uma sincronização em andamento. Espere terminar e repita o comando") from None
        if not any(state.iterdir()):
            state.rmdir()
    if menu.exists() and MARK in menu.read_text(encoding="utf-8"):
        menu.unlink()
    for name in ("abrir.py", "yabook.png", "instalado.json"):
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
    print("Desinstalado. O plugin e o Sincronizar de sempre continuam funcionando.")
    return 0


def run(config, action, yes=False, wants_automatic=False):
    if os.name == "nt":
        raise ValueError("por enquanto, só no Linux")
    return install(config, yes, wants_automatic) if action == "instalar" else uninstall(config, yes)
