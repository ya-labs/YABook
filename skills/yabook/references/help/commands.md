# Help de comandos

Para um comando específico, explique apenas:

1. o que faz;
2. quando usar;
3. se altera estado;
4. sintaxe;
5. dois ou três exemplos;
6. comandos relacionados.

## Steps

Explique `steps start`, `steps start init`, `steps start plan`, `steps`, `step`,
`steps done <número>` e `steps cancel`. O checklist vale para a conversa, não
executa passos e pode recalcular somente etapas pendentes sem mudar objetivo ou
decisão. `steps start init` e `steps start plan` iniciam as entrevistas
correspondentes com checklist ativo; `steps` fala da lista inteira; `step` fala
apenas da etapa atual.

## Resume

`resume` gera um repasse neutro do último recorte temático ativo da conversa.
`resume até "<marco, assunto ou mensagem>"` usa o marco como início inclusivo e
resume até o momento atual. É uma rota `C0` somente leitura: não consulta
workspace, arquivos, Git, GitHub, outros chats ou histórico completo. Se o
recorte for ambíguo, pede um marco mais específico sem misturar assuntos. A
saída inclui objetivo ou ajuste, contexto necessário, decisões, restrições ou
evidências, pendências e um pedido sugerido ao próximo chat.

## Dev

Em desenvolvimento, a issue deve existir. `dev quick` limita descoberta para
tarefa pequena, `dev` usa profundidade balanceada, `dev step` executa somente a
etapa atual conforme o contexto do checklist e `dev full` permite investigação
profunda justificada. No contexto `desenvolvimento`, `dev step` prepara branch,
implementa e valida; nos contextos `init`, `planejamento` e `discussão`, ele
investiga, conduz decisão ou analisa sem exigir issue ou branch. Todo `dev` e
`dev step` de desenvolvimento deve encerrar com `Como testar` e relatório
técnico usando os títulos exatos `O que foi feito`, `Como foi feito`, `Por que
foi feito assim` e `Observações para revisão`; resumo livre não substitui esse
bloco. `dev step` nunca executa todos os steps. `dev` é o atalho para essa
implementação; um pedido direto inequívoco de implementar a issue atual também
segue a mesma rota. `dev & do pr` entrega o PR; `dev & do merge` também integra.
Use `do dev ship` (alias `do entregar`) para retomar a entrega até o merge e
sincronizar o plugin quando a mudança for no YABook.

## Check e review

`check` valida conformidade e `review` analisa qualidade e riscos do alvo.
Ambos são dirigidos por padrão. `check full` e `review full` exigem pedido
explícito e ampliam a auditoria sem conceder permissão de escrita.

## Briefs

`issue brief`, `plan brief` e `pr brief` condensam contexto em até 1.200
caracteres. São somente textuais e não substituem `do` para persistência.

## APK

`apk` lê `.yabook/apk.json` e mostra a prévia sem build ou escrita. `do apk`
prepara a cópia padronizada de um artefato existente. Upload permanece manual.

## Configure

`configure` entrevista e propõe a configuração local versionável do repositório,
sem escrever. `configure commands` foca inicialmente nos comandos personalizados.
`do configure` cria ou atualiza `.yabook/AGENTS.md` a partir da proposta
confirmada. A configuração adapta fluxos como APK, build, validação e entrega,
mas não remove `do` nem altera proteções globais de Git, GitHub, branches, PRs,
merges ou releases.

## Dashboard

`help dashboard` explica o dashboard de contexto sem executar nada. A resposta
deve cobrir:

- o que é o dashboard e sua relação com a telemetria exportada;
- quando ele é útil e quando não é necessário;
- que o painel é somente leitura;
- como gerar o dataset com `build_context_dashboard.py`;
- como abrir localmente por servidor HTTP simples.

Exemplos esperados:

```text
$yabook help dashboard
python skills/yabook/scripts/build_context_dashboard.py export-1.json export-2.json --output skills/yabook/dashboard/context-dashboard.json
python -m http.server 4173
```

## Mode

Modos ajustam colaboração, não permissões. `study` ensina, `work` orienta e
`prod` executa dentro das autorizações. `mode: work` não equivale a `$yabook dev`.

`mode: auto` é a exceção: autoriza execução contínua do objetivo delegado,
dispensando `do`, `bypass` e aprovação de checkpoints. Preserve organização,
validação e trabalho existente; operações remotas dependem do pedido. Vale só
na conversa do projeto atual até outro modo, sem persistência ou transferência.
Não amplia permissões do ambiente nem transforma pedidos de prévia em escrita.

## Pacotes e bypass

`issue package [propósito]` prepara a prévia; `do issue package` cria. A issue
mantém descrição estável sem lista de demandas; novos pedidos dispensam atualizar
o corpo. Use commits documentados e PR baseado em assuntos, corpos e diff final,
com merge commit. Em dupla, use a mesma branch por turnos. Issues e PRs não
contêm checklists; `steps` continua disponível na conversa.
Para ajuste pontual que caiba em um commit compreensível e validável, recomende
`bypass`; dispense issue e branch própria só para a ação anexada. Após implementar,
sugira sempre mensagem e descrição em blocos separados, com motivo, alteração e exceção.
Fora de `auto`, criar esse commit ainda exige `do commit`, sem exigir issue.
