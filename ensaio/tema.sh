# Tema do sistema de verdade (gsettings) e Docs parado por alteração sem commit, com a rodada real. Dados inventados.
set -u
export GSETTINGS_BACKEND=keyfile
S=$PWD/skills/yabook/scripts; R=$RUNNER_TEMP; export HOME=$R/pessoa XDG_CONFIG_HOME=$R/pessoa/.config YABOOK_CONFIG=$R/cfg/config.json; mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$R/cfg" "$R/fotos"
git config --global user.name e; git config --global user.email e@example.invalid; git config --global init.defaultBranch main; F=0
diz(){ if [ "$1" = "$2" ]; then echo "ok     $3: $2"; else echo "FALHA  $3: esperava $1, veio $2"; F=1; fi; }
P=org.gnome.desktop.interface
tema(){ gsettings set $P color-scheme "$1"; gsettings set $P gtk-theme "$2"; diz "$3" "$(/usr/bin/python3 -c "import sys;sys.path.insert(0,'$S');import yabook_janela as j;print(j.system_theme())")" "$(gsettings get $P color-scheme) $(gsettings get $P gtk-theme)"; }
tema default Yaru claro; tema prefer-light Adapta-Nokto claro; tema prefer-dark Yaru escuro; tema default Adapta-Nokto escuro
cd "$R"; git init -q --bare d.git; git clone -q d.git docs 2>/dev/null; (cd docs; echo a > a.md; git add -A; git commit -qm 1; git push -q -u origin HEAD:main)
git clone -q d.git outro; (cd outro; echo b > a.md; git commit -qam 2; git push -q)
(cd docs; echo minha > a.md; touch -d '1 hour ago' a.md .git/index)
echo "{\"plano\":{\"docs\":\"$R/docs\"},\"pcs_iguais\":{\"janela\":{\"partes\":[\"memoria\",\"tasks\"],\"agendador\":\"cron\"}}}" > "$YABOOK_CONFIG"
/usr/bin/python3 "$S/yabook_pcs.py" --config "$YABOOK_CONFIG" rodar --agora docs
diz minha "$(cat docs/a.md)" "a alteração da pessoa ficou"
diz "Falta gravar" "$(/usr/bin/python3 "$S/yabook_launcher.py" --config "$YABOOK_CONFIG" situacao | /usr/bin/python3 -c "import json,sys;print([p for p in json.load(sys.stdin)['partes'] if p['id']=='docs'][0].get('rotulo'))")" "rótulo do Docs"
export DISPLAY=:7; Xvfb :7 -screen 0 700x700x24 & sleep 2; /usr/bin/python3 "$S/yabook_launcher.py" --config "$YABOOK_CONFIG" janela --sem-rede & sleep 7; import -window root "$R/fotos/tema.png"
exit $F
