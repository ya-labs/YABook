#!/usr/bin/env python3
"""CLI do YABook Tasks; o agente interpreta o pedido e chama os serviços."""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from tasks_runtime import epic_context, init as task_init
from tasks_runtime.description import SESSION_RULE, TITLE_RULE, description_help, description_model
from tasks_runtime.indicators import CATALOG, NONE as NO_INDICATOR
from tasks_runtime.store import TIPOS_TRABALHO, TaskStore, atomic_write, now


def work_type(value):
    from tasks_runtime.commands import _plain
    return _plain(value.strip())  # aceita "correção"


def machine_config(config_path):
    cfg = task_init.read_config(config_path).get("tasks")
    if not cfg or not cfg.get("root"):
        raise ValueError("YABook Tasks não configurado nesta máquina; rode task init")
    return cfg


def open_store(config_path):
    config = task_init.read_config(config_path)
    cfg = dict(
        machine_config(config_path),
        memory_root=config.get("memory_root"),
        projetos=list(config.get("projects") or ()),
        plano=config.get("plano") or {},
    )
    return TaskStore(cfg["root"], cfg.get("terms")), cfg


PLAN_HELP = "Número do plano da frente deste chat em que o card entra, ou depois:<versão> para ficar fora"


def new_issue(args, store, cfg, issueflow):
    from tasks_runtime import issue_new
    if args.fase or args.pr or args.criar or args.size_da_issue:
        raise ValueError("Use issue criar sem --fase, --pr, --criar nem --size-da-issue")
    try:
        body = Path(args.corpo).read_text(encoding="utf-8") if args.corpo else None
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError("Não foi possível ler o arquivo de --corpo: " + args.corpo) from error
    labels = [label.strip() for value in args.label for label in value.split(",") if label.strip()]
    return issue_new.create(store, cfg, args.repo_dir, title=args.titulo, body=body, labels=labels, size=args.size,
                            parent=args.pai, task=args.tarefa, repo=args.repo, project=args.projeto, status=args.status,
                            assignee=args.responsavel, ref=args.ref, plan=args.plano,
                            register=lambda _store, _cfg, ref: register_issue_with_size_retry(args, store, cfg, issueflow, ref))


