// Tela Calendário (#1319): o que os agentes têm agendado e o que a pessoa tem para fazer, por semana ou por mês. Só lê
// `/api/calendario`, ao abrir, ao trocar o período e ao voltar para a aba; o formato está em `calendar_data.py`.
// Carrega depois do app.js e usa as funções dele. A tela só diz o que o dado diz: sem registro não é "não rodou".
"use strict";

(() => {
  const NOMES = { rodou: "Rodou", rodou_atrasada: "Rodou atrasada", falhou: "Falhou", sem_registro: "Sem registro", aguardando: "Aguardando registro",
    desligada: "Desligada no computador", vai: "Vai rodar" };
  const DESENHO = { rodou: "check", rodou_atrasada: "historico", falhou: "fechar", sem_registro: "ajuda", aguardando: "mais", desligada: "pausa", vai: "ficha",
    marcada: "calendario", agora: "ficha", limite: "grafico", atrasado: "alerta", hoje: "calendario", prazo: "calendario", teste: "tarefa", voce: "usuario", decisao: "pausa" };
  const FONTES = { rotinas: "rotinas", limites: "limites", prazos: "cards", lembretes: "lembretes", decisoes: "decisões", frentes: "frentes" };
  const FALHA = "O Tasks não respondeu. Tente de novo.";
  const POR_DIA = 2, LINHAS = 4, NO_MES = 3, NO_TOPO = 2, HOJE = 3;
  const ui = { no: null, ref: null, lidas: new Map(), falhas: new Set(), lendo: "", atual: null, ultima: null, itens: new Map(), decisoes: new Set(), frente: null };

  // Datas -------------------------------------------------------------------
  const soma = (dia, n) => new Date(Date.parse(dia + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
  const segunda = (dia) => soma(dia, -((new Date(dia + "T12:00:00Z").getUTCDay() + 6) % 7));
  const distancia = (de, ate) => Math.round((Date.parse(ate) - Date.parse(de)) / 86400000);
  const hoje = () => new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
  const dm = (dia) => dia.slice(8, 10) + "/" + dia.slice(5, 7);
  const mesNome = (dia, forma) => new Date(dia + "T12:00:00Z").toLocaleDateString("pt-BR", { month: forma, timeZone: "UTC" }).replace(".", "");
  const maiuscula = (texto) => texto.charAt(0).toUpperCase() + texto.slice(1);
  const porExtenso = (dia) => `${longDay(dia)}, ${Number(dia.slice(8))} de ${mesNome(dia, "long")}`;
  const perto = (dia) => ({ "-1": "ontem", 0: "hoje", 1: "amanhã" })[distancia(hoje(), dia)] || `${weekday(dia)}, ${dm(dia)}`;
  const momento = (valor) => { const [dia, hora] = valor.split(" "); return dm(dia) + (hora ? " às " + shortHour(hora) : ""); };

  const visao = () => (pref("calendario.visao", "semana") === "mes" ? "mes" : "semana");
  const referencia = () => ui.ref || hoje();
  // O mês em que a semana termina: a semana que cruza dois meses abre no seguinte.
  const mesVisto = () => soma(segunda(referencia()), 6).slice(0, 7);
  function periodo() {
    if (visao() === "semana") return [segunda(referencia()), soma(segunda(referencia()), 6)];
    const primeiro = mesVisto() + "-01", ultimo = soma(soma(primeiro, 31).slice(0, 7) + "-01", -1);
    return [segunda(primeiro), soma(segunda(ultimo), 6)];
  }
  const diasDe = ([inicio, fim]) => Array.from({ length: distancia(inicio, fim) + 1 }, (_, n) => soma(inicio, n));

  // Leitura -----------------------------------------------------------------
  const lendo = (fonte) => !fonte.lido && Boolean(fonte.lendo || fonte.atualizando);  // ainda sem nada para mostrar, e não é falha
  const naTela = () => currentView() === "prazos";
  // `#n` só vale dentro de uma resposta, e a tela junta duas: aqui ele vira o nome, igual em todas. Não vai para a preferência nem para link.
  function acertar(dados) {
    for (const [lista, campo] of [[dados.frentes, "frente"], [dados.rotinas, "rotina"]]) {
      const nomes = new Map(lista.filter((item) => item.id?.startsWith("#")).map((item) => [item.id, "#" + item.nome]));
      if (!nomes.size) continue;
      for (const item of lista) item.id = nomes.get(item.id) || item.id;
      for (const item of [...dados.rotinas, ...dados.vezes, ...dados.lembretes, ...dados.prazos, ...dados.decisoes]) if (nomes.has(item[campo])) item[campo] = nomes.get(item[campo]);
    }
    return dados;
  }
  const nadaLido = (dados) => Object.values(dados.fontes).every((fonte) => !fonte.lido && !lendo(fonte));
  function ler() {
    const [inicio, fim] = periodo(), chave = inicio + " " + fim;
    if (ui.lendo === chave) return;
    ui.lendo = chave;
    chatRequest(`/api/calendario?inicio=${inicio}&fim=${fim}`).then((dados) => {
      if (nadaLido(dados)) return ui.falhas.add(chave);  // a leitura anterior, se houver, continua na tela
      acertar(dados);
      ui.lidas.set(chave, dados);
      ui.falhas.delete(chave);
      ui.ultima = dados;
      if (inicio <= dados.hoje && dados.hoje <= fim) ui.atual = dados;
      retryLater("calendario", Object.values(dados.fontes).some((fonte) => fonte.atualizando || lendo(fonte)), () => { if (naTela()) ler(); });
    }, () => ui.falhas.add(chave)).finally(() => {
      if (ui.lendo === chave) ui.lendo = "";
      if (naTela()) desenhar();
    });
  }

  // A cópia estática não leva a leitura do servidor: mostra os prazos, que estão no estado dela.
  function daCopia() {
    const vazio = { lido: true, ocultos: 0 }, dia = app.estado.hoje;
    return { hoje: dia, agora: "", copia: true, fontes: Object.fromEntries(Object.keys(FONTES).map((nome) => [nome, vazio])), frentes: [], rotinas: [], vezes: [], lembretes: [], limites: [], decisoes: [],
      prazos: deadlineTasks(work(app.estado)).map((card) => ({ id: card.id, numero: card.numero, titulo: card.titulo, papel: card.papel, data: card.prazo, atrasado: card.prazo < dia, frente: null, sem_dona: false })) };
  }

  // Itens: tudo o que aparece num dia, no mesmo formato ------------------------
  const DIARIAS = ["todo-dia", "a-cada", "seg,ter,qua,qui,sex"];
  const diaria = (rotina) => DIARIAS.includes(rotina.quando.split(" ")[0]);
  const faixa = (vez) => shortHour(vez.hora) + (vez.ate ? " às " + shortHour(vez.ate) : "");

  function dizVez(vez) {
    if (vez.estado === "marcada") return vez.hora ? "Marcada para " + faixa(vez) : "Marcada para este dia";
    if (vez.estado === "agora") return "Marcada até " + shortHour(vez.ate);
    if (!vez.rodou_em) return NOMES[vez.estado] + (vez.hora ? ", " + faixa(vez) : "");
    const [dia, hora] = vez.rodou_em.split(" "), longe = dia !== vez.data || vez.estado === "rodou_atrasada";
    if (!longe) return NOMES[vez.estado] + (hora ? ", " + shortHour(hora) : "");
    return `${NOMES[vez.estado]}: ${weekday(dia)}${hora ? " " + shortHour(hora) : ""}${vez.hora ? ", prevista para " + faixa(vez) : ""}`;  // a hora real e a prevista
  }
  const tarde = (dia, agora) => { const n = distancia(dia, agora); return `Atrasado ${n} dia${n === 1 ? "" : "s"}`; };
  function lugarDe(texto) {
    const casa = /casa/i.test(texto || ""), trabalho = /trabalho/i.test(texto || "");
    return texto === "qualquer" || casa && trabalho ? "todos" : casa ? "casa" : trabalho ? "trabalho" : "";
  }

  function itensDe(dados) {
    const cards = new Map((app.estado?.tarefas || []).map((card) => [card.id, card])), maquina = (id) => lugarDe(cards.get(id)?.maquina);
    const rotinas = new Map(dados.rotinas.map((rotina) => [rotina.id, rotina])), dono = ({ frente, sem_dona }) => ({ frente, sem_dona });
    const lista = dados.vezes.filter((vez) => rotinas.has(vez.rotina)).map((vez) => {
      const rotina = rotinas.get(vez.rotina), sozinha = rotina.quem === "agente";
      return { ...dono(rotina), k: `v:${vez.rotina}:${vez.data}:${vez.hora}`, tipo: "rotina", rotina, vez, dia: vez.data, hora: vez.hora, titulo: rotina.nome, e: vez.estado, diz: dizVez(vez),
        sozinho: sozinha, diaria: diaria(rotina), dele: ["pessoa", "pedido"].includes(rotina.quem) && !vez.rodou_em, lugar: lugarDe(rotina.onde) };
    });
    for (const limite of dados.limites) lista.push({ k: `m:${limite.conta || limite.nome}:${limite.janela}:${limite.data}:${limite.hora}`, tipo: "limite", limite, dia: limite.data, hora: limite.hora, sozinho: true, e: "limite", lugar: "",
      titulo: limite.nome + (limite.janela === "5h" ? ", 5 horas" : ""), diz: "Renovação prevista para " + (limite.hora ? shortHour(limite.hora) : dm(limite.data)) });
    for (const [n, prazo] of dados.prazos.entries()) {
      // O card que a pessoa acabou de mudar nesta página vale mais que a leitura de quando a tela abriu.
      const novo = prazo.id && cards.get(prazo.id), dia = novo ? novo.prazo : prazo.data, papel = novo?.papel || prazo.papel;
      if (!dia || ["concluido", "arquivado"].includes(papel)) continue;
      const e = dia < dados.hoje ? "atrasado" : dia === dados.hoje ? "hoje" : papel === "validacao" ? "teste" : "prazo";
      lista.push({ ...dono(prazo), k: "p:" + (prazo.id || "sem-id-" + n), tipo: "card", card: prazo, dia, hora: "", titulo: novo?.titulo || prazo.titulo, e, lugar: maquina(prazo.id),
        diz: { atrasado: tarde(dia, dados.hoje), hoje: "Vence hoje", teste: "Em teste", prazo: "No prazo" }[e] });
    }
    for (const [n, lembrete] of dados.lembretes.entries()) {
      const e = lembrete.atrasado ? "atrasado" : lembrete.data === dados.hoje ? "hoje" : "prazo", { tipo, valor } = lembrete.destino;
      lista.push({ ...dono(lembrete), k: "l:" + (lembrete.id || "sem-id-" + n), tipo: "lembrete", lembrete, card: lembrete.card, dia: lembrete.data, hora: lembrete.hora, titulo: lembrete.titulo, e,
        lugar: tipo === "maquina" ? lugarDe(valor) : maquina(lembrete.card?.id), diz: e === "atrasado" ? tarde(lembrete.data, dados.hoje) : "Lembrete" });
    }
    for (const [n, decisao] of dados.decisoes.entries()) if (decisao.prazo && !respondida(decisao)) lista.push({ ...dono(decisao), k: "d:" + (decisao.chave || "sem-id-" + n), tipo: "decisao", decisao, dia: decisao.prazo, hora: "",
      titulo: decisao.titulo, e: "decisao", diz: "Espera você", dele: true, lugar: maquina(decisao.card?.id) });
    for (const item of lista) ui.itens.set(item.k, item);
    return lista.sort((a, b) => (a.hora || "99").localeCompare(b.hora || "99"));
  }

  // O que passou do dia e continua aberto, e a rotina cujo último registro falhou ou que ficou sem registro.
  function atrasados(dados, itens) {
    const rotinas = dados.rotinas.filter((rotina) => rotina.situacao === "ativa" && (rotina.ultima_falha || rotina.atrasada)).map((rotina) => {
      const falha = rotina.ultima_falha, item = { k: "r:" + rotina.id, tipo: "rotina", rotina, frente: rotina.frente, sem_dona: rotina.sem_dona, titulo: rotina.nome, lugar: lugarDe(rotina.onde), e: falha ? "falhou" : "sem_registro",
        dia: (falha?.data || rotina.atrasada).slice(0, 10), hora: "", diz: falha ? "Último registro: falhou, " + momento(falha.data) : "Sem registro: " + momento(rotina.atrasada) };
      ui.itens.set(item.k, item);
      return item;
    });
    return [...rotinas.sort((a, b) => a.e.localeCompare(b.e)), ...itens.filter((item) => item.e === "atrasado").sort((a, b) => a.dia.localeCompare(b.dia))];
  }

  // Respondida nesta página: some na hora. A que a tela Decisões ainda não viu continua aqui.
  function respondida(decisao) {
    const abertas = new Set(openDecisions().map((item) => item.chave));
    for (const chave of abertas) ui.decisoes.add(chave);
    return ui.decisoes.has(decisao.chave) && !abertas.has(decisao.chave);
  }

  // Filtros -----------------------------------------------------------------
  function filtro(dados) {
    const lugar = pref("calendario.lugar", ""), guardada = ui.frente ?? pref("calendario.frente", "");
    const frente = guardada === "-" || dados?.frentes.some((item) => item.id === guardada) ? guardada : "";
    const semDado = (item) => Boolean(frente && !item.frente && !item.sem_dona || lugar && !item.lugar);
    const passa = (item) => (!frente || (frente === "-" ? item.sem_dona : item.frente === frente)) && (!lugar || item.lugar === lugar || item.lugar === "todos");
    return { frente, lugar, passa, semDado };
  }

  // Peças -------------------------------------------------------------------
  const situacao = (item) => h("span", { class: "cl-est", "data-e": item.e }, icon(DESENHO[item.e]), h("span", {}, item.diz));
  const abre = (item, onde) => ({ type: "button", "data-chave": item.k, "data-item": item.k, "data-focus": onde + item.k, title: item.titulo });
  const mais = (n, dia, onde) => (n > 0 ? h("button", { type: "button", class: "cl-mais", "data-dia": dia, "data-focus": onde + dia }, "ver mais " + n) : null);
  const botao = (acao, texto, extra = {}) => h("button", { type: "button", class: "botao", "data-acao": acao, "data-focus": "cl-" + acao, ...extra }, texto);

  function frenteDe(item) {
    const face = (ui.ultima?.frentes || []).find((frente) => frente.id === item.frente);
    if (face) return [agentIcon(face, 20), h("span", {}, face.nome.replace(/^\+/, ""))];
    return [agentIcon({}, 20), h("span", {}, item.sem_dona ? "Sem dona" : { card: "Card", lembrete: "Lembrete", decisao: "Decisão", rotina: "Rotina" }[item.tipo] || "Limite")];
  }
  const cartao = (item) => h("button", { ...abre(item, "c-"), class: "cl-card" + (item.dele ? " dele" : "") },
    h("span", { class: "cl-c1" }, frenteDe(item), item.hora ? h("time", {}, shortHour(item.hora)) : null), h("b", {}, item.titulo), situacao(item));
  const linha = (item) => h("button", { ...abre(item, "l-"), class: "cl-lin" }, h("b", {}, item.titulo), situacao(item));

  function barra(dados, filtros) {
    const opcao = (chave, valor, atual, texto) => h("button", { type: "button", class: "contexto-opcao", ["data-" + chave]: valor, "data-focus": `cl-${chave}-${valor}`, "aria-pressed": String(valor === atual) }, texto);
    const [inicio, fim] = periodo(), mes = visao() === "mes", frentes = dados?.frentes || [];
    const titulo = mes ? maiuscula(mesNome(mesVisto() + "-01", "long")) + " de " + mesVisto().slice(0, 4)
      : `${Number(inicio.slice(8))}${inicio.slice(5, 7) === fim.slice(5, 7) ? "" : " " + mesNome(inicio, "short")} a ${Number(fim.slice(8))} ${mesNome(fim, "short")}`;
    return h("div", { class: "cl-barra" },
      h("div", { class: "contexto", role: "group", "aria-label": "Visão" }, opcao("visao", "semana", visao(), "Semana"), opcao("visao", "mes", visao(), "Mês")),
      h("div", { class: "cl-nav" }, botao("antes", "‹", { "aria-label": mes ? "Mês anterior" : "Semana anterior", title: "Anterior (←)" }), botao("depois", "›", { "aria-label": mes ? "Próximo mês" : "Próxima semana", title: "Próximo (→)" }),
        botao("hoje", "Hoje", { title: "Voltar para hoje (T)", disabled: !ui.ref })),
      h("h2", { class: "cl-periodo", "aria-live": "polite" }, titulo), h("span", { class: "cl-vao" }),
      frentes.length ? h("select", { "aria-label": "Frente", "data-focus": "cl-frente", "data-filtro": "frente" },
        [["", "Todas as frentes"], ...frentes.map((frente) => [frente.id, frente.nome]), ["-", "Sem dona"]].map(([valor, texto]) => h("option", { value: valor, selected: valor === filtros.frente }, texto))) : null,
      dados?.copia ? null : h("div", { class: "contexto", role: "group", "aria-label": "Lugar" }, [["", "Todos"], ["casa", "Casa"], ["trabalho", "Trabalho"]].map(([valor, texto]) => opcao("lugar", valor, filtros.lugar, texto))));
  }

  // Os três blocos do alto falam de hoje, seja qual for o período aberto.
  const osso = (altura) => h("div", { class: "cl-osso", style: `height:${altura}px` });
  const nada = (texto) => h("p", { class: "cl-nada" }, texto);
  const bloco = (nome, titulo, conta, lado, ...corpo) => h("section", { class: "cl-bloco " + nome, "data-chave": nome, "aria-label": titulo }, h("header", {}, h("h3", {}, titulo), conta ? h("span", {}, conta) : null, lado), corpo);
  const contagem = (vezes) => {
    const feitas = vezes.filter((item) => item.vez.rodou_em).length, marcadas = vezes.filter((item) => ["vai", "marcada", "agora", "aguardando"].includes(item.e)).length;
    return [marcadas ? `${marcadas} marcada${marcadas > 1 ? "s" : ""}` : "", feitas ? `${feitas} registrada${feitas > 1 ? "s" : ""}` : ""].filter(Boolean).join(", ");
  };

  function topo(dados, filtros) {
    if (!dados) return h("div", { class: "cl-topo", "aria-hidden": "true" }, osso(108), osso(108), osso(108));
    const itens = itensDe(dados), lido = dados.fontes, agora = dados.agora.slice(11), deHoje = itens.filter((item) => item.dia === dados.hoje && filtros.passa(item));
    const faltam = deHoje.filter((item) => item.tipo === "rotina" ? ["vai", "marcada", "agora", "aguardando"].includes(item.e) : item.tipo === "limite" ? !item.hora || item.hora > agora : item.tipo !== "decisao");
    const conta = contagem(deHoje.filter((item) => item.tipo === "rotina" && item.sozinho)), atraso = atrasados(dados, itens).filter(filtros.passa);
    const abertas = dados.decisoes.filter((decisao) => !respondida(decisao)), minhas = abertas.filter((decisao) => decisao.equipe), outras = abertas.length - minhas.length;
    const semLer = (...nomes) => nomes.some((nome) => !lido[nome].lido), espera = lendo(lido.decisoes);
    return h("div", { class: "cl-topo" },
      bloco("cl-hoje", "Hoje", porExtenso(dados.hoje) + (conta ? " · " + conta : ""), faltam.length > HOJE ? mais(faltam.length - HOJE, dados.hoje, "h+") : null,
        faltam.length ? h("div", { class: "cl-tres" }, faltam.slice(0, HOJE).map((item) => h("button", { ...abre(item, "h-"), class: "cl-t" }, h("b", {}, item.titulo), situacao(item))))
          : nada(semLer("rotinas", "prazos", "lembretes") ? "Falta ler uma parte de hoje." : filtros.frente || filtros.lugar ? "Nada mais para hoje com este filtro." : "Nada mais marcado para hoje.")),
      bloco("cl-atraso", "Atrasado", atraso.length || "", atraso.length > NO_TOPO ? h("button", { type: "button", class: "cl-mais", "data-acao": "atrasados", "data-focus": "cl-atrasados" }, "ver mais " + (atraso.length - NO_TOPO)) : null,
        atraso.length ? atraso.slice(0, NO_TOPO).map((item) => h("button", { ...abre(item, "a-"), class: "cl-v" }, h("b", {}, item.titulo), situacao(item)))
          : nada(semLer("rotinas", "prazos", "lembretes") ? "Falta ler uma parte." : "Nada atrasado.")),
      dados.copia ? null : bloco("cl-voce", "Precisam de você", minhas.length || "", h("button", { type: "button", class: "botao primario", "data-acao": "decisoes", "data-focus": "cl-decisoes" }, "Abrir Decisões"),
        espera ? [h("p", { class: "sr-only", role: "status" }, "Lendo as decisões…"), osso(24), osso(24)] : minhas.length ? minhas.slice(0, NO_TOPO).map((decisao) => h(decisao.chave ? "button" : "div", { ...(decisao.chave ? { type: "button", "data-chave": decisao.chave, "data-decisao": decisao.chave, "data-focus": "e-" + decisao.chave } : {}), class: "cl-v", title: decisao.titulo },
          h("b", {}, decisao.titulo), h("small", {}, decisao.prazo ? "até " + perto(decisao.prazo) : teamAgo(decisao.desde))))
          : nada(semLer("decisoes") ? "As decisões não foram lidas." : outras ? `Nenhuma da equipe; ${outras} em outros chats.` : "Nenhuma decisão espera por você.")));
  }

  // Semana ------------------------------------------------------------------
  const vazio = (dados) => (dados.fontes.prazos.lido && dados.fontes.lembretes.lido ? h("p", { class: "cl-vazio" }, "Nenhum card ou lembrete") : null);
  const aviso = () => h("small", {}, "cards e lembretes; as etapas dos planos ainda não aparecem aqui");
  const celula = (nome, dia, titulo, ...filhos) => h("div", { class: "cl-cel " + nome, role: "group", "aria-label": `${titulo}, ${porExtenso(dia)}` }, filhos);

  function todoDia(dados, filtros) {
    const rotinas = dados.rotinas.filter((rotina) => rotina.situacao === "ativa" && rotina.quem === "agente" && diaria(rotina)).map((rotina) => {
      const [dias, horas = ""] = rotina.quando.split(" "), [hora, ate] = dias === "a-cada" ? [] : horas.split("-");
      const item = { k: "r:" + rotina.id, tipo: "rotina", rotina, frente: rotina.frente, sem_dona: rotina.sem_dona, titulo: rotina.nome, hora: hora || "", lugar: lugarDe(rotina.onde), e: rotina.estado,
        quando: dias === "a-cada" ? "a cada " + horas.replace("min", " min") : [hora ? faixa({ hora, ate }) : "", dias === "todo-dia" ? "" : "seg a sex"].filter(Boolean).join(", ") };
      if (!ui.itens.has(item.k)) ui.itens.set(item.k, { ...item, diz: "" });
      return item;
    }).filter(filtros.passa).sort((a, b) => (a.hora || "99").localeCompare(b.hora || "99"));
    return rotinas.length ? h("div", { class: "cl-todo" }, h("b", {}, "Todo dia"), rotinas.map((item) => h("button", { ...abre(item, "t-"), class: "cl-chip" }, item.quando ? h("time", {}, item.quando) : null, h("span", {}, item.titulo),
      item.e === "desligada" ? h("span", { class: "cl-est", "data-e": "desligada" }, icon("pausa"), NOMES.desligada) : null))) : null;
  }

  function semana(dados, itens, filtros) {
    const dias = diasDe(periodo()), agora = hoje(), grade = h("section", { class: "cl-sem", "aria-label": "Semana" });
    grade.append(...dias.map((dia) => h("button", { type: "button", class: "cl-dia", "data-dia": dia, "data-focus": "d-" + dia, "aria-current": dia === agora ? "date" : null, "aria-label": `Abrir ${porExtenso(dia)}` },
      h("b", {}, Number(dia.slice(8))), weekday(dia), dia === agora ? h("i", {}, "Hoje") : null)));
    if (!dados?.copia) {
      grade.append(h("h3", { class: "cl-faixa" }, icon("auto"), "Roda sozinho", h("small", {}, "o que começa pelo agente e os limites"), h("button", { type: "button", class: "cl-mais", "data-acao": "rotinas", "data-focus": "cl-rotinas" }, "Ver rotinas")));
      const fixas = dados && todoDia(dados, filtros);
      if (fixas) grade.append(fixas);
      grade.append(...dias.map((dia) => {
        if (!dados) return osso(62);
        const doDia = itens.filter((item) => item.dia === dia && item.sozinho), mostra = doDia.filter((item) => !item.diaria || ["falhou", "sem_registro"].includes(item.e));
        const registradas = dia < agora ? doDia.filter((item) => item.diaria && item.vez.rodou_em).length : 0;
        return celula("cl-auto", dia, "Roda sozinho", mostra.slice(0, LINHAS).map(linha), mais(mostra.length - LINHAS, dia, "s+"),
          registradas ? h("button", { type: "button", class: "cl-mais", "data-dia": dia, "data-focus": "g-" + dia, title: "Rotinas de todo dia" }, `${registradas} registrada${registradas > 1 ? "s" : ""}`) : null);
      }));
    }
    grade.append(h("h3", { class: "cl-faixa" }, icon("editar"), "Para fazer", aviso(), dados?.copia ? null : [h("i", { class: "cl-leg", "aria-hidden": "true" }), h("small", {}, "não anda sem você")]),
      ...dias.map((dia) => {
        if (!dados) return osso(120);
        const doDia = itens.filter((item) => item.dia === dia && !item.sozinho);
        return celula("cl-fazer", dia, "Para fazer", doDia.length ? doDia.slice(0, POR_DIA).map(cartao) : vazio(dados), mais(doDia.length - POR_DIA, dia, "f+"));
      }));
    return grade;
  }

  // Mês ---------------------------------------------------------------------
  // Títulos que começam igual perdem o começo repetido: aparece o que diferencia. O inteiro fica na dica e no detalhe.
  function curto(titulo, titulos) {
    const partes = titulo.split(" ");
    let iguais = 0;
    for (const outro of titulos) if (outro !== titulo) {
      const outras = outro.split(" ");
      let n = 0;
      while (n < partes.length - 1 && partes[n] === outras[n]) n += 1;
      iguais = Math.max(iguais, n);
    }
    return partes.slice(0, iguais).join(" ").length > 11 ? "…" + partes.slice(iguais).join(" ") : titulo;
  }

  function mes(dados, itens) {
    const agora = hoje(), visto = mesVisto(), dias = diasDe(periodo()), titulos = [...new Set(itens.filter((item) => !item.sozinho).map((item) => item.titulo))];
    return [h("p", { class: "cl-nota" }, aviso()), h("section", { class: "cl-mes", "aria-label": "Mês" }, dias.slice(0, 7).map((dia) => h("span", { class: "cl-nome", "aria-hidden": "true" }, weekday(dia))), dias.map((dia, n) => {
      const doDia = itens.filter((item) => item.dia === dia), rotinas = doDia.filter((item) => item.tipo === "rotina" && item.sozinho), mostra = doDia.filter((item) => !rotinas.includes(item)).sort((a, b) => Boolean(a.sozinho) - Boolean(b.sozinho));
      const ruins = ["falhou", "sem_registro"].map((e) => [e, rotinas.filter((item) => item.e === e).length]).filter(([, quantas]) => quantas);
      const texto = [...ruins.map(([e, quantas]) => `${quantas} ${e === "falhou" ? quantas > 1 ? "falharam" : "falhou" : "sem registro"}`), contagem(rotinas)].filter(Boolean).join(", ");
      return h("div", { class: "cl-md" + (dia === agora ? " hoje" : dia < agora ? " passou" : "") + (dia.slice(0, 7) === visto ? "" : " fora") },
        h("button", { type: "button", class: "cl-num", "data-dia": dia, "data-focus": "n-" + dia, "aria-current": dia === agora ? "date" : null, "aria-label": `Abrir ${porExtenso(dia)}` }, Number(dia.slice(8)), n === 0 || dia.endsWith("-01") ? " " + mesNome(dia, "short") : "", dia === agora ? " Hoje" : ""),
        !dados ? osso(44) : [mostra.slice(0, NO_MES).map((item) => h("button", { ...abre(item, "i-"), class: "cl-mi" + (item.dele ? " dele" : ""), "data-e": item.e, "aria-label": `${item.titulo}. ${item.diz}`, title: `${item.titulo}. ${item.diz}` },
          icon(DESENHO[item.e]), h("span", {}, item.tipo === "limite" ? item.titulo + ": renovação prevista" : curto(item.titulo, titulos)))), mais(mostra.length - NO_MES, dia, "m+"),
          texto ? h("button", { type: "button", class: "cl-mi rot", "data-dia": dia, "data-focus": "o-" + dia, "data-e": ruins[0]?.[0] || "marcada" }, icon(ruins.length ? DESENHO[ruins[0][0]] : "auto"), h("span", {}, texto)) : null]);
    }))];
  }

  // Tela --------------------------------------------------------------------
  function tela() {
    const chave = periodo().join(" "), dados = SNAPSHOT ? daCopia() : ui.lidas.get(chave), falhou = ui.falhas.has(chave) && ui.lendo !== chave;
    const base = dados || ui.ultima, filtros = filtro(base), alto = SNAPSHOT ? dados : ui.atual;
    if (falhou && !dados) return [barra(base, filtros), h("section", { class: "cl-falha", role: "alert" }, h("h3", {}, "Não consegui ler o calendário"), h("p", {}, FALHA), botao("tentar", "Tentar de novo"))];
    const todos = dados ? itensDe(dados) : [], itens = todos.filter(filtros.passa), [inicio, fim] = periodo();
    const fora = todos.filter((item) => item.dia >= inicio && item.dia <= fim && filtros.semDado(item)).length;
    const semLer = dados ? Object.keys(FONTES).filter((nome) => !dados.fontes[nome].lido && !lendo(dados.fontes[nome])).map((nome) => FONTES[nome]) : [];
    const ocultos = dados ? Object.values(dados.fontes).reduce((total, fonte) => total + (fonte.ocultos || 0), 0) : 0;
    const recado = falhou ? `${FALHA} Esta é a leitura das ${shortHour(dados.agora.slice(11))}.` : semLer.length ? `Sem leitura: ${semLer.join(", ").replace(/, ([^,]*)$/, " e $1")}. ${FALHA}` : "";
    return [barra(base, filtros), dados ? null : h("p", { class: "sr-only", role: "status" }, "Lendo o calendário…"),
      recado ? h("div", { class: "cl-aviso", role: "status" }, icon("alerta"), h("span", {}, recado), botao("tentar", "Tentar de novo")) : null,
      topo(alto, filtros), visao() === "mes" ? mes(dados, itens) : semana(dados, itens, filtros),
      dados?.agora ? h("p", { class: "cl-pe" }, [`Lido às ${shortHour(dados.agora.slice(11))}.`, fora ? `${fora} ${fora > 1 ? "itens não dizem" : "item não diz"} a frente ou o lugar e só ${fora > 1 ? "aparecem" : "aparece"} sem filtro.` : "",
        dados.fontes.lembretes.ilegiveis ? `${dados.fontes.lembretes.ilegiveis} ${dados.fontes.lembretes.ilegiveis > 1 ? "lembretes têm data que não se lê" : "lembrete tem data que não se lê"}.` : "",
        dados.fontes.decisoes.falhou ? "As decisões não foram atualizadas; são da leitura anterior." : "",
        ocultos ? `${ocultos} ${ocultos > 1 ? "itens não aparecem" : "item não aparece"} neste PC.` : ""].filter(Boolean).join(" ")) : null];
  }

  function desenhar() {
    const nova = h("div", {}, tela());
    patchChildren(ui.no, nova);
    const escolha = ui.no.querySelector("select");
    if (escolha) escolha.value = filtro(ui.ultima).frente;  // `selected` não vale mais depois que a pessoa mexe na lista
  }

  // Detalhe: a folha à direita que as outras telas usam ------------------------
  const fato = (nome, valor) => (valor ? [h("dt", {}, nome), h("dd", {}, valor)] : null);
  function folha(chave, marca, titulo, nota, ...corpo) {
    if (!startPanel("calendario:" + chave)) return;
    const caixa = h("div", { class: "cl-folha" }, corpo);
    caixa.addEventListener("click", clicar);
    teamPanel(marca, titulo, nota, caixa);
  }

  function abrirItem(item) {
    if (item.decisao?.chave) return showDecision(item.decisao.chave);
    const { rotina, vez, lembrete, limite, card } = item, face = (ui.ultima?.frentes || []).find((frente) => frente.id === item.frente), ultima = rotina?.ultima, conferida = rotina?.agendador;
    const fatos = rotina ? [fato("Quando", routineRule(rotina)), vez ? fato("Neste dia", `${maiuscula(perto(vez.data))}: ${dizVez(vez)}`) : null, vez?.resultado && fato("Resultado", vez.resultado),
      fato("Último registro", ultima ? `${NOMES[ultima.estado]}, ${momento(ultima.data)}${ultima.resultado && (!ultima.vez || ultima.vez !== vez?.vez) && ultima.resultado !== vez?.resultado ? ". " + ultima.resultado : ""}` : "Nenhum"), rotina.atrasada && fato("Sem registro", momento(rotina.atrasada)),
      fato("No computador", conferida ? `${conferida.ligada ? "Ligada" : "Desligada"}, conferida em ${momento(conferida.conferida_em)}` : "Ainda não conferida"), fato("Quem", rotina.quem_nome), fato("Onde", rotina.onde), fato("Nota", rotina.nota)]
      : limite ? [fato("Quando", maiuscula(perto(limite.data)) + (limite.hora ? ", às " + shortHour(limite.hora) : "")), fato("Janela", limite.janela === "5h" ? "5 horas" : "Semana"), limite.antiga && fato("Leitura", "Antiga; a data pode ter mudado")]
      : [fato("Quando", maiuscula(perto(item.dia)) + (item.hora ? ", às " + shortHour(item.hora) : "")), lembrete && fato("Texto", lembrete.texto), lembrete && card && fato("Card", [card.numero && "@" + card.numero, card.titulo].filter(Boolean).join(" ")), !limite && item.sem_dona && fato("Frente", "Sem dona")];
    folha(item.k, face ? agentIcon(face, 40) : null, item.titulo, face?.nome, h("section", { class: "agt-parte" }, item.diz ? h("p", { class: "cl-dest" }, situacao(item)) : null, h("dl", { class: "cl-fatos" }, fatos),
      card?.id ? h("button", { type: "button", class: "botao primario", "data-card": card.id }, "Abrir card" + (card.numero ? " @" + card.numero : ""))
        : rotina ? botao("rotinas", "Ver rotinas") : limite ? botao("limites", "Ver limites") : null));
  }

  function abrirDia(dia) {
    const dados = SNAPSHOT ? daCopia() : [ui.lidas.get(periodo().join(" ")), ui.atual].find((lida) => lida && lida.inicio <= dia && dia <= lida.fim);
    if (!dados) return;
    const itens = itensDe(dados).filter((item) => item.dia === dia && filtro(dados).passa(item)), [auto, fazer] = [true, false].map((sozinho) => itens.filter((item) => Boolean(item.sozinho) === sozinho));
    folha(dia, null, maiuscula(porExtenso(dia)), null, fazer.length ? teamPart("Para fazer", fazer.length, h("div", { class: "cl-lista" }, fazer.map(cartao))) : teamPart("Para fazer", "", vazio(dados) || nada("Falta ler uma parte.")),
      auto.length ? teamPart("Roda sozinho", auto.length, h("div", { class: "cl-lista" }, auto.map(linha))) : null);
  }

  // Ações -------------------------------------------------------------------
  function irPara(dia) {
    ui.ref = dia && segunda(dia) !== segunda(hoje()) && !(visao() === "mes" && soma(segunda(dia), 6).slice(0, 7) === soma(segunda(hoje()), 6).slice(0, 7)) ? dia : null;
    ler();
    desenhar();
  }
  function filtrarFrente(id) {
    ui.frente = id;
    if (!id.startsWith("#")) setPref("calendario.frente", id);
    desenhar();
  }
  const andar = (n) => irPara(visao() === "semana" ? soma(referencia(), 7 * n) : n > 0 ? soma(mesVisto() + "-01", 31).slice(0, 7) + "-01" : soma(mesVisto() + "-01", -1).slice(0, 7) + "-01");
  function trocarVisao(nova) {
    if (nova === visao()) return;
    if (ui.ref) ui.ref = nova === "mes" ? segunda(ui.ref) : mesVisto() + "-01";
    setPref("calendario.visao", nova);
    irPara(ui.ref);
  }
  function irUso(aba) {
    setPref("semana.aba", aba);
    location.hash = "semana";
  }
  const ACOES = { antes: () => andar(-1), depois: () => andar(1), hoje: () => irPara(null), tentar: () => { ler(); desenhar(); }, rotinas: () => irUso("rotinas"), limites: () => irUso("limites"), decisoes: () => { location.hash = "perguntas"; },
    atrasados: () => { const dados = SNAPSHOT ? daCopia() : ui.atual; folha("atrasados", null, "Atrasado", null, teamPart("", "", h("div", { class: "cl-lista" }, atrasados(dados, itensDe(dados)).filter(filtro(dados).passa).map(linha)))); } };

  function clicar(event) {
    const alvo = event.target.closest("button");
    if (!alvo || alvo.disabled) return;
    const { acao, item, dia, decisao, card, visao: nova, lugar } = alvo.dataset;
    if (acao) ACOES[acao]();
    else if (item) abrirItem(ui.itens.get(item));
    else if (decisao) showDecision(decisao);
    else if (card) openTask(card);
    else if (nova) trocarVisao(nova);
    else if (lugar !== undefined) { setPref("calendario.lugar", lugar); desenhar(); }
    else if (dia) abrirDia(dia);
  }

  function teclar(event) {
    if (!naTela() || event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || app.visualizador) return;
    if (event.target.closest?.("input, textarea, select, [contenteditable], #painel, .pn, .navegacao, dialog, [popover], [role=menu]")) return;
    const dia = event.target.closest?.(".cl-num")?.dataset.dia, passo = dia && { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[event.key];
    if (passo) {
      const novo = soma(dia, passo), [inicio, fim] = periodo();
      if (novo < inicio || novo > fim) irPara(novo);
      ui.no.querySelector(`.cl-num[data-dia="${novo}"]`)?.focus();
    } else {
      const faz = { ArrowLeft: () => andar(-1), ArrowRight: () => andar(1), t: () => irPara(null), s: () => trocarVisao("semana"), m: () => trocarVisao("mes") }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
      if (!faz) return;
      faz();
    }
    event.preventDefault();
  }

  function criar() {
    ui.no = h("div", { class: "cl" });
    ui.no.addEventListener("click", clicar);
    ui.no.addEventListener("change", (event) => { if (event.target.dataset.filtro) { filtrarFrente(event.target.value); } });
    document.addEventListener("keydown", teclar);
    window.addEventListener("decisoes:marcadas", () => { if (naTela()) desenhar(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && naTela()) ler(); });
  }

  // O mesmo nó a cada atualização do quadro: só redesenha com o que já foi lido. Lê ao entrar e na virada do dia.
  window.Calendario = { render() {
    if (!ui.no) criar();
    if (!SNAPSHOT && (!ui.no.isConnected || ui.atual && ui.atual.hoje !== hoje() && !ui.ref)) ler();
    desenhar();
    return ui.no;
  } };
})();
