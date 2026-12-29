# Voltar de versão e avançar de novo com o comando publicado, numa instalação de verdade (Codex e Claude) desta máquina.
set -u
R=$RUNNER_TEMP; export HOME=/home/runner PATH=/home/runner/.local/bin:$PATH
diz(){ [ "$1" = 0 ] && echo "ok     $2" || { echo "FALHA  $2"; touch "$R/falhou"; }; }
mkdir -p "$HOME/.local/bin" "$R/nova"; printf '#!/bin/sh\nshift\nexec "$@"\n' > "$HOME/.local/bin/rtk"; chmod +x "$HOME/.local/bin/rtk"
codex --version; claude --version
rmdir "$R/nova"; U=$(gh api repos/ya-labs/YABook/contents/plugins/yabook/.claude-plugin/plugin.json?ref=plugins --jq .content | base64 -d | python3 -c "import json,sys;print(json.load(sys.stdin)['version'])")
python3 .github/scripts/publicar_plugin.py --montar "$R/nova" --versao "$U"; N=$R/nova/plugins/yabook  # o código deste ramo com o número da última publicada: a volta à mesma versão é o caso difícil
A=$HOME/.local/share/yabook/claude-marketplace/plugins/yabook; S=$A/skills/yabook/scripts
v(){ python3 -c "import json;print(json.load(open('$1/.claude-plugin/plugin.json'))['version'])"; }
NOVA=$(v "$N"); echo "mais nova: $NOVA"
python3 "$N/skills/yabook/scripts/yabook_plugin.py" install-codex; codex plugin add yabook@yabook-local; diz $? "instalada no Codex"
python3 "$N/skills/yabook/scripts/yabook_plugin.py" sync --source "$N" --installed "$A" --adapter claude --apply | cut -c1-400; [ "$(v "$A")" = "$NOVA" ]; diz $? "instalada no Claude"
mkdir -p "$HOME/.config/yabook"; PYTHONPATH=$S python3 - <<'P'
from pathlib import Path
from tasks_runtime.store import TaskStore, scaffold
from tasks_runtime.commands import Tasks
import json
r=Path.home()/"base"; scaffold(r); t=Tasks(TaskStore(r),dict(machine="casa")); t.add("tarefa","Card da versao nova",size=1)
json.dump(dict(tasks=dict(root=str(r),machine="casa")),open(Path.home()/".config/yabook/config.json","w"))
P
quadro(){ (cd /; python3 "$S/yabook_tasks.py" board --serve --port 8799 >"$R/quadro.txt" 2>&1 & echo $! > "$R/pid"); for i in $(seq 20); do sleep 1; curl -fs http://127.0.0.1:8799/api/estado -o "$R/estado.json" && break; done
  grep -q "Card da versao nova" "$R/estado.json"; diz $? "Tasks abre na $1 e mostra o card"; curl -fs http://127.0.0.1:8799/ -o /dev/null; diz $? "a página do Tasks abre na $1"; kill "$(cat "$R/pid")"; rm -f "$R/estado.json"; sleep 1; }
confere(){ [ "$(v "$A")" = "$1" ]; diz $? "Claude, pasta na $1"; claude plugin list --json > "$R/c.json"; grep -m3 -i 'version\|enabled' "$R/c.json"; grep -q "\"$1\"" "$R/c.json"; diz $? "Claude diz $1"
  codex plugin list --marketplace yabook-local --json > "$R/x.json"; grep -q "\"$1\"" "$R/x.json"; diz $? "Codex diz $1"; }
confere "$NOVA"; quadro "$NOVA"
S0=$(md5sum < "$HOME/.config/yabook/config.json"); H0=$(git -C "$HOME/base" rev-parse HEAD 2>/dev/null)
for alvo in 0.83.0 ""; do
  python3 "$S/yabook_remote_update.py" ${alvo:+--versao $alvo} --apply > "$R/saida.json"; diz $? "comando terminou (${alvo:-mais nova})"
  python3 -c "import json;[print(k,x.get('status'),x.get('registration'),x.get('reason')) for k,x in json.load(open('$R/saida.json'))['components'].items()]"
  ls -l "$HOME/.codex/plugins/cache/yabook-local/yabook" | tail -n +2; confere "${alvo:-$NOVA}"; quadro "${alvo:-$NOVA}"
done
[ "$S0" = "$(md5sum < "$HOME/.config/yabook/config.json")" ]; diz $? "configuração igual"
[ ! -e "$R/falhou" ]
