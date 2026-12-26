#!/usr/bin/env python3
"""Confere o Docs: links, índice e trechos repetidos (#972).

Só links e índice são corrigidos, porque isso não muda o sentido de nenhuma página. O resto é mostrado à pessoa, e
nada é apagado. `ligar` copia este arquivo para os hooks do Git do Docs, onde ele corrige a cada commit; por isso só
usa a biblioteca padrão. Contradição de sentido fica fora: um programa não sabe qual das páginas vale.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from functools import cached_property
from pathlib import Path
from posixpath import dirname, normpath, relpath
from urllib.parse import unquote

INDEX = "README.md"
EXTRA = "## Outras páginas"
HISTORY = "registros"  # registro com data cita as outras páginas de propósito
REPEATED = 100  # caracteres; abaixo disso, a coincidência é comum
CARD = "Card @"  # começo da marca que liga a página ao card (tasks_runtime/doc_links.py)
HOOK = "# YABook Docs: corrige links e índice"
LINK = re.compile(r"(!?\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\()(<[^<>\n]*>|[^()\s<>]*(?:\([^()\s]*\)[^()\s<>]*)*)(?=(?:\s+\"[^\"\n]*\")?\))")
OTHER = re.compile(r"^ {0,3}\[([^\]^][^\]\n]*)\]:[ \t]+(<[^<>\n]*>|[^\s<>]+)(?=[ \t]*(?:[ \t]\"[^\"\n]*\")?[ \t]*\r?$)"
                   r"|<(?:a|img)\s(?:[^<>]*?\s)?(?:href|src)=[\"']([^\"'\n]+)", re.M | re.I)  # `[ref]: endereço` e HTML
BLOCK = r"^[ \t>]*(?P<f>```+(?![^\n]*`)|~~~+).*?(?:^[ \t>]*(?P=f)[^\n]*$|\Z)"  # também dentro de lista e de citação
CODE = re.compile(BLOCK + r"|(?P<t>`+)(?!`)[^\n]*?(?<!`)(?P=t)(?!`)", re.M | re.S)
FENCE = re.compile(BLOCK, re.M | re.S)
HEADING = re.compile(r"^\ufeff?#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\r?$", re.M)


def git(root, *args, env=None, check=True):
    result = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=root, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", env=env)
    if check and result.returncode:
        raise ValueError("O Git não respondeu em %s: %s" % (root, result.stderr.strip()))
    return result.stdout


def blank(match):
    return re.sub(r"[^\n]", " ", match.group())


def links(text):
    """Links fora de trecho de código: (início e fim do endereço, texto, endereço)."""
    text = CODE.sub(blank, text)
    found = [(m.start(3), m.end(3), m.group(2), m.group(3).strip("<>")) for m in LINK.finditer(text)]
    for m in OTHER.finditer(text):
        group = 2 if m.group(2) else 3
        found.append((m.start(group), m.end(group), m.group(1) or "", m.group(group).strip("<>")))
    return sorted(found)


def quoted(path):
    """O caminho como endereço: `notas-c#.md` sem isso abriria a seção de outra página."""
    return re.sub(r"[%#?() ]", lambda m: "%%%02X" % ord(m.group()), path)


def local(href):
    """(caminho, seção) de um endereço do próprio Docs; None para site, e-mail e arquivo do computador."""
    if not href or re.match(r"[a-z][a-z0-9+.-]*:|//", href, re.I):
        return None
    path, _, anchor = href.partition("#")
    return unquote(path), unquote(anchor)


def resolve(page, path):
    if not path:
        return page
    return normpath(path.lstrip("/") or ".") if path.startswith("/") else normpath((dirname(page) or ".") + "/" + path)


def headings(text):
    """(posição, endereço) de cada título, como o GitHub o monta."""
    found, count = [], {}
    for match in HEADING.finditer(FENCE.sub(blank, text)):
        title = match.group(1)
        title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title).replace("`", "").replace("*", "")
        base = re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")
        count[base] = count.get(base, -1) + 1
        found.append((match.start(), "%s-%d" % (base, count[base]) if count[base] else base))
    return found


def anchors(text):
    """Endereços das seções, com os marcados à mão em HTML."""
    return {anchor for _, anchor in headings(text)} | set(re.findall(r"<a\s+(?:id|name)=[\"']([^\"']+)", text))


def line_of(text, position):
    return text.count("\n", 0, position) + 1


class Docs:
    """Páginas da pasta de trabalho; com `staged`, só as que entram no commit."""

    def __init__(self, root, staged=False):
        self.root, self.staged = Path(root), staged
        listed = git(self.root, "ls-files", "-z", *([] if staged else ["-co", "--exclude-standard"])).split("\0")
        self.files = {name for name in listed if name and (self.root / name).is_file()}
        self.places = self.files | {"."} | {parent.as_posix() for name in self.files for parent in Path(name).parents}
        self.pages = {name: self.read(name) for name in sorted(self.files) if name.lower().endswith(".md")}
        self.committed = set(filter(None, git(self.root, "ls-tree", "-r", "-z", "--name-only", "HEAD", check=False).split("\0")))
        self.pending = self._pending() if self.committed - self.files else {}  # só muda de lugar o que sumiu do antigo

    @cached_property
    def moved(self):
        """{antigo: novo} de agora e do histórico. Só é lido quando há link quebrado."""
        found = dict(self.pending)
        if self.committed:
            for old, new in self._renames(git(self.root, "log", "-M", "--diff-filter=R", "--name-status", "-z", "--format=")):
                found.setdefault(old, new)
        return found

    def read(self, name):
        with open(self.root / name, encoding="utf-8", errors="surrogateescape", newline="") as stream:
            return stream.read()

    @staticmethod
    def _renames(output):
        parts = [part.strip("\n") for part in output.split("\0")]
        return [(parts[i + 1], parts[i + 2]) for i in range(len(parts) - 2) if re.fullmatch(r"R\d+", parts[i])]

    def _pending(self):
        """{antigo: novo} do que mudou de lugar desde o último commit, mesmo sem `git add`.

        O índice e os objetos do cálculo ficam numa pasta temporária: conferir não escreve nada no repositório."""
        command = ("diff", "--cached", "-M", "--diff-filter=R", "--name-status", "-z", "HEAD")
        if self.staged:
            return dict(self._renames(git(self.root, *command)))
        with tempfile.TemporaryDirectory() as folder:
            objects = (self.root / git(self.root, "rev-parse", "--git-path", "objects").strip()).resolve()
            (Path(folder) / "objects").mkdir()
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(folder) / "index"), GIT_OBJECT_DIRECTORY=str(Path(folder) / "objects"),
                       GIT_ALTERNATE_OBJECT_DIRECTORIES=str(objects))
            git(self.root, "read-tree", "HEAD", env=env)
            git(self.root, "add", "-A", env=env)
            return dict(self._renames(git(self.root, *command, env=env)))

    def follow(self, name):
        seen = set()
        while name not in self.places and name in self.moved and name not in seen:
            seen.add(name)
            name = self.moved[name]
        return name

    def former(self, page):
        """Lugares onde a página já esteve."""
        found, level = [], [page]
        while level:
            level = [old for old, new in self.moved.items() if new in level and old not in found and old != page]
            found += level
        return found

    def _before(self, page):
        """{(texto, endereço): destino} da versão do último commit, se a página mudou de lugar depois dele."""
        old = next((old for old, new in self.pending.items() if new == page), None)
        if not old:
            return {}
        tree = self.committed | {parent.as_posix() for name in self.committed for parent in Path(name).parents}
        found = {}
        for _, _, label, href in links(git(self.root, "show", "HEAD:" + old)):
            if (address := local(href)) and address[0] and resolve(old, address[0]) in tree:
                found[label, href] = resolve(old, address[0])
        return found

    def check_links(self):
        """(correções, problemas). A correção só existe quando o Git mostra para onde o arquivo foi."""
        fixes, problems, known = [], [], {}
        for page, text in self.pages.items():
            before, former = self._before(page), None
            for start, end, label, href in links(text):
                address = local(href)
                if not address:
                    continue
                path, anchor = address
                target, item = resolve(page, path), dict(pagina=page, linha=line_of(text, start), link=href)
                right = before.get((label, href))  # `../README.md` pode abrir outro README depois da mudança de pasta
                right = self.follow(right) if right else None
                if right in self.places and right != target:
                    if target in self.places and len({old for name, old in before if name == label}) > 1:
                        problems.append(dict(item, tipo="link", detalhe="a página mudou de pasta, e o link pode ser para " + right))
                        continue
                elif target in self.places:
                    right = None
                else:
                    former = self.former(page) if former is None else former
                    found = {self.follow(resolve(place, path)) for place in [page, *former]} & self.places
                    if len(found) != 1:
                        same = [name for name in self.files if name.rpartition("/")[2] == target.rpartition("/")[2] != INDEX]
                        problems.append(dict(item, tipo="link", detalhe="o arquivo não existe" + (
                            "; há um com o mesmo nome em " + same[0] if len(same) == 1 else "")))
                        continue
                    right = found.pop()
                if right:
                    new = relpath(right, dirname(page) or ".") + ("/" if path.endswith("/") else "")
                    new = quoted(new) + href[len(href.partition("#")[0]):]
                    fixes.append(dict(item, para=new, _onde=(start, end)))
                    target = right
                if anchor and target in self.pages:
                    if target not in known:
                        known[target] = anchors(self.pages[target])
                    if anchor not in known[target] and anchor.lower() not in known[target]:
                        problems.append(dict(item, tipo="seção", detalhe="a seção não existe em " + target))
        return fixes, problems

    def check_index(self):
        """Páginas a que o índice da pasta não leva, nem por outra página da mesma pasta."""
        missing, without, reach = [], {}, {}
        top = lambda name: name.partition("/")[0] if "/" in name else ""
        for page in self.pages:
            folder = top(page)
            index = INDEX if not folder or page == folder + "/" + INDEX else folder + "/" + INDEX
            if page == INDEX:
                continue
            if index not in self.pages:
                without[index] = without.get(index, 0) + 1
                continue
            if index not in reach:
                reach[index], level = {index}, [index]
                while level:
                    name = level.pop()
                    for _, _, _, href in links(self.pages[name]):
                        address = local(href)
                        target = address and resolve(name, address[0])
                        if target in self.places and target not in reach[index]:
                            reach[index].add(target)
                            if target in self.pages and top(target) == top(index):
                                level.append(target)
            covered = {parent.as_posix() for parent in Path(page).parents} - {".", folder}  # link para a subpasta vale
            if page not in reach[index] and not covered & reach[index]:
                title = HEADING.search(FENCE.sub(blank, self.pages[page]))
                title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title.group(1)) if title else Path(page).stem
                missing.append(dict(pagina=page, indice=index, titulo=re.sub(r"[\[\]]", "", title)))
        return missing, [dict(tipo="índice", pagina=index, detalhe="a pasta tem %d página(s) e não tem este índice" % count)
                         for index, count in without.items()]

    def repeated(self):
        """Trechos iguais em páginas diferentes, juntos por grupo de páginas."""
        seen, groups = {}, {}
        for page, text in self.pages.items():
            if HISTORY in page.split("/"):
                continue
            for number, line in enumerate(FENCE.sub(blank, text).splitlines(), 1):
                line = " ".join(re.sub(r"^\s*(?:[-*>]|\d+\.)\s+", "", line).split())
                if len(line) >= REPEATED and not line.startswith(CARD):
                    seen.setdefault(line, {}).setdefault(page, number)
        for line, where in seen.items():
            if len(where) > 1:
                groups.setdefault(tuple(where), []).append(dict(trecho=line, linhas=where))
        return [dict(paginas=list(pages), trechos=found) for pages, found in groups.items()]

    def correct(self, skip=()):
        """Corrige links e índice; devolve o que corrigiu. `skip`: páginas que não podem ser tocadas agora."""
        changed = {}
        fixes = [item for item in self.check_links()[0] if item["pagina"] not in skip]
        for item in sorted(fixes, key=lambda item: item["_onde"], reverse=True):
            start, end = item["_onde"]
            text = changed.get(item["pagina"], self.pages[item["pagina"]])
            changed[item["pagina"]] = text[:start] + item["para"] + text[end:]
        self.pages.update(changed)  # o índice é conferido já com os links certos
        listed = []
        for item in self.check_index()[0]:
            if item["indice"] in skip:
                continue
            text = changed.get(item["indice"], self.pages[item["indice"]])
            end = "\r\n" if "\r\n" in text else "\n"
            path = quoted(relpath(item["pagina"], dirname(item["indice"]) or "."))
            entry = "- [%s](%s)" % (item["titulo"], path)
            section = re.search(r"^%s[ \t]*\r?$" % EXTRA, FENCE.sub(blank, text), re.M)
            if section:
                following = re.search(r"^#{1,2} ", FENCE.sub(blank, text)[section.end():], re.M)
                cut = section.end() + following.start() if following else len(text)
                body, rest = text[:cut].rstrip(), text[cut:]
                gap = end * 2 if body.endswith(EXTRA) else end
                text = body + gap + entry + end + (end + rest if rest else "")
            else:
                text = text.rstrip() + end * 2 + EXTRA + end * 2 + entry + end
            if path not in [href for _, _, _, href in links(text)]:
                continue  # caiu num trecho de código sem fim: gravar repetiria a linha a cada vez
            changed[item["indice"]] = self.pages[item["indice"]] = text
            listed.append(item)
        for name, text in changed.items():
            with open(self.root / name, "w", encoding="utf-8", errors="surrogateescape", newline="") as stream:
                stream.write(text)
        return dict(links=public(fixes), indice=listed, arquivos=sorted(changed))


def public(items):
    return [{key: value for key, value in item.items() if not key.startswith("_")} for item in items]


def check(root, correct=False):
    root = git(root, "rev-parse", "--show-toplevel").strip()
    docs = Docs(root)
    done = docs.correct() if correct else None
    fixes, problems = docs.check_links()
    missing, no_index = docs.check_index()
    return dict(paginas=len(docs.pages), corrigido=done, a_corrigir=dict(links=public(fixes), indice=missing),
                para_ver=problems + no_index, repetidos=docs.repeated())


def before_commit(root):
    """Corrige e inclui no commit em andamento. Página com alteração fora do commit fica como está."""
    docs = Docs(root, staged=True)
    dirty = set(git(root, "diff", "--name-only", "-z").split("\0"))
    if Path(os.environ.get("GIT_INDEX_FILE", "")).name.startswith("next-index"):
        dirty = set(docs.pages)  # `git commit arquivo` usa um índice à parte: incluir outra página aqui o desencontra
    done = docs.correct(skip=dirty)
    if done["arquivos"]:
        git(root, "add", "--", *done["arquivos"])
    fixes, problems = docs.check_links()
    return done, public(fixes), problems


def connect(root):
    """Liga a correção a cada commit do Docs nesta máquina, sem trocar um hook que já exista."""
    root = Path(git(root, "rev-parse", "--show-toplevel").strip())
    folder = root / git(root, "rev-parse", "--git-path", "hooks").strip()
    own = (root / git(root, "rev-parse", "--git-common-dir").strip()).resolve()
    if not any(folder.resolve().is_relative_to(place) for place in (own, root.resolve())):  # `core.hooksPath` global: o hook valeria em todos os repositórios
        raise ValueError("Os hooks deste computador ficam numa pasta comum, %s; nada foi ligado" % folder)
    hook, program = folder / "pre-commit", folder / "yabook_docs.py"
    if hook.exists() and HOOK not in hook.read_text(encoding="utf-8", errors="replace"):
        raise ValueError("O Docs já tem um hook de commit em %s; nada foi trocado" % hook)
    folder.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != program.resolve():
        shutil.copyfile(__file__, program)
    hook.write_text('#!/bin/sh\n%s; nunca impede o commit.\n"%s" "%s" antes-do-commit || true\n' % (
        HOOK, Path(sys.executable).as_posix(), program.as_posix()), encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    return dict(ligado=str(hook))


def render(result):
    parts, done, todo = ["%d páginas conferidas." % result["paginas"]], result["corrigido"], result["a_corrigir"]

    def block(title, lines):
        if lines:
            parts.append("\n%s (%d)\n%s" % (title, len(lines), "\n".join("- " + line for line in lines)))
    for name, group in (("Corrigido", done), ("O programa corrige com --corrigir", todo)):
        if group:
            block(name + ": links", ["%s:%d: %s → %s" % (i["pagina"], i["linha"], i["link"], i["para"]) for i in group["links"]])
            block(name + ": páginas fora do índice", ["%s, em %s" % (i["pagina"], i["indice"]) for i in group["indice"]])
    block("Para ver", ["%s%s: %s%s" % (i["pagina"], ":%d" % i["linha"] if "linha" in i else "", i["link"] + ": " if "link" in i else "",
                                      i["detalhe"]) for i in result["para_ver"]])
    block("Trechos repetidos", ["%s: %d trecho(s)%s" % (" e ".join(group["paginas"]), len(group["trechos"]), "".join(
        "\n  - linhas %s: “%s”" % (" e ".join(map(str, item["linhas"].values())), item["trecho"]) for item in group["trechos"]))
        for group in result["repetidos"]])
    if cards := result.get("cards"):
        block("Ligação com os cards " + ("completada" if cards["gravado"] else "a completar com --corrigir"), cards["completar"])
        block("Ligação com os cards para ver", cards["para_ver"])
    if len(parts) == 1:
        parts.append("Nada a corrigir.")
    return "\n".join(parts)


def default_root():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from tasks_runtime import front_plan, init
    config = os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))
    return front_plan.docs_root(init.read_config(config).get("plano") or {})


def check_cards(root, correct=False):
    """Os dois lados da ligação entre página e card (#973); None quando `root` não é o Docs desta máquina ou não há Tasks."""
    try:
        if not Path(default_root()).samefile(git(root, "rev-parse", "--show-toplevel").strip()):
            return None
        import yabook_tasks
        store, cfg = yabook_tasks.open_store(yabook_tasks.CONFIG)
    except (OSError, ValueError, ImportError):
        return None
    from tasks_runtime import doc_links
    from tasks_runtime.commands import Tasks
    from tasks_runtime.sync_worker import schedule
    result = doc_links.check(Tasks(store, cfg), root, correct)
    if result["gravado"]:
        schedule(yabook_tasks.machine_config(yabook_tasks.CONFIG), yabook_tasks.CONFIG)
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # a cópia nos hooks do Git não tem o stdio_utf8 ao lado
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="acao", required=True)
    one = sub.add_parser("conferir", help="Mostra links quebrados, páginas fora do índice e trechos repetidos")
    one.add_argument("--corrigir", action="store_true", help="Corrige links e índice, sem commit")
    one.add_argument("--json", action="store_true")
    two = sub.add_parser("ligar", help="Corrige links e índice a cada commit do Docs nesta máquina")
    for item in (one, two):
        item.add_argument("--pasta", help="Pasta do Docs; sem ela, a da configuração")
    sub.add_parser("antes-do-commit", help="Usado pelo hook do Git")
    args = parser.parse_args(argv)
    try:
        if args.acao == "antes-do-commit":
            done, fixes, problems = before_commit(git(".", "rev-parse", "--show-toplevel").strip())
            for name in done["arquivos"]:
                print("Docs: links e índice corrigidos em " + name, file=sys.stderr)
            if fixes or problems:
                print("Docs: %d link(s) para ver; rode yabook_docs.py conferir" % len(fixes + problems), file=sys.stderr)
            return 0
        root = args.pasta or default_root()
        if args.acao == "ligar":
            print(json.dumps(connect(root), ensure_ascii=False))
            return 0
        result = check(root, args.corrigir)
        if cards := check_cards(root, args.corrigir):
            result["cards"] = cards
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
        return 0
    except (OSError, ValueError) as error:
        print("Docs: %s" % error, file=sys.stderr)
        return 0 if args.acao == "antes-do-commit" else 1


if __name__ == "__main__":
    raise SystemExit(main())
