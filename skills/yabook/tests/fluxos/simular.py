#!/usr/bin/env python3
"""Repete conversas de exemplo pelo hook e mostra o que o YABook entrega ao agente em cada mensagem, sem modelo.

    python skills/yabook/tests/fluxos/simular.py                     todas as conversas de conversas.json
    python skills/yabook/tests/fluxos/simular.py assunto --texto     só uma, com o texto entregue
    python skills/yabook/tests/fluxos/simular.py --codigo 9ba82e2    a mesma coisa em outra versão do código
    python skills/yabook/tests/fluxos/simular.py --arquivo x.json    outras conversas, no mesmo formato

Cada passo da conversa é `pessoa` (mensagem), `agente` (resposta), `le` (arquivo que o agente abre) ou `assume` (chave
da tarefa que ele inicia). `esperado` é o gabarito: os registros que servem àquele passo; lista vazia quer dizer nenhum.
Sem `esperado`, a relação aparece como incerta. O repositório é público: só conversas inventadas para o teste.

Mostra e mede; não aprova nem reprova o que foi entregue. Só termina com 1 quando o hook falha ou sai do isolamento.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from ambiente import REPOSITORY, SCOPE, Ambiente, Conversa, Falha, Resposta, source, version
from rodar import git

ACTIONS = ("pessoa", "agente", "le", "assume")
FULL = ("knowledge", "experiences", "profile", "preferences")  # trazem o conteúdo; as outras, título ou resumo
BEFORE, TITLE_BEFORE, MISSING = "já entregue", "só o título, antes", "não chegou"
LIMITS = ("Tokens são estimados: 4 caracteres por token.",
          "A relação vale só para registros de memória; regras e tarefa aparecem no tamanho, sem gabarito.",
          "O gabarito foi escrito à mão para uma base pequena e inventada: compara versões, não prevê a base real.",
          "Não mostra se o agente leu, usou ou respondeu melhor com o que recebeu; isso exigiria um modelo.")


def tokens(text):
    return (len(text) + 3) // 4


class Hook:
    """O hook da versão testada, num processo vigiado que dura enquanto a casa existir."""

    def __init__(self, env):
        self.errors = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [sys.executable, str(HERE / "hook_continuo.py"), str(env.plugin / "skills/yabook/scripts")], cwd=str(env.repo),
            env=dict(env.env, CLAUDECODE="1", CLAUDE_PLUGIN_ROOT=str(env.plugin)), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self.errors, text=True, encoding="utf-8")

    def __call__(self, event):
        try:
            self.process.stdin.write(json.dumps(event) + "\n")
            self.process.stdin.flush()
        except OSError:
            pass  # processo encerrado: a leitura abaixo vem vazia e mostra o motivo
        line = self.process.stdout.readline()
        if not line:
            self.errors.seek(0)
            return dict(saida="", erro="o hook parou: " + self.errors.read().decode("utf-8", "replace")[-600:])
        return json.loads(line)

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.process.wait(30)
        self.process.stdout.close()
        self.errors.close()


class Simulada(Conversa):
    """A mesma conversa dos fluxos, com o hook contínuo no lugar de um processo por evento."""

    def evento(self, name, **fields):
        answer = self.env.hook(dict(fields, hook_event_name=name, session_id=self.id, cwd=str(self.cwd),
                                    transcript_path=str(self.transcript)))
        if answer["erro"].strip() or not answer["saida"].strip():
            raise Falha(self.env.step_name, "%s sem erro" % name, answer["erro"] or "sem resposta")
        found = Resposta(json.loads(answer["saida"]), self.env.records)
        self._memoria(found)
        return found


def load(path):
    """Lê o arquivo e recusa passo desconhecido ou gabarito com registro ou tarefa que não existe."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    records = []
    for item in data.get("registros", []):
        proof = ("conversation", "statement") if item.get("kind") in ("preference", "profile") else ("code", "static")
        records.append(dict(dict(scope=SCOPE, kind="knowledge", state="confirmed", application="Aplicar ao caso descrito.",
                                 evidence=[dict(type=proof[0], ref="simulador", level=proof[1])]), **item))
    known, cards = {item["id"] for item in records}, {item["chave"] for item in data.get("tarefas", [])}
    for chat in data["conversas"]:
        for number, step in enumerate(chat["passos"], 1):
            place = "%s, passo %d" % (chat["id"], number)
            if len([name for name in ACTIONS if name in step]) != 1 or set(step) - {*ACTIONS, "esperado"}:
                raise ValueError("%s: use um entre %s, e `esperado`" % (place, ", ".join(ACTIONS)))
            if "agente" in step and "esperado" in step:
                raise ValueError("%s: `agente` não recebe texto; ponha `esperado` no passo seguinte" % place)
            if missing := set(step.get("esperado", [])) - known:
                raise ValueError("%s: registro inexistente: %s" % (place, ", ".join(sorted(missing))))
            if "assume" in step and step["assume"] not in cards:
                raise ValueError("%s: tarefa inexistente: %s" % (place, step["assume"]))
    return dict(registros=records, tarefas=data.get("tarefas", []), conversas=data["conversas"])


