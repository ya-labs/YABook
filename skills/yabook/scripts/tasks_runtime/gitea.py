"""Acesso ao Gitea pelo login existente do tea."""
import json
import re
import subprocess
from urllib.parse import urlsplit

ISSUE_URL = re.compile(r"https?://[A-Za-z0-9.\-]+(?::[0-9]+)?/(?:[A-Za-z0-9_.-]+/)+issues/[1-9][0-9]*")


def _tea(args, *, timeout=20, stdin=None):
    try:
        result = subprocess.run(["tea", *args], input=stdin, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=timeout)
        if result.returncode:
            return None
        body = json.loads(result.stdout) if result.stdout.strip() else {}
        # O tea sai com código 0 também em 404 e 403; o erro vem só no corpo, com `message` e `url` da documentação.
        failed = isinstance(body, dict) and "message" in body and set(body) <= {"message", "url", "errors"}
        return None if failed else body
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def parse_issue(ref):
    if not ISSUE_URL.fullmatch(ref or ""):
        return None
    repo_url, number = ref.rsplit("/issues/", 1)
    origin, owner, repo = repo_url.rsplit("/", 2)
    if urlsplit(origin).hostname in ("github.com", "www.github.com") or any(segment in (".", "..") for segment in urlsplit(repo_url).path.split("/")):
        return None
    return origin, f"{owner}/{repo}", number


def _logins():
    value = _tea(["logins", "list", "-o", "json"])
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _login(origin):
    return next((entry.get("name") for entry in _logins() if entry.get("url", "").rstrip("/") == origin), None)


def repo_from_remote(remote):
    """Aceita remotos que correspondem a um login do tea, sem inferir pelo domínio."""
    if "://" not in remote:
        match = re.fullmatch(r"(?:[^@:/]+@)?([^:/]+):(.+)", remote)
        if not match:
            return None
        remote = f"ssh://{match[1]}/{match[2]}"
    try:
        url = urlsplit(remote)
    except ValueError:
        return None
    if url.scheme not in ("https", "http", "ssh") or not url.hostname:
        return None
    path = url.path.rstrip("/").removesuffix(".git")
    for login in _logins():
        origin = login.get("url", "").rstrip("/")
        base = urlsplit(origin)
        if url.scheme == "ssh":
            if url.hostname not in (login.get("ssh_host"), base.hostname):
                continue
            repo = path.strip("/")
        else:
            if url.scheme != base.scheme or url.hostname != base.hostname or url.port != base.port:
                continue
            prefix = base.path + "/"
            if not path.startswith(prefix):
                continue
            repo = path[len(prefix):]
        if parse_issue(f"{origin}/{repo}/issues/1") == (origin, repo, "1"):
            return origin, repo
    return None


def request(origin, endpoint, *, timeout=20, method="GET", data=None):
    login = _login(origin)
    if not login:
        return None
    args = ["api", "--login", login, "--method", method]
    if data is not None:
        args.extend(["--data", "@-"])
    return _tea([*args, endpoint], timeout=timeout,
                stdin=json.dumps(data, ensure_ascii=False) if data is not None else None)


def issue(ref, *, timeout=20):
    parts = parse_issue(ref)
    if parts:
        origin, repo, number = parts
        item = request(origin, f"/repos/{repo}/issues/{number}", timeout=timeout)
        if isinstance(item, dict) and not item.get("pull_request"):
            return item
    return None


def size(item):
    labels = {label.get("name") for label in item.get("labels", [])}
    sizes = {int(name[-1]) for name in labels & {f"size/{n}" for n in range(1, 6)}}
    return next(iter(sizes)) if len(sizes) == 1 else None


def board_of(ref, boards):
    """Quadro configurado para a issue: o do repositório vence o da organização, que vale para todos os repositórios dela."""
    target = parse_issue(ref)
    if not target:
        return None
    origin, repository, _ = target
    boards = {key.rstrip("/"): value for key, value in (boards or {}).items()}
    if own := boards.get(f"{origin}/{repository}"):
        return own
    shared = boards.get(f"{origin}/{repository.split('/')[0]}")
    return dict(shared, organizacao=True) if shared else None


