#!/usr/bin/env python3
"""Janela do YABook (#1115): a situação de cada parte, sincronizar a pedido e as mudanças da versão nova. A tela é do `yabook_janela.py`.

Só abre quando a pessoa pede e não fica na memória depois de fechada. A rodada automática vem desligada
e é do `yabook_automatic.py`; o atalho do menu, do `yabook_install.py`. Quem sincroniza é o
`yabook_pcs.py`, em outro processo e com a trava dele. Precisa do Tk, que no Linux é o pacote `python3-tk`.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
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


def next_round(hours, now=None):
    """Horário da próxima rodada automática: o agendador chama nas horas cheias que dividem o dia."""
    now = now or datetime.now()
    return "às %02dh00" % ((now.hour // hours + 1) * hours % 24)


def _remote(root):
    """Se a base tem para onde enviar; sem remoto, ou sem Git, ela fica só neste PC por escolha da pessoa."""
    result = subprocess.run(["git", "-C", str(root), "remote"], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW)
    if result.returncode and (Path(root) / ".git").exists():
        raise ValueError((result.stderr.strip().splitlines() or ["sem motivo informado"])[-1])
    return bool(result.stdout.strip())


# Só o que vem do acesso ao GitHub: "Permission denied" sozinho também é arquivo aberto em outro programa.
OFFLINE = re.compile(r"could not resolve host|unable to access 'http|failed to connect|connection (was )?(timed out|reset|refused|closed)|"
                     r"operation timed out|authentication failed|could not read (username|password|from remote)|permission denied \(publickey|"
                     r"repository not found|sem acesso ao repositório", re.IGNORECASE)


def _since(value, now):
    return re.sub("^(às|em) ", "", when(value, now))


def _advice(code, late, automatic, reason, since, now):
    """O que a janela diz de um problema: `espera` cabe na linha; `aviso` e `erro` têm rótulo, e botão quando ele ajuda."""
    soon = "Tento de novo sozinho." if automatic else "Use Sincronizar agora."
    if code == "ocupado" and not late:
        return dict(estado="espera", texto="A pasta está em uso. " + soon)
    if code == "sem_commit" and automatic and not late:  # sem a rodada automática, esperar não resolve: ninguém volta a olhar
        return dict(estado="espera", texto="Há uma alteração ainda sendo gravada. " + soon)
    if code == "parado" and automatic and not late:
        return dict(estado="espera", texto="Não consegui sincronizar. " + soon)
    ask = "Peça ao agente para conferir esta parte."
    failed = "O GitHub não respondeu. Veja a internet e a conta do GitHub, e tente de novo." if OFFLINE.search(reason) else reason or ask
    state, label, button, text = dict(
        ocupado=("aviso", "Pasta em uso", "tentar", "A pasta continua em uso. Feche o que estiver usando e tente de novo."),
        sem_commit=("aviso", "Falta gravar", "pasta", "Há uma alteração sem commit que impede baixar as novidades. Grave, ou peça ao agente."),
        parado=("erro", "Não consegui sincronizar", "tentar", failed),
        manual=("aviso", "Falta enviar", "pasta", "Há uma mudança gravada que não foi enviada. Abra a pasta e envie, ou peça ao agente."),
        retido=("aviso", "Esperando revisão", "pasta", "Há uma possível senha, chave ou termo restrito que não foi enviado. Revise antes de enviar."),
        falta_termos=("aviso", "Envio parado", "", "Falta neste PC a lista de termos que não podem sair. Peça ao agente para criar."),
        destino=("aviso", "Nada foi enviado", "tentar", "Não deu para confirmar que o repositório é privado. Confira no GitHub, ou peça ao agente."),
        conflito=("erro", "Conflito desde " + _since(since, now), "", "A mesma coisa mudou aqui e em outro PC. Peça ao agente para resolver. Nada se perde."),
        divergiu=("erro", "Falta juntar desde " + _since(since, now), "", "Os dois PCs têm mudanças. Peça ao agente para juntar. Nada se perde."),
        interrompido=("erro", "Ficou pela metade", "", "Uma operação do Git parou no meio. Peça ao agente."),
        ignorado=("erro", "Precisa de conferência", "", "Um arquivo deste PC seria trocado. Peça ao agente."),
        revisao=("erro", "Não consegui sincronizar", "", reason.rstrip(". ") + ". Peça ao agente.") if reason else
                ("erro", "Repositório mal configurado", "", "A pasta não está ligada a uma branch do GitHub. Peça ao agente para arrumar."),
    ).get(code, ("erro", "Precisa de conferência", "", ask))
    return dict(estado=state, rotulo=label, botao=button, texto=text)


def _part(key, root, last, state, automatic, now):
    """O que dizer de uma parte ligada."""
    import yabook_pcs
    if not root.is_dir():
        return dict(estado="erro", rotulo="Pasta não encontrada", botao="tentar", texto="Não achei %s. Confira o caminho e tente de novo." % root)
    try:
        remote = _remote(root)
    except (OSError, ValueError) as error:
        return dict(estado="erro", rotulo="Repositório mal configurado", botao="tentar", texto="O Git não abriu a pasta: %s" % error)
    problems = [code for code in last["codigos"] if code not in NOTES] if last else []
    skipped = last.get("pulou") if last else None
    if skipped == yabook_pcs.ONLY_HERE or not remote and not problems:  # com erro na última rodada, o erro aparece
        return dict(estado="so_neste_pc", texto="Nada é enviado ao GitHub")
    if not last:
        return dict(estado="nunca", texto="Ainda não foi sincronizad" + ("a" if key == "memoria" else "o"))
    if skipped == yabook_pcs.TURNED_OFF:
        return dict(estado="desligada", texto="O envio automático está desligado")
    if skipped:
        text = skipped[:1].upper() + skipped[1:] + "."
        if skipped == yabook_pcs.SENDING:
            return dict(estado="espera", texto=text)
        if skipped == yabook_pcs.FIRST_SEND:  # a rodada nunca faz este envio: esperar não resolve
            return dict(estado="aviso", rotulo="Falta o primeiro envio", botao="", texto="A memória ainda não foi enviada ao GitHub. Peça ao agente para enviar.")
        return dict(estado="aviso", rotulo="Não sincronizou", botao="tentar", texto=text)
    lines = [re.sub(r"\b1 commit\(s\)", "1 commit", line[:1].upper() + line[1:]).replace("commit(s)", "commits") for line in last["linhas"]]
    if problems:
        code = problems[0]
        since = (state.get("desde") or {}).get(key + ":" + code, last["em"])
        # até a última conferência, e não até agora: depois dela ninguém olhou a pasta
        late = datetime.fromisoformat(last["em"]) - datetime.fromisoformat(since) >= yabook_pcs.WAIT.get(code, timedelta())
        return _advice(code, late, automatic, ". ".join(lines), since, now)
    return dict(estado="em_dia", texto=". ".join(lines) or "Nada novo", dica="Nomes de empresa ou cliente não são conferidos: falta a lista de termos."
                if "sem_termos" in last["codigos"] else "")


def automatic_round(cfg):
    mine = cfg.get("pcs_iguais") or {}
    return not mine.get("olhar") if mine.get("ligado") is True else bool(mine.get("janela"))


def automatic_parts(cfg):
    """As partes que sincronizam sozinhas."""
    if not automatic_round(cfg):
        return ()
    mine = cfg["pcs_iguais"]
    return tuple(NAMES if mine.get("ligado") is True else mine["janela"]["partes"])


def parts(config):
    """[{id, nome, estado, texto, ...}] do que sincroniza. Estados: em_dia, espera, aviso, erro, nunca, so_neste_pc e desligada."""
    import yabook_pcs
    cfg = _read(config)
    alone = automatic_parts(cfg)
    active, known = yabook_pcs.folders(cfg), yabook_pcs.folders(dict(cfg, pcs_iguais={}))
    state, now, found = _read(Path(config).parent / "pcs-iguais/estado.json"), datetime.now().astimezone(), []
    for key, name in NAMES.items():
        if key in active:
            item = dict(_part(key, active[key], (state.get("partes") or {}).get(key), state, key in alone, now), pasta=str(active[key]), roda=True, sozinha=key in alone)
        else:
            item = dict(estado="desligada", fora=key in known, texto="Fora da sincronização desta janela" if key in known else "Não configurad%s neste PC" % ("a" if key == "memoria" else "o"))
        found.append(dict(id=key, nome=name, **item))
    return found


def progress(config, since):
    """(o que já terminou, a parte de agora) da rodada em andamento; o que sobrou de uma rodada antiga não conta."""
    data = _read(Path(config).parent / "pcs-iguais/andamento.json")
    try:
        return (data["feitas"], data["agora"]) if datetime.fromisoformat(data["em"]) >= since else ({}, None)
    except (KeyError, TypeError, ValueError):
        return {}, None


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def last_round(config):
    """Quando a última parte sincronizou, ou None."""
    done = (_read(Path(config).parent / "pcs-iguais/estado.json").get("partes") or {}).values()
    return max((item["em"] for item in done if not item.get("pulou")), key=datetime.fromisoformat, default=None)


def _program(name, config, *args):
    """Roda um programa do YABook em outro processo e devolve o que ele escreveu; falha vira ValueError."""
    command = [sys.executable, "-X", "utf8", str(SCRIPTS / name), *(["--config", str(config)] if config else []), *args]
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


def switch(config, wanted):
    """Liga ou desliga a rodada automática, a pedido da pessoa."""
    return _program("yabook_automatic.py", config, "ligar" if wanted else "desligar").strip()


def choose(config, part, wanted):
    """Põe ou tira uma parte da sincronização da janela, a pedido da pessoa."""
    return _program("yabook_automatic.py", config, "ligar" if wanted else "desligar", "--parte", part).strip()


def update(config):
    """Instala a versão publicada, como o Sincronizar do VS Code. Devolve o comando que abre a janela nela."""
    import yabook_pcs  # antes da troca: depois dela, a pasta deste programa pode não existir mais
    again = [sys.executable, "-c", yabook_pcs.LAUNCHER % ("", str(SCRIPTS / "yabook_launcher.py")), "--config", str(config), "janela"]
    reports = json.loads(_program("yabook_remote_update.py", None, "--apply")).get("components", {})
    for host, report in reports.items():
        pending = str(report.get("registration") or "")
        if report.get("status") not in ("updated", "synchronized") or pending.startswith("pending"):
            raise ValueError("Falta o %s: %s" % (host.capitalize(), report.get("reason") or pending.partition(": ")[2] or "a instalação não terminou"))
    if not reports:
        raise ValueError("Nada foi instalado")
    return again


def reopen(command, version):
    """Abre a janela da versão nova, que confere se é mesmo a `version`. O aviso vai pelo ambiente: outra versão do programa o ignora, em vez de não abrir."""
    subprocess.Popen(command, cwd=str(Path.home()), env=dict(os.environ, YABOOK_ATUALIZADA=version), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, start_new_session=os.name != "nt")


def situation(config):
    """{partes, ultima, sozinha}, lidas em outro processo: carregar aqui o que as lê aumentaria a memória da janela enquanto ela existir."""
    return json.loads(_program("yabook_launcher.py", config, "situacao"))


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


# Comando ---------------------------------------------------------------------
def python_with_tk():
    """O Python do sistema, quando é ele que tem o Tk; quem usa pyenv ou conda costuma ter os dois. Nada é instalado."""
    system = Path("/usr/bin/python3")
    if os.name == "nt" or not system.exists() or system.resolve() == Path(sys.executable).resolve():
        return None
    check = "import sys, tkinter; sys.exit(sys.version_info < (3, 10))"
    return None if subprocess.run([str(system), "-c", check], capture_output=True, cwd=str(SCRIPTS)).returncode else str(system)


def in_text(config):
    """O que a janela mostraria, para quem não pode abri-la."""
    lines = ["Situação deste PC:"]
    try:
        for item in parts(config):
            lines.append("  %s: %s" % (item["nome"], ". ".join(filter(None, (item.get("rotulo"), item["texto"])))))
    except (OSError, ValueError) as error:
        lines.append("  Não deu para ler: %s" % error)
    return "\n".join([*lines, "O Sincronizar de sempre continua funcionando. Pelo terminal: %s" % shlex.join(
        ["python3", str(SCRIPTS / "yabook_pcs.py"), "--config", str(config), "rodar", "--agora"])])


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=default_config())
    sub = parser.add_subparsers(dest="acao", required=True)
    sub.add_parser("janela", help="Abre a janela").add_argument("--sem-rede", action="store_true", help="Não consulta se há versão nova")
    sub.add_parser("situacao", help="A mesma situação da janela, em JSON")
    for name, text in dict(instalar="Cria o atalho no menu do Linux", desinstalar="Tira o atalho e a rodada automática").items():
        action = sub.add_parser(name, help=text)
        action.add_argument("--sim", action="store_true", help="Não pergunta: a pessoa já concordou com o que muda")
        if name == "instalar":
            action.add_argument("--automatica", action="store_true", help="Liga também a sincronização a cada 2 horas")
    args = parser.parse_args(argv)
    if args.acao in ("instalar", "desinstalar"):
        import yabook_install
        try:
            return yabook_install.run(args.config, args.acao, args.sim, getattr(args, "automatica", False))
        except (OSError, ValueError) as error:
            print("Instalador do YABook: %s" % error, file=sys.stderr)
            return 1
    if args.acao == "situacao":
        try:
            import yabook_automatic
            found = dict(versao=installed_version(), partes=parts(args.config), ultima=last_round(args.config),
                         sozinha=yabook_automatic.state(args.config))
        except (OSError, ValueError) as error:  # a janela mostra este texto à pessoa
            print("Não deu para ler a situação: %s" % error, file=sys.stderr)
            return 1
        print(json.dumps(found, ensure_ascii=False, indent=2))
        return 0
    args.config = args.config.expanduser().resolve()
    os.chdir(Path.home())  # no Windows, ficar na pasta do plugin impediria a janela de atualizá-lo
    try:
        from yabook_janela import Window  # só aqui: a situação é lida sem o Tk
        window = Window(args.config, check=not args.sem_rede)
    except ImportError as error:
        if (error.name or "") not in ("tkinter", "_tkinter"):
            raise
        if other := python_with_tk():
            return subprocess.run([other, str(Path(__file__).resolve()), "--config", str(args.config), "janela",
                                   *(["--sem-rede"] if args.sem_rede else [])]).returncode
        print("Falta o Tk do Python para abrir a janela. Nada foi mudado. No Ubuntu, quem tem administrador instala com: "
              "sudo apt install python3-tk", file=sys.stderr)
        print(in_text(args.config))
        return 1
    except Exception as error:
        if type(error).__name__ != "TclError":  # o tkinter só é importado para abrir a janela
            raise
        print("Não há tela para abrir a janela: %s" % error, file=sys.stderr)
        print(in_text(args.config))
        return 1
    window.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