def register_issue_with_size_retry(args, store, cfg, issueflow, ref):
    """A criação pela CLI só declara conclusão depois que o Size aparece no card."""
    source = "cli_issue_create"
    result = issueflow.register_issue(store, cfg, ref, source=source)
    from yabook_hook import record_stats, spawn_background
    config_file = str(Path(args.config).expanduser().resolve())
    previous_config = os.environ.get("YABOOK_CONFIG")
    os.environ["YABOOK_CONFIG"] = config_file
    try:
        if result.get("status") != "pendente":
            record_stats("IssueSizeSync", 0, source=source, status=result.get("status"),
                         reason=result.get("motivo"), attempts=1)
        if result.get("status") == "pendente":
            script = Path(__file__).with_name("yabook_hook.py")
            environment = dict(os.environ, YABOOK_CONFIG=config_file, GIT_TERMINAL_PROMPT="0",
                               GIT_ASKPASS="true")
            try:
                spawn_background([sys.executable, str(script), "--tasks-created", ref,
                                  "--tasks-source", source], env=environment)
            except OSError:
                result.update(status="falhou", concluido=False, motivo="worker_indisponivel")
                result["mensagem"] = issueflow.size_sync_message("falhou", "worker_indisponivel", ref)
                issueflow.record_size_sync(store, cfg, ref, source, result)
                record_stats("IssueSizeSync", 0, source=source, status="falhou",
                             reason="worker_indisponivel", attempts=1)
            else:
                result["worker_agendado"] = True
                result["mensagem"] = (issueflow.size_sync_message("pendente", result.get("motivo"), ref)
                                      + " O worker repetirá a consulta no mesmo card.")
        elif result.get("status") == "falhou":
            result["concluido"] = False
        return result
    finally:
        if previous_config is None:
            os.environ.pop("YABOOK_CONFIG", None)
        else:
            os.environ["YABOOK_CONFIG"] = previous_config


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=task_init.default_config())
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("init-plan", help="Prévia do task init, sem alterar nada")
    plan.add_argument("--repository", help="proprietário/nome; padrão YABook-task-<login>")
    plan.add_argument("--root", help="Pasta local do repositório de dados")
    plan.add_argument("--machine", help="Nome desta máquina nos arquivos por máquina")
    plan.add_argument("--confidential", help="Pasta da base confidencial local")
    plan.add_argument("--terms", help="Arquivo local de termos proibidos; precisa existir, em UTF-8, com ao menos um termo")
    plan.add_argument("--local", action="store_true", help="Quadro só neste PC, sem conta nem repositório no GitHub")
    plan.add_argument("--output", required=True)
    apply = sub.add_parser("init-apply", help="Aplica o plano aprovado (do task init)")
    apply.add_argument("--plan", required=True)
    apply.add_argument("--approval-hash", required=True)
    sub.add_parser("validate", help="Valida quadro, configuração e todas as tarefas")
    sub.add_parser("summary", help="Resumo: ativas, prazos, perguntas e colunas")
    sub.add_parser("model", help="Modelos de descrição de tarefa nova, em JSON")
    links = sub.add_parser("memorias", help="Consultar ou editar vínculos de memória")
    links.add_argument("acao", choices=("tarefas", "vincular", "desvincular"))
    links.add_argument("id")
    links.add_argument("--memoria")
    links.add_argument("--revision")
    show = sub.add_parser("show", help="Card inteiro, ou só os --campos pedidos",
                          epilog='Exemplo: show "@12" --campos numero,titulo,coluna,proximo_passo,revision '
                                 '(no PowerShell, @12 sem aspas some)')
    show.add_argument("id")
    show.add_argument("--campos", help="Só estes campos, separados por vírgula, em JSON de uma linha; campo vazio volta null. "
                                       "Nome errado lista os válidos")
    chats = sub.add_parser("conversas", help="Conversas de agente recentes, com tarefa, última rodada e estado")
    chats.add_argument("--desta-maquina", action="store_true", help="Mostra só atividade desta máquina")
    chats.add_argument("--horas", type=int, default=12, help="Janela recente em horas; 0 inclui o histórico")
    chats.add_argument("--issue", metavar="REF", help="Diz se outra conversa trabalha na issue (dono/repo#n)")
    review = sub.add_parser("revisao", help="Revisões do YABook (plan retro) guardadas no Tasks para a tela Análises")
    review.add_argument("acao", choices=["listar", "ver", "gravar"])
    review.add_argument("nome", nargs="?", help="AAAA-MM-DD-retro, para ver")
    review.add_argument("--documento", help="Markdown da revisão, o mesmo de produto/revisoes/")
    review.add_argument("--registro", help="JSON com data, cobertura, avaliadas e propostas")
    metrics_cmd = sub.add_parser("metricas", help="Resumos diários de métricas por máquina, versionados no Tasks")
    metrics_cmd.add_argument("--dias", type=int, default=7)
    metrics_cmd.add_argument("--maquina", help="Só esta máquina; sem ela, todas")
    metrics_cmd.add_argument("--atualizar", action="store_true", help="Recalcula os dias recentes desta máquina antes")
    reminder = sub.add_parser("lembrete", help="Lembretes para máquina, tarefa, épico, agente ou conversa")
    reminder.add_argument("acao", choices=["add", "list", "ler", "concluir"])
    reminder.add_argument("id", nargs="?", help="Id do lembrete, para ler ou concluir")
    reminder.add_argument("--texto", help="O recado, curto; detalhes ficam na tarefa")
    reminder.add_argument("--destino", help="maquina:<nome|qualquer>, tarefa:<id|@n>, epico:<id|@n>, agente:$n[@máquina] "
                                            "(ou agente:<provedor>) ou conversa:<provedor>:<id>")
    reminder.add_argument("--data", help="AAAA-MM-DD ou \"AAAA-MM-DD HH:MM\", no fuso desta máquina; "
                                         "o lembrete só aparece a partir dela")
    reminder.add_argument("--tarefa", help="Tarefa de origem, informativa")
    reminder.add_argument("--origem", choices=["agente", "pedido"], default="pedido",
                          help="agente quando criado sem pedido da pessoa")
    reminder.add_argument("--todos", action="store_true", help="Inclui concluídos e os de outras máquinas e datas")
    routine = sub.add_parser("rotina", help="Rotinas: o que se repete, com a próxima e a última vez; não agenda nem dispara")
    routine.add_argument("acao", nargs="?", default="lista", choices=["lista", "definir", "registrar", "decidir", "itens", "disparo"])
    routine.add_argument("nome", nargs="?", help="Nome da rotina; em decidir, o id da vez ou do item; em itens, a frente ou pessoa")
    routine.add_argument("--quando", help='"todo-dia 07:00", "qua 16:00", "seg,ter 22:30-06:30", "sab", "a-cada 5min", "entregas", "sem-dia" ou "" com horário a definir')
    routine.add_argument("--quem", choices=["pessoa", "pedido", "agente"], help="pedido: o agente, quando a pessoa pede")
    routine.add_argument("--onde", help="Onde acontece, como casa ou trabalho; em disparo, o agendador: windows, claude ou github")
    routine.add_argument("--frente", help='Frente que cuida da rotina; "" tira')
    routine.add_argument("--desligada", action="store_true", help="Em disparo: o agendador está com ela desligada")
    routine.add_argument("--proxima", help="Em disparo: a próxima vez que o agendador mostra, AAAA-MM-DD HH:MM")
    routine.add_argument("--situacao", choices=["ativa", "desligada", "proposta", "encerrada"],
                         help="desligada: existe, mas falta ligar; só a ativa entra na semana")
    routine.add_argument("--nota", help="Observação curta")
    routine.add_argument("--inicio", help="Primeiro dia em que a rotina vale: AAAA-MM-DD")
    routine.add_argument("--marcada", help='Próxima data da rotina sem dia fixo: AAAA-MM-DD ou AAAA-MM-DD HH:MM; "" tira a data')
    routine.add_argument("--resultado", help="O que saiu desta vez, em uma linha")
    routine.add_argument("--falhou", action="store_true", help="A vez falhou; o motivo vai em --resultado")
    routine.add_argument("--pendente", help="O que ficou para depois")
    routine.add_argument("--decisao", help="O que a pessoa precisa decidir")
    routine.add_argument("--tarefas", nargs="+", help="Cards que nasceram desta vez: @n ou id")
    routine.add_argument("--documento", help="Endereço http(s) do documento; com --confidencial, o arquivo deste computador")
    routine.add_argument("--confidencial", action="store_true", help="Guarda o arquivo só na base confidencial desta máquina")
    routine.add_argument("--data", help="Quando aconteceu: AAAA-MM-DD ou AAAA-MM-DD HH:MM; em disparo, quando foi conferida; padrão agora")
    routine.add_argument("--resposta", help="O que a pessoa decidiu; em item: aceito, descartado ou depois")
    routine.add_argument("--itens", help="Arquivo JSON com a lista do que a vez trouxe")
    routine.add_argument("--rodada", help="Identificador da rodada; repetir a mesma não grava de novo")
    plan = sub.add_parser("plano", help="Tela Uso e atividade: metas de uso por dia, próximo card de cada plano, contas e limites")
    plan.add_argument("acao", nargs="?", default="mostrar",
                      choices=["mostrar", "uso", "limites", "adicionar-conta", "remover-conta"])
    plan.add_argument("--data", help="Primeiro dia mostrado; padrão hoje")
    plan.add_argument("--conta", help="Nome da conta, como aparece na tela")
    plan.add_argument("--usado", type=float, help="Percentual usado do limite semanal; sem ele, guarda só a renovação")
    plan.add_argument("--renova", help="Renovação semanal: AAAA-MM-DD HH:MM, no fuso desta máquina")
    plan.add_argument("--usado-5h", type=float, help="Percentual usado do limite de 5 horas")
    plan.add_argument("--renova-5h", help="Renovação do limite de 5 horas: AAAA-MM-DD HH:MM")
    plan.add_argument("--desenvolver", type=float, help="Limite de desenvolvimento, em percentual usado")
    plan.add_argument("--maximo", type=float, help="Limite máximo, em percentual usado")
    checking = sub.add_parser("termos", help="Confere, só lendo, se os dados já gravados do Tasks citam termos restritos",
                              description="Procura os termos da lista configurada nos arquivos gravados do Tasks neste PC. Mostra só o tipo, o "
                                          "número do card e a quantidade; não grava nada. Não confere o histórico do Git, o complemento "
                                          "confidencial nem o conteúdo de imagens, PDF e outros binários, contados em nao_conferidos.")
    checking.add_argument("acao", choices=["conferir"])
    usage = sub.add_parser("uso", help="Uso das contas do Claude: estimativa, leitura real, meta do dia e ordem de uso")
    usage.add_argument("acao", nargs="?", default="mostrar", choices=["mostrar", "atualizar", "conta", "leitura", "calibrar", "erro", "copias"])
    usage.add_argument("--previa", action="store_true", help="copias: mostra o que anularia, sem gravar")
    usage.add_argument("--conta", help="Nome da conta; em `conta`, nomeia a que está conectada")
    usage.add_argument("--id", dest="identidade", help="Identificador mostrado em sem_nome, para nomear outra conta")
    order = usage.add_mutually_exclusive_group()
    order.add_argument("--reserva", dest="reserva", action="store_true", default=None, help="Conta maior, usada por último, com meta do dia")
    order.add_argument("--primeiro", dest="reserva", action="store_false", help="Conta gasta primeiro, até 100%%")
    usage.add_argument("--usado", type=float, help="Percentual usado da semana; sem ele, guarda só a renovação")
    usage.add_argument("--renova", help="Renovação da semana: AAAA-MM-DD HH:MM, no fuso desta máquina")
    usage.add_argument("--usado-5h", type=float, help="Percentual usado do limite de 5 horas")
    usage.add_argument("--renova-5h", help="Renovação do limite de 5 horas: AAAA-MM-DD HH:MM")
    usage.add_argument("--dias", type=int, default=7, help="Período de `erro`")
    agent = sub.add_parser("agente", help="Agentes $n: a frente de trabalho de cada chat, entre Claude e Codex")
    agent.add_argument("acao", choices=["lista", "mostrar", "atual", "vincular", "frente",
                                        "concluir", "retomar", "unir", "cargo"])
    agent.add_argument("numero", nargs="?", help="$n do agente; sem ele, o agente desta conversa")
    agent.add_argument("destino", nargs="?", help="unir: $n que fica com os chats do primeiro; cargo: desenhista de telas ou desenvolvedor")
    agent.add_argument("--previa", action="store_true", help="unir: mostra o que muda sem gravar")
    agent.add_argument("--mesmo-trabalhando", action="store_true", help="unir: segue mesmo com um deles em uso")
    agent.add_argument("--tarefa", help="Tarefa (@n) da nova frente")
    agent.add_argument("--todos", action="store_true", help="Inclui concluídos e mesclados")
    front = sub.add_parser("frente", help="Frentes de trabalho e o plano de cada uma, com os cards em ordem")
    front.add_argument("acao", choices=["list", "mostrar", "continuar", "definir", "escrever", "incluir", "retirar",
                                       "sem-plano", "excluir", "restaurar", "fila", "pausar", "retomar", "caixa", "devolver", "rodar",
                                       "planos", "plano-criar", "plano-mudar", "plano-descartar", "renomear", "quem", "fichas", "donas", "decidir", "depois"])
    front.add_argument("--apply", action="store_true", help="donas: grava a frente dona nos cards antigos; sem ele, só conta")
    front.add_argument("--numero", type=int, help="plano-mudar, plano-descartar, incluir e retirar: número do plano; incluir e retirar sem ele usam o 1")
    front.add_argument("--titulo", help="plano-criar e plano-mudar: título do plano")
    front.add_argument("--descricao", help="plano-criar e plano-mudar: descrição do plano")
    front.add_argument("--situacao", help="plano-mudar: planejando, pausado ou - para tirar")
    front.add_argument("--mover", action="store_true", default=None, help="incluir: aceita o card que está em outro plano e o muda de lugar")
    front.add_argument("--continuo", action="store_true", help="rodar: não termina; olha a fila de novo a cada minuto")
    front.add_argument("nome", nargs="?", help="Nome da frente (+Tasks) ou $n do agente dono; quem: o assunto")
    front.add_argument("card", nargs="?", help="incluir, retirar, depois e devolver: @n do card; renomear: o nome novo")
    front.add_argument("--previa", action="store_true", default=None, help="renomear: mostra o que muda, sem gravar")
    front.add_argument("--posicao", help="incluir: número, agora, seguida (depois do card atual) ou fim; padrão fim")
    front.add_argument("--agente", help="definir: $n do agente dono")
    front.add_argument("--desenvolvedor", help="definir: liga o segundo papel, com $n ou novo; - volta a um agente só")
    front.add_argument("--copia", help="restaurar: outra cópia guardada, pelo nome listado em `outras`")
    front.add_argument("--substituir", action="store_true", help="restaurar: põe a cópia no lugar da frente atual")
    front.add_argument("--cor", help="definir: cor do coordenador nas telas; sem ela, o programa escolhe uma livre")
    front.add_argument("--emoji", help="definir: marca da frente no nome do chat do dono, uma para cada frente; - apaga")
    front.add_argument("--cuida", help="definir: uma linha com os assuntos da frente, que frente quem procura; - apaga")
    front.add_argument("--papel", choices=["coordenador", "desenvolvedor"], help="continuar: papel que este chat assume")
    front.add_argument("--estado", choices=["conferir", "bloqueada", "plano"], help="devolver: como o card volta ao coordenador")
    front.add_argument("--texto", help="devolver: resumo da entrega, pergunta ou motivo; depois: a versão")
    front.add_argument("--repo-dir", help="devolver: pasta do repositório da entrega; padrão, a atual")
    front.add_argument("--mensagem", help="devolver: mensagem do commit; padrão, o título do card")
    front.add_argument("--assunto", help="definir: assunto dos cards da frente; escrever: pasta da frente no Docs")
    front.add_argument("--documento", action="append", help="definir: página do Docs que o chat novo lê, repetível")
    front.add_argument("--plano", metavar="ARQUIVO", help="definir: JSON do plano fechado; substitui os cards do anterior")
    front.add_argument("--conversa", help="escrever: id da conversa do planejamento; padrão, esta")
    front.add_argument("--desde", help="escrever: início do planejamento, em São Paulo (21:53, 21/12 21:53 ou 2026-12-21 21:53)")
    front.add_argument("--ate", help="escrever: fim do planejamento; padrão, o fim da conversa")
    substep = sub.add_parser("subetapa", help="Subetapas do card, com o estado de cada uma")
    substep.add_argument("id")
    substep.add_argument("acao", choices=["incluir", "marcar", "excluir"])
    substep.add_argument("--titulo", action="append", help="incluir: título da subetapa, repetível")
    substep.add_argument("--numero", type=int, help="marcar e excluir: número da subetapa")
    substep.add_argument("--estado", choices=["pendente", "andamento", "feita"],
                         help="marcar: estado novo; feita, com teste indicado, testa e faz o commit")
    delivery = sub.add_parser("entrega", help="Teste, commit e conferência da task inteira, sem push nem PR")
    delivery.add_argument("id")
    delivery.add_argument("acao", choices=["definir", "fechar", "conferir"])
    delivery.add_argument("--branch", help="definir: branch da task; padrão, a do primeiro commit")
    for command in (substep, delivery):
        command.add_argument("--teste", help="Comando que precisa passar, rodado na raiz do repositório")
        command.add_argument("--arquivo", action="append", help="Arquivo ou pasta que entra no commit, repetível")
        command.add_argument("--mensagem", help="Mensagem do commit; padrão, o título")
        command.add_argument("--repo-dir", default=".")
    resume = sub.add_parser("retomar", help="Contexto das rodadas e conversas de outros agentes nesta tarefa, "
                                            "ou da frente de um agente com $n")
    resume.add_argument("id")
    resume.add_argument("--rodadas", type=int, default=5)
    resume.add_argument("--mensagens", type=int, default=6, help="Últimas mensagens por conversa disponível nesta máquina")
    search = sub.add_parser("search")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--tipo")
    search.add_argument("--coluna")
    search.add_argument("--projeto", help="Inclui as tarefas que herdam o projeto pelo pai")
    search.add_argument("--nivel", choices=["epico", "historia", "tarefa"])
    search.add_argument("--pai")
    search.add_argument("--assunto", help="Assunto próprio, herdado ou secundário; \"-\" traz os cards sem assunto")
    search.add_argument("--tipo-trabalho", type=work_type, choices=[*TIPOS_TRABALHO, "-"], help="\"-\" traz os cards sem tipo")
    search.add_argument("--limit", type=int, default=20)
    recent = sub.add_parser("recent")
    recent.add_argument("--limit", type=int, default=10)
    queue = sub.add_parser("fila", help="Próximas tarefas a começar: prioridade e última alteração")
    queue.add_argument("--limit", type=int, default=3)
    queue.add_argument("--recorte", choices=["trabalho", "pessoal"])
    review = sub.add_parser("review", help="Perguntas abertas por destinatário, prazos e tarefas paradas")
    review.add_argument("--sobre", help="Mostra as perguntas abertas ligadas à tarefa e à sua hierarquia")
    add = sub.add_parser("add", help="Cria tarefa com campos já interpretados pelo agente",
                         formatter_class=argparse.RawDescriptionHelpFormatter, epilog=description_help() + "\n\n" + SESSION_RULE + "\n\n" + epic_context.GUIDANCE)
    add.add_argument("--tipo", required=True)
    add.add_argument("--titulo", required=True, help=TITLE_RULE)
    add.add_argument("--plano", help=PLAN_HELP)
    edit = sub.add_parser("edit", epilog=epic_context.GUIDANCE)
    edit.add_argument("id")
    edit.add_argument("--titulo", help=TITLE_RULE)
    edit.add_argument("--tipo")
    edit.add_argument("--unset", action="append", default=[], help="Remove o campo")
    edit.add_argument("--append", help="Acrescenta linha ao registro da tarefa")
    edit.add_argument("--revision", help="Revisão lida; recusa se a tarefa mudou")
    edit.add_argument("--remover-dependencia", action="append", default=[], metavar="TAREFA",
                      help="Remove uma dependência por id ou @n, repetível. --unset dependencias remove todas.")
    for command in (add, edit):
        command.add_argument("--contexto-epico-decisao", action="store_true", default=None,
                             help="Indica que o épico já tem uma decisão de negócio registrada")
        command.add_argument("--depende-de", action="append", default=[], metavar="TAREFA",
                             help="Acrescenta dependência por id ou @n, repetível")
        command.add_argument("--coluna")
        command.add_argument("--prazo", help="AAAA-MM-DD, DD/MM, hoje, amanhã, +Nd ou dia da semana")
        command.add_argument("--projeto", help="Código de projeto da empresa (ex.: 1234); tira a tarefa do trabalho pessoal. "
                             "Tarefas do YABook e outras pessoais não usam: o vínculo vem de --issue")
        command.add_argument("--demanda")
        command.add_argument("--issue", action="append", help="dono/repo#n, repetível")
        command.add_argument("--ref", action="append", help="confidencial:|yabook:|github:, repetível")
        command.add_argument("--proximo-passo")
        command.add_argument("--descricao", help=("Descrição no contrato Markdown da tarefa nova (veja os modelos abaixo)"
                                                  if command is add else "Objetivo e escopo vigente em Markdown"))
        command.add_argument("--relatorio-conclusao", help="Resumo da entrega, mudanças e validações em Markdown")
        command.add_argument("--prioridade", type=int, choices=range(1, 6), metavar="1-5",
                             help="Prioridade pedida ou confirmada pela pessoa; 1 é a mais urgente")
        command.add_argument("--size", type=int, choices=range(1, 6), metavar="1-5",
                             help="Tamanho na escala de Size das issues (entrega com agentes)")
        command.add_argument("--ficha", help="Texto curto do item na observação da ficha de horas")
        command.add_argument("--aguardando", help="De quem ou do quê a tarefa espera; --unset aguardando encerra")
        command.add_argument("--sobre")
        command.add_argument("--ordem", type=int)
        command.add_argument("--nivel", choices=["epico", "historia", "tarefa"])
        command.add_argument("--pai", help="Id do épico ou da história acima")
        command.add_argument("--assunto", help="Assunto cadastrado (task assunto list); sem ele, segue o do pai"
                             + ("" if command is add else ". --unset assunto volta a seguir o pai"))
        command.add_argument("--assunto-secundario", dest="assuntos_secundarios", action="append", metavar="ASSUNTO",
                             help="Outro assunto em que o card também mexe, repetível"
                             + ("" if command is add else "; a lista nova substitui a anterior. --unset assuntos_secundarios esvazia"))
        command.add_argument("--tipo-trabalho", type=work_type, choices=TIPOS_TRABALHO,
                             help="Sem a opção, card de issue recebe feature ou correcao pelas etiquetas feature e bug")
        command.add_argument("--indicador", choices=[*CATALOG, NO_INDICATOR],
                             help="Troca o indicador que o assunto daria à entrega na retro: "
                             + "; ".join(f"{key} = {item.nome}" for key, item in CATALOG.items()).replace("%", "%%")
                             + f"; {NO_INDICATOR} dispensa" + ("" if command is add else ". --unset indicador volta à regra"))
        command.add_argument("--pessoal", choices=["sim", "nao"], help="Sem a opção, vem calculado; --unset pessoal volta ao cálculo")
    add.add_argument("--body", default="")
    annotations = sub.add_parser("anotacao", help="Cria, edita ou exclui uma anotação numerada")
    annotations.add_argument("id")
    annotations.add_argument("acao", choices=("criar", "editar", "excluir"))
    annotations.add_argument("--numero", type=int)
    annotations.add_argument("--titulo")
    annotations.add_argument("--texto")
    annotations.add_argument("--revision", help="Revisão lida com task show")
    attach = sub.add_parser("anexar", help="Anexa arquivo de até 1 MB à tarefa",
                            epilog=epic_context.GUIDANCE)
    attach.add_argument("id")
    attach.add_argument("arquivo")
    attach.add_argument("--nome", help="Nome apresentado no card")
    visibility = attach.add_mutually_exclusive_group(required=True)
    visibility.add_argument("--local", action="store_true", help="Guarda na base confidencial local")
    visibility.add_argument("--compartilhado", action="store_true", help="Versiona no repositório privado de tarefas")
    attach.add_argument("--revision", help="Revisão lida com task show")
    edit_file = sub.add_parser("editar-anexo", help="Renomeia, substitui ou exclui um anexo da tarefa")
    edit_file.add_argument("id")
    edit_file.add_argument("anexo", help="Chave do anexo (task show)")
    edit_file.add_argument("--nome", help="Nome novo, com a mesma extensão")
    edit_file.add_argument("--arquivo", help="Arquivo que substitui o conteúdo")
    edit_file.add_argument("--excluir", action="store_true", help="Remove o anexo e o arquivo guardado")
    edit_file.add_argument("--revision", required=True, help="Revisão lida com task show")
    general = sub.add_parser("documento-geral", help="Lê, cria ou edita o documento geral de um anexo confidencial; "
                                                     "sem --apply, só mostra a prévia")
    general.add_argument("id")
    general.add_argument("anexo", help="Chave do anexo ou id do documento (doc-…), no task show")
    general.add_argument("--classificacao", choices=("interna", "confidencial", "restrita"))
    text = general.add_mutually_exclusive_group()
    text.add_argument("--resumo", help="Texto em Markdown: cópia do anexo com tarjas, como [cliente]")
    text.add_argument("--arquivo", help="Arquivo Markdown com a cópia do anexo já com as tarjas")
    general.add_argument("--omitido", action="append", help="Categoria de informação tarjada, repetível; a lista nova "
                                                               "substitui a anterior, e \"\" a esvazia")
    general.add_argument("--vincular", metavar="ANEXO", help="Liga a outro anexo um documento que ficou sem vínculo")
    general.add_argument("--excluir", action="store_true", help="Retira o documento geral; o original não muda")
    general.add_argument("--revision", help="Revisão lida com task show")
    general.add_argument("--apply", action="store_true")
    general.add_argument("--approval-hash")
    download = sub.add_parser("baixar-anexo", help="Copia um anexo para um caminho novo")
    download.add_argument("id")
    download.add_argument("anexo")
    download.add_argument("--output", required=True)
    paper = sub.add_parser("documento", help="Páginas do Docs ligadas ao card, e a passagem dos anexos para o Docs")
    paper.add_argument("acao", choices=["ver", "ligar", "desligar", "transferir", "retirar"])
    paper.add_argument("alvo", nargs="*", help="ver: card ou página; ligar e desligar: card e pagina.md[#secao]; "
                                               "transferir e retirar: cards, ou nenhum para todos")
    paper.add_argument("--assunto", help="transferir: pasta do Docs, quando o assunto do card não diz qual é")
    paper.add_argument("--confidenciais", action="store_true", help="transferir: inclui os confidenciais, com o ok da pessoa")
    paper.add_argument("--conferi", action="append", default=[], metavar="CHAVE",
                       help="Anexo que a pessoa abriu e liberou, repetível")
    paper.add_argument("--apply", action="store_true", help="Executa a lista que a pessoa aprovou")
    paper.add_argument("--approval-hash")
    subject = sub.add_parser("assunto", help="Lista de assuntos dos cards e o documento principal de cada um")
    subject.add_argument("acao", choices=["list", "ler", "gravar", "definir", "excluir"])
    subject.add_argument("nome", nargs="?", help="Nome do assunto, ou uma palavra dele")
    subject.add_argument("--output", help="ler: salva o documento num arquivo novo em vez de mostrar o texto")
    subject.add_argument("--arquivo", help="gravar: arquivo com o conteúdo novo do documento inteiro")
    subject.add_argument("--versao", help="gravar: versão devolvida por ler; recusa se o documento mudou")
    subject.add_argument("--novo-nome", help="definir: renomeia o assunto; os cards dele continuam ligados")
    subject.add_argument("--documento", metavar="@N:ANEXO", help="definir: anexo de texto compartilhado do card")
    subject.add_argument("--termo", action="append", help="definir: palavra que cita o assunto, repetível; a lista nova "
                                                         "substitui a anterior")
    subject.add_argument("--excecao", action="append", help="definir: expressão que não conta, repetível; \"\" esvazia")
    forget = sub.add_parser("forget", help="Arquiva sem apagar")
    forget.add_argument("id")
    forget.add_argument("--motivo")
    start = sub.add_parser("start", help="Define a tarefa ativa")
    start.add_argument("id", nargs="?")
    start.add_argument("--sem-tarefa", action="store_true",
                       help="Segue esta sessão sem tarefa, sem atribuir horas")
    ask = sub.add_parser("ask", help="Registra pergunta pendente do agente")
    ask.add_argument("pergunta")
    ask.add_argument("--sobre")
    for command in (ask, edit):
        command.add_argument("--destinatario", help="Você (padrão) ou nome de quem deve responder")
        command.add_argument("--enviada-em", help="Data em que a pessoa enviou a pergunta")
    answer = sub.add_parser("answer", help="Responde uma pergunta, ou marca como respondida a decisão que a pessoa respondeu em outra conversa; sem nada, lista as decisões abertas")
    answer.add_argument("id", nargs="?", help="Card da pergunta ou chave da decisão")
    answer.add_argument("resposta", nargs="?")
    answer.add_argument("--desfazer", action="store_true", help="Traz de volta a decisão marcada")
    answer.add_argument("--revision", help="Revisão lida; recusa se a pergunta mudou")
    answer.add_argument("--proximo-passo", help="Atualiza a próxima ação confirmada da tarefa vinculada")
    decision = sub.add_parser("decisao", help="Decisão que espera pela pessoa, em campos curtos; só nesta máquina e nas frentes de tasks.decisoes_gravadas")
    decision.add_argument("acao", choices=["gravar", "retirar", "contagem"])
    decision.add_argument("chave", nargs="?", help="Em retirar: a decisão gravada")
    decision.add_argument("--pergunta", help="Uma frase, terminada em interrogação; até 140 caracteres")
    decision.add_argument("--sobre", help="Do que se trata; até 200")
    decision.add_argument("--recomendacao", help="O que você recomenda; até 140")
    decision.add_argument("--se-sim", help="O que acontece se a pessoa disser sim; até 140")
    decision.add_argument("--se-nao", help="Só quando recusar tem custo; até 140")
    decision.add_argument("--tarefa", help="Card: @n ou id")
    decision.add_argument("--prazo", help="AAAA-MM-DD")
    decision.add_argument("--no-lugar", metavar="CHAVE", help="Decisão gravada que esta substitui")
    log = sub.add_parser("log", help="Lança horas manuais")
    log.add_argument("id")
    log.add_argument("horas", nargs="?")
    log.add_argument("obs", nargs="?")
    log.add_argument("--data")
    log.add_argument("--inicio", help="Início do intervalo em HH:MM")
    log.add_argument("--fim", help="Fim do intervalo em HH:MM")
    log.add_argument("--observacao", help="Observação para lançamento com horário")
    sub.add_parser("sync", help="Commit local, pull com rebase e push")
    sub.add_parser("sync-background", help="Processa a fila local de sincronização do Tasks")
    clean = sub.add_parser("clean", help="Faxina: concluídas antigas e duplicatas")
    clean.add_argument("--days", type=int, default=30)
    clean.add_argument("--apply", action="store_true")
    sheet = sub.add_parser("sheet", help="Ficha de horas sugerida do dia ou da semana")
    sheet.add_argument("--data", help="Dia de referência; padrão hoje")
    sheet.add_argument("--semana", action="store_true")
    history = sub.add_parser("events", help="Histórico de ações")
    history.add_argument("--pending", action="store_true", help="Só ações do quadro não analisadas")
    history.add_argument("--limit", type=int, default=30)
    analyze = sub.add_parser("analyze", help="Registra a análise de ações do quadro")
    analyze.add_argument("--id", action="append", required=True)
    analyze.add_argument("--resultado", required=True)
    batch = sub.add_parser("lote", help="Várias ações de card numa chamada só; grava só se todas passarem na conferência")
    batch.add_argument("--input", default="-", help="JSON com a lista de ações; - lê a entrada padrão")
    capture = sub.add_parser("capture", help="Cria ou atualiza em lote as tarefas levantadas de uma conversa",
                             formatter_class=argparse.RawDescriptionHelpFormatter,
                             epilog=description_help() + "\n\n" + SESSION_RULE)
    capture.add_argument("--input", required=True, help="JSON com itens, perguntas, ativa e horas")
    capture.add_argument("--apply", action="store_true", help="Grava; na política manual exige --approval-hash")
    capture.add_argument("--approval-hash", help="Hash da prévia apresentada")
    retroactive = sub.add_parser("retroativo", help="Consulta ou atribui janelas anteriores à primeira escolha da sessão")
    retroactive.add_argument("--sessao", required=True, help="Identificador da sessão no aviso do hook")
    retroactive.add_argument("--apply", action="store_true", help="Atribui as janelas pendentes na Ficha")
    retroactive.add_argument("--approval-hash", help="Hash da prévia aprovada na política manual")
    retroactive.add_argument("--tarefa", help="Lança nesta tarefa todas as horas guardadas do chat, inclusive de dias anteriores")
    retroactive.add_argument("--descartar", action="store_true", help="Não conta as horas guardadas; o chat segue sem tarefa")
    board = sub.add_parser("board", help="Site local: --serve inicia o servidor; --output gera cópia estática")
    board.add_argument("--serve", action="store_true", help="Serve em 127.0.0.1 até Ctrl+C")
    board.add_argument("--port", type=int, help="Porta; padrão `tasks.port` ou 8765")
    board.add_argument("--output", help="Arquivo ou pasta da cópia estática somente leitura")
    flow = sub.add_parser("issue", help="Cria a issue no Project (criar) ou avança a tarefa dela: inicio, revisao ou integrado")
    flow.add_argument("acao", nargs="?", choices=["criar"],
                      help="Cria a issue no GitHub com Project, Size, Status, sub-issue e card; com --ref, completa uma existente")
    flow.add_argument("--titulo")
    flow.add_argument("--corpo", help="Arquivo Markdown com a descrição da issue")
    flow.add_argument("--label", action="append", default=[], help="Label oficial; repita para mais de uma")
    flow.add_argument("--size", type=int, choices=range(1, 6))
    flow.add_argument("--pai", help="Épico ou história: @n ou dono/repo#n")
    flow.add_argument("--tarefa", help="Tarefa aberta sem issue que recebe esta issue, em vez de um card novo")
    flow.add_argument("--repo", help="dono/nome; padrão: remoto origin")
    flow.add_argument("--projeto", help="Id do Project; padrão: project_id de .yabook/issue-project.json")
    flow.add_argument("--status", help="Opção de Status; padrão: a coluna de entrada, ou a de épicos com a label epic")
    flow.add_argument("--plano", help="criar: " + PLAN_HELP)
    flow.add_argument("--responsavel", help="Login do GitHub")
    flow.add_argument("--ref", help="dono/repo#n ou URL da issue do Gitea; padrão: branch atual e remoto origin")
    flow.add_argument("--gitea-estado", choices=["backlog", "andamento", "testes", "concluido"])
    flow.add_argument("--gitea-size", type=int, choices=range(1, 6))
    flow.add_argument("--fase", choices=["inicio", "revisao", "integrado"])
    flow.add_argument("--registro", help="Texto do registro; padrão conforme a fase")
    flow.add_argument("--pr", help="Número ou URL do PR")
    flow.add_argument("--aguardar-merge", type=int, default=0, metavar="SEGUNDOS", help="Com --pr, espera o merge automático")
    flow.add_argument("--repo-dir", default=os.getcwd(), help="Checkout usado para branch, remoto e gh")
    flow.add_argument("--size-da-issue", action="store_true", help="Copia o Size da issue no Project para a tarefa")
    flow.add_argument("--criar", action="store_true", help="Garante a tarefa da issue. Sem fase, cria no Backlog sem ativar")
    mirror = sub.add_parser("espelhar", help="Publica papel e size das tarefas no GitHub Project da issue")
    mirror.add_argument("--simular", action="store_true", help="Mostra o que mudaria, sem gravar no Project")
    hours = sub.add_parser("horas", help="Corrige horas capturadas: mover janelas de um dia entre tarefas")
    hours.add_argument("acao", choices=["mover"])
    hours.add_argument("--data", required=True, help="AAAA-MM-DD, DD/MM ou hoje")
    hours.add_argument("--de", required=True, help="Tarefa de origem (id ou @n)")
    hours.add_argument("--para", required=True, help="Tarefa de destino (id ou @n)")
    hours.add_argument("--janelas", help="Inícios separados por vírgula (ex.: 09:00,09:15); padrão: todas do dia")
    sub.add_parser("estimativa", help="Size das tarefas concluídas comparado às horas registradas")
    calibrar = sub.add_parser("calibrar", help="Consultar sugestões, aprender por escopo e propor mudança de contrato")
    calibrar.add_argument("acao", choices=["sugerir", "regras", "definir", "delegar", "desativar", "reverter", "propor-contrato"])
    calibrar.add_argument("--escopo", help="dono/repositório ou projeto:código")
    from tasks_runtime.calibration import FACTORS
    calibrar.add_argument("--fator", action="append", choices=FACTORS, default=[])
    calibrar.add_argument("--size", type=int)
    calibrar.add_argument("--motivo")
    for command in (add, edit, start, flow):
        command.add_argument("--fator-size", action="append", choices=FACTORS)
        command.add_argument("--motivo-size")
    for command in (edit, flow):
        command.add_argument("--cobertura-size", choices=["completa", "parcial"])
    edit.add_argument("--motivo-conclusao", choices=["entregue", "repassada", "cancelada"])
    edit.add_argument("--repassada-para", help="Pessoa que recebeu a tarefa repassada")
    edit.add_argument("--reestimar", help="Motivo para reestimar quando o escopo mudou")

    split = sub.add_parser("dividir-issues", help="Tarefa com várias issues vira mãe de uma tarefa por issue")
    split.add_argument("--apply", action="store_true", help="Grava a divisão; sem a opção, só mostra a prévia")
    number = sub.add_parser("numerar", help="Numera (@n) as tarefas sem número pela ordem de criação")
    number.add_argument("--corrigir", action="store_true", help="Renumera também os números repetidos")
    policy = sub.add_parser("policy")
    policy.add_argument("mode", choices=["automatic", "manual"])
    return parser


