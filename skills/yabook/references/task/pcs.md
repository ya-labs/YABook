# PCs iguais

`python3 scripts/yabook_pcs.py` mantém Tasks, memória e Docs iguais nos PCs da pessoa. O agendador
chama a cada 5 minutos, sem modelo. Vem desligado.

| Pedido | Serviço |
| --- | --- |
| ver a situação | `situacao`: "Casa em dia às 10h39 · Trabalho em dia às 18h02 de ontem" |
| ver o que faria | `rodar --olhar`: não altera nada |
| ligar neste PC | `ligar [--olhar] [--so docs tasks memoria]` |
| desligar | `desligar` |

- `ligar` e `desligar` mudam o agendador do sistema: só a pedido da pessoa. `ligar` recusa uma worktree.
- **Docs:** envia só o que já tem commit, para repositório privado do GitHub, depois da conferência de senha, chave e
  termo restrito em cada commit. Commit retido por engano: a pessoa confere e faz o `git push`. Mudança com commit nos
  dois PCs vira aviso.
- **Memória:** com commit manual à espera, não envia nem baixa até a pessoa enviar.
- A situação também aparece no rodapé do quadro, com destaque quando há aviso.
- **Opções:** seção `pcs_iguais` do config, descritas no início do script. O que cada rodada fez fica em
  `pcs-iguais/registro.log`, ao lado do config.
