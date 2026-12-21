"""Defeitos já corrigidos, recolocados um a um: o fluxo que não falhar com o defeito de volta não protege nada."""
from ambiente import source

SCRIPTS = "skills/yabook/scripts/"
# (fluxo, issue do defeito, arquivo, trecho atual, trecho com o defeito)
DEFEITOS = [
    ("issue-ao-concluido", "PR #895, issue nova fora do épico", "tasks_runtime/issueflow.py",
     '                fields["pai"] = inherited["id"]\n', "                pass\n"),
    ("worktree-duas-issues", "PR #887, só a issue da branch conclui", "tasks_runtime/issueflow.py",
     "    refs = _branch_first(closed, branch_ref)\n", "    refs = [branch_ref]\n"),
    ("go", "#779, aviso do aplicativo antes do go", "yabook_hook.py",
     'own = re.sub(r"^(?:" + HOST_NOTICE + r")+\\s*", "", prompt or "", flags=re.S)', 'own = prompt or ""'),
    ("inicio-com-memoria", "#903, corte único no início", "yabook_hook.py",
     "text = text[:CONTEXT_OTHER_LIMIT]\n        text += memory_block", "text = (text + memory_block)[:6500]"),
    # Simulado: no histórico não há defeito do Claude que perca a conversa aberta na troca de versão.
    ("atualizar-plugin", "simulado, estado preso à versão do plugin", "yabook_hook.py",
     "    identity = namespace + ", '    session += "versao nova"\n    identity = namespace + '),
    ("duas-conversas", "PR #654, issue vai para a tarefa de outra conversa", "tasks_runtime/capture.py",
     '    candidate = state.get("ativa")\n    if include_epic:',
     '    candidate = state.get("ativa") or _read(store.root / "local" / "ativa.json", {}).get("id")\n    if include_epic:'),
]


def recolocar(origin, names, work, roda, anterior, defects):
    missed = 0
    for position, (name, issue, file, current, broken) in enumerate(defects):
        if name not in names:
            continue
        package = source(origin, work / str(position))
        previous = anterior(origin, package, work / ("previa-%d" % position))
        path = package / SCRIPTS / file
        text = path.read_text(encoding="utf-8")
        if text.count(current) != 1:
            print("%-22s %s: o trecho mudou no código; atualize defeitos.py" % (name, issue), flush=True)
            missed += 1
            continue
        path.write_text(text.replace(current, broken), encoding="utf-8", newline="\n")
        failure = roda(name, package, previous)["falha"]
        missed += not failure
        print("%-22s %s: %s" % (name, issue, "pego em “%s”" % failure["passo"] if failure else "NÃO FOI PEGO"), flush=True)
    print("\nTodos os defeitos foram pegos." if not missed else "\n%d defeito(s) sem proteção." % missed)
    return 1 if missed else 0
