"""`task init` (prévia) e `do task init` (aplicação) do repositório de dados."""
import hashlib
import json
import os
import re
import shutil
import socket
from pathlib import Path

from . import processes, remote
from .precommit_hook import load_terms
from .store import is_data_repo, local_only as is_local, scaffold



# Os dois caminhos são lidos na hora do uso: guardados na importação, quem aponta para outra pasta depois de importar
# gravava na base da pessoa sem perceber.
def default_config():
    return os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))


def default_root():
    return Path.home() / ".local/share/yabook/tasks"


_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_config(path):
    path = Path(path).expanduser()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_config(path, value):
    from .store import atomic_write
    atomic_write(Path(path).expanduser(), json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def machine_name(value=None):
    name = re.sub(r"[^a-z0-9-]+", "-", (value or socket.gethostname()).lower()).strip("-")
    if not name:
        raise ValueError("Informe --machine com letras, números ou hífen")
    return name[:40]


def _resolve(path):
    return str(Path(path).expanduser().resolve()) if path else None


def _requirements():
    """O que o commit do quadro precisa, conferido antes de criar qualquer coisa."""
    if not shutil.which("git"):
        raise ValueError("Instale o Git e rode de novo: https://git-scm.com/downloads")
    found = (shutil.which(name) for name in ("python3", "python", "py"))  # os mesmos que o pre-commit procura
    if not any(path and not processes.run([path, "-c", ""], timeout=30).returncode for path in found):
        raise ValueError("Instale o Python 3 e deixe `python3`, `python` ou `py` no PATH: o commit do quadro precisa dele")


def _has_commit(root):
    return not remote.git(root, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode


def _unused(root):
    """Pasta que ainda não existe ou está vazia."""
    if root.is_file():
        raise ValueError("--root precisa ser uma pasta, não um arquivo: " + str(root))
    return not root.exists() or not any(root.iterdir())


def _local_state(root, repository):
    root = Path(root)
    if _unused(root):
        return "absent"
    if not (root / ".git").exists():
        raise ValueError("Destino local ocupado por outro conteúdo: " + str(root))
    origin = remote.git(root, "remote", "get-url", "origin", check=False).stdout.strip()
    if origin not in remote.accepted_urls(repository):
        raise ValueError("Remoto local diverge do destino solicitado: " + (origin or "sem origin"))
    return "reuse"


CONNECT = ("Ligar ao GitHub depois: crie um repositório privado vazio, rode "
           "`git remote add origin https://github.com/dono/repo.git` e `git push -u origin main` na pasta e ponha "
           '`"repository": "dono/repo"` em `tasks` na configuração. O quadro deixa de ser só local sozinho.')


def _local_folder(root):
    """Estado da pasta de um quadro só neste PC: nova ou um quadro sem remoto."""
    root = Path(root)
    if _unused(root):
        return "absent"
    if [item.name for item in root.iterdir()] == [".git"] and not _has_commit(root) and not remote.git(root, "remote").stdout.strip():
        return "absent"  # só o `git init`: o que sobra de uma aplicação interrompida
    if not (root / ".git").exists() or not is_data_repo(root):
        raise ValueError("Destino local ocupado por outro conteúdo: " + str(root))
    if remote.git(root, "remote").stdout.strip():
        raise ValueError("A pasta já tem um remoto; rode sem --local: " + str(root))
    return "reuse"


def _require_terms(path):
    """Com a lista ausente, vazia ou ilegível, o Tasks recusa gravar texto: a instalação não pode nascer assim."""
    try:
        ready = not path or load_terms(path)
    except (OSError, ValueError):
        ready = False
    if not ready:
        raise ValueError("A lista de termos restritos não existe, está vazia ou não pôde ser lida. Salve o arquivo em UTF-8, com um termo "
                         "por linha, e rode o task init de novo; sem lista, tire --terms e `tasks.terms` da configuração. Nada foi configurado")


def _plan(cfg, root, machine, confidential, terms, **fields):
    confidential = _resolve(confidential or cfg.get("confidential"))
    terms = _resolve(terms or cfg.get("terms"))
    _require_terms(terms)
    warnings = [w for w in (
        None if terms else "Sem lista de termos proibidos: o pre-commit apenas avisa nesta máquina.",
        None if not confidential or Path(confidential).is_dir() else "Base confidencial não existe nesta máquina.",
    ) if w]
    plan = dict(fields, root=root, machine=machine_name(machine or cfg.get("machine")), confidential=confidential,
                terms=terms, warnings=warnings)
    plan["operations"] = plan["operations"] + ["set-hooks-path", "set-terms" if terms else "warn-no-terms", "write-machine-config"]
    return plan


def _folder(cfg, root):
    root = _resolve(root or cfg.get("root") or default_root())
    if cfg.get("root") and cfg["root"] != root:
        raise ValueError("Configuração já usa outra pasta local: " + cfg["root"])
    return root


def init_plan(config_path, repository=None, root=None, machine=None, confidential=None, terms=None, local_only=False):
    cfg = read_config(config_path).get("tasks", {})
    _requirements()
    if local_only:  # nada de GitHub: nem a conta é consultada
        if repository or cfg.get("repository"):
            raise ValueError("--local não vale com repositório do GitHub")
        root = _folder(cfg, root)
        local = _local_folder(root)
        plan = _plan(cfg, root, machine, confidential, terms, local_only=True, owner=None, repository=None, existing=False,
                     local=local, operations=["create-local-folder", "scaffold", "commit"] if local == "absent"
                     else ["reuse-local", "scaffold-if-empty"])
        plan["warnings"].append("Quadro só neste PC: sem cópia fora dele. " + CONNECT)
        plan["approval_hash"] = digest(plan)
        return plan
    if is_local(cfg):
        raise ValueError("Este quadro é só local. " + CONNECT)
    try:
        owner = remote.whoami()
    except (OSError, ValueError) as error:
        detail = "o `gh` não está instalado" if isinstance(error, FileNotFoundError) else str(error)
        hint = "" if repository or cfg.get("repository") else " Para usar o Tasks só neste PC, sem conta: init-plan --local"
        raise ValueError("Sem acesso ao GitHub (%s).%s" % (detail, hint)) from None
    default = not repository and not cfg.get("repository")
    repository = repository or cfg.get("repository") or owner + "/YABook-task-" + owner
    if not _REPOSITORY.fullmatch(repository) or repository.split("/")[1] in (".", ".."):
        raise ValueError("Informe o repositório no formato proprietário/nome")
    if cfg.get("repository") and cfg["repository"] != repository:
        raise ValueError("Configuração já usa outro repositório: " + cfg["repository"])
    found = remote.info(repository)
    if found is None and repository.split("/")[0].lower() != owner.lower():
        raise ValueError("Repositório de outra conta precisa existir e estar acessível")
    if found is not None and not found["private"]:
        raise ValueError("Repositório existente não é privado")
    root = _folder(cfg, root)
    local = _local_state(root, repository)
    if local == "reuse" and found is None:
        raise ValueError("Repositório local existe, mas o remoto não foi encontrado")
    operations = []
    if found is None:
        operations += ["create-private-repository", "scaffold", "commit", "push"]
    elif local == "absent":
        operations += ["clone-existing", "scaffold-if-empty"]
    else:
        operations += ["reuse-local", "scaffold-if-empty"]
    plan = _plan(cfg, root, machine, confidential, terms, owner=owner, repository=repository, existing=found is not None,
                 local=local, operations=operations)
    if found is not None and default:
        plan["warnings"].insert(0, "ATENÇÃO: o quadro %s já existe no GitHub e não está na configuração. Aplicar conecta a "
                                   "ele, não cria um novo. Para começar do zero neste PC: init-plan --local." % repository)
    plan["approval_hash"] = digest(plan)
    return plan


def _commit_scaffold(root, message):
    created = scaffold(root)
    if not created and _has_commit(root):
        return None
    remote.git(root, "add", "-A")
    if not remote.git(root, "diff", "--cached", "--name-only").stdout.strip():
        return None
    remote.git(root, "commit", "-m", message)
    return remote.git(root, "rev-parse", "--short", "HEAD").stdout.strip()


def _identity(root):
    """PC sem `user.name` ou `user.email`: o quadro ganha os dele, só neste repositório, para o commit não falhar."""
    for key, value in (("user.name", "YABook Tasks"), ("user.email", "tasks@localhost")):
        if not remote.git(root, "config", key, check=False).stdout.strip():
            remote.git(root, "config", key, value)


def _write_machine(config_path, full, cfg, plan):
    for key in ("confidential", "terms"):
        if plan[key]:
            cfg[key] = plan[key]
        else:
            cfg.pop(key, None)
    cfg.setdefault("policy", "automatic")
    full["tasks"] = cfg
    write_config(config_path, full)


def _apply_local(plan, config_path):
    root = Path(plan["root"])
    full = read_config(config_path)
    cfg = full.get("tasks", {})
    if cfg.get("repository"):
        raise ValueError("Configuração já usa um repositório do GitHub")
    if _local_folder(root) != plan["local"]:
        raise ValueError("Pasta local mudou; refazer task init")
    if plan["local"] == "absent":
        root.mkdir(parents=True, exist_ok=True)
        remote.git(root, "init", "-b", "main")
    if not _has_commit(root):  # um `git init` anterior pode ter deixado outra branch; a sincronização pede `main`
        remote.git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    _identity(root)
    remote.git(root, "config", "core.hooksPath", ".githooks")
    if plan["terms"]:
        remote.git(root, "config", "yabook.terms", plan["terms"])
    commit = _commit_scaffold(root, "chore: inicializa repositório do YABook Tasks")
    _write_machine(config_path, full, dict(cfg, local_only=True, root=str(root), machine=plan["machine"]), plan)
    return dict(repository=None, root=str(root), machine=plan["machine"], created=plan["local"] == "absent",
                commit=commit, pushed=False, warnings=plan["warnings"])


def init_apply(plan, approval_hash, config_path):
    expected = dict(plan)
    expected.pop("approval_hash", None)
    if digest(expected) != approval_hash or plan.get("approval_hash") != approval_hash:
        raise ValueError("Plano alterado; refazer task init")
    _require_terms(plan["terms"])  # o arquivo pode ter mudado depois da prévia
    _requirements()
    if plan.get("local_only"):
        return _apply_local(plan, config_path)
    if remote.whoami() != plan["owner"]:
        raise ValueError("Conta autenticada mudou; refazer task init")
    repository, root = plan["repository"], Path(plan["root"])
    full = read_config(config_path)
    cfg = full.get("tasks", {})
    if cfg.get("repository") and cfg["repository"] != repository:
        raise ValueError("Configuração já usa outro repositório")
    found = remote.info(repository)
    if (found is not None) != plan["existing"]:
        raise ValueError("Existência do repositório mudou; refazer task init")
    if found is not None and not found["private"]:
        raise ValueError("Repositório deixou de ser privado")
    if _local_state(root, repository) != plan["local"]:
        raise ValueError("Pasta local mudou; refazer task init")
    message = "chore: inicializa repositório do YABook Tasks"
    commit = None
    if found is None:
        remote.create(repository)
        root.mkdir(parents=True, exist_ok=True)
        remote.git(root, "init", "-b", "main")
        remote.git(root, "remote", "add", "origin", remote.url(repository))
    elif plan["local"] == "absent":
        root.parent.mkdir(parents=True, exist_ok=True)
        remote.clone(repository, root)
    remote.git(root, "config", "core.hooksPath", ".githooks")
    if plan["terms"]:
        remote.git(root, "config", "yabook.terms", plan["terms"])
    _identity(root)
    if not is_data_repo(root) or not _has_commit(root):
        commit = _commit_scaffold(root, message)
    elif not (root / ".githooks" / "pre-commit").exists():
        commit = _commit_scaffold(root, "chore: restaura trava de commit do YABook Tasks")
    pushed = False
    if commit:
        branch = remote.git(root, "branch", "--show-current").stdout.strip() or "main"
        remote.git(root, "push", "-u", "origin", branch)
        pushed = True
    cfg = dict(cfg, repository=repository, root=str(root), machine=plan["machine"])
    cfg.pop("local_only", None)
    _write_machine(config_path, full, cfg, plan)
    return dict(repository=repository, root=str(root), machine=plan["machine"], created=found is None,
                commit=commit, pushed=pushed, warnings=plan["warnings"])
