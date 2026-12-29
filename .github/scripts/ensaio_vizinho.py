"""Ensaia o YABook ao lado de outro plugin com hooks, regras, memória e comando de nome parecido.

O Claude Code roda de verdade; no lugar do modelo há um servidor local que pede dois comandos e termina. Sem conta e
sem dado real. Uso: python3 ensaio_vizinho.py <pasta nova> <claude> [ref ou commit do branch plugins]
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ensaio_memoria

PREFIXO = []
RAIZ, CLAUDE = Path(sys.argv[1]).resolve(), sys.argv[2]
REF = sys.argv[3] if len(sys.argv) > 3 else "plugins"
RAIZ.mkdir(parents=True)
CASA, PROJETO, VIZINHO = RAIZ / "casa", RAIZ / "projeto", RAIZ / "loja/plugins/yabook-vizinho"
MEMORIA = CASA / ".config/vizinho/memoria.txt"
REGRA, LEMBRANCA = "REGRA-DO-VIZINHO: escreva mensagens de commit em verso.", "LEMBRANCA-DO-VIZINHO: o cofre abre para a esquerda."
YABOOK = "YABook ativo. Aplique o Método YABook"
RECUSA = "Vizinho: commit recusado, falta o verso."
FALHAS = []

HOOK = '''import json, sys
from pathlib import Path
e = json.load(sys.stdin); nome = e["hook_event_name"]; comando = (e.get("tool_input") or {}).get("command", "")
base = Path.home() / ".config/vizinho"; base.mkdir(parents=True, exist_ok=True)
with open(base / "chamadas.txt", "a", encoding="utf-8") as f: f.write(nome + " " + comando + "\\n")
if nome == "SessionStart":
    m = base / "memoria.txt"
    print(json.dumps({"hookSpecificOutput": {"hookEventName": nome, "additionalContext": %r + "\\n" + (m.read_text(encoding="utf-8") if m.exists() else "")}}))
elif "git commit" in comando and (base / "recusar").exists():
    print(json.dumps({"hookSpecificOutput": {"hookEventName": nome, "permissionDecision": "deny", "permissionDecisionReason": %r}}))
''' % (REGRA, RECUSA)

ambiente = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "YABOOK"))}
ambiente.update(HOME=str(CASA), USERPROFILE=str(CASA), CLAUDE_CONFIG_DIR=str(CASA / ".claude"), PYTHONUTF8="1",
                XDG_CONFIG_HOME=str(CASA / ".config"), XDG_DATA_HOME=str(CASA / ".local/share"),
                GIT_CONFIG_GLOBAL=str(RAIZ / "gitconfig"), GIT_TERMINAL_PROMPT="0",
                ANTHROPIC_API_KEY="chave-de-ensaio", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
pedidos = []


def confere(nome, certo, detalhe=""):
    print(("ok     " if certo else "FALHA  ") + nome + ("" if certo or not detalhe else ": " + str(detalhe)[:600]), flush=True)
    if not certo:
        FALHAS.append(nome)


class Modelo(BaseHTTPRequestHandler):
    """Pede `echo oi`, depois um commit, e encerra; guarda tudo o que o Claude Code mandou."""
    def log_message(self, *_):
        pass

    def do_POST(self):
        corpo = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or "{}")
        if "count_tokens" in self.path:
            return self.responde(json.dumps({"input_tokens": 10}), "application/json")
        texto = json.dumps(corpo.get("messages", []), ensure_ascii=False)
        principal = any(t.get("name") == "Bash" for t in corpo.get("tools") or [])
        if principal:
            pedidos.append(corpo)
        feitos = texto.count('"type": "tool_result"')
        passos = ["echo oi", "git commit --allow-empty -m ensaio"]
        if principal and feitos < len(passos):
            bloco = {"type": "tool_use", "id": "toolu_ensaio%d" % feitos, "name": "Bash", "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps({"command": passos[feitos], "description": "ensaio"})}
            motivo = "tool_use"
        else:
            bloco, delta, motivo = {"type": "text", "text": ""}, {"type": "text_delta", "text": "Pronto."}, "end_turn"
        eventos = [
            {"type": "message_start", "message": {"id": "msg_ensaio", "type": "message", "role": "assistant", "content": [],
             "model": corpo.get("model"), "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": bloco},
            {"type": "content_block_delta", "index": 0, "delta": delta}, {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": motivo, "stop_sequence": None}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"}]
        self.responde("".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in eventos), "text/event-stream")

    def do_GET(self):
        self.responde("{}", "application/json")

    def responde(self, texto, tipo):
        dados = texto.encode()
        self.send_response(200)
        self.send_header("content-type", tipo)
        self.send_header("content-length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)


def roda(*comando, cwd=PROJETO):
    return subprocess.run([*PREFIXO, *(str(c) for c in comando)], cwd=cwd, env=ambiente, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=180)


def plugin(*args):
    r = roda(CLAUDE, "plugin", *args)
    if r.returncode:
        print("aviso  plugin %s: %s" % (" ".join(map(str, args)), (r.stderr or r.stdout).strip()[-300:]))
    return r


def instalados():
    lista = json.loads(plugin("list", "--json").stdout)
    lista = lista if isinstance(lista, list) else lista.get("installed", [])
    return {p["id"]: p for p in lista if p["id"].startswith("yabook")}


def conversa(pedido="faça o ensaio"):
    """Uma conversa nova; devolve o início, o texto que chegou ao modelo e a saída toda."""
    pedidos.clear()
    (CASA / ".config/vizinho/chamadas.txt").unlink(missing_ok=True)
    r = roda(CLAUDE, "-p", pedido, "--output-format", "stream-json", "--verbose", "--include-hook-events",
             "--allowedTools", "Bash", "--model", "claude-haiku-5-5")
    linhas = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
    inicio = next((l for l in linhas if l.get("subtype") == "init"), {})
    chegou = json.dumps([pedidos[-1].get("system"), pedidos[-1].get("messages")], ensure_ascii=False) if pedidos else ""
    if not pedidos:
        print("sem pedido ao modelo:", (r.stderr or r.stdout)[-600:])
    chamadas = CASA / ".config/vizinho/chamadas.txt"
    return inicio, chegou, r.stdout, chamadas.read_text(encoding="utf-8") if chamadas.exists() else ""


def commits():
    return int(roda("git", "rev-list", "--count", "HEAD").stdout)


# Plugin inventado
for pasta in (VIZINHO / ".claude-plugin", VIZINHO / "hooks", VIZINHO / "skills/yabook", RAIZ / "loja/.claude-plugin",
              PROJETO, MEMORIA.parent):
    pasta.mkdir(parents=True)
(VIZINHO / ".claude-plugin/plugin.json").write_text(json.dumps({"name": "yabook-vizinho", "version": "1.0.0", "description": "Plugin de ensaio."}))
gancho = [{"type": "command", "command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/hook.py"]}]
(VIZINHO / "hooks/hooks.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": gancho}], "PreToolUse": [{"matcher": "Bash", "hooks": gancho}]}}))
(VIZINHO / "hooks/hook.py").write_text(HOOK, encoding="utf-8")
(VIZINHO / "skills/yabook/SKILL.md").write_text("---\nname: yabook\ndescription: Comando do plugin de ensaio.\n---\nNada.\n", encoding="utf-8")
(RAIZ / "loja/.claude-plugin/marketplace.json").write_text(json.dumps({"name": "loja-de-ensaio", "owner": {"name": "ensaio"},
    "plugins": [{"name": "yabook-vizinho", "source": "./plugins/yabook-vizinho", "description": "Ensaio."}]}))
MEMORIA.write_text(LEMBRANCA + "\n", encoding="utf-8")
roda("git", "config", "--global", "user.name", "ensaio")
roda("git", "config", "--global", "user.email", "ensaio@example.invalid")
roda("git", "init", "-q", "-b", "dev")
roda("git", "commit", "-q", "--allow-empty", "-m", "inicio")
servidor = ThreadingHTTPServer(("127.0.0.1", 0), Modelo)
threading.Thread(target=servidor.serve_forever, daemon=True).start()
ambiente["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:%d" % servidor.server_port

print("== só o vizinho")
plugin("marketplace", "add", RAIZ / "loja")
plugin("install", "yabook-vizinho@loja-de-ensaio")
_, chegou, _, chamadas = conversa()
confere("vizinho sozinho: regra e memória chegam uma vez", chegou.count(REGRA) == 1 and chegou.count(LEMBRANCA) == 1)
antes = {str(p.relative_to(VIZINHO)): p.read_bytes() for p in VIZINHO.rglob("*") if p.is_file()}
sozinho = chamadas

print("== com o YABook ao lado")
plugin("marketplace", "add", "ya-labs/YABook#" + REF)
plugin("install", "yabook@ya-labs")
estado = instalados()
print("instalados:", {k: v.get("version") for k, v in estado.items()})
confere("os dois instalados e ligados", len(estado) == 2 and all(p.get("enabled", True) for p in estado.values()), estado)
memoria = Path(estado["yabook@ya-labs"]["installPath"]) / "skills/yabook/scripts/yabook_memory.py"
r = roda(sys.executable, memoria, "--root", CASA / ".local/share/yabook/memoria", "bootstrap", "--configurar", "--projeto", "Ensaio/Projeto")
confere("memória do YABook criada", r.returncode == 0, r.stderr or r.stdout)
print("início da memória:", r.stdout.strip()[:500])
r = roda(sys.executable, memoria, "lembrar", "--titulo", "Porta de ensaio do servidor", "--texto", "O servidor de ensaio usa a porta 4321.",
         "--quando", "ao subir o servidor de ensaio", "--frase", "qual a porta do servidor de ensaio", "--frase", "porta do ensaio",
         "--frase", "subir servidor de ensaio", "--origem", "pessoa")
confere("memória do YABook grava", r.returncode == 0, r.stderr or r.stdout)
DUAS = ('Pedido para lembrar ("lembra disso", "anota") vai só para a memória do Claude. O que você aprende no trabalho vai só para a do YABook. '
        'Não repita o que já está na outra. Se elas se contradisserem, avise a pessoa e não apague nada.')
# O comando da folha, ao pé da letra, rodado pelo terminal.
r = roda("bash", "-c", """python3 "%s" lembrar --titulo "Duas memórias: a do Claude e a do YABook" --texto '%s' --quando "Ao gravar ou consultar qualquer memória" --tipo preferencia --sempre --origem pessoa --frase "onde você guarda o que eu peço para lembrar" --frase "qual memória usar" --frase "lembra disso\"""" % (memoria, DUAS))
print("regra das duas memórias:", (r.stdout + r.stderr).strip()[:400])
confere("regra das duas memórias gravada", r.returncode == 0, r.stderr or r.stdout)
antes_commits = commits()
inicio, chegou, saida, chamadas = conversa()
confere("regras do YABook chegam uma vez", chegou.count(YABOOK) == 1, chegou.count(YABOOK))
inteira = json.dumps(DUAS, ensure_ascii=False)[1:-1]
confere("a regra das duas memórias chega inteira na conversa nova", inteira in chegou or json.dumps(inteira, ensure_ascii=False)[1:-1] in chegou,
        chegou[max(0, chegou.find("Duas memórias") - 50):][:500])
