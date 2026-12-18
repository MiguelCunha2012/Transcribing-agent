"use strict";
/* Telas: início, gravando, resultado e escolher pasta do Drive.
   Fala com o Python pela ponte do QWebChannel. A página só manda ids, nunca caminhos. */

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
let ponte = null;

const estado = {
  itens: new Map(),
  atual: null,        // item aberto no resultado
  gravando: null,     // id da gravação aberta
  pausada: false,
  modo: "notas",
  fonte: "computador",
  busca: "",
  pasta: { id: "root", name: "Meu Drive" },
  pastaPreferida: null,
  agenda: null,       // última resposta da agenda
  gravados: new Map(), // id do compromisso -> transcrição dele
  fimReuniao: null,   // horário em que a reunião gravada deveria acabar
};

function chamar(nome, ...args) {
  return new Promise((resolve) => {
    ponte[nome](...args, (v) => {
      if (typeof v !== "string" || !v) return resolve(v);
      try { resolve(JSON.parse(v)); } catch { resolve(v); }
    });
  });
}

function esc(t) {
  return String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function hms(s) {
  s = Math.max(0, Math.floor(s || 0));
  const p = (n) => String(n).padStart(2, "0");
  return `${p(Math.floor(s / 3600))}:${p(Math.floor((s % 3600) / 60))}:${p(s % 60)}`;
}
function duracaoCurta(s) {
  s = Number(s);
  if (!Number.isFinite(s) || s <= 0) return "";
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${Math.max(1, m)} min`;
}
function dataCurta(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString("pt-BR", { day: "2-digit", month: "short" }) + " " +
         d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}
let toastTimer;
function avisar(texto) {
  const t = $("#toast");
  t.textContent = texto;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 4000);
}

function mostrar(tela) {
  for (const s of $$(".tela")) s.hidden = s.id !== `tela-${tela}`;
  window.scrollTo(0, 0);
}

/* ------------------------------------------------------------ segmentos */
function segmentos(el, valor, aoMudar) {
  const marcar = (v) => el.querySelectorAll("button").forEach((b) => b.classList.toggle("ativo", b.dataset.v === v));
  marcar(valor);
  el.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    marcar(b.dataset.v);
    aoMudar(b.dataset.v);
  });
}

/* ------------------------------------------------------------ início */
async function iniciar() {
  const ini = await chamar("inicio");
  estado.modo = ini.modo; estado.fonte = ini.fonte;
  estado.pastaPreferida = ini.pasta_drive;
  estado.drive = ini.drive;
  $("#aviso-chave").hidden = ini.tem_chave;
  if (ini.plataforma === "darwin") {
    $('#fonte button[data-v="computador"]').title = "No Mac, precisa do BlackHole instalado.";
  }
  segmentos($("#modo"), estado.modo, (v) => { estado.modo = v; ponte.preferencia("modo", v); });
  segmentos($("#fonte"), estado.fonte, (v) => { estado.fonte = v; ponte.preferencia("fonte", v); });
  await carregarLista();
  // Se havia uma gravação aberta (página recarregada), volta para ela.
  const grav = [...estado.itens.values()].find((i) => i.fase === "gravando" || i.fase === "pausada");
  if (grav) abrirGravacao(grav);
  ponte.agenda_carregar();
  setInterval(() => ponte.agenda_carregar(), 5 * 60 * 1000);
  setInterval(desenharAgenda, 30 * 1000); // "agora" e "em 5 min" andam sozinhos
}

/* ------------------------------------------------------------ agenda */
function lembrarGravado(i) {
  if (i.evento) estado.gravados.set(i.evento.id, i);
}
function horaCurta(iso) {
  return new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

function desenharAgenda() {
  const a = estado.agenda;
  if (!a) return;
  const conectada = a.estado === "ok";
  $("#agenda-desconectar").hidden = !conectada;
  $("#agenda-aviso").hidden = !a.aviso;
  $("#agenda-aviso").textContent = a.aviso || "";
  $("#agenda-quando").textContent = conectada && a.atualizado_em ? `Atualizada às ${horaCurta(a.atualizado_em)}` : "";
  const corpo = $("#agenda-corpo");
  if (a.estado === "sem_credencial") {
    corpo.innerHTML = `<div class="agenda-vazia">Para ver suas reuniões aqui, coloque o credentials.json do Google na pasta <code>credentials</code> do app (passo a passo no README) e clique em Atualizar.</div>`;
    return;
  }
  if (!conectada) {
    corpo.innerHTML = `<div class="agenda-vazia"><span>Veja suas reuniões e grave com um clique. O app só lê a agenda, não altera nada.</span>
      <button class="botao primario" data-agenda="conectar" ${a.conectando ? "disabled" : ""}>${a.conectando ? "Autorize no navegador…" : "Conectar Google Agenda"}</button></div>`;
    return;
  }
  const agora = new Date(), hoje = agora.toDateString();
  const grupos = [["Hoje", []], ["Amanhã", []]];
  a.eventos.forEach((ev) => {
    const dia = new Date(ev.inicio);
    grupos[dia <= agora || dia.toDateString() === hoje ? 0 : 1][1].push(ev);
  });
  corpo.innerHTML = grupos.map(([nome, evs]) => `<h3>${nome}</h3>` + (evs.length
    ? `<ul class="compromissos">${evs.map((ev) => desenharCompromisso(ev, agora)).join("")}</ul>`
    : `<p class="info">Nenhuma reunião.</p>`)).join("");
}

function desenharCompromisso(ev, agora) {
  const faltam = Math.ceil((new Date(ev.inicio) - agora) / 60000);
  const passou = new Date(ev.fim) <= agora;
  const g = estado.gravados.get(ev.id);
  let selo = "";
  if (!passou && faltam <= 0) selo = `<span class="selo agora">Agora</span>`;
  else if (faltam > 0 && faltam <= 15) selo = `<span class="selo andando">Em ${faltam} min</span>`;
  const gente = ev.participantes.length > 3
    ? `${ev.participantes.slice(0, 3).join(", ")} e mais ${ev.participantes.length - 3}` : ev.participantes.join(", ");
  const gravar = `<button class="botao mini" data-agenda="gravar">${g ? "Gravar de novo" : "● Gravar"}</button>`;
  const entrar = ev.link ? `<button class="botao mini primario" data-agenda="entrar">Entrar e gravar</button>` : "";
  let acoes;
  if (g && ["gravando", "pausada", "processando"].includes(g.fase)) {
    acoes = `<span class="info">${g.fase === "processando" ? "Transcrevendo…" : "Gravando…"}</span>`;
  } else if (g && g.tem_texto) {
    acoes = `<button class="botao mini" data-agenda="ver">Ver transcrição</button>` + (passou ? "" : gravar);
  } else {
    acoes = passou ? "" : gravar + entrar;
  }
  return `<li class="compromisso ${passou ? "passou" : ""}" data-id="${esc(ev.id)}">
    <span class="hora">${horaCurta(ev.inicio)} – ${horaCurta(ev.fim)}</span>
    <div class="corpo"><div class="nome">${esc(ev.titulo)}${selo}</div>
      <div class="meta">${esc([ev.servico, gente].filter(Boolean).join(" · "))}</div></div>
    <div class="acoes">${acoes}</div></li>`;
}

$("#agenda-corpo").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-agenda]");
  if (!b) return;
  const acao = b.dataset.agenda;
  if (acao === "conectar") {
    estado.agenda = { ...estado.agenda, conectando: true, aviso: null };
    desenharAgenda();
    return ponte.agenda_conectar();
  }
  const id = b.closest("[data-id]").dataset.id;
  if (acao === "ver") return abrirResultado(estado.gravados.get(id).id);
  b.disabled = true;
  const r = await chamar("gravar_evento", id, estado.modo, acao === "entrar");
  b.disabled = false;
  if (!r.ok) return avisar(r.erro);
  estado.itens.set(r.item.id, r.item);
  lembrarGravado(r.item);
  abrirGravacao(r.item);
});
$("#agenda-atualizar").addEventListener("click", () => {
  $("#agenda-quando").textContent = "Atualizando…";
  ponte.agenda_carregar();
});
$("#agenda-desconectar").addEventListener("click", () => ponte.agenda_desconectar());

async function carregarLista() {
  const r = await chamar("lista", estado.busca);
  estado.itens = new Map(r.itens.map((i) => [i.id, i]));
  if (!estado.busca) {
    estado.gravados = new Map();
    [...r.itens].reverse().forEach(lembrarGravado); // a mais recente vence
    desenharAgenda();
  }
  desenharLista();
}

const ICONES = { gravacao: "🎙", arquivo: "🎞", youtube: "▶" };

function desenharLista() {
  const ul = $("#lista");
  const itens = [...estado.itens.values()].sort((a, b) => (b.criado_em || "").localeCompare(a.criado_em || ""));
  $("#lista-vazia").hidden = itens.length > 0;
  $("#lista-vazia").textContent = estado.busca ? `Nenhuma transcrição encontrada para "${estado.busca}".` : "Sem transcrições";
  ul.innerHTML = itens.map(desenharItem).join("");
}

function desenharItem(i) {
  const meta = [dataCurta(i.criado_em), duracaoCurta(i.duracao), i.modo === "texto" && i.fase === "concluida" && !i.tem_notas ? "só o texto" : "",
    i.arquivo_local ? "💾 no computador" : "", i.doc_url ? "☁ no Drive" : ""]
    .filter(Boolean).join(" · ");
  let selo = "", msg = "", acoes = "", clicavel = false;
  switch (i.fase) {
    case "gravando":
    case "pausada":
      selo = `<span class="selo grav">${i.fase === "pausada" ? "Pausada" : "Gravando"}</span>`;
      clicavel = true;
      break;
    case "processando":
      msg = `<div class="msg"><span class="giro"></span>${esc(i.etapa || "Processando")}${i.mensagem ? ` — ${esc(i.mensagem)}` : ""}</div>`;
      acoes = `<button class="botao mini" data-acao="cancelar">Cancelar</button>`;
      break;
    case "erro":
    case "cancelada":
      selo = `<span class="selo erro">${i.fase === "erro" ? "Erro" : "Cancelada"}</span>`;
      msg = `<div class="msg erro">${esc(i.mensagem)}</div>`;
      acoes = (i.pode_repetir ? `<button class="botao mini" data-acao="tentar">Tentar de novo</button>` : "") +
              `<button class="botao mini" data-acao="apagar" title="Remover">✕</button>`;
      clicavel = i.tem_texto;
      break;
    default:
      if (i.nova) selo = `<span class="selo nova">Nova</span>`;
      if (i.erro_notas) msg = `<div class="msg erro">Notas: ${esc(i.erro_notas)}</div>`;
      clicavel = true;
  }
  return `<li class="item ${clicavel ? "clicavel" : ""}" data-id="${esc(i.id)}">
    <span class="icone">${ICONES[i.origem] || "•"}</span>
    <div class="corpo"><div class="nome">${esc(i.nome)}${selo}</div><div class="meta">${esc(meta)}</div>${msg}</div>
    <div class="acoes">${acoes}</div></li>`;
}

$("#lista").addEventListener("click", (e) => {
  const li = e.target.closest(".item");
  if (!li) return;
  const id = li.dataset.id;
  const acao = e.target.closest("[data-acao]")?.dataset.acao;
  const item = estado.itens.get(id);
  if (acao === "cancelar") return ponte.cancelar(id);
  if (acao === "tentar") return ponte.tentar_de_novo(id);
  if (acao === "apagar") return ponte.apagar(id);
  if (!li.classList.contains("clicavel")) return;
  if (item.fase === "gravando" || item.fase === "pausada") abrirGravacao(item);
  else abrirResultado(id);
});

let buscaTimer;
$("#busca").addEventListener("input", (e) => {
  clearTimeout(buscaTimer);
  buscaTimer = setTimeout(() => { estado.busca = e.target.value; carregarLista(); }, 250);
});

$("#form-chave").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await chamar("salvar_chave", $("#chave").value);
  if (!r.ok) return avisar(r.erro);
  $("#chave").value = "";
  $("#aviso-chave").hidden = true;
  avisar("Chave salva.");
});

$("#escolher").addEventListener("click", async () => {
  const r = await chamar("escolher_arquivos", estado.modo);
  if (!r.ok) return avisar(r.erro);
  r.itens.forEach((i) => estado.itens.set(i.id, i));
  desenharLista();
});

$("#form-link").addEventListener("submit", async (e) => {
  e.preventDefault();
  const link = $("#link").value.trim();
  if (!link) return;
  const r = await chamar("enviar_link", link, estado.modo);
  if (!r.ok) return avisar(r.erro);
  $("#link").value = "";
  estado.itens.set(r.item.id, r.item);
  desenharLista();
});

$("#iniciar").addEventListener("click", async () => {
  const b = $("#iniciar");
  b.disabled = true;
  const r = await chamar("gravar", $("#nome-gravacao").value, estado.fonte, estado.modo);
  b.disabled = false;
  if (!r.ok) return avisar(r.erro);
  $("#nome-gravacao").value = "";
  estado.itens.set(r.item.id, r.item);
  abrirGravacao(r.item);
});

$("#ir-inicio").addEventListener("click", () => {
  if (estado.gravando) return; // a gravação fica na tela até encerrar ou descartar
  estado.atual = null;
  mostrar("inicio");
  carregarLista();
});

/* ------------------------------------------------------------ gravando */
let relogioTimer, anotarTimer;

function abrirGravacao(item) {
  estado.gravando = item.id;
  estado.pausada = item.fase === "pausada";
  $("#grav-nome").textContent = item.nome;
  $("#anotacoes").value = "";
  $("#momentos").innerHTML = "";
  $("#grav-erro").hidden = true;
  $("#grav-fim").hidden = true;
  const fim = item.evento ? new Date(item.evento.fim) : null;
  estado.fimReuniao = fim && fim > new Date() ? fim : null;
  atualizarPausa();
  mostrar("gravando");
  clearInterval(relogioTimer);
  relogioTimer = setInterval(atualizarGravacao, 200);
  $("#anotacoes").focus();
}

async function atualizarGravacao() {
  if (!estado.gravando) return;
  const e = await chamar("estado_gravacao", estado.gravando);
  if (!e.ativa) return;
  $("#relogio").textContent = hms(e.segundos);
  $("#medidor").style.width = `${Math.round((e.pausada ? 0 : Math.sqrt(e.nivel)) * 100)}%`;
  if (e.erro) { $("#grav-erro").textContent = e.erro; $("#grav-erro").hidden = false; }
  if (estado.fimReuniao && new Date() >= estado.fimReuniao) { // avisa uma vez; quem encerra é a pessoa
    estado.fimReuniao = null;
    $("#grav-fim").hidden = false;
    ponte.chamar_atencao();
  }
}

function atualizarPausa() {
  $("#pausar").textContent = estado.pausada ? "▶ Retomar" : "❚❚ Pausar";
  $("#ponto").classList.toggle("pausado", estado.pausada);
}

function sairDaGravacao() {
  clearInterval(relogioTimer);
  clearTimeout(anotarTimer);
  estado.gravando = null;
  mostrar("inicio");
  carregarLista();
}

window.marcarMomento = async function () {
  if (!estado.gravando) return;
  const r = await chamar("marcar", estado.gravando);
  if (r.tempo == null) return;
  $("#momentos").insertAdjacentHTML("beforeend", `<span>⚑ ${hms(r.tempo)}</span>`);
  avisar(`Momento marcado em ${hms(r.tempo)}`);
};
$("#marcar").addEventListener("click", marcarMomento);
$("#pausar").addEventListener("click", () => {
  estado.pausada = !estado.pausada;
  ponte.pausar(estado.gravando, estado.pausada);
  atualizarPausa();
});
$("#anotacoes").addEventListener("input", () => {
  clearTimeout(anotarTimer);
  const id = estado.gravando, texto = $("#anotacoes").value;
  anotarTimer = setTimeout(() => ponte.anotar(id, texto), 700);
});
$("#encerrar").addEventListener("click", () => {
  const id = estado.gravando;
  ponte.anotar(id, $("#anotacoes").value);
  ponte.encerrar(id);
  avisar("Gravação encerrada. Transcrevendo…");
  sairDaGravacao();
});
$("#descartar").addEventListener("click", () => {
  if (!confirm("Descartar esta gravação? O áudio será apagado.")) return;
  ponte.descartar(estado.gravando);
  sairDaGravacao();
});

/* ------------------------------------------------------------ resultado */
async function abrirResultado(id) {
  const r = await chamar("abrir", id);
  if (!r.ok) return avisar(r.erro);
  estado.atual = r.item;
  const it = estado.itens.get(id);
  if (it) { it.nova = false; }
  desenharResultado();
  mostrar("resultado");
  trocarAba(r.item.notas ? "notas" : "texto");
}

function linkTempo(item, s, rotulo) {
  if (s == null) return "";
  const texto = esc(rotulo ?? hms(s));
  if (item.video_id) {
    return `<a class="tempo" href="https://www.youtube.com/watch?v=${esc(item.video_id)}&t=${Math.floor(s)}s">${texto}</a>`;
  }
  return `<span class="tempo">${texto}</span>`;
}

function desenharResultado() {
  const it = estado.atual;
  $("#res-titulo").textContent = (it.notas && it.notas.titulo) || it.nome;
  const reuniao = !!it.evento, rotulo = reuniao ? "notas da reunião" : "notas de estudo";
  $("#aba-notas-botao").textContent = reuniao ? "Notas da reunião" : "Notas de estudo";
  const origem = reuniao ? "Reunião" : { gravacao: "Gravação", arquivo: "Arquivo", youtube: "YouTube" }[it.origem] || "";
  $("#res-meta").innerHTML = [esc(origem), esc(dataCurta(it.criado_em)), esc(duracaoCurta(it.duracao)),
    it.url ? `<a href="${esc(it.url)}">${esc(it.url)}</a>` : ""].filter(Boolean).join(" · ");
  $("#res-doc").hidden = !it.doc_url;
  if (it.doc_url) $("#res-doc").innerHTML = `☁ Salvo no Google Docs: <a href="${esc(it.doc_url)}">abrir documento</a>`;
  $("#res-arquivo").hidden = !it.arquivo_local;
  if (it.arquivo_local) {
    $("#res-arquivo").innerHTML = `💾 Salvo em <code>${esc(it.arquivo_local)}</code> — ` +
      `<button class="link-botao" id="abrir-word">abrir no Word</button> · <button class="link-botao" id="abrir-pasta">abrir pasta</button>`;
    $("#abrir-word").addEventListener("click", () => ponte.abrir_arquivo_local(it.id));
    $("#abrir-pasta").addEventListener("click", () => ponte.mostrar_arquivo(it.id));
  }
  const pronto = !!it.transcricao && it.fase !== "processando";
  $("#res-local").disabled = !pronto;
  $("#res-drive").disabled = !pronto;

  // Notas
  const ocupado = it.fase === "processando";
  let aviso = "";
  if (!it.notas) {
    aviso = `<div class="sem-notas">
      <p>${ocupado ? `Montando as ${rotulo}…` : `Ainda não há ${rotulo}.`}</p>
      ${it.erro_notas ? `<p class="erro">${esc(it.erro_notas)}</p>` : ""}
      <button class="botao primario" id="gerar-notas" ${ocupado || !it.transcricao ? "disabled" : ""}>Gerar ${rotulo}</button></div>`;
  }
  $("#aba-notas").innerHTML = aviso + it.secoes.map((s) => `
      <h2>${esc(s.titulo)}${s.tempo != null ? linkTempo(it, s.tempo) : ""}</h2>
      ${s.paragrafos.map((p) => `<p>${esc(p)}</p>`).join("")}
      ${s.itens.length ? `<ul>${s.itens.map((i) => `<li>${i.tempo != null ? linkTempo(it, i.tempo) : esc(i.texto)}
        ${i.detalhes.length ? `<ul>${i.detalhes.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}</li>`).join("")}</ul>` : ""}
    `).join("");
  $("#gerar-notas")?.addEventListener("click", () => {
    ponte.gerar_notas(it.id);
    it.fase = "processando";
    desenharResultado();
  });

  // Transcrição
  const linhas = (it.transcricao || "").split("\n").filter((l) => l.trim());
  $("#aba-texto").innerHTML = linhas.length ? linhas.map((l) => {
    const m = l.match(/^\[(\d{2}):(\d{2}):(\d{2})\]\s*(.*)$/);
    if (!m) return `<p><em>${esc(l)}</em></p>`;
    const s = +m[1] * 3600 + +m[2] * 60 + +m[3];
    return `<p>${linkTempo(it, s, `[${hms(s)}]`)}${esc(m[4])}</p>`;
  }).join("") : `<p class="info">Sem texto.</p>`;
}

