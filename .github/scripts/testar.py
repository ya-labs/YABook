"""Roda os testes do que mudou, espera e mostra só o total, o que falhou e o trecho útil do erro.

A escolha é a de `testes_da_mudanca.py`, com os testes mais prováveis de quebrar primeiro. Cada arquivo de teste roda num
processo, com a saída inteira num registro. A falha é avisada na hora, com o registro dela; o resumo sai no fim.
O que falha é repetido uma vez, sozinho: se passar, sai como INSTÁVEL, com o nome e o erro da primeira vez.
Termina com 0 (passou), 1 (falhou), 4 (só instável) ou 3 (arquivo sem teste conhecido, ou desligado).
Com `--ci`, usado no PR, entra o grupo fixo e ficam fora as telas no navegador, que a suíte também não roda. Instável e
arquivo sem teste conhecido viram aviso no PR e terminam com 0: a suíte completa ainda roda antes de publicar.

Desligar: `"testes": {"ligado": false}` no config do YABook.
Medição: evento `Testes` no log local do hook. Pergunta: em duas semanas, caem pela metade os turnos gastos em
esperar teste e ler registro (eram 462 chamadas em 7 dias)? Se não, ou se passar defeito que a suíte pega, remover.

Uso: python .github/scripts/testar.py [--listar] [--ci] [--base origin/dev] [--limite segundos] [arquivo ...]
"""
import argparse
import ctypes
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import testes_da_mudanca as escolha

sys.path.insert(0, str(escolha.ROOT / "skills/yabook/scripts"))
from stdio_utf8 import utf8_stdio

# Medem tempo com limite curto: ao lado de outros testes, falhariam pela carga.
ALONE = {"test_memory_publish_worker", "test_session_state", "test_tasks_batch", "test_tasks_capture",
         "test_tasks_server", escolha.SCREENS}
JOBS, MEMORY_PER_JOB = 4, 500 * 2 ** 20
LIMIT = 600  # segundos por arquivo de teste
KEEP = 20  # registros guardados
SHOWN, LINES, FIRST, WIDTH = 8, 12, 5, 240  # falhas com trecho; linhas por trecho, quantas do começo; letras por linha
FAILED, UNKNOWN, UNSTABLE = 1, escolha.UNKNOWN, 4
# A proteção é só importada: rodar os testes dela em cada processo custaria segundos por arquivo.
START = ("import sys\nfor s in (sys.stdout, sys.stderr): s.reconfigure(encoding='utf-8', errors='replace')\n"
         "import unittest%s\nunittest.main(module=None)")
HEAD = re.compile(r"(?:FAIL|ERROR|UNEXPECTED SUCCESS): (\S+)(?: \(([^\s()]+)\))?")
NODE = re.compile(r"^test at .*\n✖ (.+?)(?: \([\d.]+ms\))?$", re.M)
SINGLE = re.compile(r"[\w.]+\.test\w*")  # endereço que o unittest aceita; preparo e importação não têm


def free_memory():
    """Memória livre em bytes, ou None quando o sistema não informa."""
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e")]
        status = Status(size=ctypes.sizeof(Status))
        return status.free if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) * 1024
    except (OSError, AttributeError):
        return None


