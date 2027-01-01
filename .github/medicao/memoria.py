"""Mede a memória do servidor do Tasks em vários commits, com o cenário de `test_server_memory_with_300_tasks`."""
import http.client, json, re, socket, statistics as st, subprocess, sys, tempfile, time
from pathlib import Path

PREPARE = """import sys
sys.path.insert(0, sys.argv[1])
from tasks_runtime.store import TaskStore, scaffold
scaffold(sys.argv[2]); store = TaskStore(sys.argv[2])
for i in range(300):
    store.save(dict(id="tarefa-%d" % i, tipo="tarefa", titulo="Tarefa %d com texto de exemplo" % i, coluna="backlog",
                    proximo_passo="Passo %d" % i), "## Registro\\n\\n- 2026-11-11 10:00 — feito\\n")
"""

def once(scripts, root, folder, trace=None):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0)); port = probe.getsockname()[1]
    config = folder / "cfg.json"
    config.write_text(json.dumps(dict(tasks=dict(root=str(root), machine="trabalho", port=port))))
    errors = open(trace, "w") if trace else subprocess.DEVNULL
    p = subprocess.Popen([sys.executable, *(["-X", "importtime"] if trace else []), str(scripts / "yabook_tasks.py"), "--config", str(config),
                          "board", "--serve"], stdout=subprocess.PIPE, stderr=errors, text=True)
    try:
        p.stdout.readline()
        for _ in range(3):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/api/estado"); state = json.loads(c.getresponse().read()); c.close()
        assert len(state["tarefas"]) == 300
        time.sleep(0.2)
        status = Path("/proc/%d/status" % p.pid).read_text()
        return [int(re.search(r"%s:\s+(\d+)" % k, status).group(1)) for k in ("VmRSS", "RssAnon", "RssFile")]
    finally:
        p.terminate(); p.wait(5); p.stdout.close()

before = None
for commit in sys.argv[2:]:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp); tree = tmp / "codigo"; tree.mkdir(); root = tmp / "dados"
        subprocess.run("git archive %s skills/yabook | tar -x -C %s" % (commit, tree), shell=True, check=True)
        scripts = tree / "skills/yabook/scripts"
        try:
            subprocess.run([sys.executable, "-c", PREPARE, str(scripts), str(root)], check=True)
            once(scripts, root, tmp)  # compila os módulos
            rows = [once(scripts, root, tmp) for _ in range(int(sys.argv[1]))]
            once(scripts, root, tmp, tmp / "imports.txt")
        except Exception as error:
            print("MED", commit, "falhou", repr(error)[:200], flush=True); continue
        loaded = {line.rsplit("|", 1)[1].strip() for line in (tmp / "imports.txt").read_text().splitlines() if line.count("|") == 2}
        rss, anon, file = zip(*rows)
        print("MED", sys.version.split()[0], commit, "rss min/med/max %d/%d/%d" % (min(rss), st.median(rss), max(rss)),
              "anon %d file %d" % (st.median(anon), st.median(file)), "acima %d/%d" % (sum(x >= 40960 for x in rss), len(rss)),
              "modulos %d" % len(loaded), flush=True)
        if before is not None: print("MOD", commit, "entrou", sorted(loaded - before), "saiu", sorted(before - loaded), flush=True)
        before = loaded
