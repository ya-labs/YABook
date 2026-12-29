#!/usr/bin/env python3
"""CLI de serviços; o agente YABook faz curadoria conforme a política aprovada."""
import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from memory_runtime import so_neste_pc
from memory_runtime.core import Vault, read_json
from memory_runtime.lote import LoteError, help_text
from memory_runtime.gitstore import apply_and_publish, init_plan, init_apply, inventory, keep_local, locked, publish, recover, settle, start_local
from memory_runtime.sources import source_add, refresh, sync, sync_apply, all_entries
from memory_runtime.search import search, export_vectors, import_vectors


def _config_path():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()


def _stats_path():
    return _config_path().parent / "hook-stats.jsonl"


# Gravam na base indicada por --root. learn, learn-triggers, learn-errors e learning-policy conferem a base pela política;
# bootstrap só cria base nova e já recusa pasta com conteúdo.
BASE_WRITES = {"prepare", "discard", "apply", "publish", "recover", "sync", "sync-apply", "source-add", "clean-done",
               "vectors-import", "casos-aprovar", "casos-descartar", "gravacao", "so-neste-pc"}


# Consultam a base e, sem --root, usam a configurada. Fora elas e WRITES_CONFIGURED, os comandos pedem a pasta.
BASE_READS = {"list", "show", "search", "retrieve", "index", "context", "recent", "pending", "review", "clean-check",
              "casos", "eval", "importancia", "sinais", "usage", "contract-review", "map", "vectors-export"}
# Gravam e, sem --root, usam a configurada: o destino é sempre ela e a pasta do projeto decide o escopo.
WRITES_CONFIGURED = {"lembrar"}
# Não leem uma base existente: criam uma, preparam a criação ou trabalham só com os arquivos indicados.
NO_BASE = {"bootstrap", "inventory", "init-plan", "init-apply", "eval-compare",
           "migration-start", "migration-block", "migration-checkpoint", "migration-report"}


def _config(path=None):
    """Configuração que os hooks leem; vazia quando o arquivo não existe, erro com o caminho quando não serve."""
    path = Path(path).expanduser() if path else _config_path()
    try:
        if not path.exists():
            return {}
        cfg = read_json(path)
    except (OSError, ValueError):
        raise ValueError("Configuração ilegível em %s: precisa ser um arquivo JSON em UTF-8" % path) from None
    if not isinstance(cfg, dict):
        raise ValueError("Configuração inválida em %s: precisa ser um objeto JSON" % path)
    if not isinstance(cfg.get("memory_root"), (str, type(None))):
        raise ValueError("Configuração inválida em %s: `memory_root` precisa ser o texto do caminho da base" % path)
    return cfg


def _configured_root():
    """`memory_root` da configuração; None quando não há."""
    return (_config().get("memory_root") or "").strip() or None


def _arguments(argv):
    """`retrieve --query "x"` vale como `retrieve "x"`: é a forma que os agentes tentam primeiro."""
    if not {"retrieve", "search"} & set(argv):
        return argv
    return [x[len("--query="):] if x.startswith("--query=") else x for x in argv if x != "--query"]


def _scopes(values):
    """Escopos de "A/B"; aceita espaço em volta da barra."""
    return [[part.strip() for part in value.split("/")] for value in values]


def _resolve_root(args):
    """Preenche a base das consultas e recusa pasta que não é base antes que a leitura a crie."""
    # Com --model, a busca guarda os vetores na base: conta como gravação.
    model = " --model" if args.command in ("search", "retrieve") and args.model else ""
    usage = "use yabook_memory.py --root <memory_root> %s ...%s, com a pasta em `memory_root` de %s" % (
        args.command, model, _config_path())
    if args.root is not None and not args.root.strip():
        raise ValueError("--root está vazio: " + usage)
    if args.root is None:
        if args.command not in BASE_READS | WRITES_CONFIGURED or model or getattr(args, "save_before", False):
            raise ValueError("Este comando exige a pasta da base: " + usage)
        args.root = _configured_root()
        if args.root is None:
            raise ValueError("Sem base de memória configurada: " + usage)
    if args.command not in NO_BASE | BASE_READS:  # consulta com --root não depende da configuração
        _config(getattr(args, "config", None))
    _check_destination(args)
    if args.command not in NO_BASE and not (Path(args.root).expanduser() / "memory.json").is_file():
        raise ValueError("A pasta %s não é uma base de memória: %s" % (args.root, usage))