function trocarAba(aba) {
  $$(".abas button").forEach((b) => b.classList.toggle("ativa", b.dataset.aba === aba));
  $("#aba-notas").hidden = aba !== "notas";
  $("#aba-texto").hidden = aba !== "texto";
}
$(".abas").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) trocarAba(b.dataset.aba); });

function textoNotas(it) {
  const out = [];
  for (const s of it.secoes) {
    out.push(`## ${s.titulo}${s.tempo != null ? ` (${hms(s.tempo)})` : ""}`);
    s.paragrafos.forEach((p) => out.push(p));
    s.itens.forEach((i) => { out.push(`- ${i.texto}`); i.detalhes.forEach((d) => out.push(`  - ${d}`)); });
    out.push("");
  }
  return out.join("\n");
}

$("#res-copiar").addEventListener("click", () => {
  const it = estado.atual;
  const notas = !$("#aba-notas").hidden;
  ponte.copiar(notas && it.secoes.length ? textoNotas(it) : it.transcricao || "");
  avisar(notas && it.secoes.length ? "Notas copiadas." : "Transcrição copiada.");
});
$("#res-local").addEventListener("click", async () => {
  const r = await chamar("salvar_local", estado.atual.id);
  if (!r.ok) return avisar(r.erro);
  if (r.cancelado) return;
  estado.atual.arquivo_local = r.caminho;
  desenharResultado();
  avisar("Word salvo na pasta escolhida.");
});
$("#res-apagar").addEventListener("click", () => {
  if (!confirm("Apagar esta transcrição? O Word e o Google Docs já salvos continuam lá.")) return;
  ponte.apagar(estado.atual.id);
  estado.atual = null;
  mostrar("inicio");
});

