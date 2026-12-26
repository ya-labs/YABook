// Dados INVENTADOS do protótipo da tela Agentes (@903). Trocar pelos reais é trocar este objeto.
// Situação do coordenador: trabalhando, parado, esperando (você) ou desligado.
// Fim da conversa: andamento, resolvida ou decisao. Usos em % da semana.
const AGENTES_EXEMPLO = {
  ligados: true,
  uso: { hoje: 11, teto: 18 },
  limiteTrocas: 3,  // um pedido, uma resposta e uma réplica
  coordenadores: [
    { numero: 56, nome: "+Memória", cor: "verde", situacao: "trabalhando", agora: "Organizando as anotações repetidas sobre o cadastro de exemplo.", desenvolvedor: 101, uso: 2, teto: 3, decisoes: 0 },
    { numero: 57, nome: "+Agentes", cor: "laranja", situacao: "esperando", agora: "Quer saber se um agente pode chamar outro fora do horário de trabalho.", desenvolvedor: 102, uso: 1, teto: 3, decisoes: 2 },
    { numero: 58, nome: "+Tasks", cor: "azul", situacao: "trabalhando",
      agora: "Ajustando a vitrine de exemplo do quadro: os cartões ficam menores, o texto longo abre no clique e a ordem passa a mostrar primeiro o que espera por você. Falta conferir no celular e nos dois temas antes de pedir o seu ok, e depois disso publicar a versão de teste para você olhar com calma.",
      desenvolvedor: 103, uso: 3, teto: 4, decisoes: 0 },
    { numero: 59, nome: "+Plugin", cor: "marrom", situacao: "parado", agora: "Terminou o pacote de exemplo e não tem trabalho na fila.", desenvolvedor: null, uso: 0, teto: 2, decisoes: 0 },
    { numero: 60, nome: "+Produto", cor: "preto", situacao: "desligado", agora: "Desligado por você ontem.", desenvolvedor: null, uso: 0, teto: 2, decisoes: 0 },
    { numero: 73, nome: "+Rotinas", cor: "amarelo", situacao: "trabalhando", agora: "Montando o resumo da manhã com as entregas fictícias de ontem.", desenvolvedor: 104, uso: 1, teto: 2, decisoes: 0 },
    { numero: 78, nome: "+Docs", cor: "branco", situacao: "parado", agora: "Aguardando a próxima página para revisar.", desenvolvedor: null, uso: 1, teto: 2, decisoes: 0 },
    { numero: 89, nome: "+Fluxo Git", cor: "vermelho", situacao: "esperando", agora: "Precisa do seu ok para juntar duas entregas de exemplo.", desenvolvedor: 105, uso: 2, teto: 3, decisoes: 1 },
    { numero: 96, nome: "+Métricas", cor: "roxo", situacao: "trabalhando", agora: "Somando o tempo gasto por tarefa no mês de exemplo.", desenvolvedor: null, uso: 1, teto: 2, decisoes: 0 },
  ],
  // `de` e `para`: número de um coordenador ou do desenvolvedor dele.
  conversas: [
    { id: "c1", de: 58, para: 103, tarefa: "Encurtar os cartões da vitrine de exemplo", trocas: 2, fim: "andamento", mensagens: [
      { quem: 58, hora: "09:10", texto: "Encurte os cartões da vitrine para caberem três por linha e deixe o texto inteiro no clique." },
      { quem: 103, hora: "09:42", texto: "Feito nos dois temas. No celular ainda cabem um por linha; confirma que é o que você quer?" } ] },
    { id: "c2", de: 56, para: 58, tarefa: "Onde guardar a anotação sobre o filtro", trocas: 3, fim: "resolvida", mensagens: [
      { quem: 56, hora: "08:05", texto: "A anotação sobre o filtro do quadro é sua ou minha?" },
      { quem: 58, hora: "08:11", texto: "É minha, mas o motivo da escolha vale guardar com você. Mando as duas frases que importam: o filtro guarda a última escolha e volta a ela quando a tela abre." },
      { quem: 56, hora: "08:14", texto: "Guardado. Não precisa responder." } ] },
    { id: "c3", de: 57, para: 89, tarefa: "Quem junta as entregas feitas de madrugada", trocas: 3, fim: "decisao", mensagens: [
      { quem: 57, hora: "02:30", texto: "Posso juntar sozinho as entregas que passaram nos testes durante a madrugada?" },
      { quem: 89, hora: "02:34", texto: "Pela regra atual, não: juntar precisa do ok dela." },
      { quem: 57, hora: "02:36", texto: "Então levo para ela decidir: liberar só as entregas sem mudança de tela, ou manter como está?" } ] },
    { id: "c4", de: 73, para: 96, tarefa: "Número do resumo da manhã", trocas: 2, fim: "resolvida", mensagens: [
      { quem: 73, hora: "07:00", texto: "Qual o total de horas de ontem para o resumo?" },
      { quem: 96, hora: "07:02", texto: "Seis horas e quinze minutos, em quatro tarefas de exemplo." } ] },
  ],
  colegas: [
    { id: "m1", colega: "Colega do estoque", assunto: "Data da contagem de exemplo", situacao: "conferir", hora: "Pronta às 10:20",
      texto: "Oi! A contagem de exemplo mudou para sexta de manhã. Você consegue deixar a planilha pronta até quinta à tarde? Se não der, me diga o dia que funciona para você." },
    { id: "m2", colega: "Colega do atendimento", assunto: "Texto do aviso ao cliente", situacao: "aguardando", hora: "Enviada ontem às 16:05",
      texto: "Mandei duas opções de aviso para o cliente fictício. Qual você prefere usar?" },
  ],
};
