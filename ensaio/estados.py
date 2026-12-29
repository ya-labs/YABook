"""Fotografa cada estado da janela, com dados inventados, na tela virtual."""
import subprocess, sys, tempfile, os
sys.path.insert(0, sys.argv[1]); out = sys.argv[2]
import yabook_janela as j, yabook_launcher as d
from pathlib import Path
from datetime import datetime
cfg = Path(tempfile.mkdtemp()) / "config.json"; cfg.write_text("{}")
P = lambda k, e, t="Nada novo", **x: dict(id=k, nome=d.NAMES[k], estado=e, texto=t, pasta="/x", **x)
now = datetime.now().astimezone(); old = now.replace(hour=0, minute=1).isoformat()
A = lambda k, c, late=True, auto=False, r="": dict(d._advice(c, late, auto, r, old, now), id=k, nome=d.NAMES[k], pasta="/x")
ok = lambda *ks: [P(k, "em_dia", dict(memoria="Atualizada", tasks="Atualizado", docs="Baixou 2 commits")[k]) for k in ks]
NEWS = [("0.82.%d" % n, ["Dar a cada assunto do Tasks um documento que o agente encontra pelo nome", "Outra mudança"]) for n in (3, 2, 1)]
C = dict(
    emdia=ok("memoria", "tasks", "docs"), nova=ok("memoria", "tasks", "docs"),
    github=[*ok("memoria"), A("tasks", "parado", r="could not resolve host"), *ok("docs")],
    duas=[A("memoria", "parado", r="operation timed out"), A("tasks", "conflito"), *ok("docs")],
    nunca=[P("memoria", "nunca", "Ainda não foi sincronizada"), P("tasks", "nunca", "Ainda não foi sincronizado"), P("docs", "nunca", "Ainda não foi sincronizado")],
    parados=[P("memoria", "so_neste_pc", "Nada é enviado ao GitHub"), *ok("tasks"), P("docs", "desligada", "Não sincroniza neste PC")],
    avisos=[A("memoria", "manual"), *ok("tasks"), A("docs", "retido")],
    esperando=[*ok("memoria", "tasks"), A("docs", "sem_commit", False, True)],
    termos=[*ok("memoria", "tasks"), dict(P("docs", "em_dia"), dica="Nomes de empresa ou cliente não são conferidos: falta a lista de termos.")],
    sincronizando=ok("memoria", "tasks", "docs"), mudancas=ok("memoria", "tasks", "docs"))
runs = [(n, 1, "escuro", (560, 464)) for n in C] + [("nova", 1, "claro", (560, 464)), ("duas", 1, "claro", (560, 464)), ("avisos", 1, "claro", (560, 464)), ("sincronizando", 1, "claro", (560, 464)),
        ("duas", 1, "escuro", (480, 380)), ("nova", 1, "escuro", (480, 380)), ("mudancas", 1, "escuro", (480, 380)), ("github", 1, "escuro", (900, 600)), ("duas", 1.5, "escuro", (560, 464))]
for i, (name, scale, theme, size) in enumerate(runs):
    w = j.Window(cfg, check=False, scale=scale, theme=theme)
    w.root.after_cancel(w.timer); w.timer = w.root.after(10**6, lambda: None)
    w.items, w.ready, w.last, w.automatic, w.version = C[name], True, old, name == "esperando", "0.82.0"
    w.plugin.update(estado="em_dia", texto="Versão 0.82.3, a mais nova")
    if name in ("nova", "mudancas", "github"):
        w.found = NEWS; w.plugin.update(estado="novidade", texto="Versão 0.82.3 disponível. A sua é a 0.82.0.")
    if name == "sincronizando":
        w.busy, w.steps = ("memoria", "docs", "tasks"), (dict(memoria=[]), "docs")
    if name == "mudancas": w.screen = "mudancas"
    if name == "nunca": w.last = None
    w.root.geometry("%dx%d+0+0" % tuple(int(v * scale) for v in size))
    w.show()
    for _ in range(60): w.root.update(); w.root.after(5)
    subprocess.run(["import", "-window", str(w.root.winfo_id()), "%s/%02d-%s.png" % (out, i, name)], check=True)
    w.close()
