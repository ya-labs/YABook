# Plugins separados (protótipo)

Uma base e cinco partes, montadas a partir do código de hoje. O pacote publicado não muda: continua sendo o do
`publicar_plugin.py`.

```bash
python .github/scripts/plugins_separados.py <pasta nova>
claude plugin marketplace add <pasta nova>
claude plugin install yabook-agentes@yabook-partes   # traz a base junto
```

## Como funciona

- O que cada parte leva está em `PARTS`, no `plugins_separados.py`. Nenhum arquivo vai em duas partes.
- Só a base tem hook. Ela chama o `hook_<parte>.py` das partes instaladas, pelo registro do Claude Code.
- Com o plugin `yabook` completo ligado, a base fica quieta.
- Comando de uma parte ausente diz qual instalar. Os dados continuam nos mesmos lugares.
- A montagem recusa um módulo que não carrega sem outra parte.

## O que o protótipo ainda não faz

- Avançar o card pela branch e pelo PR, guardar o diff e avisar o uso das contas: esse código ainda está no hook
  completo.
- Entregar pistas de memória a cada mensagem. A parte Memória faz o mesmo que o `yabook-memoria` de hoje.
- Criar os cards sem repositório no GitHub: o `init-plan` ainda exige um.
- Reescrever as instruções, que são cópias das atuais e têm links para outras partes.
- Migrar a instalação atual e mostrar só as partes instaladas na extensão do VS Code.
