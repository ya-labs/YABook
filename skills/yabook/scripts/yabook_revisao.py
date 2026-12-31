"""Desfecho de cada apontamento da revisão de PR e a nota do Revisor (#1049).

Quem grava é o coordenador, quando decide o conserto. O log guarda só os campos, nunca o texto do código ou do
apontamento. Grave achado depois do merge tem o desfecho `passou`. Reanotar um PR e item com outro desfecho ou outra
gravidade exige `--substituir`; a última anotação vale, e a janela de dias se aplica depois disso.

`veredito` anota à mão, no mesmo log, se a revisão de um commit passou ou barrou, quando a linha do revisor não foi lida
pelo hook (#1282). Leva `origem` "mao" e não entra na nota.

Uso: python yabook_revisao.py [--arquivo X] anotar --pr N --item K --gravidade grave|menor|estilo
                                     --desfecho confirmado|falso|sem-prova|passou [--prova teste|conserto|depois]
                                     [--sha X] [--substituir]
     python yabook_revisao.py [--arquivo X] veredito --pr N --sha X --resultado passou|barrou --barram N [--substituir]
     python yabook_revisao.py [--arquivo X] nota [--dias 30 | --tudo] [--pr N]
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

GRAVIDADES = ("grave", "menor", "estilo")
DESFECHOS = ("confirmado", "falso", "sem-prova", "passou")
RESULTADOS = ("passou", "barrou")
PROVAS = ("teste", "conserto", "depois")
PESOS = {"grave": 4.0, "menor": 0.5, "estilo": 0.0, "falso": -0.3, "passou": -5.0}
SHA = re.compile(r"[0-9a-fA-F]{7,40}")


def log_path(arquivo=None):
    """Ao lado dos outros logs locais, na pasta de `YABOOK_CONFIG`; `--arquivo` vence `YABOOK_REVISAO`."""
    if arquivo or os.environ.get("YABOOK_REVISAO"):
        return Path(arquivo or os.environ["YABOOK_REVISAO"]).expanduser()
    config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
    return config.parent / "revisao.jsonl"


def _inteiro(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def validar(pr, item, gravidade, desfecho, prova=None, sha=None):
    if not (_inteiro(pr) and _inteiro(item)):
        raise ValueError("pr e item precisam ser inteiros a partir de 1")
    if gravidade not in GRAVIDADES or desfecho not in DESFECHOS or (prova and prova not in PROVAS):
        raise ValueError("gravidade, desfecho ou prova fora da lista")
    if desfecho == "passou" and gravidade != "grave":
        raise ValueError("passou só vale para grave")
    if prova and desfecho in ("falso", "sem-prova"):
        raise ValueError("falso e sem-prova não aceitam --prova")
    if prova == "depois" and desfecho != "passou":
        raise ValueError("--prova depois só vale com o desfecho passou")
    if sha and not SHA.fullmatch(sha):
        raise ValueError("--sha aceita só hexadecimal de 7 a 40 caracteres")


def anotar(path, pr, item, gravidade, desfecho, prova=None, sha=None, substituir=False, agora=None):
    validar(pr, item, gravidade, desfecho, prova, sha)
    anterior = next((linha for linha in ler(path, None) if linha["pr"] == pr and linha["item"] == item), None)
    if anterior and (anterior["desfecho"], anterior["gravidade"]) != (desfecho, gravidade) and not substituir:
        raise ValueError("PR #%d item %d já anotado como %s %s; use --substituir"
                         % (pr, item, anterior["gravidade"], anterior["desfecho"]))
    linha = {"data": (agora or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "pr": pr, "item": item,
             "gravidade": gravidade, "desfecho": desfecho}
    linha.update({key: value for key, value in (("prova", prova), ("sha", sha)) if value})
    return _gravar(path, linha)


def _gravar(path, linha):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        if handle.tell():
            with path.open("rb") as tail:
                tail.seek(-1, os.SEEK_END)
                if tail.read(1) != b"\n":  # linha cortada: a nova começa na linha seguinte
                    handle.write(b"\n")
        handle.write((json.dumps(linha, ensure_ascii=False) + "\n").encode("utf-8"))
    return linha


def veredito(path, pr, sha, resultado, barram, substituir=False, agora=None):
    """Sem `item`, a linha é pulada por `ler`, também nas versões antigas."""
    sha = sha.lower()
    if not _inteiro(pr) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("--pr precisa ser a partir de 1 e --sha, o commit completo, com 40 caracteres")
    if resultado not in RESULTADOS or barram < 0 or (resultado == "passou") != (barram == 0):
        raise ValueError("passou pede --barram 0; barrou, a partir de 1")
    anterior = None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else ():
        try:
            linha = json.loads(raw)
            if linha["origem"] == "mao" and (linha["pr"], linha["sha"]) == (pr, sha):
                anterior = linha["resultado"], linha["barram"]
        except (ValueError, KeyError, TypeError):
            continue
    if anterior and anterior != (resultado, barram) and not substituir:
        raise ValueError("PR #%d já anotado neste commit como %s, barram %s; use --substituir" % (pr, *anterior))
    return _gravar(path, {"data": (agora or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "pr": pr, "sha": sha,
                          "resultado": resultado, "barram": barram, "origem": "mao"})


def ler(path, dias=None, pr=None, agora=None):
    """Última anotação de cada PR e item, depois a janela; linha inválida, sem fuso ou com campo em texto é pulada."""
    if not path.exists():
        return []
    found = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            linha = json.loads(raw)
            linha["_data"] = datetime.fromisoformat(linha["data"])
            if linha["_data"].tzinfo is None:
                continue
            validar(linha["pr"], linha["item"], linha["gravidade"], linha["desfecho"], linha.get("prova"))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        found[(linha["pr"], linha["item"])] = linha
    inicio = (agora or datetime.now(timezone.utc)) - timedelta(days=dias) if dias else None
    return [linha for linha in found.values()
            if not (inicio and linha["_data"] < inicio) and (pr is None or linha["pr"] == pr)]


def classe(linha):
    """Onde a anotação entra na fórmula: grave, menor, estilo, falso, passou ou sem-prova."""
    if linha.get("desfecho") == "sem-prova":
        return "sem-prova"
    if linha.get("desfecho") in ("falso", "passou"):
        return linha["desfecho"]
    return linha.get("gravidade")


def somar(linhas):
    contagem = {key: 0 for key in (*PESOS, "sem-prova")}
    for linha in linhas:
        if classe(linha) in contagem:
            contagem[classe(linha)] += 1
    contagem["nota"] = round(sum(PESOS[key] * contagem[key] for key in PESOS), 2)
    return contagem


def numero(value):
    return ("%g" % value).replace(".", ",")


def texto(contagem):
    return ("nota %s · graves %d · menores %d · estilo %d · falsos %d · graves que passaram %d · sem prova %d"
            % (numero(contagem["nota"]), contagem["grave"], contagem["menor"], contagem["estilo"], contagem["falso"],
               contagem["passou"], contagem["sem-prova"]))


def nota(path, dias=30, pr=None, agora=None):
    linhas = ler(path, dias, pr, agora)
    if not linhas:
        return "Nenhum apontamento anotado no período."
    prs = sorted({linha["pr"] for linha in linhas})
    saida = ["PR #%s: %s" % (numero_pr, texto(somar([l for l in linhas if l.get("pr") == numero_pr])))
             for numero_pr in prs]
    total = somar(linhas)
    saida.append("Total (%d PRs, %s): %s" % (len(prs), "%d dias" % dias if dias else "tudo", texto(total)))
    if total["sem-prova"]:
        saida.append("%d apontamento(s) sem prova não entram na nota." % total["sem-prova"])
    return "\n".join(saida)


def dias_validos(value):
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError("--dias precisa ser inteiro a partir de 1")
    return int(value)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Desfecho dos apontamentos de revisão e nota do Revisor.")
    parser.add_argument("--arquivo", help="log JSONL; padrão revisao.jsonl ao lado do config do YABook")
    sub = parser.add_subparsers(dest="comando", required=True)
    a = sub.add_parser("anotar")
    a.add_argument("--pr", type=int, required=True)
    a.add_argument("--item", type=int, required=True)
    a.add_argument("--gravidade", choices=GRAVIDADES, required=True)
    a.add_argument("--desfecho", choices=DESFECHOS, required=True)
    a.add_argument("--prova", choices=PROVAS)
    a.add_argument("--sha")
    a.add_argument("--substituir", action="store_true", help="troca o desfecho ou a gravidade de um PR e item já anotado")
    v = sub.add_parser("veredito", help="anota à mão se a revisão de um commit passou ou barrou")
    v.add_argument("--pr", type=int, required=True)
    v.add_argument("--sha", required=True, help="commit revisado, com 40 caracteres")
    v.add_argument("--resultado", choices=RESULTADOS, required=True)
    v.add_argument("--barram", type=int, required=True, help="quantos apontamentos barram o PR")
    v.add_argument("--substituir", action="store_true", help="troca o veredito já anotado deste PR e commit")
    n = sub.add_parser("nota")
    janela = n.add_mutually_exclusive_group()
    janela.add_argument("--dias", type=dias_validos, default=30)
    janela.add_argument("--tudo", action="store_true", help="sem janela de dias")
    n.add_argument("--pr", type=int)
    args = parser.parse_args(argv)
    path = log_path(args.arquivo)
    if args.comando == "anotar":
        try:
            anotar(path, args.pr, args.item, args.gravidade, args.desfecho, args.prova, args.sha, args.substituir)
        except ValueError as error:
            parser.error(str(error))
        print("Anotado: PR #%d item %d, %s %s." % (args.pr, args.item, args.gravidade, args.desfecho))
    elif args.comando == "veredito":
        try:
            veredito(path, args.pr, args.sha, args.resultado, args.barram, args.substituir)
        except ValueError as error:
            parser.error(str(error))
        print("Anotado: PR #%d, %s, barram %d." % (args.pr, args.resultado, args.barram))
    else:
        print(nota(path, None if args.tudo else args.dias, args.pr))
    return 0


if __name__ == "__main__":
    sys.exit(main())
