"""Rodapé da janela no Windows do GitHub, sem foco no botão."""
import sys, tempfile, ctypes
from pathlib import Path
from datetime import datetime
sys.path.insert(0, "skills/yabook/scripts")
import yabook_janela as j, yabook_launcher as d
from PIL import ImageGrab
out = Path("fotos"); out.mkdir(exist_ok=True); cfg = Path(tempfile.mkdtemp()) / "config.json"; cfg.write_text("{}")
P = lambda k, t: dict(id=k, nome=d.NAMES[k], estado="em_dia", texto=t, pasta="/x", roda=True)
OFF = dict(ligada=False, pode=True, texto="Só sincroniza quando você pedir."); ON = dict(ligada=True, pode=True, texto="Memória e Tasks, sozinhos a cada 2 horas.", horas=2)
runs = [(n, s, t, a, r) for t in ("escuro", "claro") for s in (1, 1.5) for n, a, r in (("desligada", OFF, ""), ("ligada", ON, ""), ("falhou", OFF, "Não consegui ligar. O agendador recusou o pedido."))]
for name, scale, theme, alone, refused in runs:
    w = j.Window(cfg, check=False, scale=scale, theme=theme)
    for _ in range(80): w.root.update(); w.root.after(10)
    w.root.after_cancel(w.timer); w.timer = w.root.after(10**6, lambda: None)
    w.items, w.ready, w.last, w.version, w.alone, w.refused = [P("memoria", "Atualizada"), P("tasks", "Atualizado"), P("docs", "Nada novo")], True, datetime.now().astimezone().replace(hour=0, minute=1).isoformat(), "0.87.0", alone, refused
    w.plugin.update(estado="em_dia", texto="Versão 0.87.0, a mais nova")
    w.root.geometry("+20+20"); w.root.attributes("-topmost", True); w.show()
    for _ in range(40): w.root.update(); w.root.after(10)
    r = w.root; x, y = r.winfo_rootx(), r.winfo_rooty()
    ImageGrab.grab((x - 8, y - 32, x + r.winfo_width() + 8, y + r.winfo_height() + 8)).save(out / ("%s-%s-%d.png" % (theme, name, scale * 100)))
    w.close()
