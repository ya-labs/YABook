"""Aviso do sistema quando surge uma decisão, e a marca que atualiza o número no menu.

Roda dentro do quadro, sem depender de aba aberta nem de permissão do navegador. Cada decisão avisa uma vez só, mesmo com o
quadro reiniciado; as que já existiam quando o aviso foi ligado e as antigas da fila não avisam. `tasks.avisar_decisoes: false`
desliga o aviso e mantém o número.
"""
import json
import os
import time

from . import accounts, decisions

SECONDS = 30
KEEP = 1000


class Watch:
    def __init__(self, store, cfg, url):
        self.store, self.cfg, self.url = store, cfg or {}, url
        self.path = store.root / "local" / "decisoes-avisadas.json"
        self.mark, self.waiting = None, set()

    def _sent(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return []

    def _save(self, keys):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(keys[-KEEP:]), encoding="utf-8")
        os.replace(temporary, self.path)

    def tick(self):
        """Uma volta: devolve os itens avisados agora. A decisão espera uma volta para que as que chegam juntas virem um aviso só."""
        items = [item for item in decisions.overview(self.store, self.cfg)["decisoes"] if item["origem"] != "fila"]
        self.mark = " ".join(sorted(item["chave"] for item in items))
        if self.cfg.get("avisar_decisoes") is False:
            return []
        with self.store.lock():
            sent = self._sent()
            if sent is None:
                self._save([item["chave"] for item in items])
                return []
            new = [item for item in items if item["chave"] not in sent]
            ready = any(item["chave"] in self.waiting for item in new)
            self.waiting = {item["chave"] for item in new}
            if not ready:
                return []
            # Gravado antes de avisar: na dúvida, um aviso a menos em vez de um repetido.
            self._save(sent + [item["chave"] for item in new])
        self.waiting = set()
        if len(new) == 1:
            title, text = "Decisão: " + new[0]["nome"], new[0]["resumo"]
        else:
            title, text = "%d decisões esperam por você" % len(new), "\n".join(dict.fromkeys(item["nome"] for item in new[:4]))
        accounts.notify(text, title, "%s?decisao=%s#perguntas" % (self.url, new[0]["chave"] if len(new) == 1 else ""))
        return new

    def run(self, server):
        while not getattr(server, "stopping", False):
            try:
                self.tick()
            except Exception:  # o quadro segue mesmo se uma leitura falhar; a próxima volta tenta de novo
                pass
            for _ in range(SECONDS):
                if getattr(server, "stopping", False):
                    return
                time.sleep(1)
