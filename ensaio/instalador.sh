# Instalar, sincronizar sozinha, falhar, desligar e desinstalar, na conta de verdade da máquina. Dados inventados.
set -u
R=$RUNNER_TEMP; export HOME=/home/runner; unset YABOOK_CONFIG; export DISPLAY=:7; Xvfb :7 -screen 0 900x700x24 & sleep 2
sudo loginctl enable-linger runner; export XDG_RUNTIME_DIR=/run/user/$(id -u) DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus; sleep 2
git config --global user.name e; git config --global user.email e@example.invalid
diz(){ [ "$1" = 0 ] && echo "ok     $2" || { echo "FALHA  $2"; touch "$R/falhou"; }; }
P=$HOME/.local/share/yabook/claude-marketplace/plugins; mkdir -p "$P" "$HOME/.config/yabook" "$HOME/.local/bin" "$HOME/.local/share/applications"
cp -r "$R/pacote/plugins/yabook" "$P/yabook"; S=$P/yabook/skills/yabook/scripts; C=$HOME/.config/yabook/config.json
printf '\nurl = lambda name: "%s"\naccepted_urls = lambda name: {url(name)}\n' "$R/remoto/tasks.git" >> "$S/tasks_runtime/remote.py"
python3 -c "import json;c=json.load(open('$R/cfg/config.json'));c['destinos']={};open('$C','w').write(json.dumps(c,ensure_ascii=False,indent=2)+'\n')"
printf '#!/bin/sh\necho "$@" >> %s/avisos.txt\n' "$R" > "$HOME/.local/bin/notify-send"; chmod +x "$HOME/.local/bin/notify-send"; export PATH=$HOME/.local/bin:$PATH
retrato(){ (cd "$HOME"; find .config/yabook .config/systemd .local/share/applications .local/share/yabook -type f -not -name '*.pyc' 2>/dev/null | sort | xargs -d '\n' md5sum; crontab -l 2>&1); }
retrato > "$R/antes.txt"
L="python3 $S/yabook_launcher.py"; T=yabook-pcs-iguais
chega(){ for n in tasks memoria docs; do (cd "$R/outro/$n"; git pull -q --rebase; echo "$1" >> "sozinha-$1.md"; git add -A; git commit -qm n; git push -q); done; }
tem(){ [ -f "$R/casa/$1/sozinha-$2.md" ]; }
$L instalar < /dev/null; diz $((! $?)) "sem o sim, não instala"
retrato | diff -q - "$R/antes.txt" >/dev/null; diz $? "sem o sim, nada mudou"
printf 's\ns\n' | script -qec "$L instalar" /dev/null
desktop-file-validate "$HOME/.local/share/applications/yabook.desktop"; diz $? "atalho válido"; cat "$HOME/.local/share/applications/yabook.desktop"
systemctl --user is-enabled $T.timer; diz $? "agendador ligado"; systemctl --user list-timers --no-pager | head -3; cat "$C"
while [ "$(systemctl --user is-active $T.service)" = activating ]; do sleep 1; done; chega a; systemctl --user start $T.service; diz $? "rodada do agendador"
tem memoria a; diz $? "memória chegou sozinha"; tem tasks a; diz $? "Tasks chegou sozinho"; ! tem docs a; diz $? "Docs não foi tocado pela automática"
pgrep -af 'yabook_pcs|yabook_auto|iniciar.py'; diz $((! $?)) "nada ficou na memória"
[ ! -e "$R/avisos.txt" ]; diz $? "sem erro, sem aviso"
(cd "$GITHUB_WORKSPACE"; git fetch -q --depth 1 origin 9d1daef3e053497c29f2a55ca9e32d0382f8a4fa; mkdir "$R/antiga"; git archive FETCH_HEAD plugins/yabook | tar -x -C "$R/antiga")
python3 "$R/antiga/plugins/yabook/skills/yabook/scripts/yabook_pcs.py" --config "$C" rodar | tee "$R/velha.txt"; grep -q "Desligado neste PC" "$R/velha.txt"; diz $? "voltando à 0.82.7, a automática para e não envia nada"
git -C "$R/casa/tasks" remote set-url origin "$R/errado.git"; systemctl --user start $T.service; systemctl --user start $T.service; cat "$R/avisos.txt"
[ "$(grep -c 'YABook não sincronizou' "$R/avisos.txt")" = 1 ]; diz $? "erro avisado uma vez só"
git -C "$R/casa/tasks" remote set-url origin "$R/remoto/tasks.git"
chega b; systemctl --user start $T.service & python3 "$S/yabook_pcs.py" --config "$C" rodar --agora memoria tasks; wait $!; tem memoria b && tem tasks b; diz $? "botão e automática ao mesmo tempo, sem estrago"
git -C "$R/casa/tasks" status --short | head -3; git -C "$R/casa/memoria" status --short | head -3
gio launch "$HOME/.local/share/applications/yabook.desktop" & sleep 9; import -window root "$R/fotos/inst-1-ligada.png"
W=$(xdotool search --name '^YABook$' | tail -1); [ -n "$W" ]; diz $? "o atalho abriu a janela"
xdotool windowfocus "$W"; sleep 1; xdotool key Tab Return; sleep 1; xdotool key Tab Tab Tab Return; sleep 1; import -window root "$R/fotos/inst-1b-sincronizacao.png"
xdotool key Tab Tab Tab Tab; sleep 1; xdotool key Return; sleep 7; import -window root "$R/fotos/inst-2-desligada.png"
systemctl --user is-enabled $T.timer 2>&1; [ ! -e "$HOME/.config/systemd/user/$T.timer" ]; diz $? "desligada pela janela"
cmp "$C" <(python3 -c "import json;print(json.dumps(json.load(open('$C')),ensure_ascii=False,indent=2))"); grep -q pcs_iguais "$C"; diz $((! $?)) "configuração como antes"
xdotool windowfocus "$W"; sleep 1; xdotool key shift+Tab; sleep 1; xdotool key Return; sleep 7; import -window root "$R/fotos/inst-3-religada.png"; systemctl --user is-enabled $T.timer; diz $? "religada pela janela"
xdotool key Escape; sleep 1; xdotool key Tab Return; sleep 1; xdotool key Tab Tab Tab Tab Tab Tab Tab; sleep 1; xdotool key Return; sleep 6; import -window root "$R/fotos/inst-4-tasks-fora.png"
grep -A4 repositorios "$C"; python3 -c "import json;m=json.load(open('$C'))['pcs_iguais'];assert 'tasks' not in m['repositorios'] and 'memoria' in m['repositorios'], m"; diz $? "Tasks fora pela janela"
chega e; systemctl --user start $T.service; tem memoria e && ! tem tasks e; diz $? "a rodada sozinha respeita a parte desligada"
xdotool key Return; sleep 6; ! grep -q repositorios "$C"; diz $? "Tasks de volta pela janela"
pkill -f yabook_launcher; pkill -f abrir.py; sleep 1
chega c; systemctl --user start $T.service; for n in tasks memoria docs; do git -C "$R/casa/$n" rev-parse HEAD; done > "$R/dados.txt"
$L desinstalar --sim; diz $? "desinstalar"; for n in tasks memoria docs; do git -C "$R/casa/$n" rev-parse HEAD; done | diff - "$R/dados.txt"; diz $? "dados iguais depois de desinstalar"
retrato | diff - "$R/antes.txt"; diz $? "tudo como estava antes"
echo "--- com cron, sem systemd"
mkdir -p "$R/sem"; printf '#!/bin/sh\nexit 1\n' > "$R/sem/systemctl"; chmod +x "$R/sem/systemctl"; echo '0 1 * * * outro' | crontab -; retrato > "$R/antes.txt"
PATH=$R/sem:$PATH $L instalar --sim --automatica; diz $? "instalar com cron"; crontab -l
chega d; crontab -l | grep '^0 \*/2' | sed 's/^0 \*\/2 \* \* \* //' > "$R/linha.sh"; env -i HOME="$HOME" LOGNAME=runner PATH=/usr/bin:/bin sh "$R/linha.sh"; diz $? "linha do cron roda com ambiente pobre"; tem memoria d && tem tasks d; diz $? "cron trouxe Memória e Tasks"
PATH=$R/sem:$PATH $L desinstalar --sim; retrato | diff - "$R/antes.txt"; diz $? "cron: tudo como estava, com a linha do outro programa"
[ ! -e "$R/falhou" ]
