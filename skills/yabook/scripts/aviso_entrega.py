"""Aviso de uma linha quando o agente espera o CI com `sleep` ou faz a entrega do PR à mão (#1018).

Cada rodada relê o contexto inteiro: 827 rodadas de Git, 277 de espera e 234 de gh numa semana custaram US$ 122.
O aviso reage só ao comando da ferramenta, nunca à frase da pessoa; avisa e não bloqueia, uma vez por conversa e
por tipo. Desligar: `"entregar": {"avisos": false}` no config do YABook (ou `"ligado": false`, que desliga também
o yabook_entregar.py).
Medição: evento `AvisoEntrega` no log local, com o tipo e o verbo, sem o comando. Pergunta: as rodadas de espera e
de entrega à mão caem à metade em uma semana? Se não, remover.
"""
from __future__ import annotations

import re
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("yabook_entregar.py").as_posix()
LONG = 20  # segundos: sleep sozinho a partir disto, vizinho de um comando de CI, é espera do CI
# Texto entre aspas e corpo de heredoc são argumentos (mensagem de commit, corpo do PR), não comandos.
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?.*?^\s*\1\b", re.S | re.M)
QUOTED = re.compile(r"@'.*?^'@|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S | re.M)
SEPARATOR = re.compile(r"&&|\|\||[;|\n]")
SLEEP = re.compile(r"(?<![\w.-])(?:sleep|Start-Sleep)\b", re.I)
SLEEP_TIME = re.compile(r"(?<![\w.-])(?:sleep\s+(\d+(?:\.\d+)?)([smh]?)\b|Start-Sleep\s+(?:-s(?:econds)?\s+)?(\d+)\b|"
                        r"Start-Sleep\s+-m(?:illiseconds)?\s+(\d+)\b)", re.I)
IDLE = re.compile(r"^\s*(?:sleep|Start-Sleep|date|Get-Date|echo|Write-Host|true|:)\b", re.I)
GIT = r"\bgit\s+(?:-[Cc]\s+\S+\s+)*"
GH = r"\bgh\s+(?:-R\s+\S+\s+)?"
# Campos do --json e rota do gh api podem vir entre aspas: o verbo vale fora delas, o detalhe no comando inteiro.
CI = re.compile(GH + r"(?:pr\s+checks|run\s+(?:view|watch|list))\b", re.I)
CI_DETAIL = ((re.compile(GH + r"pr\s+view\b", re.I), re.compile(r"\b(?:statusCheckRollup|mergeStateStatus)\b")),
             (re.compile(GH + r"api\b", re.I), re.compile(r"\bcheck-(?:runs|suites)\b")))
STEPS = (("push", re.compile(GIT + r"push\b")), ("create", re.compile(GH + r"pr\s+create\b")),
         ("merge", re.compile(GH + r"pr\s+merge\b")))
WAIT_NOTICE = ("YABook: espere o CI sem `sleep`, num comando em segundo plano que avisa ao terminar: "
               "`gh pr checks <n> --watch --fail-fast` ou `python \"%s\" --pr <n>`." % SCRIPT)
DELIVERY_NOTICE = ("YABook: a entrega do PR (checks, merge e limpeza) é um comando que retoma de onde parou e diz a "
                   "decisão que falta: `python \"%s\" --pr <n>`." % SCRIPT)


def enabled(cfg):
    options = cfg.get("entregar") if isinstance(cfg.get("entregar"), dict) else {}
    return options.get("ligado") is not False and options.get("avisos") is not False


def bare(command):
    return QUOTED.sub("''", HEREDOC.sub("", command))


def seconds(text):
    """Maior duração de sleep no comando, em segundos."""
    found = [0.0]
    for match in SLEEP_TIME.finditer(text):
        if match[1]:
            found.append(float(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2].lower()])
        elif match[3]:
            found.append(float(match[3]))
        else:
            found.append(float(match[4]) / 1000)
    return max(found)


def kind(command):
    """`ci` (consulta ou espera de checks, com ou sem sleep), `sleep` (só espera longa) ou ""."""
    text = bare(command)
    if CI.search(text) or any(verb.search(text) and detail.search(command) for verb, detail in CI_DETAIL):
        return "ci_sleep" if SLEEP.search(text) else "ci"
    parts = [part for part in SEPARATOR.split(text) if part.strip()]
    if parts and all(IDLE.match(part) for part in parts) and seconds(text) >= LONG:
        return "sleep"
    return ""


def waits_with_sleep(command, previous=""):
    """Espera do CI à mão: sleep junto de um comando de CI, ou sleep longo sozinho vizinho de um."""
    current = kind(command)
    return current == "ci_sleep" or {current, previous} == {"ci", "sleep"}


def steps(command):
    """Etapas da entrega no comando, na ordem em que aparecem."""
    text = bare(command)
    return [name for _, name in sorted((match.start(), name) for name, pattern in STEPS for match in pattern.finditer(text))]


def manual_delivery(command, seen):
    """Merge depois de push e PR criado na conversa; `seen` guarda o que já passou. Checks com --watch é o caminho
    certo e não conta."""
    for step in steps(command):
        if step == "push" and "push" not in seen:
            seen.append("push")
        elif step == "create" and "push" in seen and "create" not in seen:
            seen.append("create")
        elif step == "merge" and "create" in seen:
            return step
    return ""


def notices(command, state, cfg, once):
    """Pares (tipo, verbo, texto) a avisar agora; `once(state, nome)` garante um por conversa e tipo."""
    if not command or "yabook_entregar" in command or not enabled(cfg):
        return []
    found = []
    current = kind(command)
    previous = state.pop("ultimo_verbo", "")
    if current:
        state["ultimo_verbo"] = "ci" if current == "ci_sleep" else current
    if waits_with_sleep(command, previous) and once(state, "aviso_espera"):
        found.append(("espera", "sleep", WAIT_NOTICE))
    if "aviso_entrega" not in state.get("avisos_dados", []):
        seen = state.setdefault("entrega_manual", [])
        verb = manual_delivery(command, seen)
        if verb and once(state, "aviso_entrega"):
            state.pop("entrega_manual", None)
            found.append(("entrega", verb, DELIVERY_NOTICE))
    return found