/* ------------------------------------------------------------ Drive */
$("#res-drive").addEventListener("click", () => {
  if (!estado.drive) {
    return avisar("Para salvar no Drive, coloque o credentials.json do Google na pasta credentials do app (veja o README) e reabra o app.");
  }
  $("#modal-pasta").hidden = false;
  $("#pasta-erro").hidden = true;
  $("#pastas").innerHTML = `<li class="vazio">Carregando… (na primeira vez, o navegador abre para você autorizar)</li>`;
  const p = estado.pastaPreferida || { id: "root", name: "Meu Drive" };
  estado.pasta = p;
  atualizarBotaoSalvar();
  ponte.drive_listar(p.id);
});
$("#pasta-fechar").addEventListener("click", () => ($("#modal-pasta").hidden = true));
$("#form-busca-pasta").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("#busca-pasta").value.trim();
  $("#pastas").innerHTML = `<li class="vazio">Buscando…</li>`;
  t ? ponte.drive_buscar(t) : ponte.drive_listar(estado.pasta.id);
});
$("#form-nova-pasta").addEventListener("submit", (e) => {
  e.preventDefault();
  const nome = $("#nova-pasta").value.trim();
  if (!nome) return;
  $("#nova-pasta").value = "";
  ponte.drive_criar_pasta(nome, estado.pasta.id);
});
$("#pastas").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  estado.pasta = { id: li.dataset.id, name: li.dataset.nome };
  atualizarBotaoSalvar();
  $("#pastas").innerHTML = `<li class="vazio">Carregando…</li>`;
  ponte.drive_listar(li.dataset.id);
});
$("#trilha").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-id]");
  if (!b) return;
  estado.pasta = { id: b.dataset.id, name: b.dataset.nome };
  atualizarBotaoSalvar();
  ponte.drive_listar(b.dataset.id);
});
$("#pasta-salvar").addEventListener("click", () => {
  $("#pasta-salvar").disabled = true;
  $("#pasta-salvar").textContent = "Salvando…";
  ponte.drive_salvar(estado.atual.id, estado.pasta.id, estado.pasta.name);
});
$("#pasta-desconectar").addEventListener("click", () => {
  ponte.drive_desconectar();
  $("#modal-pasta").hidden = true;
  estado.pastaPreferida = null;
  avisar("Conta do Google desconectada.");
});

