"""`task lote`: várias ações de card numa chamada só (#1015).

Cada ação vira os argumentos do comando avulso e passa pelo mesmo código, então valem as mesmas regras. Não há
comando livre: só as ações e os campos listados aqui.

Antes de gravar, o lote inteiro roda numa sombra da base: os arquivos de tarefa entram por ligação física (o Tasks os
troca inteiros, nunca escreve dentro) e o resto, copiado. Uma ação recusada lá não deixa nada gravado.

`local/lotes.json` lembra por uma hora o que cada lote já aplicou, para a repetição depois de uma falha não duplicar.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from . import init as task_init
from .commands import Tasks
from .precommit_hook import find_terms
from .store import atomic_write

LIMIT = 50  # ações por lote
KEEP = 3600  # segundos em que a repetição do mesmo lote não reaplica; depois, um lote igual vale de novo
WIDTH = 160
SKIP = {".git", "anexos-tasks", "tokens", "metricas", "rodadas", "eventos", "participacoes"}  # nenhuma recusa das ações depende deles
# campo da ação -> opção de `edit`; as listas repetem a opção
EDIT = {name: "--" + name.replace("_", "-") for name in (
    "titulo", "coluna", "prazo", "projeto", "demanda", "proximo_passo", "descricao", "relatorio_conclusao", "prioridade",
    "size", "ficha", "aguardando", "sobre", "ordem", "nivel", "pai", "assunto", "tipo_trabalho", "indicador", "pessoal",
    "motivo_size", "cobertura_size", "motivo_conclusao", "repassada_para", "reestimar", "revision")}
EDIT_LISTS = {"issue": "--issue", "ref": "--ref", "unset": "--unset", "fator_size": "--fator-size",
              "depende_de": "--depende-de", "remover_dependencia": "--remover-dependencia",
              "assunto_secundario": "--assunto-secundario"}
FIELDS = {
    "mover": ("card", "coluna"),
    "editar": ("card", *EDIT, *EDIT_LISTS),
    "proximo-passo": ("card", "texto"),
    "registrar": ("card", "texto"),
    "anotar": ("card", "titulo", "texto"),
    "concluir": ("card", "relatorio_conclusao", "cobertura_size", "motivo_conclusao", "repassada_para"),
    "lembrete": ("texto", "destino", "data", "tarefa", "origem", "concluir"),
    "capturar": ("lote", "approval_hash"),
}


def _value(action, key):
    value = action.get(key)
    if isinstance(value, bool) or not isinstance(value, (str, int, float)) or not str(value).strip():
        raise ValueError("informe `%s` como texto" % key)
    return str(value)


def _card(action):
    card = _value(action, "card")
    if card.startswith("-"):
        raise ValueError("`card` é o @n ou o id da tarefa")
    return card


def _check_capture(batch):
    """O que `task capture` leria como objeto ou texto e, sendo outra coisa, quebraria sem dizer o motivo."""
    for key, field in (("itens", "titulo"), ("perguntas", "texto"), ("horas", "tarefa")):
        entries = batch.get(key)
        if entries is None:
            continue
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise ValueError("`lote.%s` é uma lista de objetos" % key)
        if not all(isinstance(entry.get(field), (str, type(None))) for entry in entries):
            raise ValueError("em `lote.%s`, `%s` é um texto" % (key, field))


def arguments(action, done_column, folder):
    """Os argumentos do comando avulso que faz esta ação; opção sempre com `=`, para o valor nunca virar outra opção."""
    if not isinstance(action, dict) or action.get("acao") not in FIELDS:
        raise ValueError("ação desconhecida; use " + ", ".join(FIELDS))
    kind = action["acao"]
    if unknown := sorted(set(action) - {"acao", *FIELDS[kind]}):
        raise ValueError("campo que não vale em %s: %s" % (kind, ", ".join(unknown)))
    option = lambda flag, key: "%s=%s" % (flag, _value(action, key))
    if kind == "mover":
        return ["edit", _card(action), option("--coluna", "coluna")]
    if kind == "proximo-passo":
        return ["edit", _card(action), option("--proximo-passo", "texto")]
    if kind == "registrar":
        return ["edit", _card(action), option("--append", "texto")]
    if kind == "anotar":
        return ["anotacao", _card(action), "criar", option("--titulo", "titulo"), option("--texto", "texto")]
    if kind == "concluir":
        extra = [option(EDIT[key], key) for key in FIELDS[kind][1:] if key in action]
        return ["edit", _card(action), "--coluna=" + done_column, *extra]
    if kind == "editar":
        options = [option(EDIT[key], key) for key in EDIT if key in action]
        for key, flag in EDIT_LISTS.items():
            if key in action:
                items = action[key] if isinstance(action[key], list) else [action[key]]
                options += ["%s=%s" % (flag, _value({key: item}, key)) for item in items]
        if not options:
            raise ValueError("informe o que mudar")
        return ["edit", _card(action), *options]
    if kind == "lembrete":
        if "concluir" in action:
            identifier = _value(action, "concluir")
            if identifier.startswith("-") or set(action) != {"acao", "concluir"}:
                raise ValueError("para concluir um lembrete, informe só o id em `concluir`")
            return ["lembrete", "concluir", identifier]
        optional = [option("--" + key, key) for key in ("data", "tarefa", "origem") if key in action]
        return ["lembrete", "add", option("--texto", "texto"), option("--destino", "destino"), *optional]
    if not isinstance(action.get("lote"), dict):
        raise ValueError("`lote` é o objeto de task capture")
    _check_capture(action["lote"])
    text = json.dumps(action["lote"], ensure_ascii=False)
    path = Path(folder) / ("captura-%s.json" % hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    path.write_text(text, encoding="utf-8")
    hashed = [option("--approval-hash", "approval_hash")] if "approval_hash" in action else []
    return ["capture", "--input=" + str(path), "--apply", *hashed]


def describe(action):
    target = action.get("card") or action.get("destino") or action.get("concluir") or ""
    detail = action.get("coluna") or action.get("titulo") or action.get("texto") or ""
    if action.get("acao") == "capturar":
        items = action["lote"].get("itens") if isinstance(action.get("lote"), dict) else None
        detail = "%d item(ns)" % len(items) if isinstance(items, list) else ""
    return " ".join(str(part) for part in (action.get("acao"), target, detail) if part)


def _line(number, status, text):
    return " ".join(("%d %s %s" % (number, status, text)).split())[:WIDTH]


def _states(actions, state, store):
    """Uma linha por card gravado: o que a releitura mostraria. Inteira, porque texto cortado obrigaria a reler."""
    tasks, seen, lines = Tasks(store), set(), []
    for index, action in enumerate(actions):
        if state.get(str(index)) != "feito" or "card" not in action:
            continue
        card = tasks.card_state(str(action["card"]))
        if not card or card["id"] in seen:
            continue
        seen.add(card["id"])
        questions = "; ".join("@%s %s (%s)" % (q["numero"], q["titulo"], q["destinatario"]) for q in card["perguntas"])
        lines.append(" ".join(("%s em %s · próximo passo: %s · espera: %s · perguntas: %s" % (
            action["card"], card["coluna"], card["proximo_passo"] or "—", card["aguardando"] or "—",
            questions or "—")).split()))
    return lines


def shadow(root, folder):
    for path, dirs, names in os.walk(root):
        relative = Path(path).relative_to(root)
        dirs[:] = [name for name in dirs if name not in SKIP]
        (folder / relative).mkdir(parents=True, exist_ok=True)
        for name in names:
            if name.startswith(".writing") or name.endswith(".lock"):
                continue
            source, target = os.path.join(path, name), folder / relative / name
            if relative.parts[:1] == ("tarefas",) and name.endswith(".md"):
                with contextlib.suppress(OSError):
                    os.link(source, target)
                    continue
            with contextlib.suppress(FileNotFoundError, PermissionError):  # temporário de outro processo
                shutil.copyfile(source, target)


def sandbox(config_path, folder):
    """A configuração da conferência: tudo o que as ações gravam fica dentro de `folder`.

    Do `tasks` verdadeiro valem as regras; a base confidencial vira uma vazia, e a memória, o plano e o repositório
    saem. A base confidencial não é copiada: nenhuma recusa depende do que está nela.
    """
    config = task_init.read_config(config_path)
    for key in ("memory_root", "plano", "repository"):
        config.pop(key, None)
    tasks = dict(config["tasks"], root=str(folder / "base"))
    tasks.pop("repository", None)
    if tasks.get("confidential"):
        tasks["confidential"] = str(folder / "confidencial")
    config["tasks"] = tasks
    task_init.write_config(folder / "config.json", config)
    return folder / "config.json"


def _attempt(execute, argv, config):
    """Roda o comando avulso. Devolve o motivo da recusa, ou vazio, e se a ação pode ter gravado antes de falhar."""
    errors = io.StringIO()
    try:
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            execute(["--config", str(config), *argv])
    except SystemExit:
        return (errors.getvalue().strip().splitlines() or ["argumento inválido"])[-1], False
    except (ValueError, KeyError) as error:  # as recusas do Tasks, antes de gravar
        return str(error).strip("'\"") or type(error).__name__, False
    except Exception as error:  # disco, arquivo preso: pode ter vindo depois de o card ser salvo
        return "%s: %s" % (type(error).__name__, error), True
    return "", False


def _journal(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return {key: item for key, item in value.items() if item["quando"] > time.time() - KEEP}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def apply(actions, *, store, config_path, execute):
    """`actions`: lista de ações; `execute`: a CLI avulsa. Devolve `ok`, `linhas` (uma por ação e uma
    por card gravado) e quantas ações foram gravadas agora.

    Ação que ficou pela metade (processo morto) não é refeita: sai como incerta, para conferir no card."""
    if isinstance(actions, dict):
        actions = actions.get("acoes")
    if not isinstance(actions, list) or not 0 < len(actions) <= LIMIT:
        raise ValueError("O lote é uma lista de 1 a %d ações" % LIMIT)
    key = hashlib.sha256(json.dumps(actions, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    journal_path = store.root / "local" / "lotes.json"
    state = _journal(journal_path).get(key, {}).get("acoes", {})
    done_column = next(column["id"] for column in store.columns() if column["papel"] == "concluido")

    def shown(action):
        """O pedido em poucas palavras; o que cita termo restrito não é repetido."""
        return "texto omitido" if find_terms(json.dumps(action, ensure_ascii=False), store.terms) else describe(action)

    def refused(number, action, reason):
        return dict(ok=False, gravadas=0, linhas=["Nada gravado.", _line(
            number, "recusada", "%s [%s]" % (reason, shown(action) if isinstance(action, dict) else ""))])

    with tempfile.TemporaryDirectory(prefix="yabook-lote-") as temporary:
        folder, commands = Path(temporary), []
        for number, action in enumerate(actions, 1):
            try:
                commands.append(arguments(action, done_column, folder))
            except (ValueError, TypeError, AttributeError) as error:
                return refused(number, action, error)
        pending = [index for index in range(len(actions)) if str(index) not in state]
        if pending:
            shadow(store.root, folder / "base")
            config = sandbox(config_path, folder)
            before = os.environ.get("YABOOK_CONFIG")
            os.environ["YABOOK_CONFIG"] = str(config)  # nada da conferência pode cair na base real
            try:
                for index in pending:
                    reason, _ = _attempt(execute, commands[index], config)
                    if reason:
                        return refused(index + 1, actions[index], reason)
            finally:
                if before is None:
                    os.environ.pop("YABOOK_CONFIG", None)
                else:
                    os.environ["YABOOK_CONFIG"] = before

        def remember():
            with store.lock():
                journal = _journal(journal_path)
                journal[key] = dict(quando=time.time(), acoes=state)
                journal_path.parent.mkdir(exist_ok=True)
                atomic_write(journal_path, json.dumps(journal))

        lines, written, doubtful = [], 0, False
        for index, action in enumerate(actions):
            number, label = index + 1, shown(action)
            if status := state.get(str(index)):
                doubtful = doubtful or status != "feito"
                lines.append(_line(number, "já aplicada" if status == "feito" else "incerta (confira no card)", label))
                continue
            state[str(index)] = "tentando"
            remember()
            reason, doubt = _attempt(execute, commands[index], config_path)
            if reason:
                if not doubt:  # a que pode ter gravado continua como tentada, para a repetição não duplicar
                    del state[str(index)]
                    remember()
                lines.append(_line(number, "incerta (confira no card)" if doubt else "falhou",
                                   "%s [%s]" % (reason, label)))
                lines.append("Entraram as anteriores; repita o mesmo lote para aplicar o resto sem duplicar.")
                return dict(ok=False, gravadas=written, linhas=lines + _states(actions, state, store))
            state[str(index)] = "feito"
            remember()
            written += 1
            lines.append(_line(number, "ok", label))
    return dict(ok=not doubtful, gravadas=written, linhas=lines + _states(actions, state, store))
