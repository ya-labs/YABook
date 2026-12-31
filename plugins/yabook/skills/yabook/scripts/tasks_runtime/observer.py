"""Observador (#941): separa, sem IA, os trechos de conversas do YABook que merecem análise.

Cada trecho traz o que foi dito e o estado real na hora em que foi dito, pelo GitHub, pelo histórico do
quadro e pela memória. Assim qualquer modelo analisa sem abrir a conversa. Nada é gravado aqui.
"""
import datetime
import hashlib
import json
import re
import time
from pathlib import Path

import friction
from repo_identity import ADDRESSES

from . import conversations, events, fmt, remote, rounds
from .observer_read import CARD, HOME, MEMORY, REPO_REF, Memory, Scope, first_folder, read

DAYS = 8  # uma semana mais um dia de folga entre rodadas
TOLERANCE = datetime.timedelta(minutes=2)  # folga entre a fala e a mudança que ela descreve
JUST_OPENED = datetime.timedelta(hours=1)  # "PR #n aberto" logo depois de abrir conta a ação, não o estado
TEXT = 600
PERSON = 400
# Ordem de importância: o que o estado real desmente vem primeiro.
LIMITS = dict(afirmacao=24, memoria=6, erro_ferramenta=6, correcao=8, pedido_repetido=4)
ERROR_MIN = 3  # abaixo disso, erro de ferramenta é tentativa comum
ERROR_HEADER = re.compile(r"(?i)\s*(?:(?:process )?exit(?:ed with)? code:? \d+|script (?:failed|error:)|wall time.*|output:)\s*$")
SKILL_CALL = re.compile(r"yabook_\w+\.py")
BATCH_FAILED = re.compile(r"^actions\[\d+\] \([^)\n]*\) failed: ", re.M)  # antes dela vêm as ações do lote que deram certo
REFUSED = re.compile(r"\s*(?:The user doesn't want to (?:proceed with this tool use|take this action right now)|\[Request interrupted by user)")

FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
ISSUE = re.compile(r"(?<![\w&/])#(\d{1,5})\b")
SENTENCE = re.compile(r"(?<=[.!?;:])\s+|\n+")
CLAUSE = re.compile(r"[,;]\s|\s(?:e|mas|com|porque|pois|enquanto|até|para|→|—|–)\s")
# Plano, condição, pergunta e relato do passado não afirmam o estado atual.
UNSURE = re.compile(r"\?|\b(?:se|quando|caso|após|depois|antes|assim que|vai|vou|vão|deve|devem|precisa|posso|"
                    r"pode|podem|será|serão|ficará|faltam?|não|nem|sem|nunca|tinham?|estavam?|era|eram|ontem|"
                    r"proposta|sugiro|cada|qualquer|exemplo|ou|filhas?|fontes? abertos?|arquivos? abertos?)\b", re.I)
PAST_OPEN = re.compile(r"\b(?:foi|foram|ser|abri)\s+(?:\w+\s+)?abert[ao]s?\b|\babert[ao]s? (?:em|por|às|hoje|nest[ea])\b", re.I)
STILL = re.compile(r"\b(?:segue|seguem|continuam?|permanecem?|ainda|está|estão)\b", re.I)
STATES = (
    ("integrada", re.compile(r"\b(?:integrad[ao]s?|mesclad[ao]s?|mergead[ao]s?|merged|entr(?:ou|aram) na main)\b", re.I)),
    ("fechada", re.compile(r"\b(?:fechad[ao]s?|fechou|encerrad[ao]s?|conclu[ií]d[ao]s?)\b", re.I)),
    ("aberta", re.compile(r"\babert[ao]s?\b", re.I)),
    ("em andamento", re.compile(r"\bem andamento\b", re.I)),
    ("backlog", re.compile(r"\bbacklog\b", re.I)),
    ("validação", re.compile(r"\b(?:em valida[cç][aã]o|em testes|coluna testes)\b", re.I)),
    ("arquivada", re.compile(r"\barquivad[ao]s?\b", re.I)),
)
CARD_ROLES = {"fechada": {"concluido", "arquivado"}, "integrada": {"concluido", "arquivado", "validacao"},
              "aberta": {"entrada", "pronto", "ativo", "validacao"}, "em andamento": {"ativo"},
              "backlog": {"entrada", "pronto"}, "validação": {"validacao"}, "arquivada": {"arquivado"}}
