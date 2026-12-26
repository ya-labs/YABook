# PCs iguais

`python3 scripts/yabook_pcs.py` mantém Tasks, memória e Docs iguais nos PCs da pessoa. O agendador chama a cada 5 minutos, sem modelo. Vem desligado.

| Pedido | Serviço |
| --- | --- |
| ver a situação | `situacao`: "Casa em dia às 10h39 · Trabalho em dia às 18h02 de ontem" |
| ver o que faria | `rodar --olhar`: não altera nada |
| ligar neste PC | `ligar [--olhar] [--so docs tasks memoria]` |
| desligar | `desligar` |

- `ligar` e `desligar` mudam o agendador do sistema: só a pedido da pessoa.
- **Docs:** envia só o que já tem commit. Mudança com commit nos dois PCs vira aviso.
- **Opções:** seção `pcs_iguais` do config, descritas no início do script. O que cada rodada fez fica em
  `pcs-iguais/registro.log`, ao lado do config.
