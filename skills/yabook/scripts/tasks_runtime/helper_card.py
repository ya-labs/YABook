"""Card em que o ajudante trabalhou em cada turno, decidido no fim dele (#1273). O card ativo do chat não conta como prova.

Turno: do pedido recebido até a parada. Recado que chega no meio e aviso de tarefa em segundo plano não abrem outro.
Ordem: PR que ele criou no turno; no primeiro, issue, PR ou card no título; os mesmos no começo do pedido do turno. Dois cards
no mesmo passo dão `ambiguo`, sem descer. O sinal que não chega a card conhecido não vale nada e o passo seguinte é olhado:
o número pode ser de outro repositório ou de PR sem card, e o título ainda pode dizer o card com todas as letras. Turno
retomado sem sinal nenhum herda o card do anterior, com a origem `turno_anterior`, que erra mais e fica fora do gasto do card.

Do PR e da issue ao card, só pelo que os cards já guardam nesta máquina: `issue:` e as linhas "PR aberto" e "Integrado no
PR" do registro. Sem rede. O texto da conversa só passa pela memória; daqui saem ids e números.
"""
import functools
import os
import re
from pathlib import Path

from repo_identity import identity

REQUEST = 300  # caracteres do pedido que contam
STEPS = ("pr_criado", "titulo", "pedido")
INHERITED = "turno_anterior"
AMBIGUOUS, NOTHING = "ambiguo", "nenhum"
SHELLS = ("Bash", "PowerShell")

_URL = re.compile(r"https?://([\w.-]+)(?::\d+)?/(?:[\w.-]+/)*?([\w.-]+/[\w.-]+)/(?:pulls?|issues)/([1-9]\d*)(?!\d|\.\.|…)", re.I)
_REPO = re.compile(r"(?<![\w./@-])([\w.-]+/[\w.-]+)#([1-9]\d*)\b")
_MORE = r"(?:\s*(?:,|/|\be\b|\band\b)\s*[#@]?\d{2,}\b)*"  # "PRs 10, 11 e 12"
# Um algarismo só costuma ser ordem ("PR 1 e PR 2", "#1"): aí vale o endereço ou `dono/repo#n`.
_NUMBER = re.compile(r"(?<![\w&/#])#(\d{2,})\b|\b(?:PR|issue|pull request)\s+#?(\d{2,})\b|\b((?:PRs|issues|pull requests)\s+#?\d{2,}\b%s)" % _MORE, re.I)
_CARD = re.compile(r"(?<![\w@/.-])@(\d+)(?![\w-]|\.\d)|\bcard\s+@?(\d+)\b(?!\s+(?:de|of)\s+\d)|\b(cards\s+@?\d+\b%s)" % _MORE, re.I)
_LOOSE = re.compile(r"(?<![\w.,:/-])\d{3,6}(?![\w.,:/]*\d|[%\w])")
_REMINDER = re.compile(r"<system-reminder[^>]*>.*?</system-reminder>", re.S)
_ENVELOPE = re.compile(r"\s*(?:The coordinator|Another Claude session) sent a message while you were working:\s*(?:<agent-message[^>]*>\s*)?")
_TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)", re.A)
_SHA = re.compile(r"(?<![\w-])[0-9a-f]{40}(?![\w-])")

