"""Roda os testes do que mudou, espera e mostra só o total, o que falhou e o trecho útil do erro.

A escolha é a de `testes_da_mudanca.py`, com os testes mais prováveis de quebrar primeiro. Cada arquivo de teste roda num
processo, com a saída inteira num registro. A falha é avisada na hora, com o registro dela; o resumo sai no fim.
O que falha é repetido uma vez, sozinho: se passar, sai como INSTÁVEL, com o nome e o erro da primeira vez.
Termina com 0 (passou), 1 (falhou), 4 (só instável) ou 3 (arquivo sem teste conhecido, ou desligado).

O número de processos é um só para o PC inteiro, entre todos os agentes (`vagas.py`): com o PC cheio, a rodada espera na
fila até 45 s e depois começa com um processo. Arquivo de `SPLIT` corre em lotes, conferidos teste a teste.

`testar.py unittest ...` faz o papel de `python -m unittest ...`: mesmos argumentos, erro inteiro no stderr e código 1 na
falha, sem repetir. O que ele não conhece vai direto ao unittest.

Desligar: `"testes": {"ligado": false}` no config do YABook.
Medição: evento `Testes` no log local do hook. Pergunta: em duas semanas, caem pela metade os turnos gastos em
esperar teste e ler registro (eram 462 chamadas em 7 dias)? Se não, ou se passar defeito que a suíte pega, remover.

Uso: python .github/scripts/testar.py [--listar] [--base origin/dev] [--limite segundos] [arquivo ...]
     python .github/scripts/testar.py unittest [-v] [teste ... | discover [-s pasta] [-p padrão]]
"""
import argparse
import importlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import testes_da_mudanca as escolha
import vagas

sys.path.insert(0, str(escolha.ROOT / "skills/yabook/scripts"))
from stdio_utf8 import utf8_stdio

# Medem tempo com limite curto: ao lado de outros testes, falhariam pela carga.
ALONE = {"test_memory_publish_worker", "test_session_state", "test_tasks_batch", "test_tasks_capture",
         "test_tasks_server", escolha.SCREENS}
JOBS = 4  # processos de uma rodada; o total do PC está em `vagas.py`
SPLIT = {"test_tasks_issueflow"}  # só entra arquivo medido e sem setUpClass, que cada lote repetiria
BY_LOT = 10  # menos testes que isso por lote não pagam abrir outro processo
LIMIT = 600  # segundos por arquivo de teste
KEEP = 24 * 3600  # segundos que um registro fica guardado; por idade, para não apagar o de outro agente em andamento
SHOWN, LINES, FIRST, WIDTH = 8, 12, 5, 240  # falhas com trecho; linhas por trecho, quantas do começo; letras por linha
FAILED, UNKNOWN, UNSTABLE = 1, escolha.UNKNOWN, 4
# A proteção é só importada: rodar os testes dela em cada processo custaria segundos por arquivo.
START = ("import sys\nfor s in (sys.stdout, sys.stderr): s.reconfigure(encoding='utf-8', errors='replace')\n"
         "import unittest%s\nunittest.main(module=None)")
CHILD = "import sys\nsys.path.append(sys.argv.pop(1))\nimport testar\ngetattr(testar, sys.argv[1])(*sys.argv[2:])"
RULE, LINE = "=" * 70 + "\n", "-" * 70 + "\n"
INCOMPLETE = "Lote incompleto: "
HEAD = re.compile(r"(?:FAIL|ERROR|UNEXPECTED SUCCESS): (\S+)(?: \(([^\s()]+)\))?")
NODE = re.compile(r"^test at .*\n✖ (.+?)(?: \([\d.]+ms\))?$", re.M)
SINGLE = re.compile(r"[\w.]+\.test\w*")  # endereço que o unittest aceita; preparo e importação não têm


def python(*names):
    # -u e -v: num teste preso, o registro já tem a saída dele e o nome na última linha.
    return [sys.executable, "-u", "-c", START % (", " + escolha.GUARD), "-v", *names]


def child(function, *args):
    return [sys.executable, "-u", "-c", CHILD, str(Path(__file__).parent), function, *map(str, args)]


