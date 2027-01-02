"""Protótipo dos plugins separados (#847): uma base e cinco partes, montadas a partir do código de hoje.

Não publica nada e não muda o pacote atual, que continua sendo o do `publicar_plugin.py`. O código de cada parte é
escolhido em PARTS; o que é só do protótipo (hook da base, manifestos e skills) fica em `plugins/separados/`.

Uso: python .github/scripts/plugins_separados.py <pasta nova>
     claude plugin marketplace add <pasta nova>
     claude plugin install yabook-agentes@yabook-partes
"""
import argparse
import ast
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publicar_plugin import IGNORE, ROOT, version, write_version  # noqa: E402

SOURCE = "plugins/separados"
CODE = "skills/yabook/scripts"
REFERENCES = "skills/yabook/references"
MARKETPLACE = "yabook-partes"
BASE = "base"
# Módulos por parte, relativos a CODE; pasta termina com barra. O resto do Tasks sem dono vai para a base, com aviso.
PARTS = {
    BASE: ("background.py", "chat_title.py", "modelo_sombra.py", "notices.py", "repo_identity.py", "stdio_utf8.py", "yabook_estado.py", "yabook_tasks.py",
           "memory_runtime/__init__.py", "memory_runtime/file_lock.py", "memory_runtime/padroes.py",
           "memory_runtime/secrets_filter.py",
           *("tasks_runtime/%s.py" % name for name in (
               "__init__", "accounts", "agents", "batch", "calibration", "capture", "choice", "commands", "company", "conversations",
               "dependencies", "description", "epic_context", "estimate", "events", "flow", "fmt", "general_docs",
               "gitea", "helper_card", "helper_queue", "helper_request", "indicators", "init", "lote", "materials", "merge_check", "metrics", "model_usage", "participations", "pc_situation", "precommit_hook",
               "remote", "rounds", "sheet", "shown", "store", "subjects", "substeps", "sync_data", "sync_worker", "terms_check", "terms_reading", "tokens",
               "tree", "verdict", "work_queue", "working"))),
    "fluxo-git": ("diff_runtime/", "aviso_entrega.py", "revisao_pr.py", "yabook_diff.py", "yabook_entregar.py", "yabook_worktree.py",
                  *("tasks_runtime/%s.py" % name for name in ("issue_cost", "issue_new", "issueflow", "mirror"))),
    "agentes": tuple("tasks_runtime/%s.py" % name for name in ("delivery", "front_choice", "front_owner", "front_queue", "front_runner", "fronts", "role_sheet", "team")),
    "tasks": ("friction.py", "yabook_metricas.py", "yabook_observador.py", "yabook_plan_retro.py", "tasks_runtime/site/",
              *("tasks_runtime/%s.py" % name for name in (
                  "agents_screen", "agents_talks", "authors", "calendar_data", "decision_alert", "decisions", "duels", "editing", "interruptions", "loose_hours", "notes", "observer", "observer_read", "panel", "plan", "reminders", "reviews",
                  "recorded", "routines", "saved_filters", "screen_cache", "server", "shown_screen", "steady", "team_screen", "unpublished", "waiting"))),
    "memoria": ("memory_runtime/", "yabook_memory.py", "tasks_runtime/memory_clue.py", "tasks_runtime/memory_links.py"),
    "docs": ("yabook_docs.py", *("tasks_runtime/%s.py" % name for name in ("card_docs", "doc_links", "doc_transfer", "docs_screen", "front_plan"))),
}
# Instruções de hoje que acompanham a skill de cada parte.
GUIDES = {
    BASE: ("task.md", "task/card.md", "task/captura.md", "task/contratos.md", "task/epicos.md", "task/prioridade.md",
           "task/retomar.md", "task/size.md", "task/assuntos.md"),
    "fluxo-git": ("artefatos", "git", "github", "git.md", "github.md", "dev.md", "diff.md", "quality.md", "rebase.md"),
    "agentes": ("task/frentes.md", "subagentes.md"),
    "tasks": ("task/decisoes.md", "task/semana.md", "task/lembretes.md", "task/uso.md", "task/horas.md", "metricas.md"),
    "docs": ("documentacao.md", "planejamento/documento.md"),
}
MEMORY = "plugins/yabook-memoria/skills/memoria"  # a skill e o hook do plugin só da memória, reaproveitados
INIT = '"""Pacote dividido entre a base e as partes instaladas."""\nimport partes\n\n__path__ = partes.package_path(__name__)\n'


def modules(root=ROOT):
    """{arquivo relativo a CODE: parte}. Um arquivo citado vence a pasta que o contém."""
    code, owners = root / CODE, {}
    for part, names in PARTS.items():
        for name in names:
            if name.endswith("/"):
                for path in sorted((code / name).rglob("*")):
                    if path.is_file() and "__pycache__" not in path.parts:
                        owners.setdefault(path.relative_to(code).as_posix(), part)
            elif not (code / name).is_file():
                raise SystemExit("PARTS cita um arquivo que não existe: " + name)
    for part, names in PARTS.items():
        owners.update({name: part for name in names if not name.endswith("/")})
    return owners


