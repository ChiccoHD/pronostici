"use strict";
/* Assistente (#/assistente, #/assistente/<id partita>): domande in italiano su partite e giocate.
   Risponde un modello aperto (Llama) di Cloudflare Workers AI, gratis entro il limite giornaliero, tramite /api/ask
   del Worker. Il telefono manda la conversazione e i dati dell'app (la partita aperta o le migliori del giorno):
   l'assistente deve basarsi solo su quelli. La chat resta solo finché l'app è aperta (sessionStorage). */

const AS_MAX_CTX = 9000;
const AS_SUGG = {
  general: ["Quali sono le giocate più equilibrate di oggi?", "Fammi una multipla prudente intorno a quota 3", "Quali partite di stasera sono più incerte?", "Come si legge la quota equa?"],
  event: ["Chi è favorito e perché?", "Quale giocata ha il miglior rapporto tra probabilità e quota?", "Cosa può andare storto?", "Conviene di più l'Over o l'Under?"],
};

const asKey = id => "as_chat_" + (id || "general");
function asLoad(id) { try { return JSON.parse(sessionStorage.getItem(asKey(id)) || "[]"); } catch { return []; } }
function asSave(id, msgs) { try { sessionStorage.setItem(asKey(id), JSON.stringify(msgs.slice(-20))); } catch { /* niente */ } }

/* numeri arrotondati e niente campi inutili (loghi, colori, foto…), per stare nel limite del modello */
function asSlim(v, depth = 0) {
  if (v == null || depth > 6) return undefined;
  if (typeof v === "number") return Math.round(v * 1000) / 1000;
  if (typeof v !== "object") return typeof v === "string" && /^https?:/.test(v) ? undefined : v;
  if (Array.isArray(v)) return v.slice(0, 12).map(x => asSlim(x, depth + 1)).filter(x => x !== undefined);
  const out = {};
  for (const [k, x] of Object.entries(v)) {
    if (/^(logo|color|alt|photo|flag|updated|odds_hist|espn|id|fd|abbr|keys|pid|headshot|img|links?)$/i.test(k)) continue;
    const y = asSlim(x, depth + 1);
    if (y !== undefined && !(typeof y === "object" && !Object.keys(y).length)) out[k] = y;
  }
  return out;
}
function asForm(f) {
  return (f?.last || []).slice(0, 6).map(g => `${g.res || ""} ${g.gf}-${g.ga} ${g.home ? "in casa con" : "fuori con"} ${g.opp}`).join("; ");
}

/* dati di una partita: probabilità, quote, forma, scontri diretti, avvisi; dei giocatori solo i più rilevanti */
function asEventCtx(d) {
  const players = {};
  for (const side of ["home", "away"]) {
    const list = (d.players?.[side] || []).slice(0, 8);
    if (list.length) players[side] = asSlim(list.map(p => { const { photo, ...r } = p; return r; }));
  }
  const base = asSlim({ ...d, players: undefined, form: undefined });
  const form = d.form ? { casa: asForm(d.form.home), ospite: asForm(d.form.away) } : undefined;
  const ctx = {
    nota: "Probabilità da 0 a 1 stimate dal modello dell'app; 'book' = probabilità dei bookmaker senza margine; quota equa = 1/probabilità. 1x2 = [casa, pareggio, ospite]. xg = gol attesi [casa, ospite]. exp = attesi [casa, ospite, totale].",
    partita: base, forma: form, giocatori: Object.keys(players).length ? players : undefined,
  };
  return JSON.stringify(ctx).slice(0, AS_MAX_CTX);
}

