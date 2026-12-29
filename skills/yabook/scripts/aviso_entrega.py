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

from stdio_utf8 import PYTHON

SCRIPT = Path(__file__).resolve().with_name("yabook_entregar.py").as_posix()
LONG = 20  # segundos: sleep sozinho a partir disto, vizinho de um comando de CI, é espera do CI
# Texto entre aspas e corpo de heredoc são argumentos (mensagem de commit, corpo do PR), não comandos.
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?.*?^\s*\1\b", re.S | re.M)
QUOTED = re.compile(r"@'.*?^'@|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S | re.M)
COMMENT = re.compile(r"(?:^|\s)#[^\n]*")
SEPARATOR = re.compile(r"&&|\|\||[;|\n]")
# Sleep só na posição de comando do trecho: `grep -i sleep` e `echo sleep` não esperam nada.
AT_COMMAND = r"(?:^|[{(!]|\b(?:do|then|else)\b)\s*"
SLEEP = re.compile(AT_COMMAND + r"(?:sleep|Start-Sleep)\b", re.I)
SLEEP_TIME = re.compile(AT_COMMAND + r"(?:sleep\s+(\d+(?:\.\d+)?)([smh]?)\b|Start-Sleep\s+(?:-s(?:econds)?\s+)?(\d+)\b|"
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
ASIDE = re.compile(r"(?:^|\s)(?:--draft|-d|-R|--repo)\b")  # rascunho ou PR de outro repositório: não é a entrega
WAIT_NOTICE = ("YABook: espere o CI sem `sleep`, num comando em segundo plano que avisa ao terminar: "
               "`gh pr checks <n> --watch --fail-fast` ou `%s \"%s\" --pr <n>`." % (PYTHON, SCRIPT))
DELIVERY_NOTICE = ("YABook: se for acompanhar ou integrar o PR, use `%s \"%s\" --pr <n>`, que retoma de onde parou e "
                   "diz a decisão que falta; na próxima entrega, `--publicar` já abre o PR." % (PYTHON, SCRIPT))


def enabled(cfg):
    options = cfg.get("entregar") if isinstance(cfg.get("entregar"), dict) else {}
    return options.get("ligado") is not False and options.get("avisos") is not False


def bare(command):
    """Comando sem heredoc, texto entre aspas e comentário no fim da linha."""
    return COMMENT.sub("", QUOTED.sub("''", HEREDOC.sub("", command)))


def segments(text):
    return [part for part in SEPARATOR.split(text) if part.strip()]


def seconds(text):
    """Maior duração de sleep no comando, em segundos."""
    found = [0.0]
    for match in (found for part in segments(text) for found in SLEEP_TIME.finditer(part)):
        if match[1]:
            found.append(float(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2].lower()])
        elif match[3]:
            found.append(float(match[3]))
        else:
            found.append(float(match[4]) / 1000)
    return max(found)


def kind(command):
    """`ci` (consulta ou espera de checks, com ou sem sleep), `sleep` (só espera longa) ou ""."""
    text, whole = bare(command), COMMENT.sub("", HEREDOC.sub("", command))
    parts = segments(text)
    if CI.search(text) or any(verb.search(text) and detail.search(whole) for verb, detail in CI_DETAIL):
        return "ci_sleep" if any(SLEEP.search(part) for part in parts) else "ci"
    if parts and all(IDLE.match(part) for part in parts) and seconds(text) >= LONG:
        return "sleep"
    return ""


def waits_with_sleep(command, previous=""):
    """Espera do CI à mão: sleep junto de um comando de CI, ou sleep longo sozinho vizinho de um."""
    current = kind(command)
    return current == "ci_sleep" or {current, previous} == {"ci", "sleep"}


def steps(command):
    """Etapas da entrega no comando, na ordem; PR em rascunho ou de outro repositório vira `create_aside`."""
    found = []
    for part in segments(bare(command)):
        for _, name in sorted((match.start(), name) for name, pattern in STEPS for match in pattern.finditer(part)):
            found.append(name + "_aside" if name == "create" and ASIDE.search(part) else name)
    return found


def manual_delivery(command, seen):
    """`create` quando o PR nasce depois de um push da conversa; `merge` é a reserva, depois de push e PR. `seen`
    guarda o que já passou. Checks com --watch é o caminho certo e não conta."""
    for step in steps(command):
        if step == "push" and "push" not in seen:
            seen.append("push")
        elif step.startswith("create") and "push" in seen:
            if "create" not in seen:
                seen.append("create")
            if step == "create":
                return step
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
