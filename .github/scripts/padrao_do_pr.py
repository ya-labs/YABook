"""Barra o PR com tipo no título ou que sai de branch fora de `numero-descricao-curta`, com issue que exista (#1038).

Lê título, branch e corpo do JSON do evento (`GITHUB_EVENT_PATH`), nunca do shell. Os PRs entre `dev` e `main` não têm
issue. O ajuste liberado com `bypass` também não: o corpo do PR o declara numa linha com a frase do padrão.
"""
import json
import os
import re
import subprocess
import sys

TYPED = re.compile(r"\s*(feat|feature|fix|bugfix|hotfix|docs|chore|refactor|ci|test|perf|style|build|revert)"
                   r"\s*(\([^)]*\))?\s*!?\s*:", re.I)
BRANCH = re.compile(r"([1-9]\d*)(-[a-z0-9]+)+")
PERMANENT = ("dev", "main")
BYPASS = "Ajuste pontual via YABook bypass, sem issue."
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
FENCE = re.compile(r" {0,3}(```|~~~)([^`]*)$")


def issue_exists(repo, number):
    """Pergunta ao GitHub. PR também responde por este endereço, mas não é issue. Falha que não seja 404 ou 410 sobe."""
    result = subprocess.run(["gh", "api", "repos/%s/issues/%s" % (repo, number)], capture_output=True, encoding="utf-8")
    if result.returncode:
        if re.search(r"HTTP (404|410)\b", result.stderr):
            return False
        raise OSError(result.stderr.strip()[-300:])
    return "pull_request" not in json.loads(result.stdout)


def bypassed(body):
    """A frase numa linha só dela, fora de comentário e de bloco de código; crase, negrito e ponto final não contam."""
    fence = None
    for line in COMMENT.sub("", (body or "").replace("\r\n", "\n")).split("\n"):
        marker = FENCE.match(line)
        if marker:
            fence = None if fence == marker.group(1) and not marker.group(2).strip() else fence or marker.group(1)
        elif not fence and re.sub(r"^\s*[-*]\s+", "", line).strip(" \t`*_.") == BYPASS.rstrip("."):
            return True
    return False


def check(pull, exists):
    """Lista de (título do erro, texto); vazia quando o PR segue o padrão. `exists` diz se o número é de uma issue."""
    problems, branch = [], pull["head"]["ref"]
    if TYPED.match(pull["title"]):
        problems.append(("Título do PR", "O título não leva tipo no começo (`feat:`, `fix:`). Corrija só o título do PR; "
                                         "a conferência roda de novo."))
    fork = (pull["head"].get("repo") or {}).get("full_name") != pull["base"]["repo"]["full_name"]
    if branch in PERMANENT and not fork or bypassed(pull.get("body")):
        return problems
    found = BRANCH.fullmatch(branch)
    if not found:
        reason = ("A branch `%s` não segue `numero-descricao-curta`: número da issue e, depois, só letras minúsculas sem "
                  "acento, números e hífen." % branch)
    elif not exists(found.group(1)):
        reason = "O número %s, da branch `%s`, não é de uma issue deste repositório. Card do Tasks e PR não servem." % (
            found.group(1), branch)
    else:
        return problems
    problems.append(("Branch do PR", reason + " Crie outra branch com o número da issue, no mesmo commit, e abra o PR por "
                                              "ela. Sem issue, só ajuste que a pessoa liberou com bypass: ponha no corpo "
                                              "do PR a linha: %s" % BYPASS))
    return problems


def main():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        pull = json.load(handle)["pull_request"]
    try:
        problems = check(pull, lambda number: issue_exists(pull["base"]["repo"]["full_name"], number))
    except OSError as error:
        problems = [("Branch do PR", "Não foi possível consultar a issue no GitHub; rode a conferência de novo. %s" % error)]
    for title, text in problems:
        print("::error title=%s::%s" % (title, text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")))
    if not problems:
        print("Título e branch do PR no padrão.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