/* senza partita: le giocate «equilibrate» e le più probabili di oggi e dei prossimi giorni, più le partite in elenco */
function asGeneralCtx() {
  const now = Date.now();
  const cats = (BEST?.categories || []).map(c => ({ name: c.name, items: c.items.filter(it => new Date(it.date).getTime() > now) }));
  const line = it => `${it.match} (${it.league_name || SPORT_NAME[it.sport] || ""}, ${fmtShort(it.date)} ${fmtTime(it.date, it.time_valid)}): ${it.label} — modello ${pct(it.p)}${it.book != null ? `, bookmaker ${pct(it.book)}` : ""}, quota circa ${odd(it.book != null ? it.book : it.p)}`;
  const bal = typeof balancedPicks === "function" ? balancedPicks(cats).slice(0, 20) : [];
  const top = cats.flatMap(c => c.items.slice(0, 3).map(it => ({ ...it, cat: c.name })));
  const evs = (INDEX?.events || []).filter(e => !e.final && new Date(e.date).getTime() > now && new Date(e.date).getTime() < now + 36 * 3600e3).slice(0, 40)
    .map(e => `${e.home} – ${e.away} (${e.league_name || e.league}, ${fmtShort(e.date)} ${fmtTime(e.date, e.time_valid)})${e.main ? `: ${e.main.map(x => pct(x)).join(" / ")}` : ""}`);
  return [`Oggi è ${new Date().toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" })}, ore ${new Date().toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}.`,
    "GIOCATE EQUILIBRATE (miglior rapporto probabilità/quota):", ...bal.map(line),
    "LE PIÙ PROBABILI PER CATEGORIA:", ...top.map(it => `[${it.cat}] ${line(it)}`),
    "PARTITE DELLE PROSSIME 36 ORE (probabilità principali):", ...evs].join("\n").slice(0, AS_MAX_CTX);
}

/* schedine salvate ancora aperte e schedina in costruzione: per domande come «com'è messa la mia schedina?» */
function asSlipsCtx() {
  const out = [];
  try {
    const open = (typeof mySlips === "function" ? mySlips() : []).filter(s => s.legs?.some(l => !l.result)).slice(-5);
    for (const s of open) out.push(`SCHEDINA SALVATA «${s.name || "senza nome"}»${s.played ? ` (giocata, quota ${s.odds || "?"}, puntata ${s.stake || "?"} €)` : ""}: `
      + s.legs.map(l => `${l.label} in ${l.match} (${fmtShort(l.date)} ${fmtTime(l.date, l.time_valid)}), modello ${pct(l.p)}${l.result ? `, esito: ${{ win: "presa", lose: "persa", void: "rimborsata" }[l.result] || l.result}` : ""}`).join("; "));
    const cur = (typeof favs === "function" ? favs() : []).filter(f => new Date(f.date).getTime() > Date.now() - 3 * 3600e3);
    if (cur.length) out.push("SCHEDINA IN COSTRUZIONE: " + cur.map(f => `${f.label} in ${f.match}, modello ${pct(f.p)}`).join("; "));
  } catch { /* niente */ }
  return out.join("\n");
}
/* giocate citate nella risposta (tra le Migliori della partita o del giorno): tasti per metterle in schedina */
function asPicksIn(text, id) {
  const items = (BEST?.categories || []).flatMap(c => c.items.map(it => ({ ...it, cat: c.name })))
    .filter(it => new Date(it.date).getTime() > Date.now() && (!id || it.event === id));
  const low = text.toLowerCase(), seen = new Set(), out = [];
  for (const it of items.sort((a, b) => b.label.length - a.label.length)) {
    const k = `${it.event}|${it.label}`;
    if (seen.has(k) || !low.includes(it.label.toLowerCase())) continue;
    if (!id && !it.match.split(" – ").some(t => low.includes(t.toLowerCase().split(" ")[0]))) continue;
    seen.add(k);
    out.push(it);
    if (out.length >= 4) break;
  }
  return out;
}
function asPickRows(text, id) {
  const ps = asPicksIn(text, id);
  if (!ps.length) return "";
  return `<div class="as-picks">${ps.map(it => {
    const key = favKey(it.label, it.p, it.book, { event: it.event, match: it.match, date: it.date, time_valid: it.time_valid, league_name: it.league_name, sport: it.sport });
    return `<div class="as-pick">${catPill(it.cat, it.sport)}<span><b>${esc(it.label)}</b><small>${esc(it.match)} · ${pct(it.p)}</small></span>${star(key)}</div>`;
  }).join("")}<small class="as-hint">★ = aggiungi alla schedina</small></div>`;
}

function asMd(t) {
  return esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/^#{1,4} ?(.+)$/gm, "<b>$1</b>")
    .replace(/^\s*(?:[-*•]|\d+[.)]) (.+)$/gm, "<span class=\"as-li\">$1</span>")
    .replace(/<\/span>\n/g, "</span>").replace(/\n/g, "<br>");
}

