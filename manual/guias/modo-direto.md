# Modo Direto

Quatro regras curtas para o agente ler, implementar e testar em menos passos. Vem **ligado**.
O agente recebe as regras junto da primeira mensagem da conversa, e de novo só depois de uma compactação.

## Ligar e desligar

Na pasta do projeto, com `<plugin>` sendo a pasta do plugin instalado:

```text
python3 <plugin>/skills/yabook/scripts/yabook_direto.py ligar
python3 <plugin>/skills/yabook/scripts/yabook_direto.py desligar
python3 <plugin>/skills/yabook/scripts/yabook_direto.py ver
```

| Quero | Use |
|---|---|
| Só este projeto, com as worktrees dele | `ligar` ou `desligar` |
| Outro projeto | `ligar` ou `desligar --projeto <pasta>` |
| Todos os projetos da máquina | `ligar --maquina` ou `desligar --maquina`; apaga as escolhas por projeto |

Sem escolha gravada, ou com o `direto.json` ilegível, vale ligado. A escolha vale para conversas novas. A conversa já aberta continua como começou.

## Medir

`yabook_direto.py medir [--dias 30]` compara as entregas com e sem o Direto: tempo, tokens, correções e o
esforço usado. Uma entrega é um card; sem card, é a conversa. A medição guarda só contagens.

Se gastar menos sem aumentar as correções, deixe ligado. Se as correções subirem, use `desligar --maquina`.

## Voltar à versão anterior do plugin

Não precisa limpar nada: a versão anterior ignora `direto.json` e `direto-uso.jsonl`.
