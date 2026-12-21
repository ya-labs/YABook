"""Os seis fluxos completos do hook (#914). Cada um conta uma história de uso e confere texto e cards a cada passo."""
from concurrent.futures import ThreadPoolExecutor

from ambiente import SCOPE, Conversa, source, version

AVISO = "<system-reminder>\nThe branch changed. Run `$yabook do push` or say go.\n</system-reminder>\n\n"
PROVA = [dict(type="code", ref="fluxo", level="static")]
EPICO = dict(chave="epico", tipo="issue", titulo="Melhorar a loja", nivel="epico")
COMISSAO = "A comissão diverge quando o pedido tem devolução parcial; some as devoluções antes de aplicar o percentual."


def preferencia(number):
    return dict(id="REG-PREF-%d" % number, title="Regra permanente %d" % number, scope=["Pessoa"], kind="preference",
                state="confirmed", authority="explicit", activation="always", application="Sempre",
                content="Regra permanente número %d da pessoa, com texto suficiente para ocupar lugar no início. " % number * 2,
                evidence=[dict(type="conversation", ref="fluxo", level="statement")])


def conhecimento(identifier, title, content, *triggers):
    return dict(id=identifier, title=title, scope=SCOPE, kind="knowledge", state="confirmed", content=content,
                application="Investigar", evidence=PROVA, triggers=list(triggers))


REGISTROS = [preferencia(1), preferencia(2),
             conhecimento("REG-COMISSAO", "Relatório de comissão diverge com devolução", COMISSAO, "relatório de comissão diverge"),
             conhecimento("REG-FRETE", "Cálculo de frete por região", "O frete usa a tabela da região de entrega.", "frete por região")]


def confere_etapas(f, card, *stages):
    """O card passou por todas as etapas, na ordem, uma vez cada."""
    f.confere(list(stages), card["caminho"])


def issue_ao_concluido(f):
    """Da issue ao card concluído, no épico certo."""
    chat = Conversa(f)
    f.passo("abrir a conversa")
    f.contem("YABook Tasks:", chat.abre().text)
    f.passo("assumir o épico")
    chat.diz("vamos criar a tela de pedidos da loja")
    f.contem("trabalho geral registrado no épico", chat.tasks("start " + f.ids["epico"]).text)
    f.passo("criar a issue")
    text = chat.comando('gh issue create --title "Criar a tela de pedidos" --body "Listar os pedidos do dia."').text
    f.contem("org/loja#1 vinculada à tarefa @", text)
    card = f.card(issue=1)
    f.confere(f.ids["epico"], card.get("pai"))
    f.confere("entrada", card["papel"])
    f.confere(2, card.get("size"))
    f.passo("abrir a branch")
    chat.comando("git checkout -q -b 1-criar-tela-pedidos")
    f.confere("ativo", f.card(issue=1)["papel"])
    f.passo("editar")
    chat.edita(f.repo / "pedidos.txt")
    f.confere("ao menos uma janela de horas", f.card(issue=1)["janelas"], f.card(issue=1)["janelas"] >= 1)
    f.passo("abrir o PR")
    chat.comando('gh pr create --title "Criar a tela de pedidos" --body "Closes #1"')
    card = f.card(issue=1)
    f.confere("validacao", card["papel"])
    f.confere("Revisar e integrar o PR", card.get("proximo_passo"))
    f.passo("terminar a resposta")
    chat.responde("PR aberto.\n\n**Próxima etapa:** integrar o PR #2.")
    f.contem("integrar o PR #2", (f.card(issue=1)["rodada"] or {}).get("proxima_etapa"))
    f.passo("integrar o PR")
    f.contem("go: execute", chat.diz("go").text)
    chat.comando("gh pr merge 2 --squash")
    card = f.card(issue=1)
    f.confere("concluido", card["papel"])
    f.confere(f.ids["epico"], card.get("pai"))
    f.contem("Integrado no PR #2", card["texto"])
    f.confere("relatório de conclusão preenchido", card.get("relatorio_conclusao"), bool(card.get("relatorio_conclusao")))
    confere_etapas(f, card, "ativo", "validacao", "concluido")