def unowned(root=ROOT):
    """Módulos do Tasks que ninguém escolheu."""
    owners = modules(root)
    found = (path.relative_to(root / CODE).as_posix() for path in sorted((root / CODE / "tasks_runtime").glob("*.py")))
    return [name for name in found if name not in owners]


def _dotted(name):
    return name[:-3].replace("/", ".").removesuffix(".__init__")


def crossings(owners, root=ROOT):
    """[(arquivo, módulo, parte do módulo, tipo)] dos imports que saem da própria parte e da base.

    Tipo: `carga` quebra ao importar; `opcional` trata ImportError; `uso` só falha no comando que precisa da outra parte."""
    table, found = {_dotted(name): part for name, part in owners.items() if name.endswith(".py")}, []
    for name, part in sorted(owners.items()):
        if not name.endswith(".py"):
            continue
        tree = ast.parse((root / CODE / name).read_text(encoding="utf-8"))
        optional = {id(node) for block in ast.walk(tree) if isinstance(block, ast.Try)
                    and any(isinstance(item.type, ast.Name) and item.type.id in ("ImportError", "ModuleNotFoundError")
                            for item in block.handlers) for statement in block.body for node in ast.walk(statement)}
        inside = {id(node) for block in ast.walk(tree) if isinstance(block, (ast.FunctionDef, ast.AsyncFunctionDef))
                  for node in ast.walk(block)}
        package = _dotted(name).rpartition(".")[0] if not name.endswith("__init__.py") else _dotted(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                origin = ".".join(filter(None, (package if node.level else "", node.module)))
                targets = [origin + "." + alias.name if origin + "." + alias.name in table else origin for alias in node.names]
            else:
                continue
            for target in sorted(set(targets)):
                if table.get(target, part) not in (part, BASE):
                    kind = "opcional" if id(node) in optional else "uso" if id(node) in inside else "carga"
                    found.append((name, target, table[target], kind))
    return found


def _copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, destination, ignore=IGNORE, dirs_exist_ok=True)
    else:
        shutil.copy2(source, destination)


def assemble(destination, root=ROOT):
    """Monta em `destination`, pasta vazia, um marketplace local com a base e as cinco partes."""
    owners = modules(root)
    owners.update({name: BASE for name in unowned(root)})
    if broken := [item for item in crossings(owners, root) if item[3] == "carga"]:
        raise SystemExit("Import que quebra sem a outra parte: " + "; ".join("%s usa %s (%s)" % item[:3] for item in broken))
    entries = []
    for part in PARTS:
        folder = destination / "plugins" / ("yabook-" + part)
        shutil.copytree(root / SOURCE / part, folder, ignore=IGNORE)
        for name in (name for name, owner in owners.items() if owner == part):
            _copy(root / CODE / name, folder / "scripts" / name)
        if part == "memoria":
            _copy(root / MEMORY / "scripts/memoria_hook.py", folder / "scripts/memoria_hook.py")
            _copy(root / MEMORY / "SKILL.md", folder / "skills/memoria/SKILL.md")
            _copy(root / MEMORY / "references", folder / "skills/memoria/references")
        for guide in GUIDES.get(part, ()):
            skill = next((folder / "skills").iterdir())
            _copy(root / REFERENCES / guide, skill / "references" / guide)
        manifest = folder / ".claude-plugin/plugin.json"
        write_version(manifest, version(root))
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries.append(dict(name=data["name"], source="./plugins/" + data["name"], description=data["description"]))
    scripts = destination / "plugins/yabook-base/scripts"
    for package in ("tasks_runtime", "memory_runtime"):
        (scripts / package / "__init__.py").write_text(INIT, encoding="utf-8")
    (scripts / "modulos.json").write_text(json.dumps(
        {_dotted(name): part for name, part in sorted(owners.items()) if name.endswith(".py")}, indent=1) + "\n", encoding="utf-8")
    catalog = destination / ".claude-plugin/marketplace.json"
    catalog.parent.mkdir()
    catalog.write_text(json.dumps(dict(
        name=MARKETPLACE, owner=dict(name="Nícolas Machado Cardoso"),
        description="Protótipo: YABook em uma base e cinco partes.", plugins=entries), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return owners


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pasta", help="pasta nova, fora do repositório")
    destination = Path(parser.parse_args(argv).pasta).resolve()
    if ROOT == destination or ROOT in destination.parents:
        raise SystemExit("Monte fora do repositório")
    destination.mkdir(parents=True)
    owners = assemble(destination)
    if loose := unowned():
        print("Sem parte definida, foram para a base: " + ", ".join(loose))
    for part in PARTS:
        files = [path for path in (destination / "plugins" / ("yabook-" + part)).rglob("*.py")]
        print("%-10s %3d módulos, %6d linhas" % (part, len(files), sum(
            len(path.read_text(encoding="utf-8").splitlines()) for path in files)))
    print("%d ligações opcionais ou por comando entre partes." % len(crossings(owners)))
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