def workers():
    free = free_memory()
    return max(1, min(JOBS, os.cpu_count() or 1, JOBS if free is None else free // MEMORY_PER_JOB))


def python(*names):
    # -u e -v: num teste preso, o registro já tem a saída dele e o nome na última linha.
    return [sys.executable, "-u", "-c", START % (", " + escolha.GUARD), "-v", *names]


def commands(tests, extras):
    """(nome, comando, pasta): um processo por arquivo de teste, mais as verificações extras."""
    found = [(Path(test).stem, python(Path(test).stem), escolha.TESTS) for test in tests]
    if escolha.BUDGET in extras:
        found.append((escolha.BUDGET, [sys.executable, "tests/check_context_budget.py", "--verbose"], "skills/yabook"))
    if escolha.SCREENS in extras:  # outra pasta, com dados de exemplo próprios: a proteção não é importável dali
        found.append((escolha.SCREENS, [sys.executable, "-u", "-c", START % "", "discover", "-v", "-s", "."],
                      escolha.SCREEN_TESTS))
    if escolha.EXTENSION in extras:
        found.append((escolha.EXTENSION, ["node", "apps/vscode/scripts/test.js"], "."))
    return found


class Runner:
    def __init__(self, root, folder, limit):
        self.root, self.folder, self.limit = Path(root), folder, limit
        self.running, self.lock, self.stopped = set(), threading.Lock(), False

    def log(self, name, suffix=""):
        return self.folder / (re.sub(r"\W+", "-", name) + suffix + ".log")

    def run(self, name, command, cwd, suffix=""):
        """Código de saída e saída completa. Vai direto ao arquivo: um filho esquecido não prende a leitura."""
        log = self.log(name, suffix)
        # Grupo próprio no Linux, para encerrar também os filhos; no Windows, o taskkill segue a árvore.
        options = {} if os.name == "nt" else dict(start_new_session=True)
        with log.open("w", encoding="utf-8") as stream:
            try:
                with self.lock:
                    if self.stopped:
                        return 1, "Interrompido."
                    process = subprocess.Popen(command, cwd=self.root / cwd, stdin=subprocess.DEVNULL, stdout=stream,
                                               stderr=subprocess.STDOUT, env=dict(os.environ, PYTHON_COLORS="0"), **options)
                    self.running.add(process)
                try:
                    code = process.wait(self.limit)
                except subprocess.TimeoutExpired:
                    self.kill(process)
                    code, note = 1, "Passou do limite de %g s e foi encerrado." % self.limit
                    stream.seek(0, os.SEEK_END)
                    stream.write("\n" + note + "\n")
                finally:
                    with self.lock:
                        self.running.discard(process)
            except OSError as error:
                code = 1
                stream.write("Não consegui iniciar %s: %s\n" % (command[0], error))
        return code, log.read_text(encoding="utf-8", errors="replace")

    def first(self, name, command, cwd):
        """Primeira vez de um arquivo: avisa a falha na hora, sem esperar os outros."""
        code, output = self.run(name, command, cwd)
        if code and not self.stopped:
            # Uma gravação só, com a quebra de linha: há outros testes terminando ao mesmo tempo.
            print("Falhou agora: %s, que será repetido no fim. Registro: %s\n" % (name, self.log(name)), end="", flush=True)
        return code, output

    @staticmethod
    def kill(process):
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait()

    def stop(self):
        with self.lock:
            self.stopped, pending = True, list(self.running)
        for process in pending:
            self.kill(process)

    def all(self, jobs):
        """Em paralelo o que é seguro; depois, um por vez, os que medem tempo."""
        together = [job for job in jobs if job[0] not in ALONE]
        try:
            with ThreadPoolExecutor(workers()) as pool:
                try:
                    done = {job[0]: future for job, future in
                            [(job, pool.submit(self.first, *job)) for job in together]}
                    results = {name: future.result() for name, future in done.items()}
                except BaseException:
                    self.stop()
                    raise
            for job in jobs:
                if job[0] in ALONE:
                    results[job[0]] = self.first(*job)
        except BaseException:
            self.stop()
            raise
        return [results[job[0]] for job in jobs]


def excerpt(text):
    """Começo (qual teste, em que linha) e fim (o erro), sem as linhas de pilha do Node."""
    lines = [line[:WIDTH] for line in text.strip().splitlines() if line.strip() and not re.match(r"\s+at \S", line)]
    if len(lines) > LINES:
        lines[FIRST:FIRST - LINES] = ["[...]"]
    return "\n".join("    " + line for line in lines)


def failures(output):
    """{nome: trecho do erro}, do unittest ou do Node."""
    found = {}
    for block in re.split(r"^={70}\n", output, flags=re.M)[1:]:
        head = HEAD.match(block)
        if not head:
            continue
        method, address = head.groups()
        name = method
        if address and "_FailedTest" not in address:  # Python 3.10 não repete o método no endereço
            name = address if address.endswith("." + method) else address + "." + method
        body = re.split(r"^-{70}\nRan \d+ test", block, maxsplit=1, flags=re.M)[0].replace("-" * 70 + "\n", "")
        found.setdefault(name, body)
    listed = output.partition("failing tests:\n")[2]
    heads = list(NODE.finditer(listed))
    for head, following in zip(heads, heads[1:] + [None]):
        found.setdefault(head.group(1), listed[head.start():following.start() if following else None])
    return found


def count(output):
    """Testes rodados e pulados, pelo resumo do unittest."""
    ran = re.findall(r"^Ran (\d+) tests? in", output, re.M)
    skipped = re.findall(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", output, re.M)
    return int(ran[-1]) if ran else 0, int(skipped[-1]) if skipped else 0


def judge(runner, job, code, output):
    """(falhas, instáveis) de um arquivo, cada uma como (nome, trecho). Repete sozinho, num processo, o que falhou."""
    if not code:
        return [], []
    name, command, cwd = job
    found = failures(output) or {name: output}
    if cwd == escolha.TESTS and all(SINGLE.fullmatch(test) for test in found):
        command = python(*found)
    code, output = runner.run(name, command, cwd, "-de-novo")
    again = failures(output)
    if code and not again.keys() & found.keys():  # falhou sem dizer onde: nada é dado como instável
        again = found
    failed, unstable = [], []
    for test, text in found.items():
        (failed if code and test in again else unstable).append((test, excerpt(text)))
    return failed, unstable


def log_folder():
    """Pasta nova para esta rodada; ficam as últimas `KEEP`."""
    base = Path(tempfile.gettempdir()) / "yabook-testes"
    base.mkdir(exist_ok=True)
    for old in sorted(base.glob("2*"))[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=base))


def show(title, items):
    for number, (name, text) in enumerate(items):
        print("\n%s: %s" % (title, name) + ("\n" + text if number < SHOWN else " (erro no registro)"))


def enabled(hook):
    try:
        return (hook.config().get("testes") or {}).get("ligado") is not False
    except (OSError, ValueError, AttributeError):  # config ilegível não impede de testar
        return True


def main(argv=None, root=escolha.ROOT):
    import yabook_hook as hook
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("arquivos", nargs="*", help="arquivos a considerar; padrão: os alterados na branch")
    parser.add_argument("--base", default="origin/dev")
    parser.add_argument("--listar", action="store_true", help="só mostra a escolha, sem rodar")
    parser.add_argument("--ci", action="store_true", help="no PR: soma o grupo fixo e troca as saídas 3 e 4 por aviso")
    parser.add_argument("--limite", type=float, default=LIMIT, help="segundos por arquivo de teste (padrão: %d)" % LIMIT)
    args = parser.parse_args(argv)
    files = [name.replace("\\", "/") for name in args.arquivos] or escolha.changed_files(args.base, root)
    tests, extras, unknown, docs, later = escolha.plan(files, escolha.Selector(root))
    if args.ci:
        extras = [name for name in extras if name != escolha.SCREENS]
        if not all(map(escolha.documentation, files)):
            tests = sorted({*tests, *escolha.FIXED})
    jobs = commands(escolha.likely_first(tests, files, root), extras)
    on = args.ci or enabled(hook)
    if args.listar or args.ci or not on:
        print("%d arquivo(s) alterado(s); %d arquivo(s) de teste escolhido(s)." % (len(files), len(tests)))
        for name, _, _ in jobs:
            print("  - " + name)
        for name, others in later.items():
            print("Só na suíte depois do merge: outros %d testes que usam %s." % (others, name))
        if docs:
            print("Sem teste a rodar (documentação ou teste removido): " + ", ".join(docs))
    if not on and not args.listar:
        print("Nada rodou: `testes.ligado` está false no config. À mão, em %s: python -m unittest %s <teste>"
              % (escolha.TESTS, escolha.GUARD))
        return UNKNOWN
    failed, unstable, ran, skipped = [], [], 0, 0
    if jobs and not args.listar:
        folder, started = log_folder(), time.monotonic()
        print("%d arquivo(s) alterado(s), %d verificação(ões). Registro completo: %s" % (len(files), len(jobs), folder),
              flush=True)
        runner = Runner(root, folder, args.limite)
        try:
            for job, (code, output) in zip(jobs, runner.all(jobs)):
                more, less = count(output)
                ran, skipped = ran + more, skipped + less
                bad, shaky = judge(runner, job, code, output)
                failed += bad
                unstable += shaky
        except BaseException as error:
            runner.stop()
            hook.record_stats("Testes", 0, ms=round((time.monotonic() - started) * 1000), result="erro",
                              reason=type(error).__name__)
            raise
        seconds = time.monotonic() - started
        show("FALHOU", failed)
        show("INSTÁVEL (falhou e passou sozinho)", unstable)
        print("%s%d testes em %.0f s: %d falha(s), %d instável(is), %d pulado(s)."
              % ("\n" if failed or unstable else "", ran, seconds, len(failed), len(unstable), skipped))
        if later:
            print("Só na suíte depois do merge: testes de %d arquivo(s) muito usado(s); veja com --listar." % len(later))
        hook.record_stats("Testes", 0, ms=round(seconds * 1000), arquivos=len(jobs), testes=ran, falhas=len(failed),
                          instaveis=[name for name, _ in unstable],
                          result="falhou" if failed else "instavel" if unstable else "ok")
    elif not args.listar:
        print("%d arquivo(s) alterado(s); nenhum teste a rodar." % len(files))
    if any(name.startswith((escolha.SITE, escolha.SCREEN_TESTS)) for name in files) and escolha.SCREENS not in extras:
        print("A tela mudou. Para usá-la num navegador, de 1 a 2 minutos: python -m unittest discover -s "
              + escolha.SCREEN_TESTS)
    if unknown:
        print("\nATENÇÃO: sem teste conhecido para: %s.\nEscolha e rode um teste à mão, ou diga no PR que não há."
              % ", ".join(unknown))
    if args.ci:
        for title, names in (("Teste instável", [name for name, _ in unstable]), ("Arquivo sem teste conhecido", unknown)):
            if names:
                print("::warning title=%s::%s" % (title, ", ".join(names)))
        return FAILED if failed else 0
    return FAILED if failed else UNSTABLE if unstable else UNKNOWN if unknown else 0


if __name__ == "__main__":
    utf8_stdio()
    if os.name != "nt":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # encerra os testes em andamento antes de sair
    sys.exit(main())
