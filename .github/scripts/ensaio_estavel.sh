#!/usr/bin/env bash
# Ensaia a instalação numa versão parada, em pasta e configuração próprias. Uso: ensaio_estavel.sh <pasta nova> <claude> <python>
set -u
R=$1; C=$2; PY=$3
[ -e "$R" ] && { echo "a pasta já existe: $R"; exit 2; }
mkdir -p "$R/casa" "$R/projeto"; R=$(cd "$R" && (pwd -W 2>/dev/null || pwd))
export HOME="$R/casa" USERPROFILE="$R/casa" CLAUDE_CONFIG_DIR="$R/casa/.claude" XDG_CONFIG_HOME="$R/casa/.config" XDG_DATA_HOME="$R/casa/.local/share"
export GIT_CONFIG_GLOBAL="$R/gitconfig" GIT_TERMINAL_PROMPT=0 PYTHONUTF8=1
unset CLAUDECODE CLAUDE_CODE_ENTRYPOINT CLAUDE_PLUGIN_ROOT
falhas=0; ok(){ echo "ok     $1"; }; ruim(){ echo "FALHA  $1"; falhas=$((falhas+1)); }
teste(){ local n=$1; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else ruim "$n"; fi; }
git clone -q --bare https://github.com/ya-labs/YABook.git "$R/espelho.git" || exit 3
G="git --git-dir=$R/espelho.git"
NOVA=$($G rev-parse plugins); ANTIGA=$($G log plugins --format=%H --grep='versão 0\.62\.0$' -1)
echo "nova: $($G log -1 --format=%s $NOVA) | antiga: ${ANTIGA:-não achada}"
$G update-ref refs/heads/estavel "$NOVA"
git config --global url."file://$R/espelho.git".insteadOf https://github.com/ya-labs/YABook.git
git config --global --add url."file://$R/espelho.git".insteadOf git@github.com:ya-labs/YABook.git
git config --global user.name ensaio; git config --global user.email ensaio@example.invalid; git config --global --add safe.directory '*'
(cd "$R/projeto" && git init -q -b dev && echo a > a.txt && git add . && git commit -qm inicio)
cd "$R/projeto"
versao(){ "$C" plugin list --json | "$PY" -c 'import json,sys;d=json.load(sys.stdin);d=d if isinstance(d,list) else d.get("installed",d);print(" ".join(p["version"] for p in d if p["id"].startswith("yabook@")))'; }
pasta(){ "$C" plugin list --json | "$PY" -c 'import json,sys;d=json.load(sys.stdin);d=d if isinstance(d,list) else d.get("installed",d);print([p["installPath"] for p in d if p["id"].startswith("yabook@")][0])'; }
ganchos(){ # roda cada hook como o Claude roda e guarda a saída
  local d="$R/saida-$1" raiz; raiz=$(pasta); mkdir -p "$d"
  "$PY" - "$raiz" "$d" "$R/projeto" "$PY" <<'P'
import json,os,subprocess,sys
raiz,d,proj,py=sys.argv[1:]
hooks=json.load(open(os.path.join(raiz,"hooks/hooks.json"),encoding="utf-8"))["hooks"]
base=dict(session_id="ensaio-"+os.path.basename(d),cwd=proj,transcript_path="",permission_mode="default")
ev=[("SessionStart",dict(source="startup")),("UserPromptSubmit",dict(prompt="Corrija o texto do arquivo a.txt")),
("PreToolUse",dict(tool_name="Bash",tool_input=dict(command="git commit -m teste"),tool_use_id="t1")),
("PostToolUse",dict(tool_name="Bash",tool_input=dict(command="git status"),tool_response=dict(stdout="",stderr=""),tool_use_id="t1")),
("Stop",dict(stop_hook_active=False,last_assistant_message="Pronto."))]
for nome,extra in ev:
    for g in hooks.get(nome,[]):
        for h in g["hooks"]:
            cmd=[py]+[a.replace("${CLAUDE_PLUGIN_ROOT}",raiz) for a in h.get("args",[])] if h.get("args") else h["command"].replace("${CLAUDE_PLUGIN_ROOT}",raiz)
            r=subprocess.run(cmd,shell=isinstance(cmd,str),input=json.dumps(dict(base,hook_event_name=nome,**extra)),capture_output=True,text=True,encoding="utf-8",cwd=proj,env=dict(os.environ,CLAUDE_PLUGIN_ROOT=raiz))
            open(os.path.join(d,nome+".txt"),"a",encoding="utf-8").write(r.stdout+("\n[erro] "+r.stderr if r.stderr else "")+"\n[codigo %d]\n"%r.returncode)
P
  grep -L 'codigo 0' "$d"/*.txt | sed 's/^/código de erro em /'
  if [ "$1" = antiga ]; then echo "info   antiga: menções ao Tasks: $(grep -ioE '\btasks?\b' "$d"/*.txt | wc -l)"
  elif grep -inE '\btasks?\b|quadro|\bcards?\b' "$d"/*.txt; then ruim "$1: apareceu texto do Tasks"; else ok "$1: nenhum texto do Tasks"; fi
  if grep -qiE 'push|branch' "$d/SessionStart.txt"; then ok "$1: regras de Git na abertura"; else ruim "$1: sem regras de Git na abertura"; fi
}
echo "== 1. do zero, pelo branch estavel"
"$C" plugin marketplace add ya-labs/YABook#estavel; "$C" plugin install yabook@ya-labs
V=$(versao); echo "instalada: $V"; [ -n "$V" ] && ok "instalou" || ruim "instalou"
ganchos zero; echo "-- o que está instalado"; "$C" plugin list; "$C" plugin marketplace list
echo "== 2. sai versão nova no plugins; o estavel fica parado"
P2=$($G commit-tree "$NOVA^{tree}" -p "$NOVA" -m "Publicar a versão 9.9.9"); $G update-ref refs/heads/plugins "$P2"
"$C" plugin marketplace update ya-labs; "$C" plugin update yabook@ya-labs
[ "$(versao)" = "$V" ] && ok "continua em $V" || ruim "mudou para $(versao)"
"$C" plugin marketplace list --json
echo "== 3. desfazer tudo"
"$C" plugin uninstall yabook@ya-labs; "$C" plugin marketplace remove ya-labs; [ -z "$(versao)" ] && ok "desinstalou" || ruim "desinstalou"
if [ -n "$ANTIGA" ]; then
echo "== 4. antiga pelo plugins, depois troca para o piloto"
$G update-ref refs/heads/plugins "$ANTIGA"
"$C" plugin marketplace add ya-labs/YABook#plugins; "$C" plugin install yabook@ya-labs; echo "instalada: $(versao)"
[ "$(versao)" = 0.62.0 ] && ok "0.62.0 instalada" || ruim "0.62.0 instalada"
ganchos antiga
mkdir -p "$HOME/.config/yabook"; echo guarda > "$HOME/.config/yabook/ensaio-guarda.txt"
echo "-- só acrescentar o endereço novo por cima (esperado: recusa)"
"$C" plugin marketplace add ya-labs/YABook#estavel
[ "$(versao)" = 0.62.0 ] && ok "por cima não troca nada" || ruim "por cima mudou para $(versao)"
trocar(){ "$C" plugin marketplace remove ya-labs; "$C" plugin marketplace add ya-labs/YABook#$1; "$C" plugin install yabook@ya-labs; }
echo "-- remover a origem, acrescentar a nova e instalar"
trocar estavel; "$C" plugin marketplace list --json; echo "ficou: $(versao)"
[ "$(versao)" = "$V" ] && ok "trocou de endereço e atualizou" || ruim "trocou de endereço e atualizou"
[ -f "$HOME/.config/yabook/ensaio-guarda.txt" ] && ok "dados do YABook mantidos na troca" || ruim "dados do YABook apagados na troca"
ganchos trocada
echo "== 5. voltar para a antiga, com o endereço apontado para ela"
$G update-ref refs/heads/estavel "$ANTIGA"
"$C" plugin marketplace update ya-labs; "$C" plugin update yabook@ya-labs; echo "com update: $(versao)"
[ "$(versao)" = 0.62.0 ] || { trocar estavel; echo "trocando a origem: $(versao)"; }
[ "$(versao)" = 0.62.0 ] && ok "voltou para a 0.62.0" || ruim "voltou para a 0.62.0"
fi
echo "falhas: $falhas"; [ $falhas = 0 ]
