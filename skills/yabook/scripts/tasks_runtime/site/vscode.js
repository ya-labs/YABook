"use strict";
// Ponte da página com a extensão do VS Code (#1229). Só age na aba "YABook Tasks" do VS Code, que bloqueia dentro da página:
// copiar, abrir endereço, caixas de confirmação e os atalhos do próprio VS Code. No navegador, nada muda.
(() => {
  const dono = location.ancestorOrigins?.[0] || "";
  if (window.parent === window || !dono.startsWith("vscode-webview://")) return;
  const enviar = (dados) => window.parent.postMessage({ yabook: 1, ...dados }, dono);
  const copias = new Map();
  let pedido = 0, confirmando = "", ate = 0;

  const copiar = (texto) => new Promise((certo, falha) => {
    const id = ++pedido;
    const espera = setTimeout(() => { copias.delete(id); falha(new Error("O VS Code não respondeu")); }, 5000);
    copias.set(id, (ok) => { clearTimeout(espera); copias.delete(id); ok ? certo() : falha(new Error("O VS Code não copiou")); });
    enviar({ tipo: "copiar", id, texto: String(texto) });
  });
  if (navigator.clipboard) Object.defineProperty(navigator.clipboard, "writeText", { configurable: true, value: copiar });
  else Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: copiar } });

  // Sem a caixa de confirmação, repetir o clique em até 8 segundos é o sim.
  window.confirm = (texto) => {
    const sim = confirmando === texto && Date.now() < ate;
    confirmando = sim ? "" : texto;
    ate = Date.now() + 8000;
    if (!sim) enviar({ tipo: "aviso", texto: `${texto} Para confirmar, repita o clique.` });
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
    const { key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey } = ev;
    enviar({ tipo: "tecla", tecla: { key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey } });
  });

  window.addEventListener("message", (ev) => {
    if (ev.source !== window.parent || ev.origin !== dono || ev.data?.yabook !== 1) return;
    if (ev.data.tipo === "copiado") copias.get(ev.data.id)?.(ev.data.ok);
    if (ev.data.tipo === "abrir") {
      const caminho = String(ev.data.caminho), id = new URLSearchParams(caminho.split("#")[0]).get("tarefa");
      if (id) openTask(id);
      else if (/^[?#]/.test(caminho)) location.href = location.origin + "/" + caminho;
    }
  });

  const tela = () => enviar({ tipo: "tela", caminho: location.hash });
  window.addEventListener("hashchange", tela);
  document.addEventListener("DOMContentLoaded", tela);
})();