def judge(delivered, expected, before):
    """Registros entregues num passo, com a relação pelo gabarito, e o que houve com cada esperado.

    delivered: registros do texto, por id, com a seção. before: nível já entregue antes, por id; é atualizado aqui."""
    rows = []
    for identifier, item in delivered.items():
        content = {key: value for key, value in item.items() if key != "secao"}
        rows.append(dict(id=identifier, nivel="completo" if item["secao"] in FULL else "título",
                         tokens=tokens(json.dumps(content, ensure_ascii=False)),
                         relacao="incerta" if expected is None else "sim" if identifier in expected else "não"))
    now = {row["id"]: row["nivel"] for row in rows}
    earlier = {"completo": BEFORE, "título": TITLE_BEFORE}
    wanted = {i: BEFORE if before.get(i) == "completo" else now.get(i) or earlier.get(before.get(i), MISSING)
              for i in expected or []}
    for identifier, level in now.items():
        if before.get(identifier) != "completo":
            before[identifier] = level
    return rows, wanted


def components(env, chat, event):
    """De onde veio o texto, pela medição do próprio hook: regras, memoria e tarefa, em tokens."""
    stem = hashlib.sha256(chat.id.encode()).hexdigest()
    session = hashlib.sha256(stem.encode()).hexdigest()[:10]
    rows = [row for row in env.stats() if row.get("sessao") == session and row["event"] == event and "componentes" in row]
    return rows[-1]["componentes"] if rows else {}


def clues(answer, records):
    """Registros do texto; o aviso do arquivo aberto traz o conteúdo fora do JSON, seguido de `(id REG-X)`.

    O id solto não conta: até 24/12/2026 o hook repetia a mensagem da pessoa, que pode citar um registro não entregue."""
    found = answer.memoria()
    for item in records:
        if item["id"] not in found and "(id %s)" % item["id"] in answer.text:
            found[item["id"]] = dict(id=item["id"], title=item["title"], content=item["content"], secao="knowledge")
    return found


def play(env, spec):
    """Uma conversa inteira; a falha de um passo encerra só esta conversa."""
    steps, before, failure = [], {}, None

    def note(kind, text, answer, event, expected=None, opening=False):
        rows, wanted = judge(clues(answer, env.records), expected, before)
        if opening:  # ainda não há mensagem: nada a comparar
            rows = [dict(row, relacao="início") for row in rows]
        steps.append(dict(tipo=kind, mensagem=text, tokens=tokens(answer.text), registros=rows, esperados=wanted,
                          gabarito=expected is not None, texto=answer.text,
                          origem=components(env, chat, event) if answer.text else {}))

    try:
        env.passo(spec["id"])
        chat = Simulada(env)
        note("abertura", "", chat.abre(), "SessionStart", opening=True)
        for step in spec["passos"]:
            expected = step.get("esperado")
            if "pessoa" in step:
                note("pessoa", step["pessoa"], chat.diz(step["pessoa"]), "UserPromptSubmit", expected)
            elif "agente" in step:
                chat.responde(step["agente"])  # o fim da resposta não entrega texto ao agente
            elif "le" in step:
                path = env.repo / step["le"]
                answer = chat.evento("PostToolUse", tool_name="Read", tool_input=dict(file_path=str(path)),
                                     tool_response=dict(filePath=str(path)))
                note("le", step["le"], answer, "PostToolUse", expected)
            else:
                note("assume", step["assume"], chat.tasks("start " + env.ids[step["assume"]]), "PostToolUse", expected)
    except Falha as error:
        failure = error.data
    return dict(id=spec["id"], nome=spec["nome"], passos=steps, falha=failure)


