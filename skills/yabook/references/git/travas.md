# Travas de processo

Digite `$yabook travas` para consultar o estado, `$yabook travas off`
para desligar as travas de processo ou `$yabook travas on` para religá-las.
A escolha é persistente e vale para todos os repositórios do perfil de
configuração da pessoa. O comando deve ser digitado pela pessoa no chat.
Preferências antigas por repositório continuam valendo até o próximo
`travas on` ou `travas off`.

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
`travas off` preserva a autorização de cada operação e persiste no perfil da pessoa.
