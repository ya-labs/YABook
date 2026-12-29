# O Tasks numa aba de um VS Code de verdade, do tarball e sem administrador. Dados inventados.
set -u
export R=$RUNNER_TEMP DISPLAY=:7 CODE=$HOME/vscode RAIZ=$PWD; mkdir -p "$R/fotos" "$HOME/.config/yabook" "$R/perfil/User" "$R/proj"
Xvfb :7 -screen 0 1400x900x24 & sleep 1
git config --global user.name e; git config --global user.email e@example.invalid
PYTHONPATH=skills/yabook/scripts python3 - <<'P'
from pathlib import Path
from tasks_runtime.store import TaskStore, scaffold
from tasks_runtime.commands import Tasks
import json
r=Path.home()/"base"; scaffold(r); t=Tasks(TaskStore(r),dict(machine="casa"))
for n in range(40): t.add("tarefa","Card %d de exemplo"%n,size=1)
json.dump(dict(tasks=dict(root=str(r),machine="casa")),open(Path.home()/".config/yabook/config.json","w"))
P
python3 -c "import json;json.dump({'yabook.scriptsDir':'$RAIZ/skills/yabook/scripts','yabook.python':'python3','workbench.startupEditor':'none','update.mode':'none','telemetry.telemetryLevel':'off','security.workspace.trust.enabled':False,'extensions.autoUpdate':False,'chat.disableAIFeatures':True},open('$R/perfil/User/settings.json','w'))"
V=$(python3 apps/vscode/scripts/package.py --saida "$R/yabook.vsix"); "$CODE/bin/code" --user-data-dir "$R/perfil" --extensions-dir "$R/ext" --install-extension "$V" 2>&1 | tail -2
"$CODE/bin/code" --version | head -2
mkdir -p "$R/bin"; printf '#!/bin/sh\necho "$@" >> "%s/abriu"\n' "$R" > "$R/bin/xdg-open"; chmod +x "$R/bin/xdg-open"; export PATH="$R/bin:$PATH"
NODE_PATH=/tmp/pw/node_modules timeout 600 node ensaio/aba.js; C=$?
[ $C = 0 ] && [ ! -e "$R/falhou" ]
