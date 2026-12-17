"""Estado da sessão do hook, disputado por hooks da mesma sessão que rodam ao mesmo tempo (#814).

Cada gravação relê o arquivo sob trava e aplica só o que este hook mudou desde a última leitura:
a alteração de outro hook no intervalo não se perde. A trava cobre só ler, fundir e gravar o arquivo."""
from __future__ import annotations

import json
import time
from pathlib import Path

from memory_runtime.core import read_json, write_json
from memory_runtime.file_lock import file_lock

WAIT = 3.0  # espera total de um hook pela trava; o host encerra o hook em 15 s
ACCESS_WAIT = 1.0  # erro de acesso no Windows (os.replace com leitor ou antivírus) costuma passar logo
RETRY = 0.05
# Listas e contagens que vários hooks acumulam; nas demais chaves vale o valor inteiro de quem mudou.
# Autorizações (auto, grant, git_actions, read_only) nunca se fundem parcialmente.
ACCUMULATED = ("delivered", "negados", "atrito_regras", "atrito_prompts",
               "turno_comandos", "turno_acoes", "turno_memoria")
ABSENT = object()


def plain(value):
    """Mesma forma que o JSON gravado, para comparar com o que outro hook gravou."""
    return json.loads(json.dumps(value))


def merge(base, mine, current, keys=None):
    """Aplica em current o que mudou de base para mine; keys limita quais chaves se acumulam."""
    merged = dict(current)
    for key in dict.fromkeys([*base, *mine]):
        before, after, now = base.get(key, ABSENT), mine.get(key, ABSENT), current.get(key, ABSENT)
        if after == before:
            continue
        if after is ABSENT:
            if now == before:  # quem mudou depois da leitura venceu a remoção
                merged.pop(key, None)
        elif now is ABSENT or now == before or (keys is not None and key not in keys):
            merged[key] = after
        else:
            merged[key] = accumulate(before, after, now)
    return merged


def accumulate(before, after, now):
    if isinstance(after, dict) and isinstance(now, dict):
        return merge(before if isinstance(before, dict) else {}, after, now)
    if isinstance(after, list) and isinstance(now, list):
        before = before if isinstance(before, list) else []
        return ([item for item in now if item in after or item not in before]
                + [item for item in after if item not in before and item not in now])
    if all(isinstance(v, int) and not isinstance(v, bool) for v in (after, now)):
        return now + after - (before if isinstance(before, int) and not isinstance(before, bool) else 0)
    return after


class SessionState:
    """adjust(state) deixa o estado lido no projeto do evento; report(**detalhes) registra erro de acesso.

    urgent: o evento decide autorizações (início de sessão, pedido da pessoa); esgotada a espera, grava
    sem trava em vez de descartar uma concessão ou revogação."""

    def __init__(self, path, adjust, report, *, urgent=False):
        self.path, self.adjust, self.report, self.urgent = Path(path), adjust, report, urgent
        self.left = WAIT
        self.base = {}

    def load(self):
        def read():
            return read_json(self.path) if self.path.exists() else None
        try:
            found = self._locked(read, "leitura", shared=True)
        except OSError:
            try:
                found = read()
            except OSError:
                found = None  # sem estado legível o hook segue sem autorizações gravadas
        state = self.adjust(found if found is not None else {})
        self.base = plain(state)
        return state

    def impose(self, state, values):
        """Valores decididos agora valem mesmo iguais aos lidos: outro hook pode tê-los mudado depois."""
        state.update(values)
        for key in values:
            self.base.pop(key, None)

    def save(self, state):
        """Funde e grava; devolve False se a trava ou o arquivo seguiram inacessíveis."""
        mine = plain(state)

        def write():
            found = read_json(self.path) if self.path.exists() else None
            current = self.adjust(found if found is not None else {})
            merged = merge(self.base, mine, current, ACCUMULATED)
            if merged != found:
                write_json(self.path, merged)
            return merged
        try:
            merged = self._locked(write, "gravacao")
        except OSError:
            if not self.urgent:
                return False
            try:
                merged = write()
            except OSError:
                return False
            self.report(operacao="gravacao", result="sem_trava")
        state.clear()
        state.update(merged)
        self.base = plain(merged)
        return True

    def _locked(self, operation, name, shared=False):
        started = time.monotonic()
        failure = None
        try:
            while True:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.with_suffix(".lock").open("a", encoding="utf-8") as stream, \
                            file_lock(stream, shared, timeout=self.left - (time.monotonic() - started)):
                        result = operation()
                    if failure:
                        self._report(name, "recuperado", failure, started)
                    return result
                except BlockingIOError as error:
                    self._report(name, "espera_esgotada", error, started)
                    raise
                except PermissionError as error:
                    failure = error
                    if time.monotonic() - started >= min(ACCESS_WAIT, self.left):
                        self._report(name, "erro_acesso", error, started)
                        raise
                    time.sleep(RETRY)
        finally:
            self.left = max(0.0, self.left - (time.monotonic() - started))

    def _report(self, name, result, error, started):
        self.report(operacao=name, result=result, error=type(error).__name__ + ": " + str(error)[:160],
                    ms=round((time.monotonic() - started) * 1000, 1))
