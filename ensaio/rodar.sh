set -eu
S=$PWD/skills/yabook/scripts; PICO=$PWD/ensaio/pico.py; cd "$RUNNER_TEMP"; mkdir -p cfg remoto casa outro fotos; R=$PWD
export HOME=$R/pessoa YABOOK_CONFIG=$R/cfg/config.json; mkdir -p "$HOME"; git config --global user.name e; git config --global user.email e@example.invalid
PYTHONPATH=$S /usr/bin/python3 - <<'P'
from pathlib import Path
from tasks_runtime.store import TaskStore, scaffold
from tasks_runtime.commands import Tasks
from memory_runtime.core import Vault
import json, os
r=Path(os.environ["RUNNER_TEMP"])
scaffold(r/"casa/tasks"); t=Tasks(TaskStore(r/"casa/tasks"),dict(machine="casa"))
t.add("tarefa","Modelo",size=1)
m=next((r/"casa/tasks/tarefas").glob("*.md")); s=m.read_text(encoding="utf-8")
Vault(r/"casa/memoria").bootstrap("demo")
(r/"casa/docs").mkdir()
for i in range(1500): (r/"casa/docs"/("p%d.md"%i)).write_text("página %d\n"%i*40,encoding="utf-8")
json.dump(dict(memory_root=str(r/"casa/memoria"),plano=dict(docs=str(r/"casa/docs")),tasks=dict(root=str(r/"casa/tasks"),machine="casa",repository="copia/tasks"),destinos={"copia/tasks":str(r/"remoto/tasks.git")}),open(r/"cfg/config.json","w"))
P
for n in tasks memoria docs; do git init -q --bare -b main remoto/$n.git; (cd casa/$n; [ -d .git ] || git init -q -b main; git branch -M main 2>/dev/null || true; git remote add origin "$R/remoto/$n.git"; git add -A; git commit -qm inicio || true; git push -q -u origin HEAD:main; git branch -m main 2>/dev/null || true; git branch -q --set-upstream-to=origin/main); git clone -q remoto/$n.git outro/$n; done
novidade(){ for n in tasks memoria docs; do (cd outro/$n; git pull -q --rebase; echo "$1" >> nota.md; git add -A; git commit -qm n; git push -q); done; echo "- linha $1" >> "$(ls casa/tasks/tarefas/*.md | head -1)"; }
cat > rodada.py <<P
import sys; sys.path.insert(0,"$S")
import json, yabook_pcs as p
c=json.load(open("$YABOOK_CONFIG")); p.remote.url=lambda r:c["destinos"][r]; p.remote.info=lambda r:dict(private=True); p._slug=lambda a:"c/d"
print("\n".join(p.round_once("$YABOOK_CONFIG", asked=[])))
P
for i in 1 2; do novidade $i; /usr/bin/python3 $PICO rodada$i /usr/bin/python3 rodada.py; cat rodada$i.saida; done
export DISPLAY=:9; Xvfb :9 -screen 0 1000x700x24 & sleep 2
/usr/bin/python3 $PICO janela timeout 9 /usr/bin/python3 $S/yabook_launcher.py janela --sem-rede & sleep 6; import -window root fotos/janela.png; wait %2 || true; cat janela.saida

mkdir -p estados; /usr/bin/python3 "$(dirname "$PICO")/estados.py" "$S" estados
montage estados/*.png -tile 5x -geometry +8+8 -background "#3a3d46" fotos/estados.png

bash "$(dirname "$PICO")/uso.sh"
HOME=/home/runner bash "$(dirname "$PICO")/instalador.sh"