# Aspas e heredoc são texto (corpo do PR, mensagem), não comando; o `$(...)` entre aspas duplas roda.
_HERE = re.compile(r"@(['\"])[ \t]*\r?\n.*?\n\1@", re.S)
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([\w-]+)\1([^\n]*)\n(?:.*?\n)??[ \t]*\2(?![\w-])", re.S)
_QUOTED = re.compile(r"'([^']*)'|\"((?:\\.|[^\"\\])*)\"", re.S)
_LEAD = r"\s*(?:\$?\w+\s?=\s?(?=\S)(?:[^\s$(]\S*\s+)?)*(?:(?:rtk|proxy|sudo|env|time|command|timeout\s+\S+)\s+)*"
_CREATE = re.compile(r"(?:^|[;&|(\n{`]|\b(?:then|else|do)\s)" + _LEAD + r"gh(?:\.exe)?(?:\s+(?:-R|--repo)[\s=]\S+)?\s+pr\s+(?:create|new)\b((?:[^;&|\n]|>&|&>)*)((?:\|(?!\|)(?:[^;&|\n]|>&)*)*)")
_NOT_REAL = re.compile(r"\s(?:--dry-run|--web|-w|--help|-h)\b")
_CUTS = re.compile(r"\bhead\s+-c|\bcut\s+-[cb]")  # o número pode sair pela metade
_FAILED = re.compile(r"a pull request for branch .*already exists|pull request create failed", re.I)
_SPLIT = re.compile(r"(&&|\|\||\$\(|[;|\n(){}`]|(?<![>&])&(?![>&]))")
_IS_CREATE = re.compile(r"(%s)gh(?:\.exe)?(?:\s+(?:-R|--repo)[\s=]\S+)?\s+pr\s+(?:create|new)\b(.*)" % _LEAD, re.S)
_ARGUMENT = re.compile(r"(\bpr\s+(?:create|new)\b[^;&|\n()]*)\$\([^()]*\)")  # `--body "$(cat x)"`: vai para o PR, não para a saída
_STDERR = re.compile(r"2>(?!&1)|&>")
_GROUPED = re.compile(r"(?:[)}]|\b(?:done|fi))\s*(?:\d?>|&>|\|(?!\|))|\bexec\s+2>")  # grupo com a saída desviada
_TROUBLE = re.compile(r"^\s*(?:aborted|fatal|error|failed|unknown|could not|must |no |none |graphql|http |x |gh(?:\.exe)?:|title|a pull request"
                      r"|to get started|you must|accepts |flag |(?:\S*/)?(?:bash|sh|zsh)(?:\.exe)?: |.*(?:not found|not recognized|create failed|no commits between|gh auth login))", re.I | re.M)
_MASKS = re.compile(r"\|\||[(){}`]|(?:^|[;\n])\s*(?:if|for|while|until|case|function)\b")  # não se sabe se ela deu certo
_STDOUT = re.compile(r"(?:^|[^2&>])>(?!&)|&>")
# Comandos que não escrevem endereço de PR alheio. Qualquer outro pode, e aí a criação precisa ter dado certo.
_QUIET = re.compile(r"""\s*(?:(?:then|else|do)\b\s*)?(?:$|-|\$\w+\s*$|(?:export\s+)?\$?\w+\s?=\S*\s*$|
    (?:cd|pushd|popd|echo|printf|true|false|exit|sleep|set|export|unset|test|mkdir|rm|mv|cp|touch|ls|date|seq|mktemp|cygpath|fi|done|Set-Location|Write-Output|
       Write-Host|Start-Sleep|Remove-Item)(?![\w-])|\[\s|cat\s*$|cat\b[^<>]*(?<!2)>(?!&)|
    git\s+(?:-[Cc]\s+\S+\s+)*(?:add|commit|push|status|switch|checkout|fetch|branch|rev-parse|rev-list|ls-remote|worktree|config)\b|
    gh(?:\.exe)?\s+pr\s+(?:checks|merge)\b)""", re.X)
_FILTER = re.compile(r"\s*(?:(?:tail|head|cat|tee|Out-String|Select-Object)(?:\s+(?:-\S+|\d+))*|tee\s+(?:-a\s+)?\S+|grep(?:\s+-[oEiPvm\d]+)*\s+\S+)\s*(?:2>\S+\s*)*$")
_DELIVER = re.compile(r"\bpy(?:thon[\d.]*)?(?:\.exe)?\s+(?:-\S+\s+)*\S*yabook_entregar\.py\b")
_DELIVERED = re.compile(r"^PR aberto em \S+: (https?://\S+)\s*$", re.M)  # o `gh pr create` dele roda por dentro


