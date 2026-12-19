"""Revisão de memória após mudança de contrato: registros que ainda citam o que saiu da
documentação ou função retirada do código."""
import re
import subprocess

from .search import fold, text

CODE = ("*.py", "*.js")
DEFINITION = r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|class|function)\s+(\w+)"


def citation(name):
    """Como a função aparece num registro: nome composto vale sozinho; palavra solta como `deny`
    é genérica demais e só conta em forma de chamada."""
    return name if "_" in name or re.search(r"[a-z][A-Z]|\d", name) else name + "("


def cites(term, body):
    """`git_state` não é citado por `git_state_key`; os demais termos valem como trecho."""
    term = fold(term)
    return bool(re.search(r"\b%s\b" % term, body)) if re.fullmatch(r"\w*_\w*", term) else term in body


def removed_definitions(git, base, head):
    """Funções e classes que o diff tirou e nenhum arquivo de código de `head` define: a que só
    mudou de arquivo fica fora. Nome ainda usado no código vai para `changed`."""
    diff = git("diff", "--unified=0", base, head, "--", *CODE)
    removed = dict.fromkeys(m.group(1) for line in diff.splitlines() if line.startswith("-")
                            for m in [re.match(DEFINITION, line[1:])] if m)
    if not removed:
        return dict(gone=[], changed=[])
    # nomes pela entrada padrão: um intervalo grande estouraria a linha de comando do Windows
    # git grep devolve 1 quando nada casa, o que aqui é resposta, não falha
    code = git("grep", "-hwF", "-f", "-", head, "--", *CODE, names="\n".join(removed), empty=1)
    defined = set(re.findall(DEFINITION, code, re.MULTILINE))
    used = set(re.findall(r"\w+", code))
    missing = [name for name in removed if name not in defined]
    return dict(gone=[citation(n) for n in missing if n not in used], changed=[citation(n) for n in missing if n in used])


def spans(line):
    """Trechos de código da linha (segmentos ímpares entre crases) com cara de comando ou
    expressão: palavra solta como `bypass` é genérica demais para apontar contradição."""
    result = []
    for span in (s.strip() for s in line.split("`")[1::2]):
        if 4 <= len(span) <= 80 and re.search(r"[\s$/.:-]", span):
            result.append(span)
    return result


def removed_terms(repository, base, head="HEAD", paths=("*.md",)):
    """Trechos de código removidos no diff da documentação e não reescritos nas linhas adicionadas,
    mais as funções retiradas do código. `gone`: `head` não os cita mais; `changed`: saíram de um
    trecho, mas seguem citados em outro."""
    def git(*args, names=None, empty=0):
        result = subprocess.run(["git", "-C", str(repository), *args], input=names, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode not in (0, empty): result.check_returncode()
        return result.stdout
    diff = git("diff", "--unified=0", base, head, "--", *paths)
    removed, added = [], []
    for line in diff.splitlines():
        if line.startswith("-") and not line.startswith("---"): removed.append(line[1:])
        elif line.startswith("+") and not line.startswith("+++"): added.append(line[1:])
    rewritten = fold("\n".join(added))
    terms = [t for t in dict.fromkeys(s for line in removed for s in spans(line)) if fold(t) not in rewritten]
    current = fold("\n".join(git("show", head + ":" + path) for path in git("ls-tree", "-r", "--name-only", head).splitlines()
                             if any(path.endswith(p.lstrip("*")) for p in paths)))
    code = removed_definitions(git, base, head)
    return dict(gone=[t for t in terms if fold(t) not in current] + code["gone"],
                changed=[t for t in terms if fold(t) in current] + code["changed"])


def review(vault, gone=(), changed=()):
    """Registros próprios ativos que citam termos removidos; os que citam termos extintos vêm primeiro.
    A lista aponta candidatos: o agente lê cada registro e decide entre atualizar, substituir ou manter."""
    groups = dict(gone=[t for t in dict.fromkeys(gone) if t.strip()], changed=[t for t in dict.fromkeys(changed) if t.strip()])
    result = []
    for entry in vault.entries():
        if entry["collection"] not in ("records", "groups"):
            continue
        body = fold(text(entry))
        found = {name: [t for t in terms if cites(t, body)] for name, terms in groups.items()}
        if found["gone"] or found["changed"]:
            result.append(dict(id=entry["id"], title=entry["title"], revision=entry.get("revision"), **found))
    result.sort(key=lambda r: (-len(r["gone"]), -len(r["changed"]), r["id"]))
    return dict(terms=groups, candidates=result)