def worktree_duas_issues(f):
    """O mesmo numa worktree, com duas issues num PR."""
    chat, folder = Conversa(f), f.base / "projetos/loja-cupom"
    f.passo("assumir o épico")
    chat.abre()
    chat.diz("vamos criar o cupom e o desconto da loja")
    chat.tasks("start " + f.ids["epico"])
    f.passo("criar as duas issues")
    for number, title in ((1, "Criar o cadastro de cupom"), (2, "Aplicar o desconto no carrinho")):
        f.contem("org/loja#%d vinculada" % number, chat.comando(
            'gh issue create --title "%s" --body "Parte da campanha %d."' % (title, number)).text)
    for number in (1, 2):
        f.confere(f.ids["epico"], f.card(issue=number).get("pai"))
    f.passo("criar a worktree")
    chat.comando('git worktree add -q -b 1-criar-cupom "%s"' % folder.as_posix())
    f.confere("ativo", f.card(issue=1)["papel"])
    f.passo("editar na worktree")
    chat.edita(folder / "cupom.txt")
    f.confere("horas no card da branch", f.card(issue=1)["janelas"], f.card(issue=1)["janelas"] >= 1)
    f.passo("abrir um PR para as duas")
    chat.comando('cd "%s" && gh pr create --title "Criar o cupom" --body "Closes #1\nCloses #2"' % folder.as_posix())
    for number in (1, 2):
        f.confere("validacao", f.card(issue=number)["papel"])
    f.passo("integrar o PR")
    chat.responde("PR aberto.\n\n**Próxima etapa:** integrar o PR #3.")
    chat.diz("go")
    chat.comando('cd "%s" && gh pr merge 3 --squash' % folder.as_posix())
    for number in (1, 2):
        card = f.card(issue=number)
        f.confere("#%d concluido" % number, "#%d %s" % (number, card["papel"]))
        f.confere(f.ids["epico"], card.get("pai"))
        confere_etapas(f, card, "ativo", "validacao", "concluido")


def go(f):
    """"go" com e sem aviso do aplicativo antes da mensagem."""
    chat = Conversa(f)
    chat.abre()
    chat.diz("ajustar o cadastro de clientes da loja")
    chat.tasks("start " + f.ids["cadastro"])
    for name, prompt in (("sem aviso", "go"), ("com aviso", AVISO + "go"), ("com dois avisos", AVISO * 2 + "Go!")):
        f.passo("go " + name)
        chat.responde("Pronto.\n\n**Próxima etapa:** corrigir a máscara do telefone.")
        f.contem("corrigir a máscara do telefone", (f.card("cadastro")["rodada"] or {}).get("proxima_etapa"))
        text = chat.diz(prompt).text
        f.contem("go: execute exatamente a Próxima etapa da resposta anterior, sem ampliar o objetivo: "
                 "corrigir a máscara do telefone.", text)
        f.nao_contem("do push", text)  # comando citado no aviso do aplicativo não é pedido da pessoa
    f.passo("go repetido")
    f.contem("não há Próxima etapa executável", chat.diz("go").text)
    f.passo("aviso sozinho não gasta a etapa")
    chat.responde("Pronto.\n\n**Próxima etapa:** rodar os testes do cadastro.")
    f.confere("", chat.diz(AVISO).text)
    f.contem("rodar os testes do cadastro", chat.diz("go").text)
    f.passo("etapa que é da pessoa")
    chat.responde("Pronto.\n\n**Próxima etapa:** decidir a cor do botão.")
    f.contem("não há Próxima etapa executável", chat.diz(AVISO + "go").text)
    f.passo("card da conversa")
    f.confere("ativo", f.card("cadastro")["papel"])


def inicio_com_memoria(f):
    """Início da conversa e primeira mensagem, com a memória entregue."""
    chat = Conversa(f)
    question = "o relatório de comissão diverge do valor esperado"

    def permanentes(answer):
        found = answer.memoria()
        for item in f.records:
            if item["kind"] == "preference":
                f.confere(item["content"].strip(), (found.get(item["id"]) or {}).get("content", "não entregue").strip())

    f.passo("abrir a conversa com o quadro cheio")
    first = chat.abre()
    f.contem("YABook ativo.", first.text)
    f.contem("YABook Tasks:", first.text)
    permanentes(first)
    f.passo("primeira mensagem")
    found = chat.diz(question).memoria()
    f.confere("registro da comissão", sorted(found), "REG-COMISSAO" in found)
    f.confere(COMISSAO, found["REG-COMISSAO"]["content"])
    f.confere("sem registro de outro assunto", sorted(found), "REG-FRETE" not in found)
    f.passo("mesma pergunta não repete o registro")
    f.confere("registro já entregue fora do texto", sorted(chat.diz(question).memoria()),
              "REG-COMISSAO" not in chat.diz(question).memoria())
    f.passo("compactar devolve a memória")
    permanentes(chat.abre("compact"))
    f.confere("registro entregue de novo", True, "REG-COMISSAO" in chat.diz(question).memoria())
    f.passo("cards intactos")
    f.confere(len(f.ids), len(f.quadro()["cards"]))