def _unquoted(match):
    text = match[1] if match[1] is not None else match[2]
    if re.fullmatch(r"[^\s;&|()]*", text):
        return text
    return "".join(re.findall(r"\$\(.*\)", text, re.S)) if match[2] is not None else ""


def _executed(command):
    text = _HEREDOC.sub(lambda match: match[3] + "\n", _HERE.sub("", command))
    return re.sub(r"[\\`]\r?\n", " ", _QUOTED.sub(_unquoted, text))


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict)) if isinstance(content, list) else ""


def _proves(run, output, error):
    """O endereço que saiu só pode ser do PR criado? Sim quando nenhum outro comando escreveria um, quando a criação deu certo à
    vista (o endereço dela está na saída, e o de outro PR seria o segundo) ou quando a falha dela apareceria e não apareceu."""
    pieces = _SPLIT.split(re.sub(r"\$\{[^}]*\}", "$v", run))
    steps = list(zip(["", *pieces[1::2]], pieces[::2]))  # (o que liga ao comando anterior, comando)
    makes = [index for index, (_, text) in enumerate(steps) if _IS_CREATE.match(text)]
    others = [index for index, (before, text) in enumerate(steps) if index not in makes
              and not _QUIET.match(text) and not (before == "|" and _FILTER.match(text))]
    if not others:
        return True
    if len(makes) != 1 or _GROUPED.search(run):
        return False
    [at] = makes
    lead, args = _IS_CREATE.match(steps[at][1]).groups()
    after = [before for before, _ in steps[at + 1:]]
    chain = after[:next((index for index, before in enumerate(after) if before not in ("&&", "|")), len(after))]
    if (steps[at][0] in ("$(", "(", "{", "`") or after[:1] and after[0] in ("|", ")", "}", "`", "&") or _STDOUT.search(args)
            or re.match(r"\s*\$\w+\s?=", lead) or after[len(chain):len(chain) + 1] == ["||"]):
        return False  # a saída dela foi desviada, ou outro comando roda quando ela falha
    if not _MASKS.search(run):
        if min(others) > at and len(chain) >= max(others) - at:  # o outro só roda se ela deu certo
            return True
        if not error and not any(text.strip() for _, text in steps[at + len(chain) + 1:]):  # tudo terminou sem erro, e ela era a última
            return True
    return not error and not _STDERR.search(args) and not _TROUBLE.search(output) and any(_URL.fullmatch(line.strip()) for line in output.splitlines())


def created(command, output, error=False):
    """Endereços dos PRs que este comando criou, pelo que ele devolveu; [] sem certeza.

    `error` sozinho não nega: em `gh pr create; gh pr checks` a falha é do segundo, e o endereço prova o primeiro."""
    if not re.search(r"\bpr\s+(?:create|new)\b|yabook_entregar", command):
        return []
    run = _executed(command)
    while (shorter := _ARGUMENT.sub(r"\1", run)) != run:
        run = shorter
    if _DELIVER.search(run):
        return list(dict.fromkeys(url for url in _DELIVERED.findall(output) if _URL.fullmatch(url)))
    calls = [(args, after) for args, after in _CREATE.findall(run) if not _NOT_REAL.search(args)]
    if not calls or _FAILED.search(output) or any(_CUTS.search(after) for _, after in calls):
        return []
    if not _proves(run, output, error):
        return []  # a criação pode ter falhado sem aparecer, e o endereço ser do outro comando
    # Quem cria não sabe o número antes: o que já está no comando é de outro PR.
    found = {match[0]: match[3] for match in _URL.finditer(output) if re.search(r"/pulls?/\d+$", match[0])}
    urls = [url for url, number in found.items() if not re.search(r"(?<!\d)%s(?!\d)" % number, command)]
    return urls if len(urls) == len(found) <= len(calls) else []


