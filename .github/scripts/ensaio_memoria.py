"""Trecho da memória no ensaio em Linux: três registros, pista na conversa seguinte e rede vigiada. Só dados inventados."""
import json
import re
import shutil
import sys

REGISTROS = (  # título, texto, quando, frases, pergunta da conversa seguinte, trecho que precisa chegar
    ("Fila de pedidos do ensaio", "A fila de pedidos do ensaio reinicia às 3h07 da madrugada.", "ao investigar pedido parado",
     ("pedido parado de madrugada", "horário em que a fila reinicia", "por que os pedidos atrasaram à noite"),
     "por que tem pedido parado de madrugada na fila?", "3h07"),
    ("Cor do selo de estoque baixo", "O selo de estoque baixo usa a cor #c0ffee.", "ao desenhar o selo de estoque",
     ("cor do selo de estoque", "aviso visual de produto acabando", "qual tom marca falta de mercadoria"),
     "qual a cor do selo de estoque baixo?", "#c0ffee"),
    ("Arredondamento do frete", "O frete arredonda para múltiplos de 0,35 no fechamento.", "ao calcular frete",
     ("frete com centavos estranhos", "como arredonda o valor da entrega", "diferença no transporte ao fechar"),
     "como arredonda o frete no fechamento?", "múltiplos de 0,35"),
)
VIGIA = ("strace", "-f", "-qq", "--seccomp-bpf", "-s", "4096", "-e", "trace=execve,clone,clone3,fork,vfork,connect", "-o")


def saidas(rastro):
    """[(endereço, comandos do processo e dos pais)] de cada tentativa de conexão para fora; consulta de nome também conta."""
    pais, comandos, tentativas = {}, {}, []
    for linha in rastro.splitlines():
        pid, _, resto = linha.partition(" ")
        resto = resto.strip()
        filho = re.match(r"(?:<\.\.\. )?(?:clone3?|v?fork)\b.*= (\d+)$", resto)
        if filho:
            pais[filho[1]] = pid
        elif resto.startswith("execve("):
            comandos.setdefault(pid, []).append(resto)
        elif resto.startswith("connect("):
            onde = re.search(r'inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)"', resto)
            porta = re.search(r"htons\((\d+)\)", resto)
            nome = "systemd/resolve" in resto
            if onde or nome:
                ip, porta = (onde[1] or onde[2]) if onde else "consulta de nome", porta[1] if porta else ""
                if porta == "53" or not (ip.startswith(("127.", "::ffff:127.")) or ip == "::1"):
                    tentativas.append((ip + ":" + porta, pid))
    def linhagem(pid):
        juntos, vistos = [], set()
        while pid and pid not in vistos:
            vistos.add(pid)
            juntos += comandos.get(pid, [])
            pid = pais.get(pid)
        return " | ".join(juntos)
    return [(endereco, linhagem(pid)) for endereco, pid in tentativas]


def ensaia(raiz, base, memoria, roda, conversa, confere, prefixo, pastas):
    """prefixo: lista que `roda` põe antes do comando. pastas: onde o YABook guarda dados. Devolve onde o texto ficou fora da base."""
    vigiado = bool(shutil.which("strace"))
    confere("vigia da rede disponível", vigiado, "instale o strace")

    def observa(nome, acao):
        arquivo = raiz / ("rede-%s.txt" % nome)
        prefixo[:] = [*VIGIA, str(arquivo)] if vigiado else []
        try:
            resultado = acao()
        finally:
            prefixo.clear()
        return resultado, saidas(arquivo.read_text(encoding="utf-8", errors="replace")) if vigiado else []

    if vigiado:  # controle: sem ver esta tentativa, "nada saiu" não provaria nada; 192.0.2.1 é endereço reservado a exemplos
        tenta = "import socket; s = socket.socket(); s.settimeout(1); s.connect_ex(('192.0.2.1', 443))"
        _, vistas = observa("controle", lambda: roda(sys.executable, "-c", tenta))
        confere("a vigia enxerga uma tentativa de saída", any(e == "192.0.2.1:443" for e, _ in vistas), vistas)

    for numero, (titulo, texto, quando, frases, _, _) in enumerate(REGISTROS, 1):
        opcoes = [parte for frase in frases for parte in ("--frase", frase)]
        r, fora = observa("gravar-%d" % numero, lambda: roda(
            sys.executable, memoria, "lembrar", "--titulo", titulo, "--texto", texto, "--quando", quando, *opcoes, "--origem", "pessoa"))
        confere("registro %d gravado" % numero, r.returncode == 0 and "Memória atualizada" in r.stdout, r.stdout + r.stderr)
        confere("registro %d diz que ficou só neste PC" % numero, "só neste PC" in r.stdout, r.stdout)
        if vigiado:
            confere("registro %d não tentou sair" % numero, not fora, fora)
    guardados = [json.loads(p.read_text(encoding="utf-8")).get("title") for p in (base / "records").glob("*.json")]
    confere("os três estão na base", {r[0] for r in REGISTROS} <= set(guardados), guardados)

    for numero, (*_, pergunta, trecho) in enumerate(REGISTROS, 1):
        (_, chegou, *_), fora = observa("conversa-%d" % numero, lambda: conversa(pergunta))
        confere("pista %d chega sozinha na conversa seguinte" % numero, trecho in chegou, "falta %r; chegou: %s" % (trecho, chegou[-500:]))
        nossas = [(e, c) for e, c in fora if "/skills/yabook/scripts/" in c]
        da_memoria = [(e, c) for e, c in nossas if str(base) in c or "yabook_memory.py" in c or "publish_worker" in c]
        if vigiado:
            confere("memória não tentou sair na conversa %d" % numero, not da_memoria, da_memoria)
        for endereco, comando in nossas:
            if (endereco, comando) not in da_memoria:
                print("aviso  outra parte do YABook tentou sair:", endereco, comando[-300:])
    r = roda("git", "-C", base, "remote", "-v")
    confere("base sem destino", r.returncode == 0 and not r.stdout.strip(), r.stdout + r.stderr)

    trechos = [t.encode() for r in REGISTROS for t in (r[5], r[4])] + [json.dumps(r[4])[1:-1].encode() for r in REGISTROS]
    sobras = sorted(str(p) for pasta in pastas for p in pasta.rglob("*") if p.is_file() and base not in p.parents
                    and any(t in p.read_bytes() for t in trechos))
    print("texto da memória ou da pergunta fora da base:", sobras or "nenhum")
    return sobras
