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
import time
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
TITLE = r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'))?"
LINK = re.compile(r"(!?\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\()(<[^<>\n]*>|[^()\s<>]*(?:\([^()\s]*\)[^()\s<>]*)*)(?=" + TITLE + r"\))")
OTHER = re.compile(r"^ {0,3}\[([^\]^][^\]\n]*)\]:[ \t]+(<[^<>\n]*>|[^\s<>]+)(?=[ \t]*(?:[ \t](?:\"[^\"\n]*\"|'[^'\n]*'))?[ \t]*\r?$)"
                   r"|<(?:a|img)\s(?:[^<>]*?\s)?(?:href|src)=[\"']([^\"'\n]+)", re.M | re.I)  # `[ref]: endereço` e HTML
BLOCK = r"^[ \t>]*(?P<f>```+(?![^\n]*`)|~~~+).*?(?:^[ \t>]*(?P=f)[^\n]*$|\Z)"  # também dentro de lista e de citação
CODE = re.compile(BLOCK + r"|(?P<t>`+)(?!`)[^\n]*?(?<!`)(?P=t)(?!`)", re.M | re.S)
FENCE = re.compile(BLOCK, re.M | re.S)
HEADING = re.compile(r"^\ufeff?#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\r?$", re.M)
# Abaixo do padrão do Git, 50%: numa página curta, só os links corrigidos já mudam metade. Quem decide é `shape`.
RAW = ("--raw", "-z", "--no-abbrev", "-M30%", "--diff-filter=ADMR")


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
    found, pieces = [], [(0, text)]
    while pieces:
        shift, piece = pieces.pop()
        for m in LINK.finditer(piece):
            found.append((shift + m.start(3), shift + m.end(3), re.sub(r"\]\([^)]*\)", "]", m.group(2)), m.group(3).strip("<>")))
            if "](" in m.group(2):  # imagem dentro do link
                pieces.append((shift + m.start(2), m.group(2)))
    for m in OTHER.finditer(text):
        group = 2 if m.group(2) else 3
        found.append((m.start(group), m.end(group), m.group(1) or "", m.group(group).strip("<>")))
    return sorted(found)


