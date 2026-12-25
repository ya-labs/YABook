#!/usr/bin/env python3
"""Métrica da busca e da entrega da memória (#906): roda o hook de uma pasta de código, sem modelo.

Medidas, sempre sobre a base e a configuração desta máquina, num estado isolado:
- `escondido`: pedido gerado do conteúdo de um registro, sem as palavras do título, e pedidos sem registro;
- `conversas`: replay das mensagens e dos fontes abertos de conversas reais do Claude Code;
- `commits`: commits com corpo, com e sem a regra entregue antes (#939), lidos do log local do hook;
- `comparar`: diferença entre duas saídas (por exemplo, o código antes e depois de uma correção).

Texto de conversa, pedido gerado e conteúdo de registro nunca vão para a saída: só contagens.
O hook roda com `YABOOK_CONFIG` e `YABOOK_STATE` temporários; a base e o log reais não mudam.
Uso: yabook_memory_metric.py {escondido|conversas} --codigo <raiz do repositório> [--saida arquivo.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

REAL_CONFIG = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
SILENCE = ("bom dia, pode continuar de onde parou", "obrigado, ficou ótimo", "qual a previsão do tempo para amanhã",
           "me explique o que é uma lista encadeada", "traduza esta frase para o inglês: bom trabalho",
           "quanto é 15% de 480", "sugira um nome para um cachorro", "como faço um bolo de cenoura",
           "ok, pode seguir", "resuma em uma linha a diferença entre TCP e UDP")
HOST_TAGS = re.compile(r"^[ \t]*<(ide_opened_file|ide_selection|browser_instruction|system-reminder|"
                       r"local-command-caveat|command-name|command-message|command-args|local-command-stdout)\b[^>]*>.*?</\1>[ \t]*",
                       re.S | re.M)
SHORT = 3  # até esta quantidade de palavras a mensagem não precisa de registro novo


def fold(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9_]+", text)


def words(text, size=5):
    return {word for word in fold(text) if len(word) >= size}


def clean(prompt):
    return HOST_TAGS.sub("", prompt or "").strip()


class Isolated:
    """Hook de uma pasta de código com configuração e estado temporários; lê as medidas que ele grava."""

    def __init__(self, code):
        self.tmp = Path(tempfile.mkdtemp(prefix="yabook-metric-"))
        cfg = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
        cfg.pop("tasks", None)  # sem Tasks: o replay não mexe no quadro
        cfg["learning"] = {"mode": "manual"}
        self.cfg = cfg
        (self.tmp / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        os.environ.update(YABOOK_CONFIG=str(self.tmp / "config.json"), YABOOK_STATE=str(self.tmp / "estado"),
                          YABOOK_QUEUE=str(self.tmp / "fila"))
        scripts = Path(code).resolve() / "skills" / "yabook" / "scripts"
        sys.path.insert(0, str(scripts))
        import yabook_hook
        self.hook = yabook_hook
        self.stats = self.tmp / "hook-stats.jsonl"
        self.seen = 0

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, event):
        output = self.hook.run(event) or {}
        rows = []
        try:
            lines = self.stats.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines[self.seen:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
        self.seen = len(lines)
        return output, rows

    def prompt(self, session, cwd, text):
        _, rows = self.call(dict(hook_event_name="UserPromptSubmit", session_id=session, cwd=cwd, prompt=text))
        row = next((r for r in rows if r.get("event") == "UserPromptSubmit"), {})
        return dict(resultado=row.get("result"), ids=row.get("ids") or [], repetidos=row.get("repeated", 0),
                    chars=row.get("chars", 0))


def records():
    config = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
    out = []
    for path in sorted((Path(config["memory_root"]) / "records").glob("*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return config, out


def folder_for(config, scope):
    """Pasta cadastrada cujo escopo contém o do registro; para escopo da pessoa, qualquer pasta cadastrada."""
    scope = scope if isinstance(scope, list) else [scope]
    for folder, found in config.get("projects", {}).items():
        if scope[0] == "Pessoa" or found[:len(scope)] == scope:
            return folder
    return None


def hidden_request(entry, size=14):
    """Pedido do conteúdo do registro sem as palavras do título; None se sobrar pouco texto."""
    banned = set(fold(entry.get("title", "")))
    for source in (entry.get("application"), entry.get("content")):
        sentence = re.split(r"(?<=[.!?])\s+", " ".join(str(source or "").split()))[0]
        kept = [word for word in sentence.split() if not set(fold(word)) & banned]
        if len(kept) >= 4:
            return " ".join(kept[:size])
    return None


def hidden(args):
    config, entries = records()
    rng = random.Random(args.seed)
    pool = [e for e in entries if e.get("kind") == "knowledge" and e.get("state") == "confirmed"]
    rng.shuffle(pool)
    cases = []
    for entry in pool:
        request, folder = hidden_request(entry), folder_for(config, entry.get("scope"))
        if request and folder:
            cases.append((entry["id"], folder, request))
        if len(cases) >= args.n:
            break
    iso = Isolated(args.codigo)
    try:
        found = delivered = extra = 0
        misses = []
        for index, (target, folder, request) in enumerate(cases):
            result = iso.prompt(f"escondido-{index}", folder, request)
            ids = result["ids"]
            delivered += bool(ids)
            extra += len([i for i in ids if i != target])
            if target in ids:
                found += 1
            else:
                misses.append(hashlib.sha256(target.encode()).hexdigest()[:8])
        silent = 0
        for index, request in enumerate(SILENCE):
            result = iso.prompt(f"silencio-{index}", next(iter(config["projects"])), request)
            silent += not result["ids"]
        total = len(cases)
        return dict(medida="escondido", codigo=str(args.codigo), versao=version(args.codigo), base_registros=len(entries),
                    semente=args.seed, casos=total, achou_entre_entregues=found,
                    taxa_achou=round(found / total, 3) if total else None, entregou_algo=delivered,
                    registros_a_mais_por_caso=round(extra / total, 2) if total else None,
                    silencio_correto=silent, silencio_casos=len(SILENCE), nao_achados=sorted(misses))
    finally:
        iso.close()


def transcripts(root):
    for path in sorted(Path(root).glob("*/*.jsonl")):
        yield path


def events_of(path, limit):
    """(cwd, [('prompt', texto) | ('fonte', caminho)]) em ordem, de uma conversa do Claude Code."""
    cwd, items = None, []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        cwd = cwd or row.get("cwd")
        message = row.get("message") or {}
        content = message.get("content")
        if row.get("type") == "user" and isinstance(content, str) and not row.get("isMeta"):
            if clean(content):
                items.append(("prompt", content))
        elif row.get("type") == "assistant" and isinstance(content, list):
            for block in content:
                target = (block.get("input") or {}).get("file_path") if block.get("type") == "tool_use" else None
                if target and block.get("name") in ("Read", "Edit", "Write", "MultiEdit"):
                    items.append(("fonte", target))
    return cwd, items[:limit]


def conversations(args):
    config, entries = records()
    index = {e["id"]: e for e in entries}
    iso = Isolated(args.codigo)
    from memory_runtime.core import project_scope
    totals = dict(conversas=0, mensagens=0, com_entrega=0, ids_entregues=0, sem_ligacao=0, outro_projeto=0, repetidos=0,
                  em_mensagem_curta=0, fontes=0, fontes_com_registro=0, escopo_resolvido=0)
    try:
        for path in transcripts(Path(args.projetos).expanduser()):
            cwd, items = events_of(path, args.max_por_conversa)
            if not cwd or not items:
                continue
            totals["conversas"] += 1
            scope = project_scope(config, cwd)
            totals["escopo_resolvido"] += bool(scope)
            session = path.stem
            last = ""
            for kind, value in items:
                if kind == "prompt":
                    text = clean(value)
                    result = iso.prompt(session, cwd, value)
                    totals["mensagens"] += 1
                    last = text
                    ids = result["ids"]
                    if not ids:
                        continue
                    totals["com_entrega"] += 1
                    link = words(text)
                    for item in ids:
                        entry = index.get(item, {})
                        totals["ids_entregues"] += 1
                        own = words(" ".join([entry.get("title", ""), " ".join(entry.get("triggers") or [])]))
                        if not link & own:
                            totals["sem_ligacao"] += 1
                        top = (entry.get("scope") or ["?"])[0]
                        if top != "Pessoa" and scope and entry.get("scope", [])[:1] != scope[:1]:
                            totals["outro_projeto"] += 1
                    totals["repetidos"] += result["repetidos"]  # o hook já retirou da entrega o que repetia
                    if len(fold(text)) <= SHORT:
                        totals["em_mensagem_curta"] += 1
                else:
                    totals["fontes"] += 1
                    _, rows = iso.call(dict(hook_event_name="PostToolUse", session_id=session, cwd=cwd, tool_name="Read",
                                            tool_input=dict(file_path=value), tool_response=dict(stdout="")))
                    if any(r.get("event") == "MemoriaFonte" and r.get("result") == "entregue" for r in rows):
                        totals["fontes_com_registro"] += 1
        sent = totals["ids_entregues"] or 1
        return dict(medida="conversas", codigo=str(args.codigo), versao=version(args.codigo), base_registros=len(entries),
                    **totals, taxa_sem_ligacao=round(totals["sem_ligacao"] / sent, 3),
                    taxa_outro_projeto=round(totals["outro_projeto"] / sent, 3),
                    taxa_repetidos=round(totals["repetidos"] / sent, 3), taxa_mensagem_curta=round(totals["em_mensagem_curta"] / max(totals["com_entrega"], 1), 3),
                    revisar_com_modelo_maior=["ligação por palavras do título e dos gatilhos, não por julgamento",
                                              "registro que existia e não chegou", "mensagem curta que precisava de registro"])
    finally:
        iso.close()


def whole_memory(text):
    """A memória saiu até o aviso final, sem corte no meio; versão antiga do código entrega JSON."""
    memory = re.search(r"^Memória(?: de [^\n]*)?:(.*)\nUse index", text, re.S | re.M)
    if not memory:
        return False
    if memory.group(1).startswith(" {"):
        try:
            json.loads(memory.group(1))
        except ValueError:
            return False
    return True


def session_start(args):
    """Início da conversa por pasta cadastrada: se a memória saiu inteira e o tamanho do texto."""
    config, _ = records()
    iso = Isolated(args.codigo)
    out = []
    try:
        for index, folder in enumerate(sorted(config.get("projects", {}))):
            output, rows = iso.call(dict(hook_event_name="SessionStart", session_id=f"inicio-{index}", cwd=folder, source="startup"))
            text = (output.get("hookSpecificOutput") or {}).get("additionalContext", "")
            out.append(dict(texto=len(text), memoria_inteira=whole_memory(text)))
        return dict(medida="inicio", codigo=str(args.codigo), versao=version(args.codigo), pastas=len(out),
                    memoria_inteira=sum(o["memoria_inteira"] for o in out), texto_maximo=max((o["texto"] for o in out), default=0))
    finally:
        iso.close()


def commits(args):
    """Lê `CommitCorpo` do log local; pacote não se reconhece pela branch e vem em --pacotes."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from memory_runtime.commit_clue import summary
    log = REAL_CONFIG.expanduser().parent / "hook-stats.jsonl"
    rows = []
    for path in (log.with_suffix(".jsonl.1"), log):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"CommitCorpo"' in line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return summary(rows, set(args.pacotes))


