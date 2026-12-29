"""Pasta do Docs de exemplo: páginas, índice e frentes inventados, com data de alteração escolhida."""
import json
import os
import time
from pathlib import Path

from tasks_runtime import fronts

FRENTES = [("Loja", "azul", "Atende o balcão, a vitrine e o caixa."), ("Entregas", "verde", "Leva o pedido até a casa de quem comprou."),
           ("Horta", "limao", "Planta e colhe o que a cozinha usa."), ("Oficina", "laranja", "Conserta o que quebra na loja e na cozinha."),
           ("Desenvolvedor", "roxo", "Cada obra em andamento, do começo ao fim."), ("Cozinha", "rosa", "")]
PASTAS = ["loja", "entregas", "horta", "oficina", "desenvolvimento", "cozinha", "aprender", "organizacao", "ideias"]
TEMAS = ["balcão", "vitrine", "caixa", "estoque", "caminho", "canteiro", "ferramenta", "receita", "horário", "limpeza", "pedido", "etiqueta"]
SITUACOES = ["vale hoje", "em planejamento", "vale em parte", "passado"]
PLANO = """# Plano da vitrine

A vitrine muda a cada estação, sem fechar a loja.

## O que muda

A tarefa @{card} cuida da troca. As cores estão em [Cores da vitrine](cores-da-vitrine.md) e o caminho das caixas em [Rota curta](../entregas/rota-curta.md).

- Trocar as fotos na segunda.
- Lavar o vidro antes de abrir.

## Quanto custa

| Peça | Preço | Quando |
| --- | --- | --- |
| Papel | 12 | Segunda |
| Lâmpada | 40 | Terça |

### Papel

O papel vem em rolo de dez metros.

### Lâmpada

A lâmpada antiga continua acesa até a nova chegar.

## Como fica pronto

{linhas}

```
abrir a caixa
colar o papel <b>sem dobra</b>
```

## HTML no texto

<img src=x onerror="window.invadiu=1"><script>window.invadiu=2</script>

[clique](javascript:window.invadiu=3)

## Em aberto

- Medir a parede do fundo.
- Qual cor usar na entrada? @{card}
- Quem lava o vidro?
"""


def criar(raiz, card=1, total=60):
    """Escreve `total` páginas em `raiz` e devolve a pasta."""
    raiz, agora = Path(raiz), time.time()
    indice = []

    def pagina(caminho, texto, dias, **campos):
        alvo = raiz / caminho
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text(texto, encoding="utf-8")
        os.utime(alvo, (agora - dias * 86400 - 60,) * 2)
        if campos:
            indice.append(dict(caminho=caminho, **campos))

    linhas = "\n\n".join("Passo %d: medir, cortar e conferir antes de seguir para o próximo canto da vitrine." % n for n in range(1, 25))
    pagina("README.md", "# Mapa\n\nComece por aqui.", 40)
    pagina("loja/plano-da-vitrine.md", PLANO.format(card=card, linhas=linhas), 0, tipo="Plano", situacao="em planejamento")
    pagina("loja/cores-da-vitrine.md", "# Cores da vitrine\n\nTons de verão na entrada.\n\n## Tons frios\n\nAzul claro no fundo.\n\nVeja o [plano](plano-da-vitrine.md).", 2, tipo="Regra", situacao="vale hoje")
    pagina("loja/vitrine-antiga.md", "# Vitrine antiga\n\nEra de madeira.\n\n## Como era\n\nAs portas corriam num trilho, e a luz vinha só da rua. Quando chovia, a madeira inchava e a porta emperrava.\n\n- Duas prateleiras fixas.\n- Um pano verde no fundo.\n\n## Por que saiu\n\nO vidro deixa ver a loja inteira e não pede pintura todo ano.\n\n## Em aberto\n\n- Pergunta que não vale mais?", 1, tipo="Plano", situacao="passado",
           nota="A madeira deu lugar ao vidro.", substituido_por="loja/plano-da-vitrine.md")
    pagina("entregas/rota-curta.md", "# Rota curta\n\nO caminho mais curto passa pela praça.\n\nVolte ao [plano](../loja/plano-da-vitrine.md).", 3, tipo="Como funciona")
    pagina("entregas/plano-de-rotas.md", "# Plano de rotas\n\nTrês saídas por dia.\n\n## Falta decidir\n\n- Sair antes do almoço?\n- Levar gelo?", 6, tipo="Plano", situacao="vale em parte")
    pagina("aprender/ler-uma-etiqueta.md", "# Ler uma etiqueta\n\nUma etiqueta diz o preço e a validade.", 4, tipo="Estudo")
    pagina("horta/estudo-do-sol.md", "# Estudo do sol\n\nO canteiro da frente pega seis horas de sol.", 12, tipo="Estudo", situacao="vale em parte")
    for n in range(total - 8):
        pasta, tema, plano = PASTAS[n % len(PASTAS)], TEMAS[n // 3 % len(TEMAS)], n % 5 == 0 and PASTAS[n % len(PASTAS)] != "aprender"
        titulo = "%s %s, parte %d" % ("Plano: arrumar" if plano else "Notas sobre", tema, n + 1)
        texto = "# %s\n\nComo cuidar de %s sem parar o resto da casa.\n\n" % (titulo, tema) + "\n\n".join("## Passo %d\n\n%s" % (k, "Uma frase inventada para encher a página. " * 12) for k in range(1, 9))
        campos = dict(tipo="Plano", situacao=SITUACOES[n // 5 % 4]) if plano else dict(tipo="Ideia") if n % 7 == 0 else {}
        pagina("%s/%s-%03d.md" % (pasta, "plano" if plano else "nota", n + 1), texto, 1 + n % 45, **campos)
    (raiz / "docs").mkdir(exist_ok=True)
    frentes = [dict(frente=nome, serve=frase) for nome, _, frase in FRENTES if frase]
    (raiz / "docs/frentes.json").write_text(json.dumps(dict(frentes=frentes), ensure_ascii=False), encoding="utf-8")
    (raiz / "docs/indice-da-tela.json").write_text(json.dumps(dict(paginas=indice), ensure_ascii=False), encoding="utf-8")
    return raiz


def definir_frentes(base):
    for nome, cor, _ in FRENTES:
        fronts.define(base, nome, color=cor)