def atualizar_plugin(f):
    """Atualizar o plugin com uma conversa aberta."""
    question = "o relatório de comissão diverge do valor esperado"
    f.passo("trabalhar na versão anterior")
    f.confere("versões diferentes", (version(f.plugin), version(f.novo)), version(f.plugin) != version(f.novo))
    chat = Conversa(f)
    chat.abre()
    chat.tasks("start " + f.ids["cadastro"])
    f.confere("registro entregue na versão anterior", True, "REG-COMISSAO" in chat.diz(question).memoria())
    chat.responde("Pronto.\n\n**Próxima etapa:** corrigir a máscara do telefone.")
    before = f.card("cadastro")
    f.passo("atualizar o plugin")
    f.run([f.python, str(f.novo / "skills/yabook/scripts/yabook_plugin.py"), "sync", "--source", str(f.novo),
           "--installed", str(f.plugin), "--home", str(f.home), "--adapter", "claude", "--apply"], f.base)
    f.confere(version(f.novo), version(f.plugin))
    f.passo("continuar a conversa aberta")
    f.contem("corrigir a máscara do telefone", chat.diz("go").text)
    f.confere("registro não repetido", True, "REG-COMISSAO" not in chat.diz(question).memoria())
    chat.edita(f.repo / "cadastro.txt")
    chat.responde("Máscara corrigida.\n\n**Próxima etapa:** rodar os testes do cadastro.")
    card = f.card("cadastro")
    f.confere("ativo", card["papel"])
    f.confere("horas mantidas", card["janelas"], card["janelas"] >= max(1, before["janelas"]))
    f.contem("rodar os testes do cadastro", (card["rodada"] or {}).get("proxima_etapa"))
    f.passo("reabrir a conversa na versão nova")
    chat.load()
    f.contem("YABook Tasks:", chat.abre("resume").text)
    f.contem("rodar os testes do cadastro", chat.diz("go").text)


def duas_conversas(f):
    """Duas conversas ao mesmo tempo, cada uma na sua tarefa."""
    chats = dict(cadastro=Conversa(f), estoque=Conversa(f))

    def juntas(action):
        with ThreadPoolExecutor(2) as pool:
            jobs = {key: pool.submit(action, key, chat) for key, chat in chats.items()}
            return {key: job.result() for key, job in jobs.items()}

    f.passo("abrir as duas")
    juntas(lambda key, chat: chat.abre())
    juntas(lambda key, chat: chat.diz("trabalhar no %s da loja" % key))
    f.passo("cada uma assume a sua tarefa")
    for key, chat in chats.items():  # em sequência, como a pessoa faz; a última iniciada vira a sugestão da máquina
        f.contem(f.ids[key], chat.tasks("start " + f.ids[key]).text)
    f.passo("editar e responder ao mesmo tempo")
    juntas(lambda key, chat: chat.edita(f.repo / (key + ".txt")))
    juntas(lambda key, chat: chat.responde("Feito no %s.\n\n**Próxima etapa:** rodar os testes do %s." % (key, key)))
    for key in chats:
        card = f.card(key)
        f.confere("rodar os testes do %s." % key, (card["rodada"] or {}).get("proxima_etapa"))
        f.confere("uma janela de horas", card["janelas"], card["janelas"] >= 1)
    f.passo("go ao mesmo tempo")
    for key, answer in juntas(lambda key, chat: chat.diz("go")).items():
        f.contem("rodar os testes do %s." % key, answer.text)
    f.passo("issue criada numa não cai na outra")
    other = Conversa(f)  # conversa nova, sem tarefa escolhida
    other.abre()
    other.comando('gh issue create --title "Emitir a nota fiscal" --body "Nova frente."')
    for key in chats:
        f.confere([], f.card(key).get("issue", []))
    chats["cadastro"].comando('gh issue create --title "Validar o telefone" --body "Do cadastro."')
    f.confere(["org/loja#2"], f.card("cadastro").get("issue", []))
    f.confere([], f.card("estoque").get("issue", []))


CADASTRO = dict(chave="cadastro", tipo="tarefa", titulo="Ajustar o cadastro de clientes", size=2)
ESTOQUE = dict(chave="estoque", tipo="tarefa", titulo="Conferir o estoque mínimo", size=2)
# Quadro cheio: as listas do início da conversa disputam espaço com a memória (#903).
CHEIO = [dict(chave="p%d" % i, tipo="tarefa", titulo="Pendência %d da loja com um título comprido para ocupar espaço" % i,
              prioridade=1, aguardando="retorno do fornecedor %d" % i) for i in range(12)]

FLUXOS = {
    "issue-ao-concluido": dict(roda=issue_ao_concluido, tarefas=[EPICO]),
    "worktree-duas-issues": dict(roda=worktree_duas_issues, tarefas=[EPICO]),
    "go": dict(roda=go, tarefas=[CADASTRO]),
    "inicio-com-memoria": dict(roda=inicio_com_memoria, tarefas=CHEIO,
                               registros=[preferencia(n) for n in range(1, 9)] + REGISTROS[2:]),
    "atualizar-plugin": dict(roda=atualizar_plugin, tarefas=[CADASTRO], anterior=True),
    "duas-conversas": dict(roda=duas_conversas, tarefas=[CADASTRO, ESTOQUE]),
}
