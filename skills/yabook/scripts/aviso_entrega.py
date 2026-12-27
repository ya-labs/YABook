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
# Texto entre aspas e corpo de heredoc são argumentos (mensagem de commit, corpo do PR), não comandos.
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?.*?^\s*\1\b", re.S | re.M)
QUOTED = re.compile(r"@'.*?^'@|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S | re.M)
SLEEP = re.compile(r"(?<![\w.-])(?:sleep|Start-Sleep)\b", re.I)
CI = re.compile(r"\bgh\s+(?:pr\s+checks|run)\b", re.I)
LOOP = re.compile(r"\b(?:while|until)\b|\bfor\s*\(|\bfor\s+\S+\s+in\b|\bdo\s*\{|\bForEach(?:-Object)?\b", re.I)
STEPS = (("push", re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?push\b")), ("create", re.compile(r"\bgh\s+pr\s+create\b")),
         ("checks", re.compile(r"\bgh\s+pr\s+checks\b")), ("merge", re.compile(r"\bgh\s+pr\s+merge\b")))
WAIT_NOTICE = ("YABook: espere o CI sem `sleep`, num comando em segundo plano que avisa ao terminar: "
               "`gh pr checks <n> --watch --fail-fast` ou `python \"%s\" --pr <n>`." % SCRIPT)
DELIVERY_NOTICE = ("YABook: push, PR, checks, merge e limpeza saem num comando, que retoma de onde parou: "
                   "`python \"%s\" --integrar <n> --metodo <squash|merge> --limpar`, só com as etapas autorizadas."
                   % SCRIPT)


def enabled(cfg):
    options = cfg.get("entregar") if isinstance(cfg.get("entregar"), dict) else {}
    return options.get("ligado") is not False and options.get("avisos") is not False


def bare(command):
    return QUOTED.sub("''", HEREDOC.sub("", command))


def waits_with_sleep(command):
    """`sleep` junto de gh pr checks, gh run ou de um laço: espera do CI feita à mão."""
    text = bare(command)
    return bool(SLEEP.search(text) and (CI.search(text) or LOOP.search(text)))


def steps(command):
    """Etapas da entrega no comando, na ordem em que aparecem."""
    text = bare(command)
    return [name for _, name in sorted((match.start(), name) for name, pattern in STEPS for match in pattern.finditer(text))]


def manual_delivery(command, seen):
    """Etapa de checks ou merge depois de push e PR criado na conversa; `seen` guarda o que já passou."""
    for step in steps(command):
        if step == "push" and "push" not in seen:
            seen.append("push")
        elif step == "create" and "push" in seen and "create" not in seen:
            seen.append("create")
        elif step in ("checks", "merge") and "create" in seen:
            return step
    return ""


def notices(command, state, cfg, once):
    """Pares (tipo, verbo, texto) a avisar agora; `once(state, nome)` garante um por conversa e tipo."""
    if not command or "yabook_entregar" in command or not enabled(cfg):
        return []
    found = []
    if waits_with_sleep(command) and once(state, "aviso_espera"):
        found.append(("espera", "sleep", WAIT_NOTICE))
    if "aviso_entrega" not in state.get("avisos_dados", []):
        seen = state.setdefault("entrega_manual", [])
        verb = manual_delivery(command, seen)
        if verb and once(state, "aviso_entrega"):
            state.pop("entrega_manual", None)
            found.append(("entrega", verb, DELIVERY_NOTICE))
    return found