def summary(chats):
    steps = [step for chat in chats for step in chat["passos"]]
    messages = [step for step in steps if step["tipo"] == "pessoa"]
    judged = [step for step in steps if step["gabarito"]]
    rows = [row for step in judged for row in step["registros"]]
    unrelated = [row for row in rows if row["relacao"] == "não"]
    wanted = [state for step in judged for state in step["esperados"].values()]
    # Só a parte da memória: o pedido do `go` e os avisos de tarefa não são memória entregue à toa.
    needless = [step["origem"].get("memoria", 0) for step in judged if not step["esperados"]]
    origin = {}
    for step in steps:
        part = origin.setdefault("abertura" if step["tipo"] == "abertura" else "conversa", {})
        for name, size in step["origem"].items():
            part[name] = part.get(name, 0) + size
    return dict(conversas=len(chats), mensagens=len(messages),
                tokens_abertura=sum(s["tokens"] for s in steps if s["tipo"] == "abertura"),
                tokens_conversa=sum(s["tokens"] for s in steps if s["tipo"] != "abertura"), origem=origin,
                registros=len(rows), com_relacao=len(rows) - len(unrelated), sem_relacao=len(unrelated),
                tokens_sem_relacao=sum(row["tokens"] for row in unrelated),
                tokens_sem_precisar=sum(needless), passos_sem_precisar=sum(1 for size in needless if size),
                esperados=len(wanted), esperados_completos=wanted.count("completo") + wanted.count(BEFORE),
                esperados_so_titulo=wanted.count("título") + wanted.count(TITLE_BEFORE), faltaram=wanted.count(MISSING),
                sem_gabarito=sum(1 for step in steps if step["tipo"] in ("pessoa", "le") and not step["gabarito"]))


def origins(parts):
    names = dict(memoria="memória")
    return " + ".join("%s %d" % (names.get(name, name), size) for name, size in parts.items() if size)


def render(result, text=False):
    lines = []
    for chat in result["conversas"]:
        lines.append("\n%s: %s" % (chat["id"], chat["nome"]))
        for step in chat["passos"]:
            label = " ".join(step["mensagem"].split())
            label = step["tipo"] + (": " + (label if len(label) <= 70 else label[:69] + "…") if label else "")
            lines.append("  %5d tokens  %s%s" % (step["tokens"], label, "  [%s]" % origins(step["origem"]) if step["origem"] else ""))
            if step["tipo"] == "abertura":
                full = sum(1 for row in step["registros"] if row["nivel"] == "completo")
                lines.append("                  %d registro(s) completos e %d só com o título" % (full, len(step["registros"]) - full))
                step = dict(step, registros=[])
            for row in step["registros"]:
                lines.append("                  %s, %s, %d tokens, relação: %s" % (row["id"], row["nivel"], row["tokens"], row["relacao"]))
            for identifier, state in step["esperados"].items():
                if state in (BEFORE, TITLE_BEFORE, MISSING):
                    lines.append("                  %s, esperado: %s" % (identifier, state))
            if text and step["texto"]:
                lines += ["      | " + line for line in step["texto"].splitlines()]
        if chat["falha"]:
            lines.append("  FALHOU em {passo}: esperado {esperado}; recebido {recebido}".format(**chat["falha"]))
    total = result["resumo"]
    lines += ["", "Resumo: %(conversas)d conversas, %(mensagens)d mensagens" % total,
              "  Abertura:   %d tokens (%s)" % (total["tokens_abertura"], origins(total["origem"].get("abertura", {}))),
              "  Conversa:   %d tokens (%s)" % (total["tokens_conversa"], origins(total["origem"].get("conversa", {}))),
              "  Registros:  %(com_relacao)d de %(registros)d com relação; %(sem_relacao)d sem relação, %(tokens_sem_relacao)d tokens" % total,
              "  Esperados:  %(esperados_completos)d de %(esperados)d completos; %(esperados_so_titulo)d só com o título; "
              "%(faltaram)d não chegaram" % total,
              "  Sem precisar: %(tokens_sem_precisar)d tokens de memória em %(passos_sem_precisar)d passo(s) que não pediam memória" % total,
              "", "O que fica incerto:"]
    if total["sem_gabarito"]:
        lines.append("  - %d passo(s) sem gabarito: a relação não foi avaliada." % total["sem_gabarito"])
    lines += ["  - " + item for item in result["incerto"]]
    if result["falha"]:
        lines.append("\nFALHOU em {passo}: esperado {esperado}; recebido {recebido}".format(**result["falha"]))
    return "\n".join(lines)


