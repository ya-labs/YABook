"""Aviso do sistema quando surge uma decisão, e a marca que atualiza o número no menu.

Roda dentro do quadro, sem depender de aba aberta nem de permissão do navegador. Cada decisão avisa uma vez só, mesmo com o
quadro reiniciado; as que já existiam quando o aviso foi ligado e as antigas da fila não avisam. `tasks.avisar_decisoes: false`
desliga o aviso e mantém o número.
"""
import time

SECONDS = 30


class Watch:
    def __init__(self, store, cfg, url, changed=None):
        self.store, self.cfg, self.url, self.changed = store, cfg or {}, url, changed
        self.mark, self.waiting = None, set()

    def tick(self):
        """Uma volta: devolve os itens avisados agora. A decisão espera uma volta para que as que chegam juntas virem um aviso só."""
        from . import accounts, decisions, waiting  # só na volta: o quadro abre sem carregar o que lê os chats e o Git
        items = [item for item in decisions.overview(self.store, self.cfg)["decisoes"] if item["origem"] != "fila"]
        # A mesma pergunta feita de novo no mesmo chat repete a chave: a hora diz que é outra.
        mark = " ".join(sorted(item["chave"] + (item["marca"] or "") + str(item.get("espera_desde") or "") + str(item["chat"] and item["chat"]["conversa"]) for item in items))
        if self.changed and self.mark is not None and mark != self.mark:
            self.changed()  # antes de publicar a marca: quem for avisado já lê de novo
        self.mark = mark
        with self.store.lock():
            known = decisions.state(self.store)
            first = known is None or decisions.EARLY in known
            quiet = first or self.cfg.get("avisar_decisoes") is False
            # Espera de chat só avisa depois de 10 minutos parado (#995); até lá não conta como vista.
            new = [item for item in items if item["chave"] not in (known or {}) and not waiting.young(item.get("espera_desde"))]
            # Trabalho local tem seção própria, e pergunta com coordenador é dele: nenhum dos dois avisa.
            asked = [item for item in new if item["origem"] != "entrega" and not waiting.relayed(item)]
            ready = any(item["chave"] in self.waiting for item in asked)
            self.waiting = {item["chave"] for item in asked}
            saved = new if quiet or ready else [item for item in new if item not in asked]
            if saved or first:  # gravado antes de avisar: na dúvida, um aviso a menos em vez de um repetido
                seen = {key: value for key, value in (known or {}).items() if key != decisions.EARLY}
                for item in saved:
                    seen.setdefault(item["chave"], dict(visto=item["em"]))  # a marca já posta fica
                decisions.save_state(self.store, seen)
        if quiet or not ready:
            return []
        new = asked
        self.waiting = set()
        if len(new) == 1:
            title, text = "Decisão: " + new[0]["nome"], new[0]["resumo"]
        else:
            title, text = "%d decisões esperam por você" % len(new), "\n".join(dict.fromkeys(item["nome"] for item in new[:4]))
        accounts.notify(text, title, "%s?decisao=%s#perguntas" % (self.url, new[0]["chave"] if len(new) == 1 else ""))
        return new

    def run(self, server):
        while not getattr(server, "stopping", False):
            for _ in range(SECONDS):  # a primeira volta também espera
                if getattr(server, "stopping", False):
                    return
                time.sleep(1)
            try:
                self.tick()
            except Exception:  # o quadro segue mesmo se uma leitura falhar; a próxima volta tenta de novo
                pass
