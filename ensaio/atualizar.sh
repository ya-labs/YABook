# Atualizar pela janela, aberta pelo atalho do menu, numa instalação de verdade do Codex e do Claude desta máquina. Dados inventados.
set -u
R=$RUNNER_TEMP; export HOME=/home/runner PATH=/home/runner/.local/bin:$PATH DISPLAY=:7; Xvfb :7 -screen 0 900x700x24 & sleep 2; mkdir -p "$R/fotos"
diz(){ [ "$1" = 0 ] && echo "ok     $2" || { echo "FALHA  $2"; touch "$R/falhou"; }; }
mkdir -p "$HOME/.local/bin" "$HOME/.config/yabook"; printf '#!/bin/sh\nshift\nexec "$@"\n' > "$HOME/.local/bin/rtk"; chmod +x "$HOME/.local/bin/rtk"
/usr/bin/python3 .github/scripts/publicar_plugin.py --montar "$R/pacote" --versao 0.84.0 >/dev/null; N=$R/pacote/plugins/yabook
A=$HOME/.local/share/yabook/claude-marketplace/plugins/yabook; S=$A/skills/yabook/scripts; C=$HOME/.config/yabook/config.json
v(){ python3 -c "import json;print(json.load(open('$A/.claude-plugin/plugin.json'))['version'])"; }
NOVA=$(gh api "repos/ya-labs/YABook/contents/plugins/yabook/.claude-plugin/plugin.json?ref=plugins" --jq .content | base64 -d | python3 -c "import json,sys;print(json.load(sys.stdin)['version'])"); echo "publicada: $NOVA"
velha(){ python3 "$N/skills/yabook/scripts/yabook_plugin.py" sync --source "$N" --installed "$A" --adapter claude --apply | cut -c1-200; [ "$(v)" = 0.84.0 ]; diz $? "0.84.0 no Claude"; }
python3 "$N/skills/yabook/scripts/yabook_plugin.py" install-codex >/dev/null; codex plugin add yabook@yabook-local; velha
mkdir "$HOME/memoria"; echo "{\"memory_root\": \"$HOME/memoria\"}" > "$C"; S0=$(md5sum < "$C")
/usr/bin/python3 "$S/yabook_launcher.py" instalar --sim | tail -2
foto(){ import -window root "$R/fotos/atualizar-$1.png"; }
abre(){ env PATH=/usr/bin:/bin gio launch "$HOME/.local/share/applications/yabook.desktop" & sleep 9; W=$(xdotool search --name '^YABook$' | tail -1); xdotool windowfocus "$W"; sleep 1; xdotool key Tab Tab Return; sleep 1; xdotool key Tab Tab; sleep 1; }
espera(){ for i in $(seq 75); do [ "$(v 2>/dev/null)" = "$NOVA" ] && return 0; sleep 1; done; return 1; }
quem(){ pgrep -f 'yabook_launcher.py|abrir.py' | tr '\n' ' '; }
mv "$HOME/.local/bin/rtk" "$R/rtk"; abre; foto 1-lista; xdotool key Return; sleep 8; foto 2-falhou; [ "$(v)" = 0.84.0 ]; diz $? "sem um programa, nada mudou"
mv "$R/rtk" "$HOME/.local/bin/rtk"; ANTES=$(quem); echo "antes: $ANTES"; T=$SECONDS; xdotool key Return; sleep 1; foto 3-atualizando; espera; diz $? "um clique instalou a $NOVA, em $((SECONDS-T)) s"
sleep 14; foto 4-reaberta; D=$(quem); echo "depois: $D"; [ -n "$D" ] && [ "$D" != "$ANTES" ]; diz $? "a janela reabriu em outro processo"; [ "$(xdotool search --name '^YABook$' | wc -l)" = 1 ]; diz $? "uma janela só"
claude plugin list --json | grep -q "\"$NOVA\""; diz $? "Claude diz $NOVA"; codex plugin list --marketplace yabook-local --json | grep -q "\"$NOVA\""; diz $? "Codex diz $NOVA"
[ "$S0" = "$(md5sum < "$C")" ]; diz $? "configuração igual"
kill $D; sleep 1; velha; abre; xdotool key Return; sleep 2; pgrep -f yabook_remote_update >/dev/null; diz $? "atualização em andamento"; kill $(quem); sleep 1; [ -z "$(quem)" ]; diz $? "janela fechada no meio"
espera; diz $? "a atualização terminou sem a janela"; sleep 5; [ -z "$(quem)" ]; diz $? "fechada, não reabre"
[ ! -e "$R/falhou" ]