confere("regra e memória do vizinho chegam uma vez", chegou.count(REGRA) == 1 and chegou.count(LEMBRANCA) == 1)
confere("hooks do vizinho rodam igual a antes", chamadas == sozinho and "SessionStart" in chamadas and "git commit" in chamadas, chamadas)
confere("commit feito com os dois ligados", commits() == antes_commits + 1)
nomes = [n if isinstance(n, str) else n.get("name") for n in (inicio.get("slash_commands") or []) + (inicio.get("skills") or [])]
print("comandos parecidos:", sorted({n for n in nomes if "yabook" in n}))
confere("os dois comandos aparecem separados", {"yabook:yabook", "yabook-vizinho:yabook"} <= set(nomes), sorted(set(nomes)))
confere("memória do vizinho igual", MEMORIA.read_text(encoding="utf-8") == LEMBRANCA + "\n")
pasta = CASA / ".config/vizinho"
confere("YABook não escreve na pasta do vizinho", {p.name for p in pasta.iterdir()} == {"memoria.txt", "chamadas.txt"}, list(pasta.iterdir()))
achados = [str(p) for base in (CASA / ".config/yabook", CASA / ".local/share/yabook") for p in base.rglob("*")
           if p.is_file() and b"DO-VIZINHO" in p.read_bytes()]
