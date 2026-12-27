# Modo Direto

Quatro regras curtas para o agente ler, implementar e testar em menos passos. Vem **desligado**.
Ligado, o agente recebe as regras junto da primeira mensagem da conversa, e de novo só depois de uma compactação.

## Ligar e desligar

Na pasta do projeto, com `<plugin>` sendo a pasta do plugin instalado:

```text
python <plugin>/skills/yabook/scripts/yabook_direto.py ligar
python <plugin>/skills/yabook/scripts/yabook_direto.py desligar
python <plugin>/skills/yabook/scripts/yabook_direto.py ver
```

| Quero | Use |
|---|---|
| Só este projeto, com as worktrees dele | `ligar` ou `desligar` |
| Outro projeto | `ligar --projeto <pasta>` |
| Todos os projetos da máquina | `ligar --maquina`; apaga as escolhas por projeto |

A escolha vale para conversas novas. A conversa já aberta continua como começou.

## Esforço do modelo

O plugin não consegue mudar o esforço, e o Direto foi medido com esforço baixo. Na conversa, digite `/effort`
e escolha `low` (a tecla `s` vale só para aquela conversa), ou abra com `claude --effort low`.

## Medir

`yabook_direto.py medir [--dias 30]` compara as entregas com e sem o Direto: tempo, tokens, correções e o
esforço usado. Uma entrega é um card; sem card, é a conversa. A medição começa na primeira vez que o Direto
é ligado na máquina e guarda só contagens.

Se gastar menos sem aumentar as correções, deixe ligado. Se as correções subirem, use `desligar --maquina`.

## Voltar à versão anterior do plugin

Não precisa limpar nada: a versão anterior ignora `direto.json` e `direto-uso.jsonl`.
