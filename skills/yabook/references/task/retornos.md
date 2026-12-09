# Retorno após conclusão

Na política `automatic`, aplique o fluxo à demanda correspondente sem pedir
confirmação. Use os IDs das colunas do quadro. Nos exemplos, `@n` é a demanda
que recebeu o retorno.

1. Ao receber o retorno de uma demanda concluída, reabra em **Em andamento** e
   registre `Retorno após conclusão` no histórico. Enquanto a causa estiver em
   análise, mantenha a tarefa nessa coluna.
2. Após confirmar falha com a versão aplicada ou mudança no comportamento
   entregue, mova para **Ajustes** e registre a causa. Se havia uma espera já
   resolvida, limpe `aguardando`.
3. Quando a próxima ação depender de outra pessoa, como aplicar o pacote ou
   enviar contexto para um print, mantenha **Em andamento** e informe em
   `aguardando` quem deve agir e o que falta. Uma dúvida que o próprio agente
   consegue analisar permanece **Em andamento** durante a análise.
4. Quando o trabalho voltar a ficar pronto, siga o fluxo normal de validação
   e conclusão.

## Exemplos de registro

```sh
task edit @n --coluna andamento --append "Retorno após conclusão" --proximo-passo "Analisar retorno e conferir a versão aplicada."
task edit @n --coluna ajustes --append "Retorno analisado: a correção falhou com a versão aplicada." --proximo-passo "Investigar a falha confirmada."
task edit @n --coluna andamento --aguardando "Solicitante — aplicar pacote da correção" --append "Retorno analisado: pacote ainda não aplicado." --proximo-passo "Retomar após confirmação da versão aplicada."
```