class Turns:
    """Os turnos do ajudante, colhidos enquanto `modelo_sombra` lê a gravação: nada é lido duas vezes."""

    def __init__(self, ending):
        self.folder, self.all, self._ending = None, [], ending  # `ending`: como o turno terminou, por essa linha, ou None
        self._running, self._ended, self._at = {}, None, None  # `_ended`: (como terminou,) depois da parada, ou None
        self._calling, self._last, self._cut = None, None, None  # respostas: a que chamou ferramenta, a última e a que um pedido cortou
        self._open(None)

    def _open(self, began):
        self.all.append(dict(turno=len(self.all) + 1, comeco=began, fim=None, como_terminou=None, pedido=None, prs=[]))

    def wants(self, line):
        """A linha da pessoa ou da ferramenta precisa ser aberta? O resultado comum de ferramenta, a maioria, não."""
        return '"tool_result"' not in line or any(key in line for key in self._running)

    def skipped(self):
        """Resultado comum de ferramenta: o ajudante continua trabalhando."""
        self._ended = None

    def feed(self, item):
        hour = _hour(item.get("timestamp"))
        content = item["message"].get("content") if isinstance(item.get("message"), dict) else None
        parts = [part for part in content if isinstance(part, dict)] if isinstance(content, list) else []
        if item.get("type") == "assistant":
            self._spoke(item["message"] if isinstance(item.get("message"), dict) else {}, parts, item)
        elif item.get("type") != "user":
            return
        elif any(part.get("type") == "tool_result" for part in parts):
            self._answered(parts)
            self._stop(self._ending(item, False))
        elif self.all[0]["pedido"] is None:
            self.folder, self.all[0]["comeco"] = item.get("cwd"), hour
            self.all[0]["pedido"] = _request(content)
        elif stopped := self._ending(item, False):
            self._stop(stopped)
        elif self._ended and _asks(item):
            self.all[-1].update(fim=self._at, como_terminou=self._ended[0])
            self._open(hour)
            self._cut = self._last if self._ended[0] is None else None
            self.all[-1]["pedido"], self._ended = _request(content), None
        self._at = hour or self._at

    def _stop(self, how):
        self._ended = (how,) if how else None

    def _spoke(self, message, parts, item):
        """Resposta do ajudante. A que não chamou ferramenta encerra o turno mesmo sem `end_turn` (cortada, recusada ou sem o
        motivo gravado). Se ela continua depois do pedido, ele era um recado no meio, e o turno aberto é desfeito."""
        self._called(parts)
        self._last = message.get("id")
        if self._cut and self._cut == self._last:
            self.all.pop()
            self.all[-1].update(fim=None, como_terminou=None)
        self._cut = None
        if any(part.get("type") == "tool_use" for part in parts):
            self._calling = self._last
        self._stop(self._ending(item, True))
        thinking = parts and all(part.get("type") in ("thinking", "redacted_thinking") for part in parts)
        if not self._ended and message.get("stop_reason") not in ("tool_use", "pause_turn") and not (
                any(part.get("type") == "tool_use" for part in parts) or self._last and self._calling == self._last
                or thinking and not message.get("stop_reason")):
            self._ended = (None,)

    def _called(self, parts):
        for part in parts:
            if part.get("type") != "tool_use" or not part.get("id"):
                continue
            if part.get("name") == "SubagentHandback":  # a resposta dela diz se o turno acabou mesmo
                self._running[part["id"]] = None
            elif part.get("name") in SHELLS:
                command = part["input"].get("command") if isinstance(part.get("input"), dict) else None
                if isinstance(command, str) and re.search(r"\bpr\s+(?:create|new)\b|yabook_entregar", command):
                    self._running[part["id"]] = command

    def _answered(self, parts):
        pulls = self.all[-1]["prs"]
        for part in parts:
            command = self._running.pop(part.get("tool_use_id"), None) if part.get("type") == "tool_result" else None
            if command:
                found = created(command, _text(part.get("content")), bool(part.get("is_error")))
                pulls += [url for url in found if url not in pulls]


