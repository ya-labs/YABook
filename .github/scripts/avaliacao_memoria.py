"""Exige no corpo do PR a comparação do avaliador quando o ranking da memória muda (#759).

Compara a assinatura do ranking no merge do PR com a da main (`HEAD^1`). Se mudou, a seção `## Avaliação da memória`
precisa trazer a saída de `eval-compare --pr`, feita com o código deste PR. Resultado pior aparece como aviso e não
barra: aceitar a troca é decisão de quem revisa.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "skills/yabook/scripts")]
import prova_real
from memory_runtime import ranking

SECTION = "avaliação da memória"
RUNTIME = "skills/yabook/scripts/memory_runtime/"


def source(ref, name, root=ROOT):
    shown = subprocess.run(["git", "show", "%s:%s%s" % (ref, RUNTIME, name)], cwd=root, capture_output=True,
                           text=True, encoding="utf-8")
    return None if shown.returncode else shown.stdout


def signature(ref, root=ROOT):
    return ranking.signature(lambda name: source(ref, name, root))


def reports(body):
    """Objetos JSON da seção, um por conjunto de casos; None sem a seção."""
    lines = prova_real.section(body, SECTION)
    if lines is None:
        return None
    text, found, decoder = "\n".join(lines), [], json.JSONDecoder()
    start = text.find("{")
    while start >= 0:
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError:
            end = start + 1
        else:
            found.append(value)
        start = text.find("{", end)
    return found


def problem(report, current, bases):
    """Por que a comparação não vale para este PR, ou None. `bases`: valores de `antes` que identificam a main."""
    versions = report.get("ranking")
    if not isinstance(versions, dict) or "antes" not in versions or "depois" not in versions:
        return "o JSON não é a saída de `eval-compare --pr`"
    if versions["depois"] != current:
        return ("a avaliação `depois` não foi feita com o ranking deste PR já atualizado com a main, ou usou `--floor` "
                "ou `--limite`; rode o `eval` de novo")
    if versions["antes"] not in bases:
        return "a avaliação `antes` não foi feita com o ranking da main, ou usou `--floor` ou `--limite`"
    if report.get("mesmos_casos") is not True or report.get("mesma_base") is not True:
        return "as duas avaliações precisam usar os mesmos casos e a mesma revisão da base"
    if report.get("mesmas_opcoes") is not True:
        return "as duas avaliações precisam usar o mesmo `--k` e o mesmo `--autoridade`"
    if not isinstance(report.get("casos"), int) or report["casos"] < 1:
        return "a comparação não tem casos"
    return None


def check(body, current, bases):
    found = reports(body)
    if found is None:
        return "o corpo do PR não tem a seção `## Avaliação da memória`"
    if not found:
        return "a seção `## Avaliação da memória` não tem o JSON do `eval-compare --pr`"
    return next(filter(None, (problem(report, current, bases) for report in found)), None)


def main(root=ROOT):
    current = signature("HEAD", root)
    base = signature("HEAD^1", root)
    if current == base:
        print("O ranking da memória não mudou.")
        return 0
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        body = (json.load(handle).get("pull_request") or {}).get("body")
    # Main anterior a este check: o `eval` dela não informa a assinatura.
    failure = check(body, current, (base,) if source("HEAD^1", "ranking.py", root) else (base, None))
    if failure:
        print("::error title=Avaliação da memória::Este PR muda o ranking da memória: %s. Rode `yabook_memory.py eval` "
              "com o código da main e com o deste PR e cole no corpo a saída de `eval-compare --pr`; editar o corpo "
              "roda o check de novo. Passo a passo em manual/guias/memoria-yabook.md." % failure)
        return 1
    for report in reports(body):
        print("Comparação válida: %s caso(s), %s melhoraram, %s pioraram."
              % (report["casos"], report.get("melhoraram"), report.get("pioraram")))
        if report.get("pioraram"):
            print("::warning title=Avaliação da memória::%s caso(s) pioraram com este ranking." % report["pioraram"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
