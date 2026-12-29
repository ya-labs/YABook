# Como a pessoa usa: pacote publicado no lugar de sempre, um comando, teclado de verdade. Dados inventados.
set -u
R=$RUNNER_TEMP; export HOME=$R/pessoa; unset YABOOK_CONFIG; export DISPLAY=:8; Xvfb :8 -screen 0 900x700x24 & sleep 2
L=$HOME/.local/share/yabook/claude-marketplace/plugins; mkdir -p "$L" "$HOME/.config/yabook"
(cd "$GITHUB_WORKSPACE"; git fetch -q --depth 1 origin 9f4ead97b8f73cfea485654737664cea5c9421f2; mkdir "$R/pacote"; git archive FETCH_HEAD plugins | tar -x -C "$R/pacote"); cp -r "$R/pacote/plugins/yabook" "$L/yabook"; grep version "$L/yabook/.claude-plugin/plugin.json"
cp "$R/cfg/config.json" "$HOME/.config/yabook/config.json"; md5sum "$HOME/.config/yabook/config.json"
(cd "$R/outro/memoria" && git pull -q --rebase && echo oi >> novo.md && git add -A && git commit -qm n && git push -q)
C="python3 $L/yabook/skills/yabook/scripts/yabook_launcher.py janela"; echo "comando: $C"
/usr/bin/$C & J=$!; sleep 8
import -window root "$R/fotos/uso-1.png"
W=$(xdotool search --name '^YABook$' | tail -1); echo "janela: $W"; xdotool windowfocus "$W"; sleep 1
xdotool key shift+Tab shift+Tab; sleep 1; import -window root "$R/fotos/uso-2.png"; xdotool key Return; sleep 1; import -window root "$R/fotos/uso-3.png"; sleep 12
import -window root "$R/fotos/uso-4.png"
kill -0 $J && echo "ok     a janela continua aberta" || echo "FALHA  a janela fechou"
cat "$HOME/.config/yabook/pcs-iguais/estado.json"; ls -a "$HOME/.config/yabook" "$HOME/.config/yabook/pcs-iguais"; md5sum "$HOME/.config/yabook/config.json"; crontab -l 2>&1 | head -2; ls "$HOME/.config/systemd" "$HOME/.config/autostart" 2>&1
[ -f "$R/casa/memoria/novo.md" ] && echo "ok     a novidade da memória chegou" || echo "FALHA  a memória não chegou"
kill $J; sleep 1; pgrep -af yabook_ || echo "ok     nada ficou rodando"