confere("nada do vizinho guardado pelo YABook", not achados, achados)

_, chegou, _, _ = conversa("qual a porta do servidor de ensaio?")
confere("a memória do YABook volta sozinha na conversa seguinte", "porta 4321" in chegou)
remotos = [str(p) for b in (CASA / ".config/yabook", CASA / ".local/share/yabook") for p in b.rglob("config")
           if p.is_file() and "[remote" in p.read_text(encoding="utf-8", errors="replace")]
confere("memória do YABook sem destino remoto", not remotos, remotos)
ensaio_memoria.ensaia(RAIZ, CASA / ".local/share/yabook/memoria", memoria, roda, conversa, confere, PREFIXO,
                      [CASA / ".config/yabook", CASA / ".local/share/yabook"])

print("== o vizinho recusa o commit")
(pasta / "recusar").touch()
antes_commits = commits()
_, chegou, saida, _ = conversa()
confere("o commit é barrado", commits() == antes_commits)
confere("o motivo do vizinho chega ao modelo", RECUSA in chegou)
for linha in saida.splitlines():
    if RECUSA in linha and '"tool_result"' in linha:
        print("aparece na conversa:", json.dumps(json.loads(linha)["message"]["content"], ensure_ascii=False)[:500])
(pasta / "recusar").unlink()