FIELDS = ("coluna", "prazo", "projeto", "demanda", "sobre", "ordem", "nivel", "pai", "assunto", "assuntos_secundarios", "tipo_trabalho", "indicador", "ficha", "aguardando", "descricao", "relatorio_conclusao", "prioridade", "size", "contexto_epico_decisao")


def fields(args, existing=None):
    result = {k: getattr(args, k) for k in FIELDS if getattr(args, k, None) is not None}
    if getattr(args, "pessoal", None) is not None:
        result["pessoal"] = args.pessoal == "sim"
    if getattr(args, "proximo_passo", None) is not None:
        result["proximo_passo"] = args.proximo_passo
    for key, flag in (("issue", "issue"), ("refs", "ref")):
        values = getattr(args, flag, None)
        if values:
            result[key] = list(dict.fromkeys((existing or {}).get(key, []) + values))
    return result


def subject_command(args, store, cfg, tasks):
    from tasks_runtime import subjects
    allowed = dict(list=(), ler=("output",), gravar=("arquivo", "versao"), definir=("termo", "excecao", "documento", "novo_nome"), excluir=())
    extra = [key for key in ("output", "arquivo", "versao", "termo", "excecao", "documento", "novo_nome")
             if getattr(args, key) is not None and key not in allowed[args.acao]]
    if extra:
        raise ValueError("--%s não vale em assunto %s" % (extra[0].replace("_", "-"), args.acao))
    if args.acao == "list":
        return dict(assuntos=subjects.listing(store))
    if not args.nome:
        raise ValueError("Informe o nome do assunto")
    if args.acao == "definir":
        return subjects.define(store, args.nome, args.termo, args.excecao, args.documento, args.novo_nome)
    if args.acao == "excluir":
        return subjects.delete(store, args.nome)
    if args.acao == "gravar":
        path = Path(args.arquivo or "").expanduser()
        if not args.arquivo or not path.is_file():
            raise ValueError("Informe --arquivo com o conteúdo novo do documento")
        return subjects.save(tasks, args.nome, path.read_bytes(), args.versao)
    result = subjects.read(store, cfg, args.nome)
    if args.output:
        path = Path(args.output).expanduser()
        try:
            with path.open("x", encoding="utf-8", newline="") as file:
                file.write(result.pop("texto"))
        except FileExistsError as error:
            raise ValueError("O caminho de saída já existe") from error
        result["arquivo"] = str(path.resolve())
    return result


