"""As Configurações no Windows do GitHub, sem foco em botão."""
import sys, tempfile
from pathlib import Path
from datetime import datetime
sys.path.insert(0, "skills/yabook/scripts")
import yabook_janela as j, yabook_launcher as d
from PIL import ImageGrab
out = Path("fotos"); out.mkdir(exist_ok=True); cfg = Path(tempfile.mkdtemp()) / "config.json"; cfg.write_text("{}")
P = lambda k, t, **x: dict(dict(id=k, nome=d.NAMES[k], estado="em_dia", texto=t, pasta="/x", roda=True), **x)
ITEMS = [P("memoria", "Atualizada"), P("tasks", "Atualizado"), P("docs", "Fora da sincronização desta janela", estado="desligada", roda=False, fora=True)]
import json, yabook_automatic
real = Path(tempfile.mkdtemp()) / "config.json"; real.write_text(json.dumps(dict(memory_root=str(out), tasks=dict(root=str(out)))))
ALONE = yabook_automatic.state(real); print(ALONE)  # o que o programa responde no Windows
runs = [(t, s, n, "") for t in ("escuro", "claro") for s in (1, 1.5) for n in ("inicio", "partes", "sincronizacao", "atualizacao", "cargos")]
runs += [("escuro", 1, "partes", "falhou"), ("escuro", 1, "partes", "minimo"), ("escuro", 1, "cargos", "minimo")]
for theme, scale, tab, case in runs:
    w = j.Window(cfg, check=False, scale=scale, theme=theme)
    for _ in range(40): w.root.update(); w.root.after(10)
    w.root.after_cancel(w.timer); w.timer = w.root.after(10**6, lambda: None)
    if case == "minimo": w.root.geometry("480x380")
    w.items, w.ready, w.last, w.version, w.alone = ITEMS, True, datetime.now().astimezone().replace(hour=0, minute=1).isoformat(), "0.89.0", ALONE
    w.plugin.update(estado="em_dia", texto="Versão 0.89.0, a mais nova"); w.screen = tab
    if case == "falhou":
        w.unsaved, w.refused, w.alone = ("tasks", "O disco está cheio."), "Não consegui ligar. O agendador recusou o pedido.", dict(ALONE, pode=True)
    w.root.geometry("+20+20"); w.root.attributes("-topmost", True)
    for _ in range(20): w.root.update(); w.root.after(10)
    w.show()
    for _ in range(20): w.root.update(); w.root.after(10)
    r = w.root; x, y = r.winfo_rootx(), r.winfo_rooty()
    ImageGrab.grab((x - 8, y - 32, x + r.winfo_width() + 8, y + r.winfo_height() + 8)).save(out / ("%s-%d-%s%s.png" % (theme, scale * 100, tab, case and "-" + case)))
    w.close()