def _hour(value):
    """A hora da gravação no formato que o `fromisoformat` do Python 3.10 aceita: sem "Z" e com 6 dígitos na fração."""
    found = _TIME.fullmatch(value) if isinstance(value, str) else None
    if not found:
        return None
    moment, fraction, zone = found.groups()
    return moment + (".%s" % fraction[:6].ljust(6, "0") if fraction else "") + ("+00:00" if zone == "Z" else zone)


def _request(content):
    return _ENVELOPE.sub("", _REMINDER.sub("", _text(content)), count=1).strip()


def _asks(item):
    """Pedido de quem abriu, de outra conversa ou da pessoa. Aviso do aplicativo e resumo da compactação não são."""
    origin = item["origin"].get("kind") if isinstance(item.get("origin"), dict) else item.get("origin")
    return origin in ("coordinator", "peer", "human") or not origin and not item.get("isMeta") and not item.get("isCompactSummary")


def commit(request):
    """O commit do pedido, só quando ele traz um único SHA completo."""
    found = set(_SHA.findall(request or ""))
    return found.pop() if len(found) == 1 else None


def _whole(text, limit):
    """O começo do texto, sem o número ou a palavra que o corte deixou pela metade."""
    text = text or ""
    return re.sub(r"\w+$", "", text[:limit]) if re.match(r"\w", text[limit:]) else text[:limit]


def _place(host, repo):
    return identity(repo) if host.lower() in ("github.com", "www.github.com") else (host + "/" + repo).lower()


def _keys(text):
    """[(repositório, número)] dos endereços e dos `dono/repo#n`."""
    return ([(_place(match[1], match[2]), int(match[3])) for match in _URL.finditer(text)]
            + [(identity(repo), int(number)) for repo, number in _REPO.findall(_URL.sub(" ", text))])


def cited(text, place):
    """(issues e PRs, números de card) citados. `#n` é do repositório da conversa; sem ele, não vale."""
    refs, rest = set(_keys(text)), _URL.sub(" ", text)
    if place:
        refs |= {(place, int(number)) for groups in _NUMBER.findall(rest) for part in groups for number in re.findall(r"\d+", part)}
    return refs, {int(number) for groups in _CARD.findall(rest) for part in groups for number in re.findall(r"\d+", part)}


