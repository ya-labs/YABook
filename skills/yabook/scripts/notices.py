"""Avisos que o aplicativo põe na mensagem da pessoa: a lista única do hook e da leitura de conversas (#982)."""
import re

HOST_NOTICE = r"\s*<system-reminder>.*?</system-reminder>"
# Avisos de tarefa em segundo plano, de subagente e de outra sessão, em qualquer linha da mensagem (#841).
# Começam no início da linha; sem fechamento, vão até o fim. A linha que o host põe depois do relatório também sai.
OPENING = (r"^(?:Another Claude session sent a message:\s*)?"
           r"<(?P<tag>task-notification|side-sessions-event|ci-monitor-event|agent-message|cross-session-message|yabook-pedido)\b[^>]*>")
AFTER = r"(?:\s*\n(?:That \"other Claude session\"|This came from another Claude session)[^\n]*)?"
SYSTEM = r"^(?:<system-reminder>\s*)?\[SYSTEM NOTIFICATION\b.*?"  # quem usa diz onde termina
AUTOMATIC = re.compile(OPENING + r".*?(?:</(?P=tag)>|\Z)" + AFTER + "|" + SYSTEM + r"(?:</system-reminder>|\Z)", re.S | re.M)
# Para a leitura de conversas, só com fechamento e sem outra abertura igual no meio: na dúvida, a fala da pessoa fica.
CLOSED = OPENING + r"(?:(?!^<(?P=tag)\b).)*?</(?P=tag)>" + AFTER

# Texto fixo que o aplicativo põe antes da fala na chamada de voz.
VOICE = re.compile(r"\ASpoken on a voice call, by a caller who may not know of the latest messages above:\s*")

# Texto que o editor (arquivo aberto, seleção) e o navegador (instruções) põem na mensagem: em 27% das pistas do estudo
# de 18/12/2026 a busca partiu dele, e não do pedido (#750). Só bloco fechado no começo da linha; citação no meio
# da linha continua sendo da pessoa. As mesmas marcas o Tasks já separa ao ler conversas.
HOST_CONTEXT = re.compile(r"^[ \t]*<(ide_opened_file|ide_selection|browser_instruction)\b[^>]*>.*?</\1>[ \t]*", re.S | re.M)


def own_prompt(prompt):
    """Só o que a pessoa escreveu: sem os avisos que o app põe antes (#779), avisos automáticos (#841) nem o
    texto do editor e do navegador (#750). Mensagem só de avisos fica vazia."""
    own = re.sub(r"^(?:" + HOST_NOTICE + r")+\s*", "", prompt or "", flags=re.S)
    return HOST_CONTEXT.sub("", AUTOMATIC.sub("", own)).strip()

# A última linha de cada resposta num chat com a troca de conversa ligada (#1327). Não faz parte do que foi dito à pessoa.
SITUACOES = ("Esperando você", "Esperando agente", "Etapa concluída", "Trabalhando")
SITUACAO = re.compile(r"(?:\A|\n)(?:%s)\s*\Z" % "|".join(SITUACOES))


def sem_situacao(texto):
    return SITUACAO.sub("", texto)
