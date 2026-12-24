# Assuntos

Assunto é uma área permanente, como Memória ou Docs. A pessoa cria e edita a
lista na base de tarefas; o agente só sugere. Ele organiza os cards e pode ter
um documento principal.

## Assunto do card

Cada card tem um assunto: o próprio ou, sem ele, o do ancestral mais próximo.
O próprio permanece quando o card muda de épico.

- Definir ou trocar: `add` ou `edit <id> --assunto <nome>`.
- Outros assuntos em que o card também mexe: `--assunto-secundario <nome>`,
  repetível. Não passam às filhas, e a lista nova substitui a anterior.
- Voltar a seguir o pai: `edit <id> --unset assunto`.
- Consultar: `search "" --assunto <nome>`, com os do assunto principal antes;
  `--assunto -` traz os sem assunto.
- `show` mostra o assunto atual e, se vier de cima, `herdado_de`.

Assunto nunca trava nada: sem ele, o card segue no quadro. Não classifique
cards em massa sem mostrar a prévia e receber o ok da pessoa.

## Tipo de trabalho

`--tipo-trabalho` aceita `ideia`, `feature`, `correcao` ou `estudo` em `add`,
`edit` e `search`. Card de issue sem tipo recebe `feature` ou `correcao` pelas
etiquetas `feature` e `bug`. Ideia fica fora do Quadro até ser pedida no filtro
de tipo, na busca ou no plano.

## Documento do assunto

O documento é achado pelo nome, sem código de card. É um anexo `.md` ou `.txt` compartilhado de qualquer tarefa, mesmo
concluída. Use quando a pessoa pedir para anotar, consultar ou tratar algo de
um assunto cadastrado, ou quando o hook indicar o documento.

| Pedido | Serviço |
| --- | --- |
| Ver os assuntos | `assunto list` |
| Ler | `assunto ler <nome> [--output <arquivo-novo>]` |
| Registrar | `assunto gravar <nome> --arquivo <arquivo> --versao <versao>` |
| Criar ou mudar | `assunto definir <nome> [--termo ...] [--excecao ...] [--documento @n:<anexo>]` |
| Renomear | `assunto definir <nome> --novo-nome <nome>`; os cards seguem ligados |
| Excluir o cadastro | `assunto excluir <nome>`; o documento fica, e os cards voltam a seguir o pai |

`<nome>` aceita o nome do assunto, parte dele ou uma das palavras cadastradas.

## Ler e registrar

1. Leia o documento inteiro antes de agir: ele pode já ter a causa ou a regra.
2. Para registrar, use `ler --output`, edite a cópia e grave com a `versao`
   devolvida. `gravar` substitui o documento e recusa se ele mudou depois da
   leitura; nesse caso, leia de novo e reaplique a mudança.
3. Ao responder, cite o assunto pelo nome, não o código do card.

## Indicação pelo hook

Quando a mensagem da pessoa cita uma das palavras de um assunto com documento, o
hook indica o documento uma vez por conversa, e de novo após a compactação do contexto. Só conta o começo do
que ela escreveu, sem colagens. É aviso: se o pedido for de outra coisa, siga sem ler.

- Palavra vale inteira, sem diferença de acento ou caixa, com plural simples.
- Exceção é a expressão que contém a palavra e fala de outra coisa, como
  `memória ram`. Se o aviso vier fora de hora, proponha a exceção à pessoa.
- `definir` altera só o que for informado, e a lista nova substitui a anterior.
- Quem escolhe os assuntos é a pessoa; o agente só sugere.

Renomear o anexo mantém o vínculo. Se ele for excluído, o aviso e o `ler` dizem
qual assunto ficou sem documento.
