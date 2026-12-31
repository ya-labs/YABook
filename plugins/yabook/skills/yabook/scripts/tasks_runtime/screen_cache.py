"""Leitura pesada das telas: feita uma vez, guardada em `local/telas` e reaproveitada até a origem mudar.

Quem pede recebe na hora o que já foi lido. `atualizando` diz que o guardado não está conferido como em dia: a leitura nova
corre por trás ou espera o descanso, e quem pediu deve perguntar de novo. `falhou` diz que a última releitura deu erro.
Pedidos iguais ao mesmo tempo esperam a mesma leitura.
"""
import datetime
import hashlib
import json
import threading
import time
from pathlib import Path

FORMAT = 8  # suba quando o conteúdo de uma leitura mudar de formato ou de filtro: o guardado antigo é descartado
WAIT = 0.3  # leitura que termina nisso já sai nova
REST = 10  # a mesma leitura só se repete depois de dez vezes o que ela custou: no máximo um décimo do processador
REST_MAX = 15  # teto do descanso, em segundos
MAX_AGE = 30  # as gravações dos chats mudam sem marca barata: depois disso, relê por trás
SLOW, DELAY = 0.5, 3.0  # releitura cara espera a tela que a pediu desenhar antes de disputar o processo
UNFINISHED = ("calculando", "conferindo")  # o valor ainda vai mudar sem a origem mudar


def _insist(action):
    """No Windows, ler e trocar o mesmo arquivo ao mesmo tempo falha por um instante."""
    for attempt in range(5):
        try:
            return action()
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


class _Job:
    def __init__(self):
        self.done, self.entry, self.error, self.stale = threading.Event(), None, None, False


class ScreenCache:
    def __init__(self, folder, stamp="", max_age=MAX_AGE, wait=WAIT):
        self.folder, self.max_age, self.wait = Path(folder), max_age, wait
        self.stamp = self._hash(stamp)
        self._lock, self._refreshing = threading.Lock(), threading.Lock()
        self._memory, self._running, self._failed = {}, {}, set()

    @staticmethod
    def _hash(stamp):
        return hashlib.sha256(("%s %s" % (FORMAT, stamp)).encode()).hexdigest()[:16]

    def restamp(self, stamp):
        """O que filtra o conteúdo mudou: o guardado anterior é apagado."""
        with self._lock:
            if self._hash(stamp) == self.stamp:
                return
            self.stamp = self._hash(stamp)
            self._memory.clear()
            self._running.clear()
            for path in self.folder.glob("*.json"):
                path.unlink(missing_ok=True)

    def _path(self, name):
        return self.folder / (name + ".json")

    def _load(self, name):
        try:
            saved = json.loads(_insist(lambda: self._path(name).read_text(encoding="utf-8")))
            return saved["entry"] if saved["stamp"] == self.stamp else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def stored(self, name):
        """Se já há leitura guardada desta tela."""
        return self._path(name).exists()

    def drop(self, name):
        """A pessoa gravou algo: a próxima leitura é nova."""
        with self._lock:
            self._memory.pop(name, None)
            self._running.pop(name, None)
            self._failed.discard(name)
            self._path(name).unlink(missing_ok=True)

    def get(self, name, mark, build, wait=None):
        """O que `build` devolveu, mais `lido_em`, `atualizando` e `falhou`. `mark` diz se a origem mudou.

        Com `wait`, a resposta sai nesse prazo mesmo sem nada guardado: None diz que a primeira leitura ainda corre."""
        with self._lock:
            entry = self._memory.get(name) or self._load(name)
            if entry:
                self._memory[name] = entry
            job = self._running.get(name)
            if job is None:
                job = self._running[name] = _Job()
                threading.Thread(target=self._run, args=(name, mark, build, job), daemon=True).start()
        job.done.wait(self.wait if wait is None and entry else wait)
        if job.done.is_set() and not job.error:
            entry, updating = job.entry, job.stale
        elif entry:
            updating = not job.done.is_set()
        elif job.done.is_set():
            raise job.error
        elif name in self._failed:
            raise RuntimeError("A última leitura falhou")
        else:
            return None
        return dict(entry["value"], lido_em=entry["at"], atualizando=updating, falhou=name in self._failed)

    def _run(self, name, mark, build, job):
        try:
            entry = self._memory.get(name)
            current = mark()
            if entry and entry["mark"] == current and time.time() - entry["time"] < self.max_age:
                job.entry = entry
                return
            # o descanso limita a releitura, nunca a resposta: o que não foi relido sai como ainda por atualizar
            if entry and entry["mark"] and time.time() - entry["time"] < min(REST * entry.get("cost", 0), REST_MAX):
                job.entry, job.stale = entry, True
                return
            if entry:  # uma releitura por vez, para não disputar o processo com quem está pedindo
                if entry.get("cost", 0) > SLOW:
                    time.sleep(DELAY)
                with self._refreshing:
                    started = time.time()
                    value = build()
            else:
                started = time.time()
                value = build()
            job.entry = dict(value=value, mark=None if any(value.get(key) for key in UNFINISHED) else current,
                             cost=time.time() - started, time=time.time(), at=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
            with self._lock:
                if self._running.get(name) is job:
                    self._failed.discard(name)
                    self._memory[name] = job.entry
                    self._save(name, job.entry)
        except Exception as error:  # quem pediu recebe; sem isso a espera não acaba
            job.error = error
            with self._lock:
                if self._running.get(name) is job:
                    self._failed.add(name)
        finally:
            with self._lock:
                if self._running.get(name) is job:
                    del self._running[name]
            job.done.set()

    def _save(self, name, entry):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            temporary = self._path(name).with_suffix(".tmp")
            temporary.write_text(json.dumps(dict(stamp=self.stamp, entry=entry), ensure_ascii=False), encoding="utf-8")
            _insist(lambda: temporary.replace(self._path(name)))
        except (OSError, TypeError, ValueError):
            pass  # sem guardar, a próxima ligada só lê de novo
