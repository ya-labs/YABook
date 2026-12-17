# YABook Tasks: calibração de Size

Leia ao estimar ou reestimar o Size de uma tarefa, em `task estimativa` e em
`task calibrar`.

A ficha e `task estimativa` comparam o Size inicial com captura repartida
entre tarefas simultâneas e horas informadas. O relatório mostra concluídas
sem horas, excluídas, dentro, abaixo e acima da faixa. `calibracao.maquinas_excluidas`
na configuração da base de tarefas é uma lista de máquinas e tem padrão
`[casa]`. Para desativar a captura numa máquina, use `tasks.capturar_horas: false`
na configuração local do plugin.

Durante um turno de trabalho, edições e testes reconhecidos pelo hook registram
uma janela na tarefa ativa naquele momento. Abrir uma issue, trocar de branch
ou integrar um PR por si só não registra uma janela nova. A repartição preserva
o tempo total da janela, inclusive quando mais de uma issue foi trabalhada no
mesmo turno. As horas históricas ficam onde foram registradas.

Conclusões como `repassada` ou `cancelada` ficam fora da estimativa
e das métricas de entrega, com as horas preservadas na ficha. Use
`task edit @n --coluna concluido --motivo-conclusao repassada --repassada-para "Nome"`
para repasses. Para cancelamento, use `--motivo-conclusao cancelada`.
O padrão é `entregue`, inclusive na leitura de cartões antigos.
A reabertura limpa o motivo e o destinatário.

Antes de iniciar, use `task calibrar sugerir --escopo dono/repo --fator escopo-claro
--fator validacao-direta`. Escopo também aceita `projeto:<código>`. Outros fatores
são `investigacao`, `integracao`, `qa` e `dependencia-externa`. Considere o
escopo entregue na tarefa, inclusive sua validação. Uma única mensagem ou
quantidade grande de testes, por si sós, não mudam o Size.

- Registre `--fator-size` (repetível) e `--motivo-size` em `task add`,
  `task edit` no Backlog, `task start` ou `task issue --fase inicio`.
  Para issues, preencha antes de trocar para a branch quando o hook for iniciar
  a tarefa automaticamente. Preserve a estimativa inicial e a escolha explícita da pessoa.
- Quando o escopo mudar, use `task edit @n --size N --reestimar "motivo"`.
- Ao concluir, confira se as horas capturadas e informadas cobrem o trabalho.
  Use `task issue --fase integrado --cobertura-size completa` ou `parcial`
  para registrar a conferência na mesma operação. Para uma tarefa sem issue,
  informe `--cobertura-size` ao editar. Cobertura completa exige horas elegíveis
  e confirmação explícita. Quando faltarem horas ou confirmação na conclusão de
  uma tarefa com Size, o histórico aponta o motivo e a cobertura fica sem confirmação.
- Por Size, sem ação manual: com 10 ou mais concluídas com horas e a maioria
  fora da faixa no mesmo sentido, a mediana das horas sugere outro Size. A
  estimativa nova guarda a sugestão em `calibracao_size` e o início avisa quando
  ela difere do Size escolhido; a decisão continua na estimativa. As versões
  ficam em `calibracao/por-size/regras.json` e aparecem em `task calibrar regras`.
- Após cinco resultados comparáveis, a mediana sugere um Size em observação.
  A amostra é específica ao conjunto de fatores e ao escopo. Para ativação
  automática, a pessoa delega aquele recorte com `task calibrar delegar`.
  São exigidos pelo menos cinco resultados previstos em observação, com mais
  melhorias que pioras e sem aumentar a quantidade de subestimativas.
- Feedback explícito pode ser aplicado via `task calibrar definir --escopo ...
  --fator ... --size N --motivo "..."`. Use escopo específico e motivo genérico,
  sem dados confidenciais. O Tasks guarda as versões na sua base privada,
  sincronizadas pelo fluxo de tarefas. `task calibrar regras`, `desativar` e
  `reverter` permitem auditar o histórico. O painel de calibração e o atalho da
  extensão dão acesso à desativação e restauração.
- `task calibrar propor-contrato` gera rascunhos sustentados por resultados em
  pelo menos dois escopos. O comando é de leitura. Incluir a proposta nas
  instruções distribuídas segue o fluxo de edição, revisão e entrega do YABook.