def find(entries, wanted):
    """Registro pelo id ou pelo título: o texto da abertura traz só o título."""
    from memory_runtime.search import fold
    named = [x for x in entries if x["id"] == wanted] or [x for x in entries if fold(x["title"]) == fold(wanted)]
    named = [x for x in named if x.get("state") not in ("archived", "superseded")] or named
    if len(named) > 1:
        raise ValueError("Título repetido; use o id: " + ", ".join(x["id"] for x in named))
    return named[0] if named else None


def _read_batch(path):
    """Lote de learn/prepare; aceita a marca UTF-8 que o PowerShell põe no começo do arquivo."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError:
        raise LoteError(["O arquivo de --input precisa estar em UTF-8"]) from None
    except json.JSONDecodeError as error:
        raise LoteError(["O arquivo de --input não é JSON válido: confira a linha %d, coluna %d"
                         % (error.lineno, error.colno)]) from None


def _check_destination(args):
    """Escrita só na base configurada nesta máquina; init-apply só na base do plano apresentado."""
    target = Path(args.root).expanduser().resolve()
    if args.command == "init-apply":
        if Path(read_json(args.plan)["root"]).expanduser().resolve() != target:
            raise ValueError("Base diferente do plano de inicialização: " + args.root)
        return
    if args.command not in BASE_WRITES and not (args.command == "clean-check" and args.save_before):
        return
    configured = _configured_root()
    if not configured or Path(configured).expanduser().resolve() != target:
        raise ValueError("Destino de memória diferente da base configurada em %s: informe --root <memory_root>; "
                         "--workspace identifica o projeto e não substitui --root." % _config_path())


def _authority(vault, weight=None):
    """Peso do multiplicador de autoridade (#599): argumento, senão `memory_authority` da configuração; 0 é neutro.
    O fator de uso vem da importância de cada registro (#600)."""
    from memory_runtime import importance
    if weight is None:
        weight = _config(_stats_path().parent / "config.json").get("memory_authority", 0.0)
    return dict(authority=float(weight or 0), usage=importance.values(vault, _stats_path()) if weight else None)


def _register_project(cfg, vault, name, folder):
    """Liga a pasta do projeto ao escopo dele na configuração desta máquina."""
    from memory_runtime.core import same_path
    from memory_runtime.errors import repository_root
    if not cfg.get("memory_root") or Path(cfg["memory_root"]).expanduser().resolve() != vault.root:
        raise ValueError("Esta máquina não usa esta base: repita com --configurar")
    scope = [part.strip() for part in name.split("/")]
    if not all(scope) or scope[0] == "Pessoa":
        raise ValueError("Informe o projeto como Org/Projeto")
    if not Path(folder).expanduser().is_dir():
        raise ValueError("Pasta do projeto não encontrada: %s" % folder)
    root = str(repository_root(folder))
    projects = cfg.setdefault("projects", {})
    known = next((key for key in projects if same_path(key) == same_path(root)), None)
    if known and projects[known] != scope:
        raise ValueError("A pasta %s já é o projeto %s. Para trocar, edite projects em %s" % (root, "/".join(projects[known]), _config_path()))
    projects[known or root] = scope
    return dict(pasta=root, escopo=scope)


def _remember(args):
    """Resposta em texto curto, na saída comum: o agente lê e segue, sem JSON."""
    from memory_runtime.lembrar import NOTHING, remember
    args.config = str(_config_path())
    try:
        _resolve_root(args)
        cfg = _config()
        for name in ("learning", "projects"):
            if not isinstance(cfg.get(name, {}), dict):
                raise ValueError("Configuração inválida em %s: `%s` precisa ser um objeto JSON" % (args.config, name))
        text, done = remember(Vault(args.root), args, 'python3 "%s" lembrar' % Path(__file__).resolve().as_posix())
    except (ValueError, KeyError, OSError) as error:
        text, done = "%s: %s" % (NOTHING, error), False
    print(text)
    sys.exit(0 if done else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", help="Base local da memória; as consultas e `lembrar` usam a configurada quando falta")
    sub = parser.add_subparsers(dest="command", required=True)
    bootstrap = sub.add_parser("bootstrap", help="Cria a base só neste PC, já com versões; não pede conta nem rede")
    bootstrap.add_argument("--owner", help="Apelido do dono da base, local por padrão; não precisa ser uma conta")
    bootstrap.add_argument("--configurar", action="store_true", help="Usa esta base nesta máquina, se nenhuma estiver configurada")
    bootstrap.add_argument("--projeto", help="Cadastra o projeto da pasta, como Org/Projeto, para gravar conhecimento dele")
    bootstrap.add_argument("--pasta", default=os.getcwd(), help="Pasta do projeto; padrão: a atual")
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("id", help="Id ou título exato")
    raw = argparse.RawDescriptionHelpFormatter
    prepare = sub.add_parser("prepare", help="Prepara proposta para a pessoa aprovar", formatter_class=raw, epilog=help_text(False))
    prepare.add_argument("--input", required=True)
    prepare.add_argument("--actor", required=True)
    learning = sub.add_parser("learn", help="Aplica um lote curado pela política de aprendizado",
                              formatter_class=raw, epilog=help_text(True))
    learning.add_argument("--input", required=True)
    learning.add_argument("--actor", required=True)
    learning.add_argument("--workspace", default=os.getcwd())
    learning.add_argument("--config", default=os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
    from memory_runtime import lembrar
    remember = sub.add_parser("lembrar", help="Grava ou completa uma memória, sem arquivo", allow_abbrev=False)
    lembrar.add_arguments(remember)
    remember.add_argument("--actor", help=argparse.SUPPRESS)
    remember.add_argument("--workspace", default=os.getcwd(), help="pasta do projeto; padrão: a atual")
    triggers = sub.add_parser("learn-triggers", help="Acrescenta a frase da pessoa como gatilho de um registro")
    triggers.add_argument("--id", required=True)
    triggers.add_argument("--phrase", action="append", required=True)
    triggers.add_argument("--actor", required=True)
    triggers.add_argument("--workspace", default=os.getcwd())
    triggers.add_argument("--config", default=os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
    errors = sub.add_parser("learn-errors", help="Acrescenta o trecho do erro que o registro resolve (#848)")
    errors.add_argument("--id", required=True)
    errors.add_argument("--error", action="append", help="Linha do erro; sem ela, usa a falha recente do projeto")
    errors.add_argument("--actor", required=True)
    errors.add_argument("--workspace", default=os.getcwd())
    errors.add_argument("--config", default=os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
    policy = sub.add_parser("learning-policy")
    policy.add_argument("--mode", required=True, choices=["automatic", "manual"])
    policy.add_argument("--config", default=os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
    autosave = sub.add_parser("gravacao", help="Gravação automática do que importa nas conversas paradas (#968)")
    autosave.add_argument("acao", nargs="?", default="ver", choices=["ver", "ligar", "desligar", "apagar", "rodar"])
    autosave.add_argument("id", nargs="?", help="Registro ou proposta a apagar")
    autosave.add_argument("--agente", choices=["claude", "codex"])
    autosave.add_argument("--modelo")
    autosave.add_argument("--limite", type=int, help="Tokens por dia, somando entrada e saída")
    autosave.add_argument("--dias", type=int, default=0, help="Ao ligar, inclui as conversas dos últimos dias")
    autosave.add_argument("--motivo", choices=["errado", "desatualizado", "sem_utilidade", "repetido", "confidencial"])
    autosave.add_argument("--conversa", help=argparse.SUPPRESS)
    recent = sub.add_parser("recent")
    recent.add_argument("--limit", type=int, default=10)
    dc = sub.add_parser("discard", help="Descarta proposta pendente sem alterar a base")
    dc.add_argument("id")
    pending = sub.add_parser("pending")
    pending.add_argument("id", nargs="?")
    apply = sub.add_parser("apply")
    apply.add_argument("id")
    apply.add_argument("--approval-hash", required=True)
    sub.add_parser("review")
    sub.add_parser("recover")
    inv = sub.add_parser("inventory")
    inv.add_argument("--agent", required=True, help="Nome do agente de origem, sem lista fechada")
    inv.add_argument("--source", required=True)
    ini = sub.add_parser("init-plan")
    ini.add_argument("--agent", required=True, help="Nome do agente de origem")
    ini.add_argument("--source", required=True)
    ini.add_argument("--curated")
    ini.add_argument("--repository", help="Repositório privado existente proprietário/nome; padrão usa o login autenticado")
    ini.add_argument("--migration", help="Checkpoint completo da migração detalhada")
    ini.add_argument("--output", required=True)
    ms = sub.add_parser("migration-start", help="Inventaria ou retoma a leitura integral da origem")
    ms.add_argument("--agent", required=True)
    ms.add_argument("--source", required=True)
    ms.add_argument("--output", required=True)
    ms.add_argument("--block-lines", type=int, default=200)
    mb = sub.add_parser("migration-block", help="Lê um bloco completo, sem truncar o conteúdo")
    mb.add_argument("--state", required=True)
    mb.add_argument("--id")
    mc = sub.add_parser("migration-checkpoint", help="Registra as avaliações e referências dos blocos")
    mc.add_argument("--state", required=True)
    mc.add_argument("--input", required=True)
    mr = sub.add_parser("migration-report", help="Relatório de cobertura e pendências")
    mr.add_argument("--state", required=True)
    ai = sub.add_parser("init-apply")
    ai.add_argument("--plan", required=True)
    ai.add_argument("--curated", required=True)
    ai.add_argument("--approval-hash", required=True)
    ai.add_argument("--config", required=True)
    sub.add_parser("publish", help="Conclui o commit e o envio pendentes").add_argument(
        "--so-neste-pc", action="store_true", help="Confirma que a base sem remoto fica só neste PC")
    only = sub.add_parser("so-neste-pc", help="Marca um projeto cuja memória nunca é enviada; sem --projeto, lista os marcados")
    only.add_argument("--projeto", help="Org/Projeto")
    only.add_argument("--desfazer", action="store_true", help="Volta a enviar o que for gravado daqui em diante; exige --confirmado")
    only.add_argument("--confirmado", action="store_true", help="A pessoa confirmou que quer desfazer")
    sub.add_parser("publish-background", help=argparse.SUPPRESS)
    source = sub.add_parser("source-add")
    source.add_argument("--input", required=True)
    sub.add_parser("sync", help="Sincroniza a base e prepara novidades externas para curadoria")
    incorporation = sub.add_parser("sync-apply", help="Incorpora um lote externo curado pelo agente")
    incorporation.add_argument("--input", required=True)
    incorporation.add_argument("--actor", required=True)
    lookup = sub.add_parser("search")
    lookup.add_argument("query")
    lookup.add_argument("--scope", action="append", default=[], help="Componentes separados por /")
    lookup.add_argument("--limit", type=int, default=8)
    lookup.add_argument("--budget", type=int, default=6000)
    lookup.add_argument("--model")
    lookup.add_argument("--kind", action="append", default=[])
    lookup.add_argument("--level", choices=["all", "index", "knowledge", "experience"], default="all")
    lookup.add_argument("--embedding-url", default="http://127.0.0.1:11434/api/embed")
    lookup.add_argument("--explain", action="store_true", help="Posição em cada busca, fusão, fator de autoridade e campos casados")
    lookup.add_argument("--autoridade", type=float, help="Peso do multiplicador de autoridade (0 = neutro; padrão da configuração)")
    index = sub.add_parser("index", help="Índice por tipo, projeto e assunto")
    index.add_argument("--scope", action="append", default=[])
    context = sub.add_parser("context", help="Perfil, preferências explícitas e índice inicial")
    context.add_argument("--scope", default="")
    context.add_argument("--budget", type=int, default=4500)
    retrieve = sub.add_parser("retrieve", help="Recuperação em camadas")
    retrieve.add_argument("query"); retrieve.add_argument("--scope", action="append", default=[])
    retrieve.add_argument("--budget", type=int, default=6000)
    retrieve.add_argument("--experiences", action="store_true")
    retrieve.add_argument("--autoridade", type=float, help="Peso do multiplicador de autoridade (0 = neutro; padrão da configuração)")
    retrieve.add_argument("--evidence", action="store_true")
    retrieve.add_argument("--model")
    ev = sub.add_parser("eval", help="Avalia a recuperação do hook com um conjunto de casos (prompt e ids esperados)")
    ev.add_argument("--cases", help="JSON: lista de {prompt, esperados, proibidos, escopo, tipo}; "
                                     "sem ele, os casos aprovados da base (avaliacao/casos.json)")
    sub.add_parser("casos", help="Candidatos a caso do avaliador colhidos do uso e total de casos aprovados")
    for name, text in (("casos-aprovar", "Aprova candidatos para os casos do avaliador e publica"),
                       ("casos-descartar", "Descarta candidatos a caso do avaliador")):
        sub.add_parser(name, help=text).add_argument("ids", nargs="+")
    ev.add_argument("--k", type=int, default=3)
    ev.add_argument("--floor", type=int)
    ev.add_argument("--limite", type=int, help="Registros com conteúdo por caso; 0 não limita (padrão: o do hook)")
    ev.add_argument("--autoridade", type=float, help="Peso do multiplicador de autoridade (0 = neutro; padrão da configuração)")
    ec = sub.add_parser("eval-compare", help="Compara duas saídas do eval: métricas por tipo e casos que mudaram")
    ec.add_argument("--antes", required=True)
    ec.add_argument("--depois", required=True)
    ec.add_argument("--pr", action="store_true", help="Só os números, sem perguntas nem ids, para o corpo do PR")
    imp = sub.add_parser("importancia", help="Importância por registro a partir das entregas, dos usos e das marcas de retorno")
    imp.add_argument("ids", nargs="*")
    imp.add_argument("--limite", type=int, default=20)
    signs = sub.add_parser("sinais", help="Quantas vezes cada registro chegou e quantas deu sinal de ter ajudado")
    signs.add_argument("--limite", type=int, default=20)
    ret = sub.add_parser("retorno", help="Marca um registro como util, errado ou desatualizado (limpar remove a marca)")
    ret.add_argument("id")
    ret.add_argument("--marca", required=True, choices=["util", "errado", "desatualizado", "limpar"])
    us = sub.add_parser("usage", help="Taxa de uso e custo da memória injetada, do log local do hook")
    us.add_argument("--dias", type=int, default=7)
    contract = sub.add_parser("contract-review", help="Registros que citam trechos removidos de um contrato")
    contract.add_argument("--repo", help="Repositório do contrato (diff da documentação)")
    contract.add_argument("--base", help="Referência anterior à mudança, ex.: main ou o commit de base do PR")
    contract.add_argument("--head", default="HEAD")
    contract.add_argument("--term", action="append", default=[], help="Termo extra, repetível")
    clean = sub.add_parser("clean-check", help="Diagnóstico da faxina (somente leitura por padrão)")
    clean.add_argument("--save-before", action="store_true", help="Salva o diagnóstico anterior na execução autorizada")
    done = sub.add_parser("clean-done", help="Registra a faxina concluída na base")
    done.add_argument("--batches", type=int, required=True, help="Lotes aplicados na faxina")
    done.add_argument("--note", default="")
    done.add_argument("--actor", required=True)
    ve = sub.add_parser("vectors-export"); ve.add_argument("--output", required=True)
    vi = sub.add_parser("vectors-import"); vi.add_argument("--input", required=True)
    visual = sub.add_parser("map")
    visual.add_argument("--output")
    visual.add_argument("--serve", action="store_true")
    visual.add_argument("--port", type=int, default=8765)
    visual.add_argument("--scope", action="append", default=[])
    args = parser.parse_args(_arguments(lembrar.command_arguments(sys.argv[1:])))
    if args.command == "lembrar":
        return _remember(args)
    _resolve_root(args)
    vault = Vault(args.root)
    failed = False  # o resultado sai inteiro, mas o comando não cumpriu o pedido
    if args.command == "index":
        from memory_runtime.views import overview
        result = overview(all_entries(vault, _scopes(args.scope)))
    elif args.command == "context":
        from memory_runtime.views import session_context
        result = session_context(vault, _scopes([args.scope])[0] if args.scope else [], args.budget)
    elif args.command == "eval":
        from memory_runtime import usage
        from memory_runtime import cases as harvested
        cases = json.loads(Path(args.cases).read_text(encoding="utf-8")) if args.cases else harvested.cases(vault.root)
        if not cases:
            raise ValueError("Sem casos: informe --cases ou aprove candidatos com casos-aprovar")
        result = usage.evaluate(vault, cases, args.k, usage.FLOOR if args.floor is None else args.floor,
                                limit=usage.LIMIT if args.limite is None else args.limite,
                                **_authority(vault, args.autoridade))
    elif args.command == "casos":
        from memory_runtime import cases as harvested
        result = harvested.listing(vault.root)
    elif args.command == "casos-aprovar":
        from memory_runtime import cases as harvested
        parts = harvested.split(vault, args.ids)
        if parts[0][0] is vault and so_neste_pc.is_open(vault, _config(), Path.cwd()):
            raise ValueError("Caso aprovado vai para o repositório da memória, e este projeto fica só neste PC: rode de outra pasta")
        results = [harvested.approve(base, ids) for base, ids in parts]
        result = results[0] if len(results) == 1 else dict(partes=results)
    elif args.command == "casos-descartar":
        from memory_runtime import cases as harvested
        results = [harvested.discard(base.root, ids) for base, ids in harvested.split(vault, args.ids)]
        result = dict(descartados=[i for part in results for i in part["descartados"]])
    elif args.command == "importancia":
        from memory_runtime import importance
        result = dict(registros=importance.table(vault, _stats_path(), args.ids, args.limite))
    elif args.command == "retorno":
        from memory_runtime import importance
        if not any(e.get("id") == args.id for e in all_entries(vault)):
            raise ValueError("Registro inexistente: " + args.id)
        result = importance.mark(vault, args.id, args.marca)
    elif args.command == "sinais":
        from memory_runtime import importance, sinal
        result = sinal.summary(_stats_path().parent, args.limite, importance.marks(vault))
    elif args.command == "eval-compare":
        from memory_runtime import usage
        from memory_runtime import ranking
        reports = [json.loads(Path(path).read_text(encoding="utf-8")) for path in (args.antes, args.depois)]
        result = (ranking.summary if args.pr else usage.compare)(*reports)
    elif args.command == "usage":
        from memory_runtime import usage
        config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
        result = usage.report(config.parent / "hook-stats.jsonl", args.dias)
        result["aprendizado"] = usage.learning(vault.root, (date.today() - timedelta(days=args.dias - 1)).isoformat(),
                                               date.today().isoformat())
    elif args.command == "retrieve":
        from memory_runtime.retrieval import retrieve
        result = retrieve(vault, args.query, _scopes(args.scope), args.budget,
                          args.experiences, args.evidence, args.model, **_authority(vault, args.autoridade))
    elif args.command in ("clean-check", "clean-done"):
        from memory_runtime import maintenance
        cfg = _config()
        if args.command == "clean-check":
            result = maintenance.check(vault, cfg, save_before=args.save_before)
        else:
            if args.note and so_neste_pc.is_open(vault, cfg, Path.cwd()):
                raise ValueError("A nota da faxina é enviada, e este projeto fica só neste PC: repita sem --note")
            assessment = dict(verdict="update", reason="Faxina da memória concluída", utility="Base a recomendar a próxima faxina",
                              application="Manutenção periódica", evidence_status="Lotes aplicados: %d" % args.batches)
            proposal = vault.prepare([maintenance.done_change(vault, args.batches, args.note, cfg)], assessment, args.actor)
            result = apply_and_publish(vault, proposal["id"], proposal["approval_hash"])
    elif args.command == "contract-review":
        from memory_runtime.contract import removed_terms, review
        if bool(args.repo) != bool(args.base): raise ValueError("Informe --repo e --base juntos")
        terms = removed_terms(args.repo, args.base, args.head) if args.repo else dict(gone=[], changed=[])
        terms["gone"] += args.term  # termo informado à mão é tratado como extinto
        if not terms["gone"] + terms["changed"]: raise ValueError("Nenhum termo removido; informe --term")
        result = review(vault, terms["gone"], terms["changed"])
    elif args.command == "map":
        from memory_runtime.map import export_map, serve  # traz o servidor HTTP; só este comando usa
        scopes=_scopes(args.scope)
        if args.serve:
            try:  # o plugin só da memória vem sem o Tasks: o mapa sai sem os cards
                from tasks_runtime.memory_links import map_links
                links = lambda: map_links(_config_path())
            except ImportError:
                links = None
            serve(vault, args.port, scopes, links); return
        if not args.output: raise ValueError("Informe --output ou --serve")
        result=export_map(vault,args.output,scopes)
    elif args.command == "search":
        result = search(vault, args.query, includes=_scopes(args.scope), limit=args.limit,
                        budget=args.budget, model=args.model, endpoint=args.embedding_url,
                        kinds=args.kind, level=args.level, explain=args.explain, **_authority(vault, args.autoridade))
    elif args.command == "vectors-export":
        result = export_vectors(vault, args.output)
    elif args.command == "vectors-import":
        result = import_vectors(vault, read_json(args.input))
    elif args.command == "source-add":
        value = read_json(args.input)
        if so_neste_pc.names_marked(vault, value):
            raise ValueError("O cadastro de fontes é enviado e cita um projeto que fica só neste PC: tire-o de includes e excludes")
        result = source_add(vault, value)
    elif args.command == "sync":
        result = sync(vault)
    elif args.command == "sync-apply":
        result = sync_apply(vault, read_json(args.input), args.actor)
    elif args.command == "inventory":
        result = inventory(args.agent, args.source)
    elif args.command == "init-plan":
        from memory_runtime.core import write_json
        result = init_plan(args.root, args.agent, args.source, read_json(args.curated) if args.curated else None,
                           args.repository, read_json(args.migration) if args.migration else None)
        write_json(args.output, result)
        # O plano integral fica no arquivo; não reinjetar toda a base no contexto.
        result = {k: v for k, v in result.items() if k not in {"baseline", "inventory", "migration"}}
        result["output"] = str(Path(args.output).expanduser().resolve())
    elif args.command.startswith("migration-"):
        from memory_runtime.migration import start, block, checkpoint, coverage
        if args.command == "migration-start":
            result = start(args.agent, args.source, args.output, args.block_lines)
        elif args.command == "migration-block":
            result = block(read_json(args.state), args.id)
        elif args.command == "migration-checkpoint":
            result = checkpoint(args.state, read_json(args.input))
        else:
            state = read_json(args.state)
            result = dict(coverage(state), details=state["blocks"])
    elif args.command == "init-apply":
        result = init_apply(read_json(args.plan), args.approval_hash, read_json(args.curated), args.config)
    elif args.command == "publish":
        result = keep_local(vault) if args.so_neste_pc else settle(vault, explicit=True) or publish(vault)
        if result["status"] == "unchanged" and (lock := vault.root / ".git/index.lock").exists():
            result = dict(status="locked", mensagem=locked(lock))
        failed = result["status"] not in ("published", "unchanged", "local_only")
    elif args.command == "so-neste-pc":
        scope = [part.strip() for part in (args.projeto or "").split("/")]
        if not args.projeto:
            result = so_neste_pc.listing(vault)
        elif not all(scope) or scope[0] == "Pessoa" or len(scope) < 2:
            raise ValueError("Informe o projeto como Org/Projeto")
        elif args.desfazer and not args.confirmado:
            raise ValueError("Desfazer faz a memória deste projeto voltar a ser enviada: confirme com a pessoa e repita com --confirmado")
        else:
            result = (so_neste_pc.turn_off if args.desfazer else so_neste_pc.turn_on)(vault, scope)
            if not args.desfazer and scope not in _config().get("projects", {}).values():
                result["aviso_pasta"] = "Nenhuma pasta deste PC está ligada a este projeto: rode `bootstrap --projeto %s` na pasta dele" % args.projeto
    elif args.command == "publish-background":
        from memory_runtime.publish_worker import work
        work(args.root)
        result = {}
    elif args.command == "bootstrap":
        config, cfg = _config_path(), _config()
        configured = cfg.get("memory_root")
        if args.configurar and configured and Path(configured).expanduser().resolve() != vault.root:
            raise ValueError("Esta máquina já usa a base %s. Para trocar, edite memory_root em %s" % (configured, config))
        result = start_local(vault, args.owner)
        before = json.dumps(cfg)
        if args.configurar and not configured:
            cfg["memory_root"] = configured = str(vault.root)
            cfg.setdefault("learning", {}).setdefault("mode", "automatic")
        if args.projeto:
            result["projeto"] = _register_project(cfg, vault, args.projeto, args.pasta)
        if json.dumps(cfg) != before:
            from memory_runtime.core import write_json
            write_json(config, cfg)
        if not configured:
            result["proximo"] = "Para gravar nesta base, rode `bootstrap --configurar` com o mesmo --root"
        elif not cfg.get("projects"):
            result["proximo"] = "Para gravar conhecimento de um projeto, rode na pasta dele `bootstrap --projeto Org/Projeto`"
    elif args.command == "learn":
        from memory_runtime.learning import attach_recent_failure, learn
        payload = _read_batch(args.input)
        result = learn(vault, payload, args.actor, args.config, args.workspace, publish="background")
        # Conhecimento gravado logo após uma falha no projeto leva o trecho do erro (#848).
        result = attach_recent_failure(vault, payload, result, args.actor, args.config, args.workspace, publish="background")
    elif args.command == "discard":
        result = so_neste_pc.holder(vault, args.id).discard(args.id)
    elif args.command == "learn-triggers":
        from memory_runtime.learning import learn_triggers
        result = learn_triggers(vault, args.id, args.phrase, args.actor, args.config, args.workspace, publish="background")
    elif args.command == "learn-errors":
        from memory_runtime.learning import learn_errors
        result = learn_errors(vault, args.id, args.error, args.actor, args.config, args.workspace, publish="background")
    elif args.command == "learning-policy":
        from memory_runtime.learning import set_policy
        result = set_policy(args.config, vault.root, args.mode)
    elif args.command == "gravacao":
        from memory_runtime import autosave
        if args.acao == "ver":
            result = autosave.listing(vault, read_json(_config_path()))
        elif args.acao == "apagar":
            if not args.id:
                raise ValueError("Informe o id mostrado em `gravacao ver`")
            result = autosave.erase(vault, args.id, args.motivo)
        elif args.acao == "rodar":
            result = autosave.run(vault.root, _config_path(), args.conversa)
        else:
            result = autosave.configure(vault, _config_path(), args.acao == "ligar", args.agente, args.modelo, args.limite, args.dias)
    elif args.command == "recent":
        from memory_runtime.learning import recent
        result = recent(vault, args.limit)
    elif args.command == "prepare":
        payload = _read_batch(args.input)
        if not isinstance(payload, dict):
            raise LoteError(["O lote precisa ser um objeto JSON com assessment e changes"])
        vault, payload = so_neste_pc.route(vault, _config(), Path.cwd(), payload)
        result = vault.prepare(payload.get("changes"), payload.get("assessment"), args.actor)
    elif args.command == "pending":
        other = so_neste_pc.private(vault)
        if not args.id and other and not any((vault.local / "proposals").glob("P-*.json")):
            vault = other
        result = so_neste_pc.holder(vault, args.id).proposal(args.id)
    elif args.command == "apply":
        result = apply_and_publish(so_neste_pc.holder(vault, args.id), args.id, args.approval_hash)
    elif args.command == "recover":
        result, other = recover(vault), so_neste_pc.private(vault)
        if other and (other.local / "transaction.json").exists():
            result = dict(result, so_neste_pc=other.recover())
        failed = result.get("status") in ("locked", "blocked") or (result.get("publication") or {}).get("status") == "failed"
    elif args.command == "review":
        result = vault.review()
    else:
        entries = list(vault.entries(include_archived=True)) if args.command == "show" else all_entries(vault)
        # A abertura também traz títulos de fontes externas, que não estão na base própria.
        result = (find(entries, args.id) or find(all_entries(vault), args.id)) if args.command == "show" else entries
        if result is None:
            raise ValueError("Registro não encontrado")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    try:
        main()
    except (ValueError, KeyError, OSError) as exc:
        from memory_runtime.sandbox import hint, is_read_only
        report = {"error": str(exc)}
        if isinstance(exc, LoteError):
            report["ajuda"] = "Exemplo completo e valores aceitos: learn --help ou prepare --help"
        if is_read_only(exc):
            option = argparse.ArgumentParser(add_help=False)
            option.add_argument("--root")
            root = option.parse_known_args()[0].root
            report["sandbox"] = hint(_configured_root() if root is None else root)
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
