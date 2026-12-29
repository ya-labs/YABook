"""Leitura firme do quadro enquanto o Git junta as tarefas dos dois computadores.

No meio de um rebase, a pasta dos dados tem arquivo com marca de conflito e arquivo que some por um instante. Nesse tempo,
quem pede recebe a última resposta boa ou espera a junção acabar. Erro sem junção em andamento passa como está.
"""
import collections
import threading
import time
from pathlib import Path

MARKS = ("rebase-merge", "rebase-apply", "MERGE_HEAD")
WAIT = 60  # segundos que um pedido sem resposta guardada espera a junção
STOPPED = 60  # junção sem avanço há tanto tempo está parada, à espera da pessoa: volta a ler o que está no disco
STEP = 0.05
RETRIES = 5
KEPT_AGE = 120  # resposta mais antiga pode já não valer: melhor esperar a junção
KEPT_BYTES = 8 * 1024 * 1024


class Steady:
    def __init__(self, root):
        self._git = self._folder(Path(root) / ".git")
        self._lock, self._kept, self._size = threading.Lock(), collections.OrderedDict(), 0
        self._turn = 0  # sobe quando o guardado perde a validade
        self.served = 0  # respostas guardadas que saíram: quem as recebeu precisa reler quando a junção acabar
        self._served_at = -KEPT_AGE

    @staticmethod
    def _folder(git):
        try:
            return (git.parent / git.read_text(encoding="utf-8").split(":", 1)[1].strip()) if git.is_file() else git
        except (OSError, IndexError):
            return git

    def _stat(self, name):
        try:
            return (self._git / name).stat()
        except OSError:
            return None

    def merging(self):
        """Junção em andamento. O Git regrava a pasta dele a cada passo: a data parada mostra que ela parou."""
        return any(stat and time.time() - stat.st_mtime < STOPPED for stat in map(self._stat, MARKS))

    def _state(self):
        """Muda quando o Git começa, avança ou termina: o que foi lido no meio não vale."""
        head = self._stat("logs/HEAD")
        return head and (head.st_mtime_ns, head.st_size), self.merging()

    def wait(self):
        """Espera a junção acabar ou parar, até `WAIT` segundos."""
        limit = time.monotonic() + WAIT
        while self.merging() and time.monotonic() < limit:
            time.sleep(STEP)

    def read(self, build, key=None, failed=lambda value: False):
        """O que `build` devolve com os arquivos parados. Com `key`, a resposta (status, bytes, ...) fica para a próxima junção."""
        for attempt in range(RETRIES + 1):
            before = self._state()
            if before[1]:
                if kept := self._last(key):
                    return kept
                self.wait()
                before = self._state()
            writing = self._stat("index.lock")
            error, value, turn = None, None, self._turn
            try:
                value = build()
            except (FileNotFoundError, ValueError) as found:
                error = found
            bad = error is not None or failed(value)
            moved = self._state() != before
            if not bad and not moved:
                self._keep(key, value, turn)
                return value
            # arquivo que sumiu entre listar e ler, ou erro com o Git gravando: mudou, lê de novo
            if attempt == RETRIES or not (moved or writing or self._stat("index.lock") or isinstance(error, FileNotFoundError)):
                break
            time.sleep(STEP * (attempt + 1))
        if bad and any(map(self._stat, MARKS)) and (kept := self._last(key, promise=False)):  # junção parada com arquivo em conflito
            return kept
        if error:
            raise error
        return value

    def _last(self, key, promise=True):
        """A última resposta boa. `promise`: quem a recebeu será avisado quando a junção acabar."""
        with self._lock:
            kept = self._kept.get(key)
            if not kept or time.monotonic() - kept[0] > KEPT_AGE:
                return None
            if promise:
                self.served, self._served_at = self.served + 1, time.monotonic()
            return kept[1]

    def served_lately(self):
        return time.monotonic() - self._served_at < STEP * 200

    def _keep(self, key, value, turn):
        if key is None:
            return
        with self._lock:
            if turn != self._turn:  # lido antes de a pessoa gravar ou de o filtro mudar
                return
            self._drop(key)
            self._kept[key] = time.monotonic(), value
            self._size += len(value[1])
            while self._kept and (self._size > KEPT_BYTES or time.monotonic() - next(iter(self._kept.values()))[0] > KEPT_AGE):
                self._drop(next(iter(self._kept)))

    def _drop(self, key):
        if old := self._kept.pop(key, None):
            self._size -= len(old[1][1])

    def forget(self):
        """A pessoa gravou ou o filtro mudou: o guardado não vale mais, nem a leitura que já tinha começado."""
        with self._lock:
            self._turn += 1
            self._kept.clear()
            self._size = 0