def shape(text):
    """O texto sem o que este programa muda: endereço de link e a lista posta no índice."""
    text = text.replace("\r\n", "\n")
    for start, end, _, _ in reversed(links(text)):
        text = text[:start] + text[end:]
    return re.sub(r"^%s\n+(?:- \[.*\n?)*" % EXTRA, "", text, flags=re.M).rstrip()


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
        self.versions, self.recent = {}, False
        self.pending = self._pending()

    @property
    def history(self):
        """Mudanças de lugar, da mais nova para a mais antiga; a primeira é a que ainda não está em commit. Com `recent`, só ela."""
        return [self.pending] if self.recent or not self.committed else [self.pending, *self.past]

    @cached_property
    def past(self):
        """O histórico inteiro: demora segundos, e só é lido quando há link quebrado."""
        return self._steps(git(self.root, "log", *RAW, "--format=%x01%H"))

    @cached_property
    def entering(self):
        """Páginas do commit em andamento."""
        return set(git(self.root, "diff", "--cached", "--name-only", "-z", "HEAD").split("\0")) if self.committed else self.files

    def read(self, name):
        with open(self.root / name, encoding="utf-8", errors="surrogateescape", newline="") as stream:
            return stream.read()

    def fresh(self, page):
        """A página como está agora: outro chat pode ter escrito nela depois que o Docs foi lido."""
        if (self.root / page).is_file():
            self.pages[page] = self.read(page)
        return self.pages.get(page)

    def write(self, page, text, expected=None):
        """Troca o arquivo inteiro de uma vez. Com `expected`, só se a página ainda tiver esse texto."""
        path = (self.root / page).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".writing-")
        try:
            with open(handle, "w", encoding="utf-8", errors="surrogateescape", newline="") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            if path.exists():
                shutil.copymode(path, temporary)
            for wait in (0.02, 0.05, 0.1, 0.2, 0.3, 0.5, None):  # no Windows, a página aberta por outro programa é recusada
                if expected is not None and self.read(page) != expected:
                    return False
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if wait is None:
                        raise
                    time.sleep(wait)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        self.pages[page] = text
        self.files.add(page)
        return True

    def _steps(self, output, env=None):
        """Por commit: `foi` {antigo: novo, ou None se foi apagada}, `veio` (criadas) e `parecida` {apagada: criada}.

        Só é a mesma página quando o texto é o mesmo, fora o que este programa corrige. O Git também chama de mudança
        de nome a página apagada e a outra, parecida, criada no lugar: essa só vira sugestão."""
        steps, unsure, parts = [], [], iter(output.split("\0"))
        for part in parts:
            part = part.strip("\n")
            if part.startswith("\1"):
                commit, _, part = part[1:].partition("\n")
                steps.append(dict(commit=commit, foi={}, veio=set(), parecida={}, _antes={}, _depois={}))
                part = part.strip("\n")
            if not part.startswith(":"):
                continue
            _, _, old_text, new_text, kind = part.split(" ")
            step, old = steps[-1], next(parts)
            new = next(parts) if kind[0] == "R" else old
            if kind[0] != "A":
                step["_antes"][old] = old_text
            if kind[0] != "D":
                step["_depois"][new] = new_text
            if kind[0] == "A":
                step["veio"].add(new)
            elif kind[0] == "D":
                step["foi"][old] = None
            elif kind == "R100":
                step["foi"][old] = new
            elif kind[0] == "R":
                unsure.append((step, old, new, int(kind[1:])))
        texts = self._texts({text for step, old, new, _ in unsure if new.lower().endswith(".md")
                             for text in (step["_antes"][old], step["_depois"][new])}, env)
        for step, old, new, score in unsure:
            before, after = (texts.get(text) for text in (step["_antes"][old], step["_depois"][new]))
            marks = [re.findall(r"^> %s\d+ · .*" % CARD, text or "", re.M) for text in (before, after)]
            # A marca do card também identifica a página que mudou de lugar e de texto ao mesmo tempo.
            if before is not None and after is not None and (shape(before) == shape(after) or marks[0] and marks[0] == marks[1]):
                step["foi"][old] = new
            else:
                step["foi"][old] = None
                step["veio"].add(new)
                if score >= 50:
                    step["parecida"][old] = new
        for step in steps:  # A vira B, e B vira C: para o Git, B só foi alterada
            before = step.pop("_antes")
            for old, text in before.items():
                same = [new for new, other in step["_depois"].items() if other == text and new != old]
                taken = old not in step["_depois"] or step["_depois"][old] in [other for name, other in before.items() if name != old]
                if taken and step["foi"].get(old) is None and len(same) == 1:
                    step["foi"][old] = same[0]
                    step["veio"].discard(same[0])
            del step["_depois"]
        return steps

    def _texts(self, names, env=None):
        """{objeto do Git: texto}, numa chamada só."""
        found, start, names = {}, 0, sorted(names)
        output = subprocess.run(["git", "cat-file", "--batch"], input="\n".join(names).encode(), cwd=self.root, capture_output=True,
                                env=env).stdout if names else b""
        for name in names:
            end = output.index(b"\n", start)
            size = output[start:end].split()[2:]
            if size:
                found[name] = output[end + 1:end + 1 + int(size[0])].decode("utf-8", "replace")
                end += int(size[0]) + 1
            start = end + 1
        return found

    def _pending(self):
        """O que mudou de lugar desde o último commit, mesmo sem `git add`.

        O índice e os objetos do cálculo ficam numa pasta temporária: conferir não escreve nada no repositório."""
        command = ("diff", "--cached", *RAW, "HEAD")
        if not self.committed:
            return self._steps("\1")[0]
        if self.staged:
            return self._steps("\1\0" + git(self.root, *command))[0]
        if not self.committed - self.files and git(self.root, "diff", "--name-only", "-z", "HEAD").count("\0") < 2:
            return self._steps("\1")[0]  # nada sumiu, e uma página só não troca de nome com outra
        with tempfile.TemporaryDirectory() as folder:
            objects = (self.root / git(self.root, "rev-parse", "--git-path", "objects").strip()).resolve()
            (Path(folder) / "objects").mkdir()
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(folder) / "index"), GIT_OBJECT_DIRECTORY=str(Path(folder) / "objects"),
                       GIT_ALTERNATE_OBJECT_DIRECTORIES=str(objects))
            git(self.root, "read-tree", "HEAD", env=env)
            git(self.root, "add", "-A", env=env)
            return self._steps("\1\0" + git(self.root, *command, env=env), env)[0]

    def _gone(self, name):
        """Posição da última mudança que tirou este nome do lugar."""
        return next((number for number, step in enumerate(self.history) if name in step["foi"]), None)

    def _walk(self, name, number):
        """Onde está agora a página que tinha este nome antes da mudança `number`; None se foi apagada."""
        for step in reversed(self.history[:number + 1]):
            name = step["foi"].get(name, name)
        return name

    def follow(self, name):
        number = None if name in self.places else self._gone(name)
        found = name if number is None else self._walk(name, number)
        return found if found in self.places else name

    def former(self, page):
        """[(lugar, mudança que a tirou de lá)] onde a página já esteve, sem confundir com outra que teve o mesmo nome."""
        found = []
        for number, step in enumerate(self.history):
            old = next((old for old, new in step["foi"].items() if new == page), None)
            if old:
                found.append((old, number))
                page = old
            elif page in step["veio"]:
                break
        return found

    def _links_at(self, ref, page):
        """[(texto, endereço, destino)] de uma versão da página."""
        if (ref, page) not in self.versions:
            self.versions[ref, page] = [(label, href, resolve(page, address[0])) for _, _, label, href in
                                        links(git(self.root, "show", "%s:%s" % (ref, page), check=False)) if (address := local(href))]
        return self.versions[ref, page]

    def _successors(self, page, path, label, former):
        """(destinos provados, prováveis) de um link quebrado. Prova: antes da mudança, este link abria a página que mudou."""
        sure, maybe = set(), set()
        for place, moment in [(page, None), *former]:
            name = resolve(place, path)
            for number in {moment, self._gone(name)} - {None}:
                right = self._walk(name, number)
                at = next((old for old, step in reversed(former) if step <= number), page)
                if right not in self.places:
                    maybe |= {step["parecida"][name] for step in self.history if name in step["parecida"]} & self.places
                elif not number or any((text, target) == (label, name) for text, _, target in self._links_at(self.history[number]["commit"] + "^", at)):
                    sure.add(right)
                else:
                    maybe.add(right)
        return sure, maybe

    def _before(self, page):
        """({(texto, endereço): destino}, se o texto é o mesmo) do último commit, quando a página mudou de lugar depois dele."""
        old = next((old for old, new in self.pending["foi"].items() if new == page), None)
        if not old:
            return {}, False
        tree = self.committed | {parent.as_posix() for name in self.committed for parent in Path(name).parents}
        found = {(label, href): target for label, href, target in self._links_at("HEAD", old) if local(href)[0] and target in tree}
        clean = lambda text: text.replace("\r\n", "\n").encode("utf-8", "replace")
        return found, clean(git(self.root, "show", "HEAD:" + old)) == clean(self.pages[page])

    def check_links(self):
        """(correções, problemas). A correção só existe quando o Git mostra para onde o arquivo foi."""
        fixes, problems, known = [], [], {}
        for page, text in self.pages.items():
            (before, untouched), former = self._before(page), None
            for start, end, label, href in links(text):
                address = local(href)
                if not address:
                    continue
                path, anchor = address
                target, item = resolve(page, path), dict(pagina=page, linha=line_of(text, start), link=href)
                right = before.get((label, href))  # `../README.md` pode abrir outro README depois da mudança de pasta
                right = self.pending["foi"].get(right, right)
                if right in self.places and right != target:
                    # Texto alterado depois da mudança: o link pode já ter sido escrito para a pasta nova.
                    if target in self.places and (not untouched or len({old for name, old in before if name == label}) > 1):
                        problems.append(dict(item, tipo="link", detalhe="a página mudou de pasta, e o link pode ser para " + right))
                        continue
                elif target in self.places:
                    right = None
                    owner = self.pending["foi"].get(target)
                    if owner and not before and (label, href) in [link[:2] for link in self._links_at("HEAD", page)]:
                        problems.append(dict(item, tipo="link", detalhe="outra página ficou com este nome; a antiga está em " + owner))
                        continue
                else:
                    # Link que já estava quebrado em página fora do commit não pode atrasar todo commit: fica para o `conferir`.
                    self.recent = self.staged and page not in self.entering
                    former = self.former(page) if former is None else former
                    found, maybe = self._successors(page, path, label, former)
                    if len(found) != 1:
                        same = [name for name in self.files if name.rpartition("/")[2] == target.rpartition("/")[2] != INDEX]
                        problems.append(dict(item, tipo="link", detalhe="o arquivo não existe" + (
                            "; pode ser " + " ou ".join(sorted(found | maybe)) if found | maybe else
                            "; há um com o mesmo nome em " + same[0] if len(same) == 1 else "")))
                        continue
                    right = found.pop()
                if right:
                    new = relpath(right, dirname(page) or ".") + ("/" if path.endswith("/") else "")
                    new = quoted(new) + href[len(href.partition("#")[0]):]
                    fixes.append(dict(item, para=new, _onde=(start, end), _texto=label))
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

    @staticmethod
    def _entry(text, item):
        """O índice com a página; None quando a linha cairia num trecho de código sem fim, que a repetiria a cada vez."""
        end = "\r\n" if "\r\n" in text else "\n"
        path = quoted(relpath(item["pagina"], dirname(item["indice"]) or "."))
        listed = lambda: path in [href for _, _, _, href in links(text)]
        if listed():  # outro chat pôs antes
            return text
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
        return text if listed() else None

    @staticmethod
    def _again(before, now, fixes, listed):
        """As mesmas correções no texto que outro chat gravou no meio; None quando não cabem com segurança."""
        wanted = {}
        for item in fixes:
            wanted.setdefault((item["_texto"], item["link"]), []).append(item["para"])
        old, new = links(before), links(now)
        for key, target in wanted.items():
            if len(set(target)) > 1 or {sum(link[2:] == key for link in found) for found in (old, new)} != {len(target)}:
                return None
        for start, end, *key in reversed(new):
            if tuple(key) in wanted:
                now = now[:start] + wanted[tuple(key)][0] + now[end:]
        for item in listed:
            now = now and Docs._entry(now, item)
        return now

    def _save(self, page, change):
        """Aplica `change` ao texto de agora. False: a mudança não coube, ou a página sumiu ou está em uso."""
        try:
            for _ in range(3):
                now = self.read(page)
                text = change(now)
                if text is None:
                    return False
                if self.write(page, text, expected=now):
                    return True
        except OSError:
            pass
        return False

    def correct(self, skip=()):
        """Corrige links e índice; devolve o que corrigiu. `skip`: páginas que não podem ser tocadas agora.

        `adiados` são as páginas que mudaram no meio, ou estavam em uso, e ficaram como estavam."""
        before, changed = dict(self.pages), {}
        fixes = [item for item in self.check_links()[0] if item["pagina"] not in skip]
        for item in sorted(fixes, key=lambda item: item["_onde"], reverse=True):
            start, end = item["_onde"]
            text = changed.get(item["pagina"], self.pages[item["pagina"]])
            changed[item["pagina"]] = text[:start] + item["para"] + text[end:]
        self.pages.update(changed)  # o índice é conferido já com os links certos
        listed = []
        for item in self.check_index()[0]:
            text = None if item["indice"] in skip else self._entry(self.pages[item["indice"]], item)
            if text is not None:
                changed[item["indice"]] = self.pages[item["indice"]] = text
                listed.append(item)
        late = []
        for name, text in sorted(changed.items()):
            own = [item for item in fixes if item["pagina"] == name], [item for item in listed if item["indice"] == name]
            # No commit, o que chegou no meio não pode entrar junto: a página fica para depois.
            if not self._save(name, lambda now: text if now == before[name] else None if self.staged else self._again(before[name], now, *own)):
                late.append(name)
                self.pages[name] = before[name]
                self.fresh(name)
        return dict(links=public(item for item in fixes if item["pagina"] not in late),
                    indice=[item for item in listed if item["indice"] not in late],
                    arquivos=sorted(set(changed) - set(late)), adiados=late)


