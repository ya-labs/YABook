"""Ensaia quem tem a skill avulsa do YABook, de antes do plugin, em ~/.claude/skills. Roda os comandos da folha ao pé da letra.

O Claude Code roda de verdade, com um servidor local no lugar do modelo. Uso: python3 ensaio_skill.py <pasta nova> <claude>
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RAIZ, CLAUDE = Path(sys.argv[1]).resolve(), sys.argv[2]
REPO, ANTIGA = Path(__file__).resolve().parents[2], "418e3c99^"  # o último commit antes de existir o plugin
RAIZ.mkdir(parents=True)
CASA, PROJETO = RAIZ / "casa", RAIZ / "projeto"
SKILLS = CASA / ".claude/skills"
SKILLS.mkdir(parents=True), PROJETO.mkdir()
ambiente = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "YABOOK"))}
ambiente.update(HOME=str(CASA), PYTHONUTF8="1", GIT_CONFIG_GLOBAL=str(RAIZ / "gitconfig"), GIT_TERMINAL_PROMPT="0",
                XDG_CONFIG_HOME=str(CASA / ".config"), XDG_DATA_HOME=str(CASA / ".local/share"),
                ANTHROPIC_API_KEY="chave-de-ensaio", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
VER = "grep -RlisE --include=SKILL.md '^name: *yabook' ~/.claude/skills .claude/skills"
GUARDAR = "mkdir -p ~/yabook-skill-antiga && mv ~/.claude/skills/yabook ~/yabook-skill-antiga/"
VOLTAR = "mv ~/yabook-skill-antiga/yabook ~/.claude/skills/"
pedidos, FALHAS = [], []


def confere(nome, certo, detalhe=""):
    print(("ok     " if certo else "FALHA  ") + nome + ("" if certo else ": " + str(detalhe)[:600]), flush=True)
    if not certo:
        FALHAS.append(nome)


class Modelo(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        corpo = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or "{}")
        if "count_tokens" in self.path:
            return self.responde('{"input_tokens": 10}', "application/json")
        if corpo.get("tools"):
            pedidos.append(corpo)
        eventos = [
            {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "content": [], "model": corpo.get("model"),
             "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Pronto."}}, {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
        self.responde("".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in eventos), "text/event-stream")

    def do_GET(self):
        self.responde("{}", "application/json")

    def responde(self, texto, tipo):
        self.send_response(200)
        self.send_header("content-type", tipo)
        self.send_header("content-length", str(len(texto.encode())))
        self.end_headers()
        self.wfile.write(texto.encode())


def roda(*comando, cwd=PROJETO):
    return subprocess.run([str(c) for c in comando], cwd=cwd, env=ambiente, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=180)


def folha(comando):
    r = roda("bash", "-c", comando)
    print("$", comando, "\n ", (r.stdout + r.stderr).strip().replace(str(CASA), "~").replace("\n", "\n  ")[:500])
    return r


def conversa(pedido="oi"):
    """(skills do yabook que o Claude carregou, tudo o que chegou ao modelo)."""
    pedidos.clear()
    r = roda(CLAUDE, "-p", pedido, "--output-format", "stream-json", "--verbose", "--model", "claude-haiku-5-5")
    inicio = next((l for l in map(json.loads, filter(lambda l: l.startswith("{"), r.stdout.splitlines())) if l.get("subtype") == "init"), {})
    nomes = {n if isinstance(n, str) else n.get("name") for n in (inicio.get("slash_commands") or []) + (inicio.get("skills") or [])}
    return sorted(n for n in nomes if "yabook" in n.lower()), json.dumps(pedidos, ensure_ascii=False)


def arquivos(pasta):
    return {str(p.relative_to(pasta)): p.read_bytes() for p in pasta.rglob("*") if p.is_file()}


def instala():
    for passo in (("marketplace", "add", "ya-labs/YABook#plugins"), ("install", "yabook@ya-labs")):
        r = roda(CLAUDE, "plugin", *passo)
        confere("plugin " + " ".join(passo), r.returncode == 0, r.stderr or r.stdout)


servidor = ThreadingHTTPServer(("127.0.0.1", 0), Modelo)
threading.Thread(target=servidor.serve_forever, daemon=True).start()
ambiente["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:%d" % servidor.server_port
roda("git", "init", "-q", "-b", "dev")
copia = RAIZ / "clone"
copia.mkdir()
subprocess.run("git -C '%s' archive '%s' skills/yabook | tar -x -C '%s'" % (REPO, ANTIGA, copia), shell=True, check=True)
subprocess.run(["cp", "-r", str(copia / "skills/yabook"), str(SKILLS / "yabook")], check=True)
antes = arquivos(SKILLS / "yabook")
FRASE = "Orchestrate the YA LABS Method through"  # só na descrição da antiga

print("== só a skill avulsa")
nomes, chegou = conversa()
print("valendo:", nomes)
confere("a avulsa vale sozinha, como yabook", nomes == ["yabook"], nomes)
confere("a descrição da antiga chega ao modelo", FRASE in chegou)
confere("claude plugin list não mostra a avulsa", "yabook" not in roda(CLAUDE, "plugin", "list").stdout)
confere("o comando da folha acha a avulsa", ".claude/skills/yabook/SKILL.md" in folha(VER).stdout)

print("== instalar o plugin sem tirar a avulsa")
instala()
nomes, chegou = conversa()
print("valendo:", nomes, "| descrição da antiga no pedido:", FRASE in chegou)
duas = nomes == ["yabook", "yabook:yabook"]
confere("ficam as duas valendo (é o que a folha evita)", duas, nomes)
_, chegou = conversa("/yabook status")
print("quem atende /yabook com as duas:", "a antiga" if ".claude/skills/yabook" in chegou else "a do plugin" if "plugins/cache" in chegou else "não identificado")

print("== guardar a avulsa")
confere("guarda sem erro", folha(GUARDAR).returncode == 0)
confere("o comando da folha não acha mais nada", not folha(VER).stdout.strip())
nomes, chegou = conversa()
print("valendo:", nomes)
confere("só a do plugin vale", nomes == ["yabook:yabook"], nomes)
confere("a descrição da antiga não chega mais", FRASE not in chegou)
confere("a cópia guardada está inteira", arquivos(CASA / "yabook-skill-antiga/yabook") == antes)
_, chegou = conversa("/yabook status")
print("/yabook depois de guardar chega à do plugin:", "plugins/cache" in chegou)

print("== voltar")
for passo in (("uninstall", "yabook@ya-labs"), ("marketplace", "remove", "ya-labs")):
    roda(CLAUDE, "plugin", *passo)
confere("volta sem erro", folha(VOLTAR).returncode == 0)
nomes, chegou = conversa()
confere("a avulsa vale de novo, sozinha", nomes == ["yabook"] and FRASE in chegou, nomes)
confere("e está igual à de antes", arquivos(SKILLS / "yabook") == antes)

print("== a avulsa é um atalho para um clone")
roda("rm", "-r", SKILLS / "yabook")
(SKILLS / "yabook").symlink_to(copia / "skills/yabook")
confere("o comando da folha acha o atalho", "yabook/SKILL.md" in folha(VER).stdout)
instala()
confere("guarda o atalho", folha(GUARDAR).returncode == 0)
confere("o clone continua inteiro", arquivos(copia / "skills/yabook") == antes)
nomes, _ = conversa()
confere("só a do plugin vale", nomes == ["yabook:yabook"], nomes)

print("== a avulsa está no projeto")
(PROJETO / ".claude/skills").mkdir(parents=True)
subprocess.run(["cp", "-r", str(copia / "skills/yabook"), str(PROJETO / ".claude/skills/yabook")], check=True)
confere("o comando da folha acha a do projeto", ".claude/skills/yabook/SKILL.md" in folha(VER).stdout)
print("valendo:", conversa()[0])
print("falhas:", len(FALHAS))
sys.exit(bool(FALHAS))