def update_issue_metadata(ref, *, state=None, issue_size=None, project=None):
    target = parse_issue(ref)
    current = issue(ref) if target else None
    if not current:
        raise ValueError("Não foi possível consultar a issue pelo login do tea.")
    origin, repository, number = target
    repo_path = f"/repos/{repository}"
    labels = {}
    for page in range(1, 101):
        batch = request(origin, f"{repo_path}/labels?limit=50&page={page}")
        if not isinstance(batch, list):
            raise ValueError("Não foi possível consultar as etiquetas do Gitea.")
        labels.update({label["name"]: label for label in batch})
        if len(batch) < 50:
            break
    wanted = ([f"estado/{state}"] if state else []) + ([f"size/{issue_size}"] if issue_size else [])
    ids = []
    for name in wanted:
        label = labels.get(name)
        if label is None:
            label = request(origin, f"{repo_path}/labels", method="POST",
                            data=dict(name=name, color="#536dfe", exclusive=True))
        if not label or not label.get("id") or not label.get("exclusive"):
            raise ValueError(f"A etiqueta {name} precisa existir com escopo exclusivo.")
        ids.append(int(label["id"]))
    result = request(origin, f"{repo_path}/issues/{number}/labels", method="POST", data=dict(labels=ids))
    if not isinstance(result, list) or not set(wanted) <= {label.get("name") for label in result}:
        raise ValueError("O Gitea não confirmou a aplicação das etiquetas.")
    status = "somente_etiquetas"
    if state and project:
        version = request(origin, "/version") or {}
        match = re.match(r"^(?:1\.)?(\d+)\.", version.get("version", ""))
        if match and int(match[1]) >= 28:
            project_id, column_id = project["id"], project["colunas"][state]
            if type(project_id) is not int or type(column_id) is not int or min(project_id, column_id) < 1:
                raise ValueError("Configure IDs inteiros positivos para projeto e coluna no Gitea.")
            owner = repository.split("/")[0]
            shared = project.get("organizacao")
            project_path = f"/orgs/{owner}/projects/{project_id}" if shared else f"{repo_path}/projects/{project_id}"
            if request(origin, f"{project_path}/columns/{column_id}") is None:
                place = f"da organização {owner}" if shared else f"do repositório {repository}"
                return dict(etiquetas=wanted, quadro="api_indisponivel", aviso=(
                    f"Etiquetas aplicadas ({', '.join(wanted)}), mas a coluna {column_id} do projeto {project_id} {place} "
                    "não foi encontrada. Confira id, colunas e organizacao no mapeamento do Gitea e o acesso do login do tea."))
            issue_id = int(current["id"])
            assigned = request(origin, f"{project_path}/columns/{column_id}/issues/{issue_id}", method="POST")
            if assigned is None:
                assigned = request(origin, f"{project_path}/issues/{issue_id}/move", method="POST",
                                   data=dict(column_id=column_id))
            status = "atualizado" if assigned is not None else "revisao_pendente"
    return dict(etiquetas=wanted, quadro=status)


def pull_of(pull, number):
    """O PR é da issue: a branch começa pelo número dela ou o texto declara `Closes #n`."""
    return (((pull.get("head") or {}).get("ref") or "").startswith(number + "-")
            or bool(re.search(rf"(?im)^\s*closes\s+#{number}\b", pull.get("body") or "")))


def open_pulls(origin, repository, *, timeout=20):
    found = []
    for page in range(1, 101):
        pulls = request(origin, f"/repos/{repository}/pulls?state=open&limit=50&page={page}", timeout=timeout)
        if not isinstance(pulls, list):
            return found
        found += pulls
        if len(pulls) < 50:
            break
    return found


def issue_pulls(ref, *, timeout=20):
    origin, repository, number = parse_issue(ref)
    matches = []
    for page in range(1, 101):
        pulls = request(origin, f"/repos/{repository}/pulls?state=all&limit=50&page={page}", timeout=timeout)
        if not isinstance(pulls, list):
            return None
        matches += [pull for pull in pulls if pull_of(pull, number)]
        if len(pulls) < 50:
            return matches
    return None
