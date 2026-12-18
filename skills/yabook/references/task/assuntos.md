# Documento por assunto

Cada assunto do Tasks tem um documento principal, achado pelo nome, sem código
de card. É um anexo `.md` ou `.txt` compartilhado de qualquer tarefa, mesmo
concluída. Use quando a pessoa pedir para anotar, consultar ou tratar algo de
um assunto cadastrado, ou quando o hook indicar o documento.

| Pedido | Serviço |
| --- | --- |
| Ver os assuntos | `assunto list` |
| Ler | `assunto ler <nome> [--output <arquivo-novo>]` |
| Registrar | `assunto gravar <nome> --arquivo <arquivo> --versao <versao>` |
| Criar ou mudar | `assunto definir <nome> --termo ... [--excecao ...] --documento @n:<anexo>` |
| Excluir o cadastro | `assunto excluir <nome>`; o documento continua no card |

`<nome>` aceita o nome do assunto, parte dele ou uma das palavras cadastradas.

## Ler e registrar

1. Leia o documento inteiro antes de agir: ele pode já ter a causa ou a regra.
2. Para registrar, use `ler --output`, edite a cópia e grave com a `versao`
   devolvida. `gravar` substitui o documento e recusa se ele mudou depois da
   leitura; nesse caso, leia de novo e reaplique a mudança.
3. Ao responder, cite o assunto pelo nome, não o código do card.

## Indicação pelo hook

Quando a mensagem da pessoa cita uma das palavras, o hook indica o documento uma
vez por conversa, e de novo após a compactação do contexto. Só conta o começo do
que ela escreveu, sem colagens. É aviso: se o pedido for de outra coisa, siga sem ler.

- Palavra vale inteira, sem diferença de acento ou caixa, com plural simples.
- Exceção é a expressão que contém a palavra e fala de outra coisa, como
  `memória ram`. Se o aviso vier fora de hora, proponha a exceção à pessoa.
- `definir` altera só o que for informado, e a lista nova substitui a anterior.
- Quem escolhe os assuntos é a pessoa; o agente só sugere.

Renomear o anexo mantém o vínculo. Se ele for excluído, o aviso e o `ler` dizem
qual assunto ficou sem documento.
