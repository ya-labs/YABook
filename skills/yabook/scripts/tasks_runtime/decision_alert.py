"""Aviso do sistema quando surge uma decisão, e a marca que atualiza o número no menu.

Roda dentro do quadro, sem depender de aba aberta nem de permissão do navegador. Cada decisão avisa uma vez só, mesmo com o
quadro reiniciado; as que já existiam quando o aviso foi ligado e as antigas da fila não avisam. `tasks.avisar_decisoes: false`
desliga o aviso e mantém o número; a tela muda essa chave (#1230), e ela é relida do arquivo a cada volta.
"""
import contextlib
import time
from pathlib import Path

SECONDS = 30
KEY = "avisar_decisoes"
OFF = "_aviso_desligado"  # no registro das decisões: até quando o aviso esteve desligado, para religar sem soltar o que chegou
UNWRITTEN = "Não consegui gravar a configuração deste PC (config.json)."


def _load(config):
    from . import init, store
    try:
        full = store._patient(lambda: init.read_config(config))
    except (OSError, ValueError, RecursionError):
        raise ValueError("Não consegui ler a configuração deste PC (config.json). Nada foi alterado.") from None
    if not isinstance(full, dict) or not isinstance(full.get("tasks"), dict):
        raise ValueError("A configuração deste PC (config.json) está sem a parte do Tasks. Nada foi alterado.")
    return full


def read(config):
    if not config:
        raise ValueError("Configuração indisponível neste quadro")
    return dict(ligado=_load(config)["tasks"].get(KEY) is not False)


@contextlib.contextmanager
def _alone(config):
    """Uma gravação por vez, entre quadros e processos."""
    from memory_runtime.file_lock import file_lock
    path = Path(config).expanduser()
    try:
        stream = path.with_name(path.name + ".lock").open("a+", encoding="utf-8")
    except OSError:
        raise ValueError(UNWRITTEN) from None
    with stream:
        try:
            with file_lock(stream, timeout=5):
                yield
        except BlockingIOError:
            raise ValueError("A configuração deste PC está em uso. Tente de novo.") from None


def handle(store, config, body):
    """Muda só `tasks.avisar_decisoes`, sobre o arquivo relido na hora."""
    from . import decisions, init
    on = body.get("ligado") if isinstance(body, dict) else None
    if not isinstance(on, bool):
        raise ValueError("Informe ligado: true ou false")
    read(config)  # sem arquivo legível, nem a trava é criada
    with store.lock(), _alone(config):  # a trava dos dados segura a volta do aviso até a chave estar gravada
        full = _load(config)
        if (full["tasks"].get(KEY) is not False) != on:
            if not on:  # antes da chave: desligar e religar entre duas voltas também conta
                known = decisions.state(store)
                decisions.save_state(store, dict({decisions.EARLY: {}} if known is None else known, **{OFF: dict(ate=time.time())}))
            full["tasks"][KEY] = on
            try:
                init.write_config(config, full)
            except OSError:
                raise ValueError(UNWRITTEN) from None
    return dict(ligado=on)


class Watch:
    def __init__(self, store, cfg, url, changed=None, config=None):
        self.store, self.cfg, self.url, self.changed, self.config = store, cfg or {}, url, changed, config
        self.mark, self.waiting, self.last = None, set(), None

    def setting(self):
        """(ligado, hora em que o arquivo mudou). Sem conseguir ler, vale a última leitura."""
        if self.config:
            try:
                self.last = read(self.config)["ligado"], Path(self.config).expanduser().stat().st_mtime
            except (OSError, ValueError):
                pass
        return self.last or (self.cfg.get(KEY) is not False, 0)

    def before(self, item, limit):
        """A decisão já existia em `limit`? Na dúvida, sim: um aviso a menos."""
        from . import rounds
        when = item.get("espera_desde") or item["em"]
        if item["origem"] == "card":  # `em` pode ser só o dia
            with contextlib.suppress(KeyError, ValueError, OSError):
                when = self.store.get(item["tarefa"])["data"].get("atualizada") or when
        moment = rounds._moment(when)
        return moment is None or moment.timestamp() <= limit

    def tick(self):
        """Uma volta: devolve os itens avisados agora. A decisão espera uma volta para que as que chegam juntas virem um aviso só."""
        from . import accounts, decisions, waiting  # só na volta: o quadro abre sem carregar o que lê os chats e o Git
        started, setting = time.time(), self.setting()
        items = [item for item in decisions.overview(self.store, self.cfg)["decisoes"] if item["origem"] != "fila"]
        # A mesma pergunta feita de novo no mesmo chat repete a chave: a hora diz que é outra.
        mark = " ".join(sorted(item["chave"] + (item["marca"] or "") + str(item.get("espera_desde") or "") + str(item["chat"] and item["chat"]["conversa"]) for item in items))
        if self.changed and self.mark is not None and mark != self.mark:
            self.changed()  # antes de publicar a marca: quem for avisado já lê de novo
        self.mark = mark
        with self.store.lock():
            if self.setting() != setting:  # mudou durante a leitura: a próxima volta decide
                return []
            on, since = setting
            known = decisions.state(self.store)
            first = known is None or decisions.EARLY in known
            quiet, was_off = first or not on, OFF in (known or {})
            limit = max(since, (known[OFF] or {}).get("ate") or 0) if was_off else 0
            # O que chegou com o aviso desligado fica visto, mesmo com menos de 10 minutos: religar não solta nada antigo.
            missed = {item["chave"] for item in items if item["chave"] not in (known or {}) and (not on or was_off and self.before(item, limit))}
            # Espera de chat só avisa depois de 10 minutos parado (#995); até lá não conta como vista.
            new = [item for item in items if item["chave"] in missed or item["chave"] not in (known or {}) and not waiting.young(item.get("espera_desde"))]
            # Trabalho local tem seção própria, e pergunta com coordenador é dele: nenhum dos dois avisa.
            # A descartada em outro computador chega já marcada e também não avisa.
            asked = [item for item in new if item["chave"] not in missed and item["origem"] != "entrega" and item["marca"] != decisions.DISCARDED and not waiting.relayed(item)]
            ready = any(item["chave"] in self.waiting for item in asked)
            self.waiting = {item["chave"] for item in asked}
            saved = new if quiet or ready else [item for item in new if item not in asked]
            if saved or first or was_off == on:  # gravado antes de avisar: na dúvida, um aviso a menos em vez de um repetido
                seen = {key: value for key, value in (known or {}).items() if key not in (decisions.EARLY, OFF)}
                for item in saved:
                    seen.setdefault(item["chave"], dict(visto=item["em"]))  # a marca já posta fica
                if not on:
                    seen[OFF] = known[OFF] if was_off else dict(ate=started)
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
