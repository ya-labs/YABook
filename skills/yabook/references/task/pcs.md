# PCs iguais

`python3 scripts/yabook_pcs.py` mantém Tasks, memória, Docs e o código do YABook iguais nos PCs
da pessoa. O agendador chama a cada 5 minutos, sem modelo. Vem desligado.

| Pedido | Serviço |
| --- | --- |
| ver a situação | `situacao`: "Casa em dia às 10h39 · Trabalho em dia às 18h02 de ontem" |
| ver o que faria | `rodar --olhar`: não altera nada |
| ligar neste PC | `ligar [--olhar] [--so docs tasks memoria codigo] [--codigo <pasta>] [--copia dono/nome] [--exigir-termos]` |
| desligar | `desligar` |

- `ligar` e `desligar` mudam o agendador do sistema: só a pedido da pessoa.
- **Docs:** envia só o que já tem commit. Mudança com commit nos dois PCs vira aviso.
- **Código:** a branch principal só avança com a pasta livre. Branch que só existe no PC vai à cópia
  privada como `<máquina>/<branch>`, depois da conferência de senha, chave e termo restrito em
  cada commit. A retida por engano pode ser enviada à cópia pela pessoa.
- **Opções:** seção `pcs_iguais` do config, descritas no início do script. O que cada rodada fez fica em
  `pcs-iguais/registro.log`, ao lado do config.
