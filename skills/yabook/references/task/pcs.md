# PCs iguais

`python3 scripts/yabook_pcs.py` mantém Tasks, memória e Docs iguais nos PCs da pessoa. O agendador
chama a cada 5 minutos, sem modelo. Vem desligado.

| Pedido | Serviço |
| --- | --- |
| ver a situação | `situacao`: "Casa em dia às 10h39 · Trabalho em dia às 18h02 de ontem" |
| ver o que faria | `rodar --olhar`: não altera nada |
| sincronizar agora, a pedido | `rodar --agora [docs tasks memoria]`: vale com o agendador desligado, sem ligá-lo; o Docs só é enviado com a lista de termos |
| abrir a janela | `python3 scripts/yabook_launcher.py janela`: situação, sincronizar agora e mudanças da versão nova; sem o Tk (`python3-tk`), diz a situação em texto |
| ligar neste PC | `ligar [--olhar] [--so docs tasks memoria]` |
| liberar um commit do Docs retido por engano | `liberar <commit>` |
| desligar | `desligar` |

- `ligar` e `desligar` mudam o agendador do sistema: só a pedido da pessoa. `ligar` recusa uma worktree.
- **Docs:** envia só o que já tem commit, para repositório privado do GitHub, depois de conferir senha, chave e termo
  restrito em cada commit, também dentro de Word, Excel, PowerPoint e PDF. Imagem não é lida e passa; `.zip`, `.doc` e
  PDF sem texto ficam retidos. Mudança com commit nos
  dois PCs vira aviso. Só baixa com a pasta parada há 3 minutos e sem o quadro gravando nela.
- **Commit retido:** o motivo fica no registro. `liberar` vale só para aquele commit, neste PC, e só depois de a pessoa
  conferir e pedir. Termo no autor: a pessoa troca o `user.email` do Docs.
- **`index.lock` num `git commit` direto no Docs:** era a rodada baixando; nada se perdeu, repita o commit.
- **Termos restritos:** a lista é o arquivo de `tasks.terms`, fora do Git, um termo por linha. Sem ela, o envio segue com
  aviso; com `exigir_termos` ligado, como no PC do trabalho, o Docs espera a lista.
- **Tela Documentos:** `tasks.documentos_ocultos`, lista no config deste PC, tira da tela a área e o título com esses termos; só exibição, sem relação com `tasks.terms`, vale ao reabrir o quadro.
- **Memória:** com commit manual à espera, não envia nem baixa até a pessoa enviar.
- A situação também aparece no rodapé do quadro, com destaque quando há aviso.
- **Opções:** seção `pcs_iguais` do config, descritas no início do script. O que cada rodada fez fica em
  `pcs-iguais/registro.log`, ao lado do config.