function atualizarBotaoSalvar() {
  const b = $("#pasta-salvar");
  b.disabled = false;
  b.textContent = `Salvar em "${estado.pasta.name}"`;
}

function desenharPastas(d) {
  if (d.trilha && d.trilha.length) {
    $("#trilha").innerHTML = d.trilha.map((p) => `<button data-id="${esc(p.id)}" data-nome="${esc(p.name)}">${esc(p.name)}</button>`)
      .join(`<span class="sep">›</span>`);
    const ultima = d.trilha[d.trilha.length - 1];
    estado.pasta = { id: ultima.id, name: ultima.name };
    atualizarBotaoSalvar();
  } else {
    $("#trilha").innerHTML = `<span>Resultados da busca</span>`;
  }
  $("#pastas").innerHTML = d.pastas.length
    ? d.pastas.map((p) => `<li data-id="${esc(p.id)}" data-nome="${esc(p.name)}">📁 ${esc(p.name)}</li>`).join("")
    : `<li class="vazio">Nenhuma pasta aqui.</li>`;
}

/* ------------------------------------------------------------ eventos do Python */
function aoEvento(texto) {
  const e = JSON.parse(texto);
  if (e.tipo === "trabalho") {
    const i = e.item;
    estado.itens.set(i.id, i);
    lembrarGravado(i);
    if (!$("#tela-inicio").hidden) { desenharLista(); desenharAgenda(); }
    if (estado.atual && estado.atual.id === i.id) {
      const antes = estado.atual.fase;
      estado.atual.fase = i.fase;
      if (antes === "processando" && i.fase !== "processando") abrirResultado(i.id);
    }
  } else if (e.tipo === "removido") {
    estado.itens.delete(e.id);
    estado.gravados.forEach((g, ev) => { if (g.id === e.id) estado.gravados.delete(ev); });
    if (!$("#tela-inicio").hidden) { desenharLista(); desenharAgenda(); }
  } else if (e.tipo === "agenda" || e.tipo === "agenda_conectada") {
    // Uma atualização de rotina não desfaz o "Autorize no navegador…".
    if (e.tipo === "agenda" && estado.agenda?.conectando && e.ok && e.dados.estado !== "ok") return;
    estado.agenda = e.ok ? e.dados : { ...(estado.agenda || { estado: "desconectada", eventos: [] }), conectando: false, aviso: e.erro };
    desenharAgenda();
  } else if (e.tipo === "drive_pastas") {
    if (!e.ok) { $("#pasta-erro").textContent = e.erro; $("#pasta-erro").hidden = false; $("#pastas").innerHTML = ""; return; }
    desenharPastas(e.dados);
  } else if (e.tipo === "drive_salvo") {
    $("#pasta-salvar").disabled = false;
    atualizarBotaoSalvar();
    if (!e.ok) { $("#pasta-erro").textContent = e.erro; $("#pasta-erro").hidden = false; return; }
    $("#modal-pasta").hidden = true;
    estado.pastaPreferida = estado.pasta;
    if (estado.atual && estado.atual.id === e.dados.id) { estado.atual.doc_url = e.dados.url; desenharResultado(); }
    avisar("Salvo no Google Docs.");
  }
}

new QWebChannel(qt.webChannelTransport, (canal) => {
  ponte = canal.objects.ponte;
  ponte.evento.connect(aoEvento);
  iniciar();
});