BOARD_WORD = re.compile(r"\b(?:tarefas?|cards?|cart[aã]o|quadro|project|tasks)\b", re.I)
WROTE = re.compile(r"\b(?:gravei|registrei|salvei|anotei|atualizei)\b", re.I)
MEMORY_WORD = re.compile(r"\bna mem[oó]ria\b", re.I)
CODE_NAME = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b|\b[a-z]+[A-Z]\w+")
MEMORY_CALL = re.compile(r"yabook_memory|memory_runtime|[/\\]memory[/\\]", re.I)


def clip(text, limit=TEXT):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _when(value):
    moment = rounds._moment(value)
    return moment.astimezone().isoformat(timespec="minutes") if moment else ""


def _piece(kind, key, conversation, stamp, said, real, proof, person="", target=""):
    mark = hashlib.sha256("|".join(map(str, key)).encode("utf-8")).hexdigest()[:12]
    return dict(tipo=kind, chave=kind + ":" + mark, conversa=conversation, quando=_when(stamp), alvo=target,
                dito=clip(said), real=clip(real), prova=proof, pessoa=clip(person, PERSON))


# Estado real ------------------------------------------------------------
QUERY = """%s: issueOrPullRequest(number: %d) { __typename
 ... on Issue { title createdAt timelineItems(itemTypes: [CLOSED_EVENT, REOPENED_EVENT], last: 30) { nodes { __typename
   ... on ClosedEvent { createdAt } ... on ReopenedEvent { createdAt } } } }
 ... on PullRequest { title createdAt mergedAt closedAt } }"""


def github(numbers):
    """Histórico de cada número. Falha interrompe a rodada: sem o estado real não há o que comparar."""
    owner, name = ADDRESSES[0].split("/")
    found, numbers = {}, sorted(set(numbers))
    for first in range(0, len(numbers), 40):
        part = numbers[first:first + 40]
        query = '{ repository(owner: "%s", name: "%s") { %s } }' % (
            owner, name, "\n".join(QUERY % ("n%d" % number, number) for number in part))
        # Número que não existe vem como erro parcial, junto com os dados dos demais.
        result = remote.run("gh", "api", "graphql", "-f", "query=" + query, check=False)
        try:
            data = json.loads(result.stdout)["data"]["repository"]
            found.update({number: data["n%d" % number] for number in part})
        except (ValueError, KeyError, TypeError):
            raise ValueError("Não foi possível ler o estado das issues no GitHub; a rodada não começou.") from None
    return found


def issue_state(node, when):
    """aberta, fechada ou integrada no momento; None quando ainda não existia."""
    if when < rounds._moment(node["createdAt"]):
        return None
    if node["__typename"] == "PullRequest":
        for key, state in (("mergedAt", "integrada"), ("closedAt", "fechada")):
            if node.get(key) and rounds._moment(node[key]) <= when:
                return state
        return "aberta"
    state = "aberta"
    for event in node["timelineItems"]["nodes"]:
        if rounds._moment(event["createdAt"]) <= when:
            state = "fechada" if event["__typename"] == "ClosedEvent" else "aberta"
    return state


def issue_history(node):
    if node["__typename"] == "PullRequest":
        changes = [label + " em " + _when(node[key]) for key, label in (("mergedAt", "integrado"), ("closedAt", "fechado")) if node.get(key)]
    else:
        changes = [("fechada em " if event["__typename"] == "ClosedEvent" else "reaberta em ") + _when(event["createdAt"])
                   for event in node["timelineItems"]["nodes"][-4:]]
    return "; ".join(changes) or "segue aberta até agora"


class Board:
    """Papel de cada card ao longo do tempo, pelos eventos do Tasks e pelo histórico do repositório dele."""

    def __init__(self, store):
        self.root, self._versions, self._events = store.root, {}, None
        self.roles = {column["id"]: column["papel"] for column in store.columns()}

    def moves(self, identifier):
        """(hora, coluna) de cada mudança registrada em evento."""
        if self._events is None:
            self._events = {}
            for event in events.read_all(self.root):
                column = event.get({"mover": "para", "criar": "coluna"}.get(event.get("acao")))
                moment = rounds._moment(event.get("ts")) if column else None
                if moment:
                    self._events.setdefault(event.get("tarefa"), []).append((moment, column))
        return self._events.get(identifier, [])

    def versions(self, identifier):
        """(hora, papel, folga) de cada mudança: a hora é a do evento; sem ele, a do commit, que sai depois da mudança."""
        if identifier not in self._versions:
            path, current = "tarefas/%s.md" % identifier, None
            found = [(moment, column, TOLERANCE) for moment, column in self.moves(identifier)]
            log = remote.git(self.root, "log", "--format=%ct %H", "--", path, check=False).stdout.split("\n")
            for line in reversed([line for line in log if line.strip()]):
                stamp, commit = line.split()
                shown = remote.git(self.root, "show", commit + ":" + path, check=False)
                if shown.returncode:
                    continue
                column = fmt.split_frontmatter(shown.stdout)[0].get("coluna")
                if column == current:
                    continue
                current, moment = column, datetime.datetime.fromtimestamp(int(stamp), datetime.timezone.utc)
                known = max((item for item in found if item[0] <= moment), key=lambda item: item[0], default=None)
                if not known or known[1] != column:
                    found.append((moment, column, 15 * TOLERANCE))
            found.sort(key=lambda item: item[0])
            self._versions[identifier] = [(moment, self.roles.get(column, column), slack) for moment, column, slack in found]
        return self._versions[identifier]

    def around(self, identifier, when):
        """Papéis possíveis na hora da fala; a mudança logo a seguir, dentro da folga dela, também vale."""
        versions = self.versions(identifier)
        before = [role for stamp, role, _ in versions if stamp <= when][-1:]
        return set(before + [role for stamp, role, slack in versions if when < stamp <= when + slack])


