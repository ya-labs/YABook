"use strict";
// Ponte da página com a extensão do VS Code (#1229). Só age na aba "YABook Tasks" do VS Code, que bloqueia dentro da página:
// copiar, abrir endereço, caixas de confirmação e os atalhos do próprio VS Code. No navegador, nada muda.
(() => {
  const dono = location.ancestorOrigins?.[0] || "";
  if (window.parent === window || !dono.startsWith("vscode-webview://")) return;
  const enviar = (dados) => window.parent.postMessage({ yabook: 1, ...dados }, dono);
  const copias = new Map();
  let pedido = 0, confirmando = {};

  // O que se perde ao recarregar: o texto não aplicado do card e o que a própria página avisa ao sair.
  const pendente = () => {
    const saida = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(saida);
    return Boolean(saida.defaultPrevented || unapplied());
  };

  const copiar = (texto) => new Promise((certo, falha) => {
    const id = ++pedido;
    const espera = setTimeout(() => { copias.delete(id); falha(new Error("O VS Code não respondeu")); }, 5000);
    copias.set(id, (ok) => { clearTimeout(espera); copias.delete(id); ok ? certo() : falha(new Error("O VS Code não copiou")); });
    enviar({ tipo: "copiar", id, texto: String(texto) });
  });
  if (navigator.clipboard) Object.defineProperty(navigator.clipboard, "writeText", { configurable: true, value: copiar });
  else Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: copiar } });

  // Sem a caixa de confirmação, o sim é clicar de novo no mesmo lugar, depois de dar tempo de ler: nunca o clique duplo, o Esc nem outro botão.
  let gesto = {};
  const lugar = (alvo) => {
    if (!(alvo instanceof Element)) return "";
    const no = alvo.closest("button, a, summary, label, [role=button]") || alvo, { left, top } = no.getBoundingClientRect();
    return [no.tagName, no.id, no.getAttribute("class"), no.getAttribute("aria-label"), no.textContent.slice(0, 80), Math.round(left), Math.round(top)].join("|");
  };
  for (const nome of ["click", "keydown", "change", "submit"]) window.addEventListener(nome, (ev) => {
    gesto = { nome, onde: lugar(ev.target) };
    if (nome === "click" && gesto.onde !== confirmando.onde) confirmando = {};  // foi fazer outra coisa: o sim recomeça
  }, true);
  window.addEventListener("input", () => { confirmando = {}; }, true);
  window.confirm = (texto) => {
    const agora = Date.now(), passou = agora - confirmando.quando, clique = ["click", "pedido"].includes(gesto.nome);
    const sim = clique && confirmando.texto === texto && confirmando.onde === gesto.onde && passou >= 700 && passou < 10000;
    confirmando = sim ? {} : { texto, onde: clique ? gesto.onde : null, quando: agora };
    if (!sim) enviar({ tipo: "aviso", texto: `${texto} ${clique ? "Para confirmar, clique de novo no mesmo lugar." : "Nada mudou. Para confirmar, use o botão, com o mouse."}` });
    return sim;
  };
  window.alert = (texto) => enviar({ tipo: "aviso", texto: String(texto) });
  window.prompt = (texto, valor) => { enviar({ tipo: "aviso", texto: [texto, valor].filter(Boolean).join(" ") }); return null; };

  // Por último: o clique que a página já tratou não chega aqui.
  window.addEventListener("click", (ev) => {
    const link = ev.target instanceof Element ? ev.target.closest("a[href]") : null;
    if (!link || ev.defaultPrevented || link.hasAttribute("download") || link.protocol === "blob:") return;
    const fora = link.origin !== location.origin || link.target === "_blank" || ev.ctrlKey || ev.metaKey || ev.shiftKey;
    if (!fora) return;
    ev.preventDefault();
    enviar({ tipo: "link", url: link.href });
  });

  const EDICAO = new Set(["a", "c", "v", "x", "y", "z", "insert", "backspace", "delete", "arrowleft", "arrowright", "arrowup", "arrowdown", "home", "end", "enter"]);
  window.addEventListener("keydown", (ev) => {
    const funcao = /^F\d+$/.test(ev.key), junto = ev.ctrlKey || ev.metaKey || ev.altKey;
    if (ev.defaultPrevented || ev.isComposing || !funcao && !junto || ev.getModifierState("AltGraph") || EDICAO.has(ev.key.toLowerCase())) return;
    if (["Control", "Alt", "Shift", "Meta"].includes(ev.key)) return;
    ev.preventDefault();
    if (ev.ctrlKey && ["w", "f4"].includes(ev.key.toLowerCase()) && pendente()) {
      enviar({ tipo: "aviso", texto: "Há texto não salvo. Salve antes de fechar a aba." });
      return;
    }
    const { key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey } = ev;
    enviar({ tipo: "tecla", tecla: { key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey } });
  });

  window.addEventListener("message", (ev) => {
    if (ev.source !== window.parent || ev.origin !== dono || ev.data?.yabook !== 1) return;
    if (ev.data.tipo === "copiado") copias.get(ev.data.id)?.(ev.data.ok);
    if (ev.data.tipo === "pendente") enviar({ tipo: "pendente", id: ev.data.id, sim: pendente() });
    if (ev.data.tipo === "abrir") {
      const caminho = String(ev.data.caminho), id = new URLSearchParams(caminho.split("#")[0]).get("tarefa");
      if (id) {
        gesto = { nome: "pedido", onde: id };  // clique num card da extensão: só o mesmo card confirma
        if (!cardOpen(id)) openTask(id);  // pedir de novo o card aberto o fecharia
      } else if (pendente()) enviar({ tipo: "aviso", texto: "Há texto não salvo. Salve antes de trocar de tela." });
      else if (/^[?#]/.test(caminho)) location.href = location.origin + "/" + caminho;
    }
  });

  const tela = () => enviar({ tipo: "tela", caminho: location.hash });
  window.addEventListener("hashchange", tela);
  document.addEventListener("DOMContentLoaded", tela);
})();