def list_tests(target, *names):
    """No processo filho: grava em `target` o nome de cada teste. Sai com 1 se algo não carrega."""
    importlib.import_module(escolha.GUARD)
    loader, found = unittest.TestLoader(), []
    pending = [loader.loadTestsFromNames(names)]
    while pending:
        item = pending.pop()
        if isinstance(item, unittest.TestSuite):
            pending.extend(item)
        else:
            found.append(item.id())
    Path(target).write_text(json.dumps(sorted(set(found))), encoding="utf-8")
    sys.exit(1 if loader.errors else 0)


def run_lot(names, results):
    """No processo filho: roda os testes de um arquivo de nomes e grava o resultado de cada um assim que sai."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    importlib.import_module(escolha.GUARD)
    with open(results, "w", encoding="utf-8", buffering=1) as stream:
        class Result(unittest.TextTestResult):
            pass

        def recorded(method, outcome):
            def add(self, test, *args):
                getattr(super(Result, self), method)(test, *args)
                if method != "addSubTest" or args[1]:  # subteste que passou não encerra o teste
                    stream.write(json.dumps([test.id(), outcome]) + "\n")
            return add

        for method, outcome in dict(addSuccess="ok", addFailure="falhou", addError="erro", addSkip="pulado",
                                    addSubTest="falhou", addExpectedFailure="ok", addUnexpectedSuccess="falhou").items():
            setattr(Result, method, recorded(method, outcome))
        runner = unittest.TextTestRunner(verbosity=2, resultclass=Result)
        unittest.main(module=None, argv=["unittest", *json.loads(Path(names).read_text(encoding="utf-8"))],
                      testRunner=runner)


def absent(names, results):
    """Testes da lista sem resultado próprio nem erro ou pulo da classe (ou do módulo) deles."""
    try:
        done = {json.loads(line)[0] for line in results.read_text(encoding="utf-8").splitlines()}
    except (OSError, ValueError):  # o lote morreu antes de abrir, ou no meio de uma linha
        done = set()
    whole = tuple(match.group(1) + "." for match in (re.match(r"setUp(?:Class|Module) \((.+)\)$", name) for name in done)
                  if match)
    return [name for name in names if name not in done and not name.startswith(whole or "\0")]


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
    def __init__(self, root, folder, limit, repeats=True):
        self.root, self.folder, self.limit, self.repeats = Path(root), folder, limit, repeats
        self.slot, self.waited, self.lots = None, 0, {}
        self.running, self.lock, self.stopped = set(), threading.Lock(), False

    def say(self, text):
        # Uma gravação só, com a quebra de linha: há outros testes terminando ao mesmo tempo.
        print(text + "\n", end="", flush=True, file=sys.stdout if self.repeats else sys.stderr)

    def __enter__(self):
        """Pega a vaga que fica com a rodada até o fim. Sem trava ou sem pasta, segue com um processo por vez."""
        started = time.monotonic()
        try:
            self.slot = vagas.enter(self.say)
        except OSError as error:
            self.say("Sem o limite de testes do PC (%s): um processo por vez." % error)
        self.waited = time.monotonic() - started
        if self.waited >= 1:
            self.say("Fila de testes do PC: esperei %.1f s." % self.waited)
        return self

    def __exit__(self, *_):
        if self.slot:
            self.slot.release()

    def log(self, name, suffix=""):
        return self.folder / (re.sub(r"\W+", "-", name) + suffix + ".log")

    def run(self, name, command, cwd, suffix=""):
        """Código de saída e saída completa. Vai direto ao arquivo: um filho esquecido não prende a leitura."""
        log = self.log(name, suffix)
        # Grupo próprio no Linux, para encerrar também os filhos; no Windows, o taskkill segue a árvore.
        options = dict(creationflags=escolha.NO_WINDOW) if os.name == "nt" else dict(start_new_session=True)
        with log.open("w", encoding="utf-8") as stream:
            try:
                with self.lock:
                    if self.stopped:
                        return 1, "Interrompido."
                    process = subprocess.Popen(command, cwd=self.root / cwd, stdin=subprocess.DEVNULL, stdout=stream,
                                               stderr=subprocess.STDOUT, env=dict(os.environ, PYTHON_COLORS="0"), **options)
                    self.running.add(process)
                    vagas.tie(process)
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
        if name in self.lots:
            code, output = self.check(name, code, output)
        if code and self.repeats and not self.stopped:
            self.say("Falhou agora: %s, que será repetido no fim. Registro: %s" % (name, self.log(name)))
        return code, output

    def check(self, name, code, output):
        """Confere o lote por nome. O que faltou entra como erro, no formato do unittest."""
        lost = [("%s (%s)" % (test.rpartition(".")[2], test), "este teste não apareceu no resultado.")
                for test in absent(*self.lots[name])]
        if not lost and ("\nRan " not in output or code and not failures(output)):  # morreu no fim, sem o resumo
            lost = [(name.replace(" ", "-"), "o processo terminou com código %s sem dizer o motivo." % code)]
        blocks = "".join("%sERROR: %s\n%s%s%s\n\n" % (RULE, test, LINE, INCOMPLETE, text) for test, text in lost)
        return (1 if lost else code), blocks + output

    @staticmethod
    def spare():
        """Quantas vagas além da primeira esta rodada conseguiria agora."""
        slots = []
        try:
            while len(slots) < JOBS - 1 and (slot := vagas.extra()):
                slots.append(slot)
        except OSError:
            pass
        for slot in slots:
            slot.release()
        return len(slots)

    def split(self, job):
        """Os lotes de um arquivo medido, um por vaga. Sem vaga sobrando fica inteiro: lote em fila só soma partidas."""
        name, command, cwd = job
        if name not in SPLIT or not self.slot or not self.spare():
            return [job]
        target = self.folder / (name + "-lista.json")
        code, _ = self.run(name, child("list_tests", target, *command[command.index("-v") + 1:]), cwd, "-lista")
        names = [] if code else json.loads(target.read_text(encoding="utf-8"))
        total, found = min(1 + self.spare(), len(names) // BY_LOT), []
        if total < 2:
            return [job]
        for number in range(total):
            lot = "%s lote %d de %d" % (name, number + 1, total)
            files = self.log(lot).with_suffix(".json"), self.log(lot).with_suffix(".jsonl")
            files[0].write_text(json.dumps(names[number::total]), encoding="utf-8")
            self.lots[lot] = names[number::total], files[1]
            found.append((lot, child("run_lot", *files), cwd))
        return found

    @staticmethod
    def kill(process):
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                           creationflags=escolha.NO_WINDOW)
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

    def work(self, pending, results, empty, more):
        """Roda o que falta. `more` é processo além do primeiro: só com vaga, pedida de novo a cada arquivo."""
        while pending and not self.stopped:
            try:
                slot = vagas.extra() if more else None
            except OSError:
                return
            if more and not slot:
                empty.wait(1)
                continue
            try:
                try:
                    job = pending.popleft()
                except IndexError:  # outro processo da rodada pegou o último
                    return
                if not pending:
                    empty.set()
                results[job[0]] = self.first(*job)
            finally:
                if slot:
                    slot.release()

    def alone(self, job):
        try:
            mark = vagas.alone() if self.slot else None
        except OSError:
            mark = None
        try:
            return self.first(*job)
        finally:
            if mark:
                mark.release()

    def all(self, jobs):
        """[(verificação, resultado)]. Em paralelo o que é seguro; depois, um por vez, os que medem tempo."""
        results, empty = {}, threading.Event()
        try:
            jobs = [part for job in jobs for part in self.split(job)]
            pending = deque(job for job in jobs if job[0] not in ALONE)
            with ThreadPoolExecutor(JOBS) as pool:
                try:
                    for future in [pool.submit(self.work, pending, results, empty, number > 0)
                                   for number in range(JOBS if self.slot else 1)]:
                        future.result()
                except BaseException:
                    self.stop()
                    raise
            for job in jobs:
                if job[0] in ALONE:
                    results[job[0]] = self.alone(job)
        except BaseException:
            self.stop()
            raise
        return [(job, results[job[0]]) for job in jobs]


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
    lost = [(test, excerpt(text)) for test, text in found.items() if INCOMPLETE in text]
    found = {test: text for test, text in found.items() if INCOMPLETE not in text}
    if not found:  # lote que morreu ou perdeu teste é falha, mesmo que passe ao repetir
        return lost, []
    if cwd == escolha.TESTS and all(SINGLE.fullmatch(test) for test in found):
        command = python(*found)
    code, output = runner.run(name, command, cwd, "-de-novo")
    again = failures(output)
    if code and not again.keys() & found.keys():  # falhou sem dizer onde: nada é dado como instável
        again = found
    failed, unstable = lost, []
    for test, text in found.items():
        (failed if code and test in again else unstable).append((test, excerpt(text)))
    return failed, unstable


def log_folder():
    """Pasta nova para esta rodada; saem as mais velhas que `KEEP`."""
    base = Path(tempfile.gettempdir()) / "yabook-testes"
    base.mkdir(exist_ok=True)
    for old in base.glob("2*"):
        try:
            if time.time() - old.stat().st_mtime > KEEP:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:  # outra rodada apagou antes
            pass
    return Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=base))


def show(title, items):
    for number, (name, text) in enumerate(items):
        print("\n%s: %s" % (title, name) + ("\n" + text if number < SHOWN else " (erro no registro)"))


def enabled(hook):
    try:
        return (hook.config().get("testes") or {}).get("ligado") is not False
    except (OSError, ValueError, AttributeError):  # config ilegível não impede de testar
        return True


def address(name, here, tests):
    """(arquivo de teste, endereço a partir da pasta de testes), ou None se não é um teste da pasta."""
    if name.endswith(".py"):
        path = (here / name).resolve()
        return (path.stem, path.stem) if path.parent == tests and path.is_file() else None
    parts = name.split(".")
    for size in range(1, len(parts) + 1):
        path = here.joinpath(*parts[:size - 1], parts[size - 1] + ".py")
        if path.is_file() and path.resolve().parent == tests:
            return parts[size - 1], ".".join(parts[size - 1:])
    return None


def unittest_jobs(args, root):
    """Um processo por arquivo de teste, na ordem pedida; None quando só o unittest sabe tratar os argumentos."""
    here, tests, found = Path.cwd(), (Path(root) / escolha.TESTS).resolve(), {}
    names = [arg for arg in args if arg not in ("-v", "--verbose")] or ["discover"]
    if names[0] == "discover":
        options = dict(zip(names[1::2], names[2::2]))
        if len(names) % 2 == 0 or options.keys() - {"-s", "-p"} or (here / options.get("-s", ".")).resolve() != tests:
            return None
        found = {path.stem: [path.stem] for path in sorted(tests.glob(options.get("-p", "test*.py")))}
    for name in names if not found else ():
        known = address(name, here, tests)
        if not known:
            return None
        found.setdefault(known[0], []).append(known[1])
    return [(name, python(*wanted), escolha.TESTS) for name, wanted in found.items()] or None


def unittest_report(results, seconds, verbose):
    """Escreve no stderr o que o unittest escreveria e devolve o código de saída dele."""
    total, ran, code = Counter(), 0, 0
    for _, (status, output) in results:
        body, summary, tail = output.rpartition("\n" + LINE + "Ran ")
        if not summary:
            body = output
        ran += int(tail.split()[0]) if summary else 0
        listed = re.search(r"^(?:OK|FAILED) \((.*)\)$", tail, re.M) if summary else None
        total.update({key: int(value) for key, value in re.findall(r"([a-z ]+)=(\d+)", listed.group(1))} if listed else {})
        lost = output.count(INCOMPLETE)
        empty = bool(summary) and "NO TESTS RAN" in tail
        if status and not empty:
            code = FAILED
            total["errors"] += lost or (0 if summary else 1)
        start = body.find(RULE)
        if verbose or status and not empty:
            sys.stderr.write(body[0 if verbose or start < 0 else start:].rstrip("\n") + "\n")
    counts = {key.strip(): value for key, value in total.items() if value}
    order = ("failures", "errors", "skipped", "expected failures", "unexpected successes")
    details = ", ".join("%s=%d" % (key, counts[key]) for key in order if key in counts)
    nothing = not ran and not code and not counts and any(status for _, (status, _) in results)
    sys.stderr.write("\n%sRan %d test%s in %.3fs\n\n%s\n" % (
        LINE, ran, "" if ran == 1 else "s", seconds,
        "NO TESTS RAN" if nothing else ("FAILED" if code else "OK") + (" (%s)" % details if details else "")))
    return 5 if nothing else code  # 5 é o código do próprio unittest


def direct(args):
    # As saídas vão explícitas: sem janela, o filho não herda as do terminal.
    process = subprocess.Popen([sys.executable, "-m", "unittest", *args], stdin=subprocess.DEVNULL, stdout=sys.__stdout__,
                               stderr=sys.__stderr__, creationflags=escolha.NO_WINDOW)
    vagas.tie(process)
    return process.wait()


def like_unittest(args, root):
    """`python -m unittest`, dentro do limite do PC. Erro antes do primeiro teste também cai no unittest."""
    try:
        import yabook_hook as hook
        if not enabled(hook):
            return direct(args)
        jobs, folder = unittest_jobs(args, root), log_folder()
    except Exception as error:
        print("Indo direto ao unittest: %s: %s" % (type(error).__name__, error), file=sys.stderr)
        return direct(args)
    started = time.monotonic()
    with Runner(root, folder, None, repeats=False) as runner:
        if not jobs:
            return direct(args)
        runner.say("Registro completo: %s" % folder)
        code = unittest_report(runner.all(jobs), time.monotonic() - started, "-v" in args or "--verbose" in args)
    hook.record_stats("Testes", 0, ms=round((time.monotonic() - started) * 1000), espera=round(runner.waited * 1000),
                      arquivos=len(jobs), modo="unittest", result="falhou" if code else "ok")
    return code


def main(argv=None, root=escolha.ROOT):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["unittest"]:
        return like_unittest(argv[1:], root)
    import yabook_hook as hook
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("arquivos", nargs="*", help="arquivos a considerar; padrão: os alterados na branch")
    parser.add_argument("--base", default="origin/dev")
    parser.add_argument("--listar", action="store_true", help="só mostra a escolha, sem rodar")
    parser.add_argument("--limite", type=float, default=LIMIT, help="segundos por arquivo de teste (padrão: %d)" % LIMIT)
    args = parser.parse_args(argv)
    files = [name.replace("\\", "/") for name in args.arquivos] or escolha.changed_files(args.base, root)
    tests, extras, unknown, docs, later = escolha.plan(files, escolha.Selector(root))
    jobs = commands(escolha.likely_first(tests, files, root), extras)
    on = enabled(hook)
    if args.listar or not on:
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
            with runner:
                for job, (code, output) in runner.all(jobs):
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
        hook.record_stats("Testes", 0, ms=round(seconds * 1000), espera=round(runner.waited * 1000), arquivos=len(jobs), testes=ran, falhas=len(failed),
                          instaveis=[name for name, _ in unstable],
                          result="falhou" if failed else "instavel" if unstable else "ok")
    elif not args.listar:
        print("%d arquivo(s) alterado(s); nenhum teste a rodar." % len(files))
    if any(name.startswith(escolha.SITE) for name in files) and escolha.SCREENS not in extras:
        print("A tela mudou. Para usá-la num navegador, de 1 a 2 minutos: python -m unittest discover -s "
              + escolha.SCREEN_TESTS)
    if unknown:
        print("\nATENÇÃO: sem teste conhecido para: %s.\nEscolha e rode um teste à mão, ou diga no PR que não há."
              % ", ".join(unknown))
    return FAILED if failed else UNSTABLE if unstable else UNKNOWN if unknown else 0


if __name__ == "__main__":
    utf8_stdio()
    if os.name != "nt":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # encerra os testes em andamento antes de sair
    sys.exit(main())
