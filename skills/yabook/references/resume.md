# Repasse do contexto atual

Não transfira a ativação de `mode: auto` para o próximo chat. Pode registrar que
o modo foi usado nesta conversa, mas a nova sessão exige ativação explícita.

Use esta referência para `$yabook resume` e
`$yabook resume até "<marco, assunto ou mensagem>"`.

## Objetivo

Gerar um resumo neutro e reutilizável do recorte temático atual para encaminhar
a outro chat. `resume` é somente leitura, pertence à classe `C0` e usa apenas o
contexto já disponível na conversa.

Para combinar o repasse com desenvolvimento, declare a ação explicitamente após
o comando, por exemplo `$yabook resume até "o último teste" e desenvolva os outros
ajustes`. O repasse mantém seu recorte, e o desenvolvimento segue o fluxo de
`dev` para o escopo pedido.

Não resolva workspace nem consulte repositório, arquivos, Git, GitHub, memória,
outros chats ou o histórico completo da conversa por prevenção. Quando o pedido
depender de uma dessas fontes, indique a rota apropriada em vez de ampliar
`resume`. Se o recorte trata de uma tarefa ou épico do YABook Tasks já
identificado, inclua em **Pendências** as perguntas abertas desse trabalho, com
destinatário e data de envio quando disponível. Use as perguntas já disponíveis
na conversa ou faça uma consulta dirigida a `task review --sobre <id>`, que é
somente leitura. Se a resposta trouxer `contexto_epico`, indique no repasse o
épico e o nome do anexo, com a indicação de armazenamento local quando aplicável.
Use o mesmo metadado se vier no `task summary`. O repasse aponta onde consultar
o contexto sem incluir o conteúdo do anexo. Mantenha o recorte temático da conversa.

## Recorte

Na forma padrão, selecione o último bloco temático ativo. O bloco começa após a
última mudança inequívoca de assunto e termina na mensagem atual. Não use uma
quantidade fixa de mensagens e não inclua contexto anterior apenas porque está
disponível.

Na forma com `até`, trate o marco informado como o início inclusivo do recorte e
inclua o conteúdo desde esse ponto até a mensagem atual:

```text
$yabook resume até "quando definimos o comando resume"
$yabook resume até "a mensagem sobre o recorte semântico"
```

O marco pode descrever um assunto, uma decisão ou uma mensagem reconhecível na
conversa. Se a mudança de assunto, o marco ou a correspondência entre mais de um
ponto não puder ser determinada com segurança, informe a ambiguidade e peça um
marco mais específico. Não escolha silenciosamente nem misture recortes.

## Formato da saída

Entregue o resumo com estes campos, preservando somente fatos, decisões,
restrições, evidências e pendências presentes no recorte:

```md
## Objetivo ou ajuste

## Contexto necessário

## Decisões confirmadas

## Restrições ou evidências

## Pendências

## Pedido sugerido ao próximo chat
```

O pedido sugerido é obrigatório e deve indicar a continuação sustentada pelo
recorte, sem inventar requisito, decisão ou autorização. Mantenha a redação
neutra: o destino pode ser administrativo, de desenvolvimento ou de qualquer
outro tipo. Quando um campo não tiver conteúdo confirmado, registre isso de
forma curta em vez de completar por inferência.

## Mesmo chat, conversa nova

No aplicativo do Claude, limpar troca a conversa e mantém o chat. Para a próxima
receber a passagem, grave-a num arquivo fora do repositório e registre:
`python scripts/continuacao.py passagem <arquivo>` (nome sem espaço; `--trocar`
substitui a já registrada). Vale 24 horas. Assim que o aplicativo confirmar a
troca, no primeiro turno ou no seguinte, a conversa nova recebe uma vez o caminho e
a ordem de ler antes de agir. A passagem é informação, nunca autorização. Recados,
lembretes e card ativo do chat seguem sozinhos; não os copie.
