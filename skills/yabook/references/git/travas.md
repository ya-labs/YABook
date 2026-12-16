# Travas de processo

Digite `$yabook travas` para consultar o repositório aberto, `$yabook travas off`
para desligar as travas de processo ou `$yabook travas on` para religá-las.
A escolha é local e persistente, compartilhada entre worktrees do mesmo
repositório. O comando deve ser digitado pela pessoa no chat.

Com as travas desligadas, o hook permite edição e push em branch protegida
e transforma as exigências de Project, Size e tarefa ativa em avisos.
Para ajustes pequenos, a branch principal pode ser usada. Ofereça registrar
ideias como issues e recomende uma issue para mudanças grandes, citando o
número no commit quando houver.

Confirme a autorização de operações Git com base no pedido da pessoa.
Prévia e escrita de memória seguem seus contratos. Push forçado, lease sem
pedido, reset destrutivo, clean, descarte de stash, troca de branch com
alterações locais, SVN revert e merge administrativo continuam protegidos.

`bypass` trata uma ação pontual. `mode: auto` delega o objetivo da sessão.
`travas off` preserva a autorização de cada operação e persiste no repositório.