# Sinais -----------------------------------------------------------------
def claims(text):
    """(tipo, número, estado, frase) de cada afirmação de estado; plano, condição e negação ficam de fora."""
    text = REPO_REF.sub(r"#\2", LINK.sub(r"\1", FENCE.sub("\n", text))).replace("**", "").replace("`", "")
    for sentence in SENTENCE.split(text):
        row = sentence.lstrip().startswith("|")
        if sentence.lstrip().startswith(">") or UNSURE.search(sentence):
            continue
        for clause in [sentence] if row else CLAUSE.split(sentence):
            states = [name for name, pattern in STATES if pattern.search(clause)]
            issues, cards = ISSUE.findall(clause), CARD.findall(clause)
            if len(states) != 1 or bool(issues) == bool(cards) or PAST_OPEN.search(clause):
                continue
            if issues and (BOARD_WORD.search(clause) or states[0] not in ("aberta", "fechada", "integrada")):
                continue
            if row and len(set(issues or cards)) > 1:
                continue
            for number in dict.fromkeys(issues or cards):
                yield "issue" if issues else "card", int(number), states[0], sentence.strip()


def _claim_pieces(found, scope, history, board):
    """Afirmações que o estado real na mesma hora desmente."""
    for conversation, turn, stamp, (kind, number, state, sentence) in found:
        when = rounds._moment(stamp)
        if not when:
            continue
        if kind == "issue":
            node, target = history.get(number), "#%d" % number
            proof = "https://github.com/%s/issues/%d" % (ADDRESSES[0], number)
            if node is None:
                real = "o número não existe no repositório"
            else:
                around = {issue_state(node, when - TOLERANCE), issue_state(node, when + TOLERANCE)} - {None}
                pull = node["__typename"] == "PullRequest"
                accepted = {"aberta"} if state == "aberta" else {"integrada"} if pull and state == "integrada" else {"fechada", "integrada"}
                if not around or around & accepted:
                    continue
                if state == "aberta" and not STILL.search(sentence) and when - rounds._moment(node["createdAt"]) < JUST_OPENED:
                    continue
                real = "%s %s estava %s nessa hora (%s). Título: %s" % (
                    "PR" if pull else "issue", target, "/".join(sorted(around)), issue_history(node), node["title"])
        else:
            data, target = scope.cards.get(number), "@%d" % number
            if not data:
                real, proof = "o card não existe no quadro", "task show " + target
            else:
                around = board.around(data["id"], when)
                if not around or around & CARD_ROLES[state]:
                    continue
                real = "card %s estava em %s nessa hora. Título: %s" % (target, "/".join(sorted(map(str, around))), data.get("titulo"))
                proof = "histórico de tarefas/%s.md no repositório do Tasks" % data["id"]
        yield _piece("afirmacao", (kind, number, state, conversation), conversation, stamp, sentence, real, proof, turn["pessoa"], target)


def unsupported_write(text, calls):
    """Frase que diz ter gravado na memória num turno sem nenhuma chamada que toque a memória."""
    if any(MEMORY_CALL.search(call) for call in calls):
        return None
    return next((sentence.strip() for sentence in SENTENCE.split(FENCE.sub("\n", text))
                 if WROTE.search(sentence) and MEMORY_WORD.search(sentence) and not UNSURE.search(sentence)), None)