def public(items):
    return [{key: value for key, value in item.items() if not key.startswith("_")} for item in items]


def check(root, correct=False):
    root = git(root, "rev-parse", "--show-toplevel").strip()
    docs = Docs(root)
    done = docs.correct() if correct else None
    fixes, problems = docs.check_links()
    missing, no_index = docs.check_index()
    problems += [dict(pagina=name, tipo="gravação", detalhe="a página mudou ou está em uso e não foi gravada; rode de novo")
                 for name in (done or {}).get("adiados", ())]
    return dict(paginas=len(docs.pages), corrigido=done, a_corrigir=dict(links=public(fixes), indice=missing),
                para_ver=problems + no_index, repetidos=docs.repeated())


def before_commit(root):
    """Corrige e inclui no commit em andamento. Página com alteração fora do commit fica como está."""
    lock = Path(root) / (git(root, "rev-parse", "--git-path", "index").strip() + ".lock")
    for wait in (0.2, 0.5, 1):
        if not lock.exists():
            break
        time.sleep(wait)
    else:  # sem o índice, a correção ficaria na pasta e fora do commit
        raise ValueError("o índice do Git está ocupado; nada foi corrigido neste commit. Rode yabook_docs.py conferir --corrigir")
    docs = Docs(root, staged=True)
    dirty = set(git(root, "diff", "--name-only", "-z").split("\0"))
    if Path(os.environ.get("GIT_INDEX_FILE", "")).name.startswith("next-index"):
        dirty = set(docs.pages)  # `git commit arquivo` usa um índice à parte: incluir outra página aqui o desencontra
    done = docs.correct(skip=dirty)
    if done["arquivos"]:
        try:
            git(root, "add", "--", *done["arquivos"])
        except ValueError as error:
            raise ValueError("páginas corrigidas na pasta, mas fora deste commit: %s. %s" % (", ".join(done["arquivos"]), error)) from None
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
        from tasks_runtime import init as task_init
        config = task_init.default_config()
        store, cfg = yabook_tasks.open_store(config)
    except (OSError, ValueError, ImportError):
        return None
    from tasks_runtime import doc_links
    from tasks_runtime.commands import Tasks
    from tasks_runtime.sync_worker import schedule
    result = doc_links.check(Tasks(store, cfg), root, correct)
    if result["gravado"]:
        schedule(yabook_tasks.machine_config(config), config)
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
            if fixes:
                print("Docs: %d link(s) para corrigir fora deste commit; rode yabook_docs.py conferir --corrigir" % len(fixes), file=sys.stderr)
            if problems:
                print("Docs: %d link(s) para ver; rode yabook_docs.py conferir" % len(problems), file=sys.stderr)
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
