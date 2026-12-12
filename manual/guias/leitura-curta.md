# Leitura curta das respostas do agente

Como reduzir o texto que o agente escreve, em Claude Code e Codex, sem perder o
que importa para decidir.

## O que o YABook entrega

- **Cartão de turno** nos turnos que alteram algo: Resultado, Mudou, Você decide
  e Próxima etapa. Vale só para desenvolvimento.
- **Resposta primeiro** em análises e perguntas: abre com a resposta, sem formato
  fixo.
- O estilo opcional `YABook curto` reúne as duas regras. Ele não é forçado pelo
  plugin; a escolha continua da pessoa.
- O efeito aparece em `yabook metricas`: mediana e p90 de caracteres da resposta
  final por período.

## Claude Code

1. Ative o estilo `YABook curto`: no app, Configurações → Code → Estilo de saída;
   no terminal, `/config` → Output style. O sync do plugin instala o estilo em
   `~/.claude/output-styles/`; vale para sessões novas.
2. Para ler menos ainda, use também o estilo nativo **Concise**.
3. Use o **Focus view** para ver só o resultado final do turno.
4. Em tarefas grandes, prefira o **Plan mode** e comente o plano em vez de ler a
   implementação inteira.

## Codex

1. Cole as duas regras do estilo `YABook curto` em `AGENTS.md` do projeto, na
   seção de instruções de resposta.
2. Peça o plano antes (`/plan`) e revise-o por comentários.

## Verificação

Compare uma resposta de desenvolvimento antes e depois: ela deve terminar no
cartão e caber numa tela. Se não couber, o estilo não está ativo.