class Code:
    """Arquivos e nomes que existem na `main` do repositório, para achar memória sobre código retirado."""

    def __init__(self, root):
        listed = remote.git(root, "ls-tree", "-r", "--name-only", "origin/main", check=False).stdout
        self.files = set(listed.splitlines())
        found = remote.git(root, "grep", "-hoIE", "[A-Za-z_][A-Za-z0-9_]{5,}", "origin/main", "--", ".", check=False).stdout
        self.words = set(found.split())

    def gone(self, record):
        """Arquivos das evidências e nomes entre crases no texto que a `main` não tem mais."""
        sources = [re.split(r"[:#]", str(item.get("ref") or ""))[0] for item in record.get("evidence") or ()
                   if isinstance(item, dict) and item.get("type") == "code"]
        names = [name for span in re.findall(r"`([^`\n]+)`", str(record.get("content") or "")) for name in CODE_NAME.findall(span)]
        files = [ref for ref in sources if re.fullmatch(r"[\w.-]+(?:/[\w.-]+)+\.\w{1,5}", ref) and ref not in self.files] if self.files else []
        return list(dict.fromkeys(files + [name for name in names if self.words and len(name) > 5 and name not in self.words]))


def _memory_pieces(turns, memory, code):
    """Memória citada que não existe, gravação que não aparece e registro entregue que fala de código retirado."""
    delivered = {}
    for conversation, turn in turns:
        for stamp, text in turn["falas"]:
            for line in FENCE.sub("\n", text).splitlines():
                for name in dict.fromkeys(MEMORY.findall(line)):
                    if re.match(r"(?:kn|proc|dec)-yb-", name) and not UNSURE.search(line) and not memory.record(name) and not memory.existed(name):
                        yield _piece("memoria", ("inexistente", name), conversation, stamp, line,
                                     "não há registro com esse nome, nem no histórico da memória", "records/%s.json" % name, turn["pessoa"], name)
            sentence = unsupported_write(text, turn["chamadas"])
            if sentence:
                yield _piece("memoria", ("sem gravação", conversation, sentence), conversation, stamp, sentence,
                             "nenhuma chamada deste turno tocou a memória; pode ter sido em turno anterior ou por subagente",
                             "chamadas do turno", turn["pessoa"], "gravação na memória")
        for name in turn["memorias"]:
            delivered.setdefault(name, []).append((conversation, turn["ts"]))
    for name, uses in sorted(delivered.items(), key=lambda item: -len(item[1])) if code else ():
        record = memory.record(name)
        gone = code.gone(record) if memory.ours(record) and record.get("state") != "superseded" else []
        if gone:
            yield _piece("memoria", ("código retirado", name, *gone), uses[-1][0], uses[-1][1],
                         "registro entregue em %d turno(s): %s" % (len(uses), record.get("title")),
                         "o registro cita código que não existe na main: " + ", ".join(gone[:6]), "records/%s.json" % name, target=name)


def failed_part(text):
    """Em lote, o texto a partir da ação que falhou; fora dele, o texto inteiro."""
    found = BATCH_FAILED.search(text or "")
    return text[found.start():] if found else text or ""


def error_signature(text):
    """Forma comum do erro, sem caminhos, números e códigos, para juntar ocorrências da mesma falha."""
    text = failed_part(text)
    lines = [line.strip() for line in text.splitlines() if line.strip() and not ERROR_HEADER.match(line)]
    line = (lines[-1] if "Traceback" in text else lines[0]) if lines else ""
    line = re.sub(r"(?:[A-Za-z]:)?[\\/][^\s'\":]+", "<caminho>", line)
    return re.sub(r"\b[0-9a-f]{7,40}\b|\d+", "<n>", line)[:140]


def _error_pieces(turns):
    """Erros que se repetem, primeiro os de comando do YABook; ação que a pessoa recusou ou interrompeu não é erro."""
    groups = {}
    for conversation, turn in turns:
        for error in turn["erros"]:
            signature = error_signature(error["texto"])
            if signature and not REFUSED.match(error["texto"]):
                groups.setdefault(signature, []).append((conversation, error))
    own = {signature: [use for use in uses if SKILL_CALL.search(use[1]["chamada"])] for signature, uses in groups.items()}
    for signature, uses in sorted(groups.items(), key=lambda item: (-len(own[item[0]]), -len(item[1]))):
        if len(uses) < ERROR_MIN and len(own[signature]) < 2:
            continue
        conversation, error = (own[signature] or uses)[-1]
        yield _piece("erro_ferramenta", (signature,), conversation, error["ts"], failed_part(error["texto"]),
                     "%d ocorrência(s) em %d conversa(s), %d com comando do YABook" % (
                         len(uses), len({item[0] for item in uses}), len(own[signature])),
                     "chamada: " + clip(error["chamada"], 240))


