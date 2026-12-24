"""Confere no corpo do PR a seção `## Prova real` presente e preenchida (#748).

Lê o corpo do JSON do evento (`GITHUB_EVENT_PATH`), nunca do shell. Só confere presença e conteúdo: o texto
da prova não é julgado.
"""
import json
import os
import re
import sys

SECTION = "prova real"
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^ {0,3}(```|~~~)")
COMMENT = re.compile(r"<!--.*?-->", re.S)


def section(body, title=SECTION):
    """Linhas da seção `## <title>` até o próximo título de nível 1 ou 2 ou o bloco `<details>`; None sem a seção."""
    found, fence = None, None
    for line in COMMENT.sub("", (body or "").replace("\r\n", "\n")).split("\n"):
        marker = FENCE.match(line)
        if marker:
            fence = None if fence == marker.group(1) else fence or marker.group(1)
        heading = None if fence or marker else HEADING.match(line)
        if found is None:
            if heading and len(heading.group(1)) == 2 and heading.group(2).strip().lower() == title:
                found = []
            continue
        if not fence and (heading and len(heading.group(1)) <= 2 or line.lstrip().lower().startswith("<details")):
            break
        if not (marker or heading):  # subtítulo e cerca de código não são prova
            found.append(line)
    return found


def filled(lines):
    """Algum conteúdo além de marcadores de lista."""
    return any(re.search(r"\w", re.sub(r"^\s*(?:[-*+]|\d+[.)])", "", line)) for line in lines or [])


def check(body):
    lines = section(body)
    if lines is None:
        return "o corpo do PR não tem a seção `## Prova real`"
    if not filled(lines):
        return "a seção `## Prova real` está vazia"
    return None


def main():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        body = (json.load(handle).get("pull_request") or {}).get("body")
    problem = check(body)
    if problem is None:
        print("Seção Prova real presente e preenchida.")
        return 0
    print("::error title=Prova real::PR que altera skills/yabook/scripts/ precisa da prova no uso real: %s. "
          "Informe o comando rodado na máquina real e o resultado observado; editar o corpo do PR roda o check de novo."
          % problem)
    return 1


if __name__ == "__main__":
    sys.exit(main())
