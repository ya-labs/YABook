"""Squash com a mensagem do YABook: assunto `Título do PR (#PR)` e histórico da branch no corpo (#983).

Uso: yabook_squash.py gh pr merge [<pr>] --squash [--auto] [outras opções do gh] [--simular]

O `gh pr merge` vai inteiro na linha de comando: o hook reconhece o merge por ela e avança o card.
Sem `--squash`, ou com assunto ou corpo já informados, o comando segue sem mudança.
`--simular` mostra o comando e o corpo, sem integrar.
"""
import json
import os
import subprocess
import sys
import tempfile

from stdio_utf8 import utf8_stdio

VALUED = {"-R", "--repo", "-t", "--subject", "-b", "--body", "-F", "--body-file", "-A", "--author-email",
          "--match-head-commit"}
OWN_MESSAGE = {"-t", "--subject", "-b", "--body", "-F", "--body-file"}


def compose(view):
    """Assunto e corpo do squash a partir de `gh pr view --json number,title,baseRefName,commits`."""
    subject = f"{view['title'].strip()} (#{view['number']})"
    lines = [f"- {commit['messageHeadline'].strip()} ({commit['oid'][:7]})" for commit in view.get("commits") or []]
    return subject, "\n".join([f"Histórico da branch contra {view['baseRefName']}:", *lines]) + "\n"


def split(args):
    """Alvo do merge (número, URL ou branch), repositório e opções presentes."""
    target, repo, flags, index = None, None, set(), 0
    while index < len(args):
        item = args[index]
        name = item.split("=", 1)[0]
        if name.startswith("-"):
            flags.add(name)
            if name in VALUED and "=" not in item:
                if name in {"-R", "--repo"} and index + 1 < len(args):
                    repo = args[index + 1]
                index += 1
            elif name == "--repo":
                repo = item.split("=", 1)[1]
        elif target is None:
            target = item
        index += 1
    return target, repo, flags


def pr_view(target, repo):
    command = ["gh", "pr", "view", *([target] if target else []), *(["-R", repo] if repo else []),
               "--json", "number,title,baseRefName,commits"]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise SystemExit(result.stderr.strip() or "gh pr view falhou")
    return json.loads(result.stdout)


def main(argv, view=pr_view, run=subprocess.call):
    utf8_stdio()
    simulate = "--simular" in argv
    argv = [item for item in argv if item != "--simular"]
    if argv[:3] != ["gh", "pr", "merge"]:
        print("Uso: yabook_squash.py gh pr merge [<pr>] --squash [opções do gh] [--simular]", file=sys.stderr)
        return 2
    args = argv[3:]
    target, repo, flags = split(args)
    body_file = body = None
    if flags & {"-s", "--squash"} and not flags & OWN_MESSAGE:
        subject, body = compose(view(target, repo))
        handle, body_file = tempfile.mkstemp(prefix="yabook-squash-", suffix=".md")
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        argv = [*argv, "--subject", subject, "--body-file", body_file]
    try:
        if simulate:
            print(subprocess.list2cmdline(argv))
            if body:
                print("\n" + body, end="")
            return 0
        return run(argv)
    finally:
        if body_file:
            os.unlink(body_file)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