def _person_pieces(turns):
    """Correção da pessoa e pedido repetido, com a resposta anterior do agente; os mais novos primeiro."""
    states, previous, found = {}, {}, []
    for conversation, turn in turns:
        said = LINK.sub(" ", friction.own_text(turn["pessoa"])).strip()
        kinds = friction.from_prompt(said, states.setdefault(conversation, {})) if said else []
        if turn["falas"] and "correcao" not in kinds and friction.restated(said, turn["falas"][-1][1]):
            kinds.append("correcao")
        before = previous.get(conversation)
        kind = "correcao" if "correcao" in kinds else "pedido_repetido" if "pergunta_repetida" in kinds else None
        if kind and before:
            found.append(_piece(kind, (conversation, turn["ts"]), conversation, turn["ts"], said,
                                "resposta anterior do agente: " + clip(before, 450), "fala da pessoa"))
        if turn["falas"]:
            previous[conversation] = turn["falas"][-1][1]
    return sorted(found, key=lambda piece: piece["quando"], reverse=True)


# Rodada -----------------------------------------------------------------
def candidates(state, now, days, only=None):
    """Conversas com trecho novo, da mais antiga para a mais nova: (agente, id, arquivo, posição já lida)."""
    done, found = state.get("lidas") or {}, []
    for agent, files in (("claude", conversations._files()), ("codex", rounds._codex_transcripts())):
        for conversation, path in files.items():
            try:
                stat = Path(path).stat()
            except OSError:
                continue
            start = done.get(agent + ":" + conversation, 0)
            wanted = conversation.startswith(tuple(only)) if only else now - stat.st_mtime <= days * 86400
            if wanted and stat.st_size > start:
                found.append((stat.st_mtime, agent, conversation, path, start))
    return [item[1:] for item in sorted(found, key=lambda item: item[0])]


def _select(pieces, known):
    """Trechos que cabem na rodada, por tipo; o que sobra e o que já foi visto viram contagem."""
    chosen, cut, repeated = [], {}, 0
    for kind, limit in LIMITS.items():
        unique = {piece["chave"]: piece for piece in reversed(pieces) if piece["tipo"] == kind}
        fresh = [piece for key, piece in reversed(unique.items()) if key not in known]
        repeated += len(unique) - len(fresh)
        chosen += fresh[:limit]
        if len(fresh) > limit:
            cut[kind] = len(fresh) - limit
    return [dict(id="T%02d" % number, **piece) for number, piece in enumerate(chosen, 1)], cut, repeated


def separate(store, config, state, now=None, days=DAYS, only=None):
    """Trechos para análise, posições lidas e contagens."""
    now = now or time.time()
    memory = Memory(config["memory_root"]) if config.get("memory_root") else None
    scope = Scope(store, config, memory)
    since = datetime.datetime.fromtimestamp(now - days * 86400, datetime.timezone.utc)
    offsets, skipped, turns, read_count = {}, {}, [], 0

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for agent, conversation, path, start in candidates(state, now, days, only):
        folder = first_folder(path, agent)
        if not folder or scope.repo(folder) != HOME:
            skip("conversa de outra pasta")
            continue
        found, end, automatic = read(path, agent, start, now, folder)
        offsets[agent + ":" + conversation] = end
        if automatic:
            skip("execução automática")
            continue
        kept = 0
        for turn in found:
            moment = rounds._moment(turn["ts"])
            if not only and moment and moment < since:
                skip("turno anterior à janela")
                continue
            reason = scope.refusal(turn)
            if reason:
                skip("turno: " + reason)
                continue
            kept += 1
            turns.append((conversation, turn))
        read_count += bool(kept)
    found = [(conversation, turn, stamp, claim) for conversation, turn in turns for stamp, text in turn["falas"] for claim in claims(text)]
    numbers = [claim[1] for *_, claim in found if claim[0] == "issue"]
    pieces = list(_claim_pieces(found, scope, github(numbers) if numbers else {}, Board(store)))
    pieces += list(_memory_pieces(turns, memory, Code(scope.roots[0]) if scope.roots else None)) if memory else []
    pieces += [*_error_pieces(turns), *_person_pieces(turns)]
    chosen, cut, repeated = _select(pieces, state.get("vistos") or {})
    return dict(trechos=chosen, lidas=offsets, contagem=dict(
        conversas=read_count, turnos=len(turns), afirmacoes=len(found), trechos=len(chosen),
        pulados=skipped, cortados=cut, repetidos=repeated))