@functools.lru_cache(maxsize=None)
def place_of(folder):
    """Repositório da pasta, pelo `origin` gravado no `.git` dela ou de uma pasta acima: a worktree já apagada vale pela que a
    continha. Lê os arquivos em vez de abrir o Git, que custaria mais que o resto da decisão."""
    for path in (Path(folder), *Path(folder).parents) if folder else ():
        git = path / ".git"
        try:
            if git.is_file():  # worktree: a configuração é a do repositório principal
                git = path / git.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
                if (git / "commondir").is_file():
                    git = git / (git / "commondir").read_text(encoding="utf-8").strip()
            elif not git.is_dir():
                continue
            text = (git / "config").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        section = re.search(r'^\[remote "origin"\]((?:\n(?!\[).*)*)', text, re.M)
        url = section and re.search(r"^\s*url\s*=\s*(.+?)\s*$", section[1], re.M)
        found = url and re.search(r"^(?:\w+://)?(?:[^@/\s]+@)?([\w.-]+)(?::\d+/|[:/])(?:[\w.-]+/)*?([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url[1])
        return _place(found[1], found[2]) if found else None
    return None


_VALUE = re.compile(r"\w+:[ \t]*(.*(?:\n[ \t]*- .*)*)")
_NOTE = re.compile(r"^- \d{4}-\d\d-\d\d \d\d:\d\d — (?:PR aberto: |Integrado no PR )(?:(https?://\S+?)|#?(\d+))\.?[ \t]*$", re.M)


def _field(head, name):
    """Um campo do cabeçalho do card. Procurar o texto antes da regra é o que deixa a leitura de todos barata."""
    at = head.find("\n%s:" % name)
    return _VALUE.match(head, at + 1)[1].strip("\"' ") if at >= 0 else ""


def _card(path):
    with open(path, "rb", buffering=0) as stream:
        head, _, body = stream.read().decode("utf-8", "replace").replace("\r\n", "\n").partition("\n---")
    return head, body


def links(store):
    """(cards de cada issue ou PR, cards de cada número). Lê o texto dos cards, sem montar as tarefas."""
    refs, numbers = {}, {}
    with os.scandir(store.root / "tarefas") as entries:
        paths = [entry.path for entry in entries if entry.name.endswith(".md")]
    for path in paths:
        try:
            head, body = _card(path)
        except OSError:
            continue
        if _field(head, "tipo") == "pergunta":
            continue
        task, number = os.path.basename(path)[:-3], _field(head, "numero")
        issues, notes = _keys(_field(head, "issue")), _NOTE.findall(body) if "PR " in body else ()
        opened = [key for url, _ in notes for key in _keys(url)]
        places = {place for place, _ in issues + opened}
        # "Integrado no PR #n" não diz o repositório: vale o do card, quando ele só tem um
        merged = [(place, int(number)) for _, number in notes if number for place in places if len(places) == 1]
        for key in issues + opened + merged:
            refs.setdefault(key, set()).add(task)
        if number.isdecimal():
            numbers.setdefault(int(number), set()).add(task)
    return refs, numbers


def _size(store, task):
    try:
        size = _field(_card(store.root / "tarefas" / (task + ".md"))[0], "size")
    except OSError:
        return None
    return int(size) if size.isdecimal() else None


def decide(store, signals, known=None):
    """{tarefa, origem_card, size} do turno. `signals`: prs, titulo (só no primeiro turno), pedido, pasta e anterior, o card do
    turno anterior; `known` devolve `links(store)`, para ler os cards uma vez só."""
    title, request, before = signals.get("titulo") or "", signals.get("pedido") or "", signals.get("anterior")
    bare = any(_NUMBER.search(_URL.sub(" ", text)) for text in (title, request))
    place = place_of(signals.get("pasta")) if bare or before else None
    made = {key for url in signals.get("prs") or () for key in _keys(url)}
    whole = cited(request, place) if before else (set(), set())  # o pedido inteiro só pesa na herança
    numbered = {int(number) for number in _LOOSE.findall(request)} if before else ()
    steps = [(made, set()), cited(title, place), cited(_whole(request, REQUEST), place)]
    by_ref, by_number = (known or functools.partial(links, store))() if numbered or any(whole) or any(map(any, steps)) else ({}, {})
    for origin, (refs, numbers) in zip(STEPS, steps):
        found = set().union(*(by_ref.get(key, ()) for key in refs), *(by_number.get(number, ()) for number in numbers))
        # criou também um PR de card que não se sabe qual é: o gasto não é todo do conhecido
        if len(found) > 1 or found and origin == STEPS[0] and refs - by_ref.keys():
            return dict(tarefa=None, origem_card=AMBIGUOUS, size=None)
        if found:
            [task] = found
            return dict(tarefa=task, origem_card=origin, size=_size(store, task))
    # O pedido inteiro, e não só o começo: o que não é do card anterior pode ser de outro trabalho. O número solto ("o 1218
    # entrou", `1218-branch`) não liga a card nenhum, mas basta ser de outro para não herdar.
    same = [by_ref.get(key) == {before} for key in whole[0]] + [by_number.get(number) == {before} for number in whole[1]]
    loose = [by_ref.get((place, number), set()) | by_number.get(number, set()) for number in numbered]
    same += [not cards or before in cards for cards in loose]
    if before and not made and all(same):
        return dict(tarefa=before, origem_card=INHERITED, size=_size(store, before))
    return dict(tarefa=None, origem_card=NOTHING, size=None)


def names(urls):
    """`dono/repo#n` de cada PR; fora do GitHub, com o servidor na frente."""
    found = [_URL.fullmatch(url) for url in urls or ()]
    return ["%s%s#%s" % ("" if match[1].lower() == "github.com" else match[1] + "/", match[2], match[3]) for match in found if match]