async function showAssistant(id) {
  if (!BEST) { try { BEST = await getJSON("data/migliori.json"); } catch { BEST = { categories: [] }; } }
  let d = null;
  if (id) { try { d = await getJSON(`data/events/${id}.json`); } catch { d = null; } }
  if (!location.hash.startsWith("#/assistente")) return;
  const msgs = asLoad(id);
  const title = d?.home?.name ? `${d.home.name} – ${d.away.name}` : "";
  const hasSlips = !!asSlipsCtx();
  const sugg = [...(hasSlips && !d ? ["Com'è messa la mia schedina?"] : []), ...AS_SUGG[d ? "event" : "general"]];
  $app.innerHTML = `${backBtn(d ? "Partita" : "Indietro")}<h1 class="page-h">✨ Assistente</h1>
    ${d ? `<a class="as-ctx" href="#/e/${encodeURIComponent(id)}">Parliamo di <b>${esc(title)}</b> ›</a>` : `<p class="as-ctx">Domande sulle partite e le giocate di oggi. Per una partita precisa aprila e tocca «Chiedi».</p>`}
    <div class="as-chat" id="as-chat"></div>
    <div class="as-sugg" id="as-sugg">${sugg.map(s => `<button type="button" data-as-s>${esc(s)}</button>`).join("")}</div>
    <form class="as-form" id="as-form"><textarea id="as-in" rows="1" placeholder="Scrivi una domanda…" maxlength="600"></textarea><button type="submit" aria-label="Invia">➤</button></form>
    <p class="note">Risponde un modello di intelligenza artificiale gratuito (Llama, tramite Cloudflare), usando solo i dati dell'app. Può sbagliare: le percentuali restano stime e nessuna giocata è sicura. ${msgs.length ? `<button type="button" class="linkbtn" id="as-clear">Nuova conversazione</button>` : ""}</p>`;
  const chat = document.getElementById("as-chat"), input = document.getElementById("as-in");
  const paint = (pending) => {
    chat.innerHTML = msgs.map(m => `<div class="as-m ${m.role === "user" ? "me" : "ai"}">${m.role === "user" ? esc(m.content) : asMd(m.content) + asPickRows(m.content, id)}</div>`).join("")
      + (pending ? `<div class="as-m ai wait"><i></i><i></i><i></i></div>` : "");
    document.getElementById("as-sugg").hidden = msgs.length > 0;
    chat.lastElementChild?.scrollIntoView({ block: "end", behavior: "smooth" });
  };
  paint(false);
  let busy = false;
  const send = async q => {
    q = q.trim();
    if (!q || busy) return;
    busy = true;
    msgs.push({ role: "user", content: q });
    asSave(id, msgs); paint(true); input.value = "";
    let text;
    try {
      const r = await fetch("/api/ask", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ messages: msgs.slice(-8), context: (asSlipsCtx() + "\n" + (d ? asEventCtx(d) : asGeneralCtx())).slice(0, AS_MAX_CTX + 2000) }) });
      const j = await r.json().catch(() => ({}));
      text = j.text || `⚠️ ${j.error || "L'assistente non risponde ora, riprova tra poco."}`;
      if (!j.text) msgs.pop();   // la domanda non resta se non c'è risposta: si può riprovare
    } catch {
      text = "⚠️ Senza rete: riprova quando sei connesso."; msgs.pop();
    }
    if (!text.startsWith("⚠️")) { msgs.push({ role: "assistant", content: text }); asSave(id, msgs); paint(false); }
    else { paint(false); chat.insertAdjacentHTML("beforeend", `<div class="as-m ai err">${esc(text)}</div>`); input.value = q; }
    busy = false;
  };
  document.getElementById("as-form").onsubmit = e => { e.preventDefault(); send(input.value); };
  input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); } });
  input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; });
  document.querySelectorAll("[data-as-s]").forEach(b => b.onclick = () => send(b.textContent));
  document.getElementById("as-clear")?.addEventListener("click", () => { sessionStorage.removeItem(asKey(id)); showAssistant(id); });
}