def resume_agent(data, store, cfg):
    """Agente dono de frente retoma pelo plano; os outros, pela frente e pelas rodadas."""
    from tasks_runtime import agents
    ref = agents.reference(data)
    try:
        from tasks_runtime import front_queue, fronts
    except ImportError:  # plugins separados: sem a parte de Agentes não há plano de frente
        return agents.resume(store, ref)
    front = fronts.of_agent(store, data)
    return front_queue.view(store, front["nome"], cfg.get("machine"), ref) if front else agents.resume(store, ref)


def assume_agent(number, origin, store, cfg, tasks):
    """Liga a conversa que chamou ao agente `$n`; o card atual do plano, ou a frente dele, vira a tarefa ativa."""
    from tasks_runtime import agents
    if origin.get("sub"):
        raise ValueError("Subagente não troca o agente do chat; rode pelo chat principal")
    with store.lock():
        data, warning = agents.bind(store, number, origin["provedor"], cfg.get("machine"), origin["conversa"])
        resumed = resume_agent(data, store, cfg)
        session = store.root / "local" / "sessoes" / (origin["sessao"] + ".json")
        try:
            state = json.loads(session.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        state.update(agente_id=data["numero"], agente_ref=agents.reference(data))
        active = (resumed.get("atual") or {}).get("id") or data.get("frente")
        if resumed.get("papel") == "coordenador":
            active = None  # o card atual é do desenvolvedor; as rodadas daqui não são dele
        elif resumed.get("papel"):
            active = (resumed["atual"] or {}).get("id")  # sem fila, não volta a uma task antiga
        # O desenvolvedor troca de task a cada `continuar`; manter a anterior poria as rodadas no card errado.
        if active and store.exists(active) and (resumed.get("papel") or not state.get("ativa")):
            state["ativa"] = active
        session.parent.mkdir(parents=True, exist_ok=True)
        session.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tasks._event("agente_vincular", alvo=data["numero"])
    if warning and "avisos" in resumed:
        resumed["avisos"].append(warning)
    result = dict(agente=data["numero"], frente=data.get("frente"), retomar=resumed)
    return dict(result, aviso=warning) if warning else result


def merge_agents(args, store, tasks):
    """`agente unir $duplicado $n`: o registro duplicado do mesmo chat volta a um número só (#1048)."""
    from tasks_runtime import agents
    if not args.numero or not args.destino:
        raise ValueError("Informe o duplicado e o agente que fica: agente unir $107 $89")
    try:
        from tasks_runtime import fronts
    except ImportError:  # plugins separados: sem a parte de Agentes não há dono de frente
        fronts = None
    with store.lock():
        front = fronts and fronts.of_agent(store, agents.get(store, args.numero))
        if front:
            raise ValueError("$%d é da frente %s; quem tem frente fica com o número: inverta a ordem"
                             % (agents.get(store, args.numero)["numero"], front["nome"]))
        result = agents.merge(store, args.numero, args.destino, args.previa, args.mesmo_trabalhando)
    if not args.previa:
        tasks._event("agente_unir", alvo=result["para"])
    return result


def agent_command(args, store, cfg, tasks):
    """Agentes `$n` (#693): a conversa que chamou vem do hook, por `local/chamadas.jsonl`."""
    from tasks_runtime import agents
    if args.acao == "lista":
        return agents.listing(store, args.todos)
    if args.acao == "unir":
        return merge_agents(args, store, tasks)
    if args.acao == "cargo":  # o coordenador muda o cargo de outro chat; ele recebe a ficha na próxima mensagem
        from tasks_runtime import team
        if not args.numero:
            raise ValueError("Informe o $n e o cargo: agente cargo '$n' desenhista")
        cargo, front = team.role(args.destino or "", team.front_names(store))
        if cargo not in team.ROLES:
            raise ValueError(team.unknown(args.destino) if cargo is None else
                             "coordenador do +X é do próprio chat: \"YABook assume coordenador do +X\" ou frente definir +X --agente")
        with store.lock():
            data, changed = team.give(store, agents.get(store, args.numero), cargo, "coordenador", front_name=front,
                                      machine=cfg.get("machine"))
        if not changed:  # o mesmo cargo na mesma frente: nada gravado, e a ficha não é mandada de novo
            return dict(agente=agents.reference(data), equipe=data["equipe"], ficha_pendente=bool(data.get(team.PENDING)),
                        aviso="O agente já tem este cargo nesta frente; nada mudou.")
        tasks._event("agente_cargo", alvo=data["numero"])
        return dict(agente=agents.reference(data), equipe=data["equipe"], ficha_pendente=True)
    origin = agents.caller(store)
    current = agents.find_chat(store, origin.get("provedor"), origin.get("conversa"))
    number = args.numero or (agents.reference(current) if current else origin.get("agente_id"))
    if args.acao == "atual":
        if not origin:
            raise ValueError("Conversa não identificada: rode pelo chat com o plugin YABook ativo")
        return dict(conversa=origin, agente=agents.get(store, number) if number else None)
    if args.acao == "vincular":
        if not args.numero:
            raise ValueError("Informe o $n do agente a assumir")
        if not origin.get("conversa"):
            if len(agents.recent_callers(store)) > 1:
                raise ValueError("Outra conversa chamou o Tasks agora; rode o vincular de novo em alguns segundos")
            raise ValueError("Conversa não identificada: rode pelo chat com o plugin YABook ativo")
        return assume_agent(args.numero, origin, store, cfg, tasks)
    if not number:
        raise ValueError("Informe o $n do agente")
    if args.acao == "mostrar":
        return agents.get(store, number)
    if args.acao == "retomar":
        tasks._event("retomar", alvo=agents.get(store, number)["numero"])
        return resume_agent(agents.get(store, number), store, cfg)
    task = store.resolve(args.tarefa) if args.tarefa else None
    if args.acao == "frente":
        if not task:
            raise ValueError("Informe --tarefa com a nova frente")
        store.get(task)
        result = agents.update(store, number, front=task)
    else:
        result = agents.update(store, number, conclude=True)
    tasks._event("agente_" + args.acao, alvo=result["numero"])
    return result


def front_command(args, store, cfg, tasks):
    """Frentes (#964): o plano é dado do Tasks, e a etapa de cada item vem do card."""
    from tasks_runtime import agents, front_choice, front_queue, fronts
    texts = ("titulo", "descricao", "documento")
    allowed = dict(incluir=("posicao", "numero", "mover"), retirar=("numero",), definir=("agente", "desenvolvedor", "assunto", "documento", "plano", "cor", "emoji", "cuida"),
                   **{"plano-criar": texts, "plano-mudar": texts + ("numero", "situacao"), "plano-descartar": ("numero",)},
                   continuar=("papel",), devolver=("estado", "texto", "repo_dir", "mensagem"), depois=("texto",),
                   escrever=("assunto", "conversa", "desde", "ate"), renomear=("previa",))
    extra = [key for key in ("posicao", "agente", "desenvolvedor", "papel", "estado", "texto", "repo_dir", "mensagem", "assunto", "documento", "plano",
                             "cor", "emoji", "cuida", "conversa", "desde", "ate", "numero", "titulo", "descricao", "situacao", "mover", "previa")
             if getattr(args, key) is not None and key not in allowed.get(args.acao, ())]
    if extra:
        raise ValueError("--%s não vale em frente %s" % (extra[0].replace("_", "-"), args.acao))
    if args.continuo and args.acao != "rodar":
        raise ValueError("--continuo vale só em frente rodar")
    if args.apply and args.acao != "donas":
        raise ValueError("--apply vale só em frente donas")
    if args.acao == "donas":
        if args.nome:
            raise ValueError("frente donas vale para todas as frentes; tire o nome")
        from tasks_runtime import front_owner
        result = front_owner.fill(store, args.apply)
        if result.get("gravados"):
            tasks._event("frente_donas", gravados=result["gravados"])
        return result
    if args.acao == "renomear" and not args.card:
        raise ValueError("Informe o nome atual e o novo: frente renomear +Antigo +Novo")
    if bool(args.card) != (args.acao in ("incluir", "retirar", "devolver", "renomear", "depois")) and args.acao != "quem":
        raise ValueError("Informe a frente e o card" if not args.card else "frente %s não recebe card" % args.acao)
    if args.acao == "list":
        return dict(frentes=fronts.listing(store))
    if args.acao == "quem":
        return fronts.who(store, " ".join(filter(None, (args.nome, args.card))), cfg.get("machine"))
    if args.acao == "fichas":
        from tasks_runtime import role_sheet
        return dict(markdown=role_sheet.board(store, cfg.get("machine"), Path(args.config).expanduser().parent / role_sheet.LOCAL_NAME))
    if args.acao == "definir":
        plan = None
        if args.plano:
            try:
                plan = json.loads(Path(args.plano).expanduser().read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as error:
                raise ValueError("Não foi possível ler o plano: %s" % error) from None
        result = fronts.define(store, args.nome, agent=args.agente, subject=args.assunto, documents=args.documento, plan=plan,
                               developer=args.desenvolvedor, machine=cfg.get("machine"), color=args.cor, cares=args.cuida,
                               emoji=args.emoji)
        if plan and "cards" in plan:
            result = dict(result, **front_queue.release(tasks, result["nome"]))
    elif not args.nome:
        raise ValueError("Informe o nome da frente")
    elif args.acao == "renomear":
        result = fronts.rename(store, args.nome, args.card, bool(args.previa))
        if args.previa:
            return result
    elif args.acao.startswith("plano"):
        if args.acao != "planos" and args.acao != "plano-criar" and args.numero is None:
            raise ValueError("Informe --numero do plano")
        if args.acao == "planos":
            return dict(planos=fronts.plans(store, args.nome))
        if args.documento and len(args.documento) > 1:
            raise ValueError("O plano tem um documento só")
        document = args.documento[0] if args.documento else None
        if args.acao == "plano-criar":
            result = fronts.create_plan(store, args.nome, args.titulo, args.descricao, document)
        elif args.acao == "plano-mudar":
            result = fronts.change_plan(store, args.nome, args.numero, args.titulo, args.descricao, document, args.situacao)
        else:
            result = fronts.discard_plan(store, args.nome, args.numero)
    elif args.acao == "mostrar":
        return front_queue.view(store, args.nome, cfg.get("machine"))
    elif args.acao == "fila":
        return front_queue.queue(store, args.nome)
    elif args.acao == "caixa":
        return front_queue.inbox(store, args.nome)
    elif args.acao == "sem-plano":
        return dict(cards=fronts.without_plan(store, args.nome))
    elif args.acao == "decidir":
        cards = front_choice.undecided(store, entry=True).get(fronts.find(store, args.nome)["id"], [])
        return dict(cards=[{key: data[key] for key in ("numero", "titulo", "coluna", "issue") if data.get(key)} for data in cards])
    elif args.acao == "depois":
        result = front_choice.postpone(tasks, args.nome, args.card, args.texto)
    elif args.acao == "continuar":
        front = fronts.find(store, args.nome)
        if not front["agente"]:
            raise ValueError("A frente %s não tem agente; informe com task frente definir --agente" % front["nome"])
        if args.papel and not front["desenvolvedor"]:
            raise ValueError("A frente %s tem um agente só; ligue o outro com task frente definir --desenvolvedor" % front["nome"])
        owner = front["agente"]
        if front["desenvolvedor"] and (args.papel == "desenvolvedor" or not args.papel and agents.is_ref(args.nome)
                                       and agents.reference(agents.get(store, args.nome)) == front["desenvolvedor"]):
            owner = front["desenvolvedor"]
        origin = agents.caller(store)
        if origin.get("conversa"):
            return assume_agent(owner, origin, store, cfg, tasks)["retomar"]
        result = front_queue.view(store, front["nome"], cfg.get("machine"), owner)
        result["avisos"].append("Conversa não identificada: rode task agente vincular '%s' para assumir o número." % owner)
        return result
    elif args.acao == "rodar":
        return run_front(args, store, cfg, tasks)
    elif args.acao == "escrever":
        from tasks_runtime import front_plan
        result = front_plan.write(store, args.nome, task_init.read_config(args.config).get("plano"), conversation=args.conversa,
                                  since=args.desde, until=args.ate, subject=args.assunto)
    elif args.acao == "incluir":
        if args.numero not in (None, 1):
            if args.posicao:
                raise ValueError("--posicao vale só no plano 1")
            result = fronts.link(store, args.nome, args.numero, args.card, bool(args.mover))
        else:
            result = fronts.include(store, args.nome, args.card, args.posicao, bool(args.mover))
        front_choice.clear(tasks, args.card)
    elif args.acao == "retirar":
        result = (fronts.withdraw(tasks, args.nome, args.card) if args.numero in (None, 1)
                  else fronts.unlink(store, args.nome, args.numero, args.card))
    elif args.acao in ("pausar", "retomar"):
        result = fronts.pause(store, args.nome, args.acao == "pausar")
    elif args.acao == "devolver":
        result = front_queue.give_back(tasks, args.nome, args.card, args.estado, args.texto, folder=args.repo_dir or ".",
                                       message=args.mensagem, origin=agents.caller(store))
    elif args.acao == "restaurar":
        result = fronts.restore(store, args.nome, args.copia, args.substituir)
    else:
        result = fronts.delete(store, args.nome)
    tasks._event("frente_" + args.acao, alvo=result.get("nome") or result.get("excluida"))
    return result


def run_front(args, store, cfg, tasks):
    """O desenvolvedor sozinho: o programa decide sem modelo e liga cada sessão nova ao `$n` da frente."""
    from tasks_runtime import front_runner, fronts, sync_worker
    config = Path(args.config).expanduser().resolve()
    owner = fronts.find(store, args.nome)["desenvolvedor"]

    def assume(conversation):
        session = hashlib.sha256(conversation.encode()).hexdigest()  # o nome que o hook dá à sessão
        assume_agent(owner, dict(provedor="claude", conversa=conversation, sessao=session), store, cfg, tasks)

    return front_runner.run(tasks, args.nome, continuous=args.continuo, assume=assume,
                            command='"%s" "%s" --config "%s"' % tuple(
                                Path(path).as_posix() for path in (sys.executable, Path(__file__).resolve(), config)),
                            changed=lambda: sync_worker.schedule(machine_config(args.config), args.config))


def docs_folder(args):
    from tasks_runtime import front_plan
    return front_plan.docs_root(task_init.read_config(args.config).get("plano") or {})


def paper_command(args, store, tasks):
    """Ligação entre card e página do Docs, e a passagem dos anexos (#973)."""
    from tasks_runtime import doc_links, doc_transfer
    root, moving = docs_folder(args), args.acao in ("transferir", "retirar")
    if not moving and (args.apply or args.approval_hash or args.conferi or args.assunto or args.confidenciais):
        raise ValueError("documento %s só recebe o card e a página" % args.acao)
    if args.acao == "retirar" and (args.assunto or args.confidenciais):
        raise ValueError("--assunto e --confidenciais são de documento transferir")
    if args.acao == "transferir":
        return doc_transfer.copy(tasks, root, args.alvo, subject=args.assunto, confidential=args.confidenciais,
                                 seen=args.conferi, apply=args.apply, approval_hash=args.approval_hash)
    if args.acao == "retirar":
        return doc_transfer.withdraw(tasks, root, args.alvo, seen=args.conferi, apply=args.apply,
                                     approval_hash=args.approval_hash)
    if len(args.alvo) != (1 if args.acao == "ver" else 2):
        raise ValueError("Informe o card ou a página" if args.acao == "ver" else "Informe o card e a página")
    if args.acao == "ver":
        if args.alvo[0].startswith("@") or re.fullmatch(r"[a-z0-9-]+", args.alvo[0]):
            data = store.get(args.alvo[0])["data"]
            return dict(card=data["id"], documentos=doc_links.of_card(data, root))
        return doc_links.of_page(store, root, args.alvo[0])
    return (doc_links.connect if args.acao == "ligar" else doc_links.disconnect)(tasks, root, *args.alvo)


def delivery_command(args, store, tasks):
    from tasks_runtime import agents, delivery
    allowed = dict(definir=("teste", "arquivo", "branch"), fechar=("mensagem",), conferir=())[args.acao]
    if extra := [key for key in ("teste", "arquivo", "branch", "mensagem") if getattr(args, key) and key not in allowed]:
        raise ValueError("--%s não vale em entrega %s" % (extra[0], args.acao))
    if args.acao == "definir":
        return delivery.define(tasks, args.id, test=args.teste, paths=args.arquivo, branch=args.branch)
    if args.acao == "fechar":
        return delivery.close(tasks, args.id, args.repo_dir, message=args.mensagem, origin=agents.caller(store))
    return delivery.check(store, args.id, args.repo_dir)


def confirm_number(store, tasks, number):
    """Número sem arroba que também é a issue de outro card aberto não muda nada; `@n` é sempre o card."""
    found = [task["data"] for task in store.list()]
    roles = tasks.roles()
    cards = [data for data in found if str(data.get("numero")) == number]
    if len(cards) != 1 or roles.get(cards[0].get("coluna")) not in ("entrada", "pronto"):
        return
    others = [data for data in found if data["id"] != cards[0]["id"] and roles.get(data.get("coluna")) not in ("concluido", "arquivado")
              and any(str(ref).rpartition("#")[2] == number for ref in data.get("issue") or [])]
    if others:
        raise ValueError("%s é o card @%s «%s» (id %s) e também a issue #%s do card @%s «%s» (id %s). "
                         "Nada mudou; repita com start @%s (o card) ou start <id>"
                         % (number, number, cards[0]["titulo"], cards[0]["id"], number, others[0].get("numero"),
                            others[0]["titulo"], others[0]["id"], number))


def run(args):
    if args.command == "model":
        return dict(issue=description_model(), pacote=description_model(package=True))
    if args.command == "init-plan":
        result = task_init.init_plan(args.config, args.repository, args.root, args.machine, args.confidential, args.terms, args.local)
        task_init.write_config(args.output, result)
        return dict(result, output=str(Path(args.output).expanduser().resolve()))
    if args.command == "init-apply":
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        return task_init.init_apply(plan, args.approval_hash, args.config)
    if args.command == "validate":
        store, _ = open_store(args.config)
        store.config()
        errors = []
        tasks = store.list()
        for task in tasks:
            try:
                store.validate(store.normalize(task["data"]))
            except ValueError as exc:
                errors.append(dict(id=task["data"].get("id"), error=str(exc)))
        return dict(ok=not errors, tasks=len(tasks), errors=errors, numeros_repetidos=store.duplicate_numbers())
    if args.command == "policy":
        from tasks_runtime.commands import set_policy
        return set_policy(args.config, args.mode)
    if args.command == "termos":
        from tasks_runtime import terms_check
        return terms_check.run(lambda: machine_config(args.config))
    from tasks_runtime.commands import Tasks, sync, validate_task_details
    store, cfg = open_store(args.config)
    if args.command == "sync-background":
        from tasks_runtime.sync_worker import work
        if cfg.get("repository") and cfg.get("sync_automatico") is not False:
            from tasks_runtime import metrics
            work(store, cfg["repository"], cfg.get("confidential"),
                 lambda: metrics.refresh(store.root, cfg.get("machine"), metrics.stats_path(args.config),
                                         memory_root=cfg.get("memory_root"), lock=store.lock))
        return {}
    tasks = Tasks(store, cfg)
    if args.command == "lote":
        from tasks_runtime import lote
        text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        return lote.apply(json.loads(text.lstrip("\ufeff")), store=store, config_path=args.config,
                          execute=lambda argv: run(parse(argv)))
    from tasks_runtime import agents
    if args.command == "retomar" and agents.is_ref(args.id):
        args.command, args.acao, args.numero, args.tarefa, args.texto, args.todos = "agente", "retomar", args.id, None, None, False
    if args.command == "agente":
        return agent_command(args, store, cfg, tasks)
    if args.command == "frente":
        return front_command(args, store, cfg, tasks)
    if args.command == "start" and args.id and args.id.isdigit():
        confirm_number(store, tasks, args.id)
    for key in ("id", "sobre", "pai"):  # `@n` vira o id da tarefa antes de qualquer serviço
        if isinstance(getattr(args, key, None), str):
            setattr(args, key, store.resolve(getattr(args, key)))
    for key in ("depende_de", "remover_dependencia"):
        if hasattr(args, key):
            setattr(args, key, [store.resolve(ref) for ref in getattr(args, key)])
    if args.command == "subetapa":
        from tasks_runtime import agents, substeps
        return substeps.change(tasks, args.id, args.acao, titles=args.titulo or (), number=args.numero, state=args.estado,
                               test=args.teste, paths=args.arquivo, message=args.mensagem, folder=args.repo_dir,
                               origin=agents.caller(store))
    if args.command == "entrega":
        return delivery_command(args, store, tasks)
    if args.command == "numerar":
        return dict(numeradas=store.number_all(args.corrigir, cfg))
    state = store.root / "local" / "ativa.json"
    if args.command == "summary":
        return tasks.summary(json.loads(state.read_text(encoding="utf-8")) if state.exists() else None)
    if args.command == "memorias":
        from tasks_runtime import memory_links
        if args.acao == "tarefas":
            return memory_links.origins(store).get(args.id, [])
        return memory_links.update(store, cfg.get("memory_root"), args.id, args.memoria, args.acao, args.revision,
                                   origem="agente")
    if args.command == "show":
        result = tasks.show(args.id)
        if result["data"].get("documentos"):
            from tasks_runtime import doc_links
            try:
                result["documentos"] = doc_links.of_card(result["data"], docs_folder(args))
            except ValueError:  # máquina sem o Docs: fica só o endereço, em `data`
                pass
        if args.campos is not None:
            from tasks_runtime.commands import pick_fields
            return pick_fields(result, args.campos)
        return result
    if args.command == "conversas":
        from tasks_runtime import rounds
        if args.issue:
            return rounds.issue_status(store, args.issue, machine=cfg.get("machine") or "local", hours=args.horas or 24 * 7)
        machine = (cfg.get("machine") or "local") if args.desta_maquina else None
        result = dict(conversas=rounds.chats(store, hours=args.horas, machine=machine))
        if args.desta_maquina:  # avisos do painel Agora, mostrados direto à pessoa (#878)
            from tasks_runtime import loose_hours, reviews
            result.update(horas_sem_tarefa=loose_hours.listing(store, cfg), retro=reviews.trigger(store, cfg))
        return result
    if args.command == "revisao":
        from tasks_runtime import reviews
        if args.acao == "gravar":
            if not (args.documento and args.registro):
                raise ValueError("Informe --documento e --registro")
            return reviews.save(store, args.documento, args.registro)
        return reviews.detail(store, args.nome) if args.acao == "ver" else reviews.listing(store)
    if args.command == "metricas":
        from tasks_runtime import metrics
        written = metrics.refresh(store.root, cfg.get("machine"), metrics.stats_path(args.config), force=True,
                                  memory_root=cfg.get("memory_root")) if args.atualizar else []
        result = dict(atualizados=written, resumos=metrics.read(store.root, args.dias, args.maquina))
        if args.atualizar:
            from tasks_runtime import flow
            result["fluxo"] = flow.refresh(store)
        return result
    if args.command == "lembrete":
        from tasks_runtime import reminders
        machine = cfg.get("machine")
        if args.acao == "add":
            if not args.destino:
                raise ValueError("Informe --destino")
            from tasks_runtime.agents import event_fields
            return reminders.create(store.root, machine, args.texto, args.destino, due=args.data,
                                    task=args.tarefa, origin=args.origem, store=store,
                                    author=event_fields(store) or None)
        if args.acao in ("ler", "concluir"):
            if not args.id:
                raise ValueError("Informe o id do lembrete")
            return (reminders.read if args.acao == "ler" else reminders.conclude)(store.root, machine, args.id)
        items = list(reminders.state(store.root).values()) if args.todos else reminders.pending(store.root)
        return dict(maquina=machine, lembretes=sorted(items, key=lambda item: item["criado"]),
                    nesta_maquina=[item["id"] for item in reminders.for_machine(store.root, machine)],
                    nao_entregues=[item["id"] for item in items if not item["exibido"] and not item["concluido"]])
    if args.command == "rotina":
        from tasks_runtime import routines
        from tasks_runtime.commands import parse_date
        machine = cfg.get("machine")
        if args.acao == "definir":
            return routines.define(store, machine, args.nome, args.quando, args.quem, args.onde, args.situacao, args.nota,
                                   parse_date(args.inicio) if args.inicio else args.inicio, args.marcada, args.frente)
        if args.acao == "disparo":
            return routines.dispatch(store, machine, args.nome, args.onde, not args.desligada, args.proxima, args.data)
        if args.acao == "registrar":
            return routines.register(store, machine, args.nome, args.resultado, args.pendente, args.data, args.falhou,
                                     args.tarefas, args.decisao, args.documento, args.confidencial, cfg,
                                     json.loads(Path(args.itens).read_text(encoding="utf-8")) if args.itens else None, args.rodada)
        if args.acao == "decidir":
            return routines.decide(store, machine, args.nome, args.resposta, args.nota)
        if args.acao == "itens":
            return dict(itens=routines.items(store, args.nome))
        return routines.listing(store, cfg)
    if args.command == "plano":
        from tasks_runtime import plan
        from tasks_runtime.commands import parse_date
        machine = cfg.get("machine")
        if args.acao == "uso":
            return plan.record_usage(store, machine, args.conta, args.usado, args.renova, args.usado_5h, args.renova_5h)
        if args.acao in ("adicionar-conta", "remover-conta"):
            change = plan.add_account if args.acao == "adicionar-conta" else plan.remove_account
            return change(store, machine, args.conta)
        if args.acao == "limites":
            return plan.set_limits(store, machine, args.conta, args.desenvolver, args.maximo)
        from tasks_runtime.server import Board
        return Board(store, cfg).plan(parse_date(args.data) if args.data else None)
    if args.command == "uso":
        from tasks_runtime import accounts
        machine = cfg.get("machine")
        if args.acao == "conta":
            return accounts.name_account(store, machine, args.conta, args.identidade, args.reserva)
        if args.acao == "leitura":
            return accounts.record_reading(store, machine, args.conta, args.usado, args.renova, args.usado_5h, args.renova_5h)
        if args.acao == "atualizar":
            return accounts.update(store, machine)
        if args.acao == "calibrar":
            return accounts.calibrate_history(store, machine)
        if args.acao == "copias":
            return accounts.void_copies(store, machine, args.previa)
        return accounts.errors(store, machine, args.dias) if args.acao == "erro" else accounts.overview(store, machine)
    if args.command == "retomar":
        from tasks_runtime import rounds
        data = store.get(args.id)["data"]
        tasks._event("retomar", tarefa=data["id"])
        card = {key: data.get(key) for key in ("id", "numero", "titulo", "coluna", "proximo_passo", "aguardando", "issue")}
        return dict(tarefa=card, **rounds.resume(store, args.id, args.rodadas, args.mensagens))
    if args.command == "search":
        return tasks.search(args.query, args.tipo, args.coluna, args.projeto, args.limit, args.nivel, args.pai, args.assunto,
                            args.tipo_trabalho)
    if args.command == "recent":
        return tasks.recent(args.limit)
    if args.command == "fila":
        from tasks_runtime import choice
        result = tasks.queue(args.limit, args.recorte)
        choice.offer(store, [item["id"] for item in result["tarefas"]])
        return result
    if args.command == "review":
        from tasks_runtime import events
        from tasks_runtime.commands import group_questions
        review = tasks.review()
        if args.sobre:
            questions = tasks.focused_questions(args.sobre, review["perguntas"])
            index = {task["data"]["id"]: task["data"] for task in store.list()}
            target = store.resolve(args.sobre)
            context = epic_context.for_task(index.get(target, {}), index)
            result = dict(perguntas=questions, perguntas_por_destinatario=group_questions(questions))
            if context:
                result["contexto_epico"] = context
            return result
        return dict(review, eventos_pendentes=events.pending(store.root))
    if args.command == "calibrar":
        from tasks_runtime import calibration
        if args.acao == "regras":
            return dict(regras=calibration.rules(store), por_size=calibration.size_rules(store))
        if args.acao == "propor-contrato":
            return dict(propostas=calibration.proposal(store))
        if not args.escopo:
            raise ValueError("Informe --escopo e --fator")
        if args.acao == "sugerir":
            return calibration.suggest(store, args.escopo, args.fator)
        return calibration.update_rule(store, args.acao, args.escopo, args.fator, size=args.size, reason=args.motivo)
    if args.command == "add":
        values = fields(args)
        if args.fator_size:
            values["fatores_estimativa"] = args.fator_size
        if args.motivo_size:
            values["motivo_estimativa"] = args.motivo_size
        if args.depende_de:
            values["dependencias"] = list(dict.fromkeys(args.depende_de))
        if args.tipo != "pergunta":
            validate_task_details(values, required=True)
        if args.plano:
            from tasks_runtime import front_choice
            choice = front_choice.check(tasks, args.plano)
        added = tasks.add(args.tipo, args.titulo, body=args.body, **values)
        if args.plano:
            front_choice.place(tasks, added["id"], choice)
        from tasks_runtime import tree
        warning = " ".join(filter(None, (tree.mixed_code_warning(store.get(added["id"])["data"]), tasks.plan_warning(added["id"]))))
        return dict(added, aviso=warning) if warning else added
    if args.command == "edit":
        task = store.get(args.id)
        current = task["data"]
        changes = fields(args, current)
        for arg, field in (("fator_size", "fatores_estimativa"), ("motivo_size", "motivo_estimativa"),
                           ("cobertura_size", "cobertura_estimativa")):
            if getattr(args, arg) is not None:
                changes[field] = getattr(args, arg)
        if args.reestimar is not None:
            if not args.reestimar.strip() or not (changes.get("size") or current.get("size")):
                raise ValueError("Informe um motivo e um Size para a reestimativa")
            changes["reestimativas"] = [*current.get("reestimativas", []),
                                        dict(size=changes.get("size") or current.get("size"), motivo=args.reestimar, em=now())]
            args.revision = args.revision or task["revision"]
        if args.depende_de or args.remover_dependencia:
            if "dependencias" in args.unset:
                raise ValueError("Use --unset dependencias sozinho para apagar todas as dependências")
            args.revision = args.revision or task["revision"]
            changes["dependencias"] = list(dict.fromkeys(
                [ref for ref in current.get("dependencias", []) if ref not in args.remover_dependencia] + args.depende_de))
        for key in ("titulo", "tipo"):
            if getattr(args, key):
                changes[key] = getattr(args, key)
        for key in ("destinatario", "enviada_em", "motivo_conclusao", "repassada_para"):
            if getattr(args, key) is not None:
                changes[key] = getattr(args, key)
        result = tasks.edit(args.id, changes, args.unset, args.append, args.revision)
        roles = tasks.roles()
        if "coluna" in changes and roles.get(changes["coluna"]) == "concluido" and roles.get(current.get("coluna")) != "concluido":
            index = {item["data"]["id"]: item["data"] for item in store.list()}
            if notice := epic_context.review_notice(index[current["id"]], index, roles):
                result["aviso_contexto_epico"] = notice
        return dict(tasks.card_state(result["id"]), **result)
    if args.command == "anotacao":
        if args.acao != "criar" and not args.revision:
            raise ValueError("Leia a anotação com task show e informe a revisão com --revision")
        op = dict(acao=args.acao, numero=args.numero, titulo=args.titulo, texto=args.texto)
        return tasks.update_materials(args.id, operations=[op], expected_revision=args.revision)
    if args.command == "anexar":
        import base64
        from tasks_runtime.materials import MAX_FILE

        path = Path(args.arquivo).expanduser()
        if not path.is_file():
            raise ValueError("Anexo precisa ser um arquivo")
        with path.open("rb") as file:
            raw = file.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE:
            raise ValueError("Cada anexo pode ter até 1 MB")
        name = args.nome or ("Documento confidencial" + path.suffix if args.local else path.name)
        item = dict(nome=name, local=args.local, base64=base64.b64encode(raw).decode("ascii"))
        result = tasks.update_materials(args.id, uploads=[item], expected_revision=args.revision)
        if args.local:
            result["aviso_documento_geral"] = ("Nas outras máquinas só aparece o nome deste anexo. Leve o conteúdo, com "
                                               "tarjas no que é crítico, com task documento-geral.")
        return result
    if args.command == "documento-geral":
        from tasks_runtime import general_docs

        summary = args.resumo
        if args.arquivo:
            path = Path(args.arquivo).expanduser()
            if not path.is_file() or path.stat().st_size > 4 * general_docs.MAX_TEXT:
                raise ValueError("O texto precisa ser um arquivo Markdown de até %d caracteres" % general_docs.MAX_TEXT)
            summary = path.read_text(encoding="utf-8-sig")
        changes = dict(classificacao=args.classificacao, resumo=summary,
                       omitidos=[] if args.omitido == [""] else args.omitido)
        return general_docs.run(tasks, args.id, args.anexo, changes, remove=args.excluir, link=args.vincular, apply=args.apply,
                                approval_hash=args.approval_hash, revision=args.revision)
    if args.command == "editar-anexo":
        import base64
        from tasks_runtime.materials import MAX_FILE

        if args.excluir == bool(args.nome or args.arquivo):
            raise ValueError("Use --excluir sozinho ou informe --nome e/ou --arquivo")
        op = dict(acao="excluir" if args.excluir else "editar", id=args.anexo)
        if args.nome:
            op["nome"] = args.nome
        if args.arquivo:
            path = Path(args.arquivo).expanduser()
            if not path.is_file():
                raise ValueError("Anexo precisa ser um arquivo")
            with path.open("rb") as file:
                raw = file.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:
                raise ValueError("Cada anexo pode ter até 1 MB")
            op["base64"] = base64.b64encode(raw).decode("ascii")
        return tasks.update_materials(args.id, uploads=[op], expected_revision=args.revision)
    if args.command == "baixar-anexo":
        from tasks_runtime.materials import read_attachment

        item, raw = read_attachment(store, cfg, args.id, args.anexo)
        path = Path(args.output).expanduser()
        try:
            with path.open("xb") as file:
                file.write(raw)
        except FileExistsError as error:
            raise ValueError("O caminho de saída já existe") from error
        return dict(arquivo=str(path.resolve()), nome=item["nome"])
    if args.command == "documento":
        return paper_command(args, store, tasks)
    if args.command == "assunto":
        return subject_command(args, store, cfg, tasks)
    if args.command == "forget":
        return tasks.forget(args.id, args.motivo)
    if args.command == "start":
        if args.sem_tarefa == bool(args.id):
            raise ValueError("Informe a tarefa ou --sem-tarefa")
        if args.sem_tarefa and (args.fator_size or args.motivo_size is not None):
            raise ValueError("Informe uma tarefa para registrar fatores do Size")
        if args.sem_tarefa:  # o hook liga a decisão à sessão ao ver este marcador mudar
            atomic_write(store.root / "local" / "sem-tarefa.json", json.dumps(dict(desde=now()), ensure_ascii=False) + "\n")
            return dict(sem_tarefa=True)
        return tasks.start(args.id, state, factors=args.fator_size, reason=args.motivo_size)
    if args.command == "ask":
        options = {"recipient": args.destinatario} if args.destinatario is not None else {}
        return tasks.ask(args.pergunta, args.sobre, sent=args.enviada_em, **options)
    if args.command == "answer":
        if not args.id or re.fullmatch(r"[0-9a-f]{16}", args.id):
            from tasks_runtime import agents, decisions
            if not args.id:
                return dict(decisoes=[{key: item.get(key) for key in ("chave", "resumo", "nome", "numero", "marca")}
                                      for item in decisions.overview(store, cfg, entregas=False)["decisoes"]
                                      if item["origem"] in ("chat", "card")])
            origin = agents.caller(store) or {}
            current = agents.find_chat(store, origin.get("provedor"), origin.get("conversa"))
            who = agents.reference(current) if current else origin.get("conversa") or "linha de comando"
            return decisions.handle(store, dict(chave=args.id, marca=None if args.desfazer else "resolvida"), by=who, machine=cfg.get("machine"))
        if args.resposta is None:
            raise ValueError("Informe a resposta da pergunta")
        result = tasks.answer(args.id, args.resposta, next_step=args.proximo_passo, expected_revision=args.revision)
        about = store.get(result["id"])["data"].get("sobre")
        return dict(result, sobre=tasks.card_state(about)) if about and store.exists(about) else result
    if args.command == "decisao":
        from tasks_runtime import agents, recorded
        if args.acao == "contagem":
            return recorded.totals(store)
        if args.acao == "retirar":
            return recorded.withdraw(store, args.chave)
        origin = agents.caller(store) or {}
        return recorded.record(store, cfg, {key: getattr(args, key) for key in (*recorded.FIELDS, "tarefa")},
                               origin.get("conversa") if origin.get("provedor") == "claude" else None, args.no_lugar)
    if args.command == "log":
        return tasks.log(args.id, args.horas, args.observacao or args.obs, args.data, inicio=args.inicio, fim=args.fim)
    if args.command == "sync":
        from tasks_runtime import sync_worker
        request = sync_worker._read(store.root / "local", sync_worker.REQUEST)
        result = sync(store.root, confidential=cfg.get("confidential"))
        sync_worker.settle(store, request)
        return result
    if args.command == "sheet":
        from tasks_runtime import sheet
        from tasks_runtime.commands import parse_date, today
        day = parse_date(args.data, past=True) if args.data else today().isoformat()
        build = sheet.week_sheet if args.semana else sheet.day_sheet
        return build(store, day, tasks.complement)
    if args.command == "events":
        from tasks_runtime import events
        entries = events.pending(store.root) if args.pending else events.read_all(store.root)
        return dict(total=len(entries), eventos=entries[-args.limit:])
    if args.command == "analyze":
        from tasks_runtime import events
        if tasks.find_terms_in(args.resultado):
            raise ValueError("Resultado com termo confidencial")
        return events.analyze(store.root, cfg.get("machine"), args.id, args.resultado)
    if args.command == "board":
        from tasks_runtime import server
        if args.output:
            return server.Board(store, cfg).export(args.output)
        if not args.serve:
            raise ValueError("Use --serve para iniciar o site ou --output para a cópia estática")
        from tasks_runtime import editing
        from functools import partial
        from tasks_runtime.sync_worker import schedule
        return server.serve(store, cfg, args.port, writer=editing.handle,
                            schedule_sync=partial(schedule, cfg, args.config), config=args.config)
    if args.command == "issue":
        from tasks_runtime import issueflow
        if args.acao == "criar":
            return new_issue(args, store, cfg, issueflow)
        if any((args.titulo, args.corpo, args.label, args.size, args.pai, args.tarefa, args.repo, args.projeto,
                args.status, args.responsavel, args.plano)):
            raise ValueError("Título, corpo, label, size, pai, tarefa, repo, projeto, status, plano e responsável são de task issue criar")
        if (args.fator_size or args.motivo_size is not None) and args.fase != "inicio":
            raise ValueError("Informe fatores do Size na fase início")
        if args.cobertura_size and (args.fase != "integrado" and not (args.pr and not args.fase)
                                    or args.size_da_issue or (args.criar and not args.fase)):
            raise ValueError("Informe a cobertura no fechamento da tarefa")
        if args.pr and not args.fase:  # PR integrado: confere no GitHub antes de concluir
            return issueflow.conclude_pr(store, cfg, args.repo_dir, args.pr, args.registro, args.cobertura_size,
                                         wait=args.aguardar_merge)
        ref = args.ref or issueflow.ref_from_branch(args.repo_dir)
        if args.gitea_estado or args.gitea_size:
            from tasks_runtime import gitea
            if not gitea.parse_issue(ref):
                raise ValueError("Informe a referência da issue do Gitea.")
            project_path = Path(args.repo_dir) / ".yabook" / "issue-project.json"
            project = json.loads(project_path.read_text(encoding="utf-8")).get("gitea") if project_path.is_file() else None
            project = project or gitea.board_of(ref, (cfg.get("espelho") or {}).get("gitea"))
            if project and args.gitea_estado and args.gitea_estado not in project.get("colunas", {}):
                raise ValueError("Configure a coluna do estado no projeto do Gitea.")
            result = gitea.update_issue_metadata(ref, state=args.gitea_estado, issue_size=args.gitea_size, project=project)
            result["tasks"] = issueflow.register_issue(store, cfg, ref)
            return result
        if ref and args.criar and not args.fase:
            return register_issue_with_size_retry(args, store, cfg, issueflow, ref)
        if ref and args.size_da_issue:
            return issueflow.sync_size(store, cfg, ref)
        if not ref or not args.fase:
            raise ValueError("Informe --fase e --ref (ou rode na branch n-descricao de um repositório do GitHub)")
        created = issueflow.create_from_issue(store, cfg, ref) if args.criar else None
        result = issueflow.advance(store, cfg, ref, args.fase, args.registro, args.pr, factors=args.fator_size,
                                   reason=args.motivo_size, coverage=args.cobertura_size) or dict(id=None, ref=ref, motivo="Sem tarefa para a issue")
        return dict(result, criada=created) if created else result
    if args.command == "espelhar":
        from tasks_runtime import mirror
        return mirror.run(store, cfg, args.simular)
    if args.command == "horas":
        from tasks_runtime import sheet
        from tasks_runtime.commands import parse_date
        starts = {s.strip() for s in args.janelas.split(",") if s.strip()} if args.janelas else None
        return sheet.move_windows(store, cfg.get("machine"), parse_date(args.data, past=True),
                                  store.resolve(args.de), store.resolve(args.para), starts)
    if args.command == "dividir-issues":
        return tasks.split_issues(args.apply)
    if args.command == "estimativa":
        from tasks_runtime import estimate
        return estimate.compare(store)
    if args.command == "capture":
        from tasks_runtime.batch import Capture
        batch = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
        capture = Capture(store, cfg)
        if not args.apply:
            return dict(capture.plan(batch), politica=cfg.get("policy", "automatic"))
        if cfg.get("policy") == "manual" and not args.approval_hash:
            raise ValueError("Política manual: apresente a prévia e aplique com --approval-hash após do task capture")
        return capture.apply(batch, args.approval_hash)
    if args.command == "retroativo":
        if args.tarefa or args.descartar:
            from tasks_runtime import loose_hours
            return loose_hours.resolve(store, cfg, args.sessao, args.tarefa, discard=args.descartar, apply=args.apply,
                                       approval_hash=args.approval_hash)
        from tasks_runtime import capture
        return capture.retroactive(store, cfg, args.sessao, apply=args.apply, approval_hash=args.approval_hash)
    if args.command == "clean":
        return tasks.clean(args.days, args.apply)
    raise ValueError("Comando desconhecido: " + args.command)


def parse(argv=None):
    """Sobra no comando devolve o uso daquele comando e a forma certa do que sobrou."""
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra and args.command == "frente" and args.acao == "quem" and not any(item.startswith("-") for item in extra):
        args.card, extra = " ".join(filter(None, (args.card, *extra))), []  # o assunto sem aspas: frente quem tela de login
    if extra and args.command == "agente" and args.acao == "cargo" and not any(item.startswith("-") for item in extra):
        args.destino, extra = " ".join(filter(None, (args.destino, *extra))), []  # agente cargo $88 desenhista de telas
    if extra:
        commands = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
        command = commands.choices[args.command]
        hint = ""
        if args.command == "add" and not extra[0].startswith("-"):
            hint = '. O título vai em --titulo: add --tipo %s --titulo "%s"' % (args.tipo, extra[0])
        command.error("argumento não reconhecido: %s%s" % (" ".join(extra), hint))
    return args


def main(argv=None):
    args = parse(argv)
    try:
        result = run(args)
    except (ValueError, KeyError) as exc:
        payload = dict(error=str(exc).strip("'\""))
        if args.command == "sync":
            payload["codigo"] = getattr(exc, "code", "indisponivel")
            if files := getattr(exc, "files", None):
                payload["arquivos"] = files
        print(json.dumps(payload, ensure_ascii=False))
        return 1
    writes = {"add", "edit", "forget", "start", "ask", "answer", "log", "anotacao",
              "anexar", "editar-anexo", "analyze", "horas", "issue", "numerar", "retomar", "subetapa"}
    previews = {"capture", "retroativo", "clean", "dividir-issues", "documento-geral", "documento"}
    rules_write = args.command == "calibrar" and args.acao in {"definir", "delegar", "desativar", "reverter"}
    links_write = (args.command == "memorias" and args.acao != "tarefas") or (args.command == "revisao" and args.acao == "gravar")
    links_write = links_write or (args.command == "entrega" and args.acao != "conferir")
    links_write = links_write or (args.command == "lembrete" and args.acao != "list")
    links_write = links_write or (args.command == "rotina" and args.acao not in ("lista", "itens"))
    links_write = links_write or (args.command == "plano" and args.acao != "mostrar")
    links_write = links_write or (args.command == "uso" and args.acao in {"conta", "leitura", "calibrar"}
                                 or args.command == "uso" and args.acao == "copias" and not args.previa)
    links_write = links_write or (args.command == "assunto" and args.acao not in {"list", "ler"})
    links_write = links_write or (args.command == "documento" and args.acao in {"ligar", "desligar"})
    links_write = links_write or (args.command == "frente" and args.acao not in {"list", "mostrar", "sem-plano", "decidir", "escrever", "fila", "caixa", "planos",
                                                                                   "quem", "fichas"})
    links_write = links_write and not (args.command == "frente" and args.acao == "donas" and not args.apply)
    links_write = links_write or (args.command == "agente" and args.acao in {"vincular", "frente", "concluir", "retomar", "cargo"}
                                 or args.command == "agente" and args.acao == "unir" and not args.previa)
    links_write = links_write or (args.command == "lote" and result["gravadas"] > 0)  # uma sincronização por lote
    if args.command in writes or rules_write or links_write or (args.command in previews and args.apply):
        from tasks_runtime.sync_worker import schedule
        schedule(machine_config(args.config), args.config)
    if args.command == "lote":  # uma linha por ação
        print("\n".join(result["linhas"]))
        return 0 if result["ok"] else 1
    if args.command == "frente" and args.acao in ("quem", "fichas"):  # texto pronto: a linha de quem cuida ou o Markdown
        print(result.get("markdown") or result.get("linha") or "\n".join(result.get("provaveis", [])))
        return 0
    short = args.command == "show" and args.campos is not None
    print(json.dumps(result, ensure_ascii=False, indent=None if short else 2))
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