def version(code):
    try:
        return json.loads((Path(code) / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


def compare(args):
    before, after = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.antes, args.depois))
    keys = [k for k, v in after.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and k in before]
    return dict(antes=before.get("versao"), depois=after.get("versao"),
                diferenca={k: round(after[k] - before[k], 3) for k in keys if after[k] != before[k]})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="medida", required=True)
    for name in ("escondido", "conversas", "inicio"):
        item = sub.add_parser(name)
        item.add_argument("--codigo", default=str(Path(__file__).resolve().parents[3]), help="raiz do repositório com o hook a medir")
        item.add_argument("--saida")
        if name == "escondido":
            item.add_argument("--n", type=int, default=60)
            item.add_argument("--seed", type=int, default=1)
        if name == "conversas":
            item.add_argument("--projetos", default=str(Path.home() / ".claude" / "projects"))
            item.add_argument("--max-por-conversa", type=int, default=40)
    item = sub.add_parser("commits")
    item.add_argument("--pacotes", type=int, nargs="*", default=[], help="números das issues de pacote, que permitem corpo")
    item.add_argument("--saida")
    comp = sub.add_parser("comparar")
    comp.add_argument("--antes", required=True)
    comp.add_argument("--depois", required=True)
    args = parser.parse_args(argv)
    result = {"escondido": hidden, "conversas": conversations, "inicio": session_start, "comparar": compare,
              "commits": commits}[args.medida](args)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if getattr(args, "saida", None):
        Path(args.saida).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