def houses(chats):
    """Conversas que dividem a mesma casa. Assumir uma tarefa muda o quadro e a abertura da conversa seguinte, então
    a casa termina ali; a ordem das conversas não muda o resultado de nenhuma."""
    groups = [[]]
    for chat in chats:
        groups[-1].append(chat)
        if any("assume" in step for step in chat["passos"]):
            groups.append([])
    return [group for group in groups if group]


def visit(data, chats, package):
    """Uma casa temporária: as conversas dela e a falha das garantias, se houver."""
    env = Ambiente(package, data["tarefas"], data["registros"])
    try:
        env.hook = Hook(env)
        try:
            found = [play(env, chat) for chat in chats]
        finally:
            env.hook.close()
        try:
            env.garantias()
        except Falha as error:
            return found, error.data
        return found, None
    finally:
        env.fecha()


def simulate(data, package):
    found, failure = [], None
    for chats in houses(data["conversas"]):
        played, problem = visit(data, chats, package)
        found += played
        failure = failure or problem
    return dict(ok=not failure and not any(chat["falha"] for chat in found), falha=failure, conversas=found,
                resumo=summary(found), incerto=list(LIMITS))


def label(origin):
    """Revisão simulada, para não confundir versões: a pasta responde pelo próprio Git e avisa o que não tem commit."""
    if not Path(origin).is_dir():
        return git("rev-parse", "--short", origin)
    revision = git("-C", str(Path(origin).resolve()), "rev-parse", "--short", "HEAD")
    if not revision:
        return "sem Git"
    changed = git("-C", str(Path(origin).resolve()), "status", "--porcelain", "--", "skills/yabook/scripts", "hooks")
    return revision + (" com alterações" if changed else "")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("conversas", nargs="*", metavar="conversa", help="id das conversas; padrão, todas")
    parser.add_argument("--arquivo", default=str(HERE / "conversas.json"), help="Arquivo de conversas")
    parser.add_argument("--codigo", default=str(REPOSITORY), help="Pasta ou revisão do Git simulada; padrão, este checkout")
    parser.add_argument("--texto", action="store_true", help="Mostra também o texto entregue em cada passo")
    parser.add_argument("--saida", help="Arquivo JSON do resultado, sempre com o texto entregue")
    args = parser.parse_args(argv)
    try:
        data = load(args.arquivo)
    except (OSError, ValueError, KeyError) as error:
        parser.error("%s: %s" % (args.arquivo, error))
    if unknown := set(args.conversas) - {chat["id"] for chat in data["conversas"]}:
        parser.error("conversa desconhecida: " + ", ".join(sorted(unknown)))
    if args.conversas:
        data["conversas"] = [chat for chat in data["conversas"] if chat["id"] in args.conversas]
    if not Path(args.codigo).is_dir() and not git("rev-parse", "--verify", "--quiet", args.codigo + "^{commit}"):
        parser.error("nem pasta nem revisão do Git: " + args.codigo)
    started, now = time.monotonic(), datetime.now().astimezone()
    with tempfile.TemporaryDirectory(prefix="yabook-simulador-", ignore_cleanup_errors=True) as folder:
        package = source(args.codigo, Path(folder).resolve() / "pacote")
        revision = label(args.codigo)
        result = dict(formato=1, quando=now.isoformat(timespec="seconds"), revisao=revision, versao=version(package),
                      **simulate(data, package))
    output = Path(args.saida) if args.saida else HERE / "resultados" / (now.strftime("simulador-%Y-%m-%d-%H%M%S") + ".json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(render(result, args.texto))
    print("\nCódigo %s, em %.0f s. Resultado completo: %s" % (revision, time.monotonic() - started, output))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