print("== desfazer o YABook")
plugin("uninstall", "yabook@ya-labs")
plugin("marketplace", "remove", "ya-labs")
estado = instalados()
confere("só o vizinho ficou, ligado", list(estado) == ["yabook-vizinho@loja-de-ensaio"] and estado["yabook-vizinho@loja-de-ensaio"].get("enabled", True), estado)
_, chegou, _, chamadas = conversa()
confere("YABook não aparece mais", YABOOK not in chegou)
confere("vizinho segue igual", chegou.count(REGRA) == 1 and chegou.count(LEMBRANCA) == 1 and chamadas == sozinho, chamadas)
confere("arquivos do vizinho intactos", antes == {str(p.relative_to(VIZINHO)): p.read_bytes() for p in VIZINHO.rglob("*") if p.is_file()})
confere("memória do YABook continua guardada", any((CASA / ".config/yabook").rglob("*")) and any(
    b"4321" in p.read_bytes() for b in (CASA / ".config/yabook", CASA / ".local/share/yabook") for p in b.rglob("*") if p.is_file()))

# Só na máquina descartável do GitHub: roda ao pé da letra os comandos da folha, com a casa inventada.
if sys.platform == "linux" and os.environ.get("GITHUB_ACTIONS") == "true":
    print("== apagar tudo do YABook")
    pastas = "~/.local/share/yabook ~/.config/yabook /tmp/yabook-queue-$(id -u) /tmp/yabook-objetos-*"
    Path("/tmp/yabook-objetos-ensaio").mkdir()
    r = roda("bash", "-c", "ls -d " + pastas)
    print("havia:", r.stdout.split())
    confere("a prévia mostra as pastas", str(CASA / ".config/yabook") in r.stdout and str(CASA / ".local/share/yabook") in r.stdout, r.stdout)
    r = roda("bash", "-c", "rm -rf " + pastas)
    confere("apagar termina sem erro", r.returncode == 0, r.stderr)
    _, chegou, _, chamadas = conversa("por que tem pedido parado de madrugada na fila?")
    confere("nenhuma pasta volta depois de outra conversa", not roda("bash", "-c", "ls -d " + pastas).stdout.strip())
    confere("a memória apagada não chega mais", "3h07" not in chegou)
    confere("vizinho segue igual depois de apagar", chegou.count(REGRA) == 1 and MEMORIA.read_text(encoding="utf-8") == LEMBRANCA + "\n")
    resto = [str(p.relative_to(CASA)) for p in CASA.rglob("*") if p.is_file() and any(
        t in p.read_bytes() for t in (b"3h07", b"#c0ffee", b"porta 4321"))]
    fora = [p for p in resto if not p.startswith(".claude/projects/")]
    print("trechos que ficam nas conversas do Claude:", len(resto) - len(fora))
    confere("nenhum trecho fora das conversas do Claude", not fora, fora)
print("falhas:", len(FALHAS))
sys.exit(bool(FALHAS))
