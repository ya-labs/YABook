<!-- Adaptado da skill Impeccable (Apache 2.0) e modificado pela YA LABS. Ver NOTICE.md. -->
# Estados e interação

- **Controle:** normal, mouse, foco, pressionado e desativado; quando couber, carregando, erro e sucesso.
- **Conteúdo:** carregando mostra a forma do que vem; vazio explica e dá o próximo passo; erro aparece onde a ação aconteceu e permite tentar de novo.
- **O que roda:** andando, parado, terminado ou esperando a pessoa, e desde quando. O sinal muda junto com o fato: nada de "trabalhando" com tudo parado.
- Pedido respondido sai da lista na hora e deixa um aviso curto com o resultado e, se der, "Desfazer"; se a gravação falhar, volta com o erro.
- Antes do clique se vê o efeito: o que, quantos, quanto. Depois, o resultado fica visível.
- Prefira desfazer a confirmar. Confirme o que publica, paga ou não tem volta.
- Tudo funciona pelo teclado, com foco visível e ordem lógica. Nada depende só do mouse em cima.
- Use o elemento nativo certo: `button`, `a`, `label`, `dialog`. Janela que prende a tela é o último recurso e só abre por ação da pessoa. Painel e balão não cobrem o que ela está usando.
- Ação frequente fica à vista e pode ter atalho.

**Movimento**
- 150 a 250 ms para resposta; até 500 ms para abrir ou reorganizar. Desaceleração, sem quique.
- Anime transformação e opacidade antes de altura, largura ou posição.
- Respeite `prefers-reduced-motion`. O conteúdo já é visível sem a animação.
