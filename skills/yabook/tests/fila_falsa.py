"""Programa de fila falso: cumpre os pedidos do contrato `work_queue` sem abrir nenhum agente.

Serve aos testes e à conferência no navegador: python fila_falsa.py <pasta do contrato> [segundos por passo]
"""
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import work_queue


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class FakeQueue:
    def __init__(self, root, jobs, slots=1, usage=None):
        self.root, self.slots, self.usage, self.mode = root, slots, usage, "ligada"
        self.jobs = [dict(dict(situacao="agendado", feito=0), **job) for job in jobs]
        self.executed = []

    def job(self, identifier):
        return next(job for job in self.jobs if job["id"] == identifier)

    def running(self):
        return [job for job in self.jobs if job["situacao"] == "rodando"]

    def fulfil(self, item):
        """Devolve (resposta, detalhe). Cada ação leva a um estado: repetir dá no mesmo."""
        action = item["acao"]
        self.executed.append((action, item.get("trabalho")))
        if action == "vagas":
            self.slots = item["vagas"]
        elif action in work_queue.QUEUE_ACTIONS:
            self.mode = dict(ligar="ligada", terminar="terminando").get(action, "parada")
            for job in self.jobs:
                if action == "parar tudo" and job["situacao"] == "rodando":
                    job["situacao"] = "parado"
                elif action == "ligar" and job["situacao"] == "parado":
                    job["situacao"] = "rodando"
        else:
            job = self.job(item["trabalho"])
            needs, after = dict([("parar", ("rodando", "parado")), ("continuar", ("parado", "rodando")), ("segurar", ("agendado", "segurado")),
                                 ("soltar", ("segurado", "agendado"))]).get(action, ("agendado", "agendado"))
            if job["situacao"] == after and needs != after or (action, job["situacao"]) == ("rodar agora", "rodando"):
                return "cumprido", None
            if job["situacao"] != needs:
                return "recusado", "o trabalho está " + job["situacao"]
            job["situacao"] = after
            if action in ("rodar agora", "subir"):
                self.jobs.remove(job)
                target = self.job(item["antes_de"]) if action == "subir" else next((j for j in self.jobs if j["situacao"] == "agendado"), None)
                self.jobs.insert(self.jobs.index(target) if target else len(self.jobs), job)
                if action == "rodar agora" and len(self.running()) >= self.slots:
                    return "cumprido", "está na frente e começa quando abrir uma vaga"
        return "cumprido", None

    def read(self):
        for item in work_queue.pending(self.root):
            if item["situacao"] == "enviado":
                work_queue.confirm(self.root, item["id"], "recebido")

    def step(self, only_received=False):
        answers = [(item["id"], self.fulfil(item)) for item in work_queue.pending(self.root)
                   if item["situacao"] == "recebido" or not only_received]
        while self.mode == "ligada" and len(self.running()) < self.slots:
            job = next((job for job in self.jobs if job["situacao"] == "agendado"), None)
            if not job:
                break
            job.update(situacao="rodando", desde=now())
        for job in self.running():
            job.update(feito=job["feito"] + 1, sinal=now())
        self.publish()  # antes da confirmação: a tela não mostra "cumprido" com o estado antigo
        for identifier, answer in answers:
            work_queue.confirm(self.root, identifier, *answer)

    def publish(self, closed=False):
        work_queue.publish(self.root, self.mode, self.jobs, self.slots, self.usage, closed)


EXAMPLE = [
    dict(id="limites", titulo="Ler os limites certo e simplificar a tela Semana", grupo="Tasks", card="@1", etapa="revisão", situacao="rodando", desde=now(),
         conversa="11111111-1111-4111-8111-111111111111"),
    dict(id="nota", titulo="Corrigir a nota da busca da memória", grupo="Memória", situacao="rodando", desde=now()),
    dict(id="plano", titulo="Gravar o plano com um pedido só", grupo="Docs", situacao="parado", desde=now(), detalhe="Parado pela pessoa"),
    dict(id="menu", titulo="Escolher o nome do menu novo", grupo="Tasks", situacao="espera ok", detalhe="Pergunta: o menu se chama Rotinas ou Agenda?"),
    dict(id="painel", titulo="Medir o tempo dos testes", grupo="Plugin", situacao="falhou", fim=now(), detalhe="Não passou nos testes depois de três correções"),
    dict(id="dev", titulo="Pronto para dev e espera recolhida", grupo="Tasks", card="@2"),
    dict(id="rotinas", titulo="Criar a tela de Rotinas", grupo="Tasks", detalhe="Espera: Pronto para dev e espera recolhida"),
    dict(id="casos", titulo="Juntar casos novos de memória", grupo="Memória", situacao="segurado"),
    dict(id="numero", titulo="Filtrar os cards pelo número da issue", grupo="Tasks", situacao="terminado", fim=now(), detalhe="No pacote"),
]

if __name__ == "__main__":
    usage = dict(five_hour=dict(pct=68.0, renova=time.time() + 7200), seven_day=dict(pct=20.0, renova=time.time() + 300000))
    queue = FakeQueue(sys.argv[1], EXAMPLE, 2, usage)
    pause = float(sys.argv[2]) if len(sys.argv) > 2 else 2
    try:
        while True:
            queue.read()
            time.sleep(pause)  # deixa ver "recebido" na tela
            queue.step(only_received=True)
            time.sleep(pause)
    finally:
        queue.publish(closed=True)
