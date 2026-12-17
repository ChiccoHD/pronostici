// Worker di Cloudflare: pubblica il sito (cartella public/), fa da timer per l'aggiornamento dei dati
// e manda le notifiche delle partite (worker/push.js).
//
// Timer: un solo orario in wrangler.jsonc ("ogni minuto"). Ogni minuto controlla le notifiche;
// agli orari di UPDATE avvia su GitHub il workflow "Aggiorna dati" (gli orari di GitHub partono con ore
// di ritardo e restano solo come riserva). Il segreto GITHUB_TOKEN si imposta su Cloudflare
// (Worker "pronostici" → Settings → Variables and Secrets): token GitHub "fine-grained" limitato a questo
// repository, permesso Actions: Read and write.
export { Push } from "./push.js";

const REPO = "ChiccoHD/pronostici";
const WORKFLOW = "aggiorna-dati.yml";
// Orari UTC dell'aggiornamento, gli stessi del workflow: in Italia d'inverno 7:17, 10:47, 13:47, 16:47, 19:47, 23:17
const UPDATE = [[6, 17], [22, 17], [9, 47], [12, 47], [15, 47], [18, 47]];
// NBA: gli assenti si sanno poco prima della palla a due (di solito 1-2 ore prima): un aggiornamento solo NBA
// alle 0:32 e alle 2:02 ora italiana, così Migliori e percentuali tolgono chi non gioca
const NBA_UPDATE = [[23, 32], [1, 2]];

/* F1: dopo ogni sessione del weekend un aggiornamento solo della F1 (tempi, settori, meteo, mercato, griglia).
   75 minuti dopo l'inizio delle prove e delle qualifiche, 150 dopo gara e Sprint (il risultato ufficiale arriva più tardi). */
const F1_AFTER = { FP1: [75], FP2: [75], FP3: [75], SQ: [75], Q: [75, 180], Sprint: [90], Race: [150, 300] };
function f1Due(events, now) {
  const m = Math.floor(now / 60000);
  return events.some(e => e.sport === "f1" && (e.f1?.sessions || []).some(s =>
    (F1_AFTER[s.k] || []).some(after => Math.floor((Date.parse(s.date) + after * 60000) / 60000) === m)));
}

async function avvia(env, solo) {
  if (!env.GITHUB_TOKEN) { console.log("Timer: manca il segreto GITHUB_TOKEN, aggiornamento non avviato"); return; }
  const r = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${env.GITHUB_TOKEN}`,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "pronostici-timer",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(solo ? { ref: "main", inputs: { solo } } : { ref: "main" }),
  });
  console.log(r.ok ? "Timer: aggiornamento avviato" : `Timer: GitHub ha risposto ${r.status} ${await r.text()}`);
}

const pushObject = env => env.PUSH.get(env.PUSH.idFromName("notifiche"));

async function notifiche(env) {
  // l'elenco delle partite è un file del sito: lo legge senza uscire da Cloudflare
  const r = await env.ASSETS.fetch(new Request("https://assets.local/data/index.json"));
  if (!r.ok) return;
  const idx = await r.json();
  const events = (idx.events || []).filter(e => e.espn || e.sport === "f1").map(e => ({ id: e.id, sport: e.sport, espn: e.espn, date: e.date, home: e.home, away: e.away,
    league: e.league, league_name: e.league_name, final: e.final || null, main: e.main, book: e.book || null, move: e.move || null, extra: e.extra || null,
    ...(e.f1 ? { f1: { sessions: e.f1.sessions } } : {}) }));
  if (f1Due(events, Date.now())) await avvia(env, "f1").catch(e => console.log("Avvio F1:", e?.message || e));
  await pushObject(env).fetch("https://push/api/push/tick", { method: "POST", body: JSON.stringify({ events }) });
  // alle 9 (ora italiana): le migliori giocate del giorno, a chi le ha chieste
  const rome = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Rome", hour: "2-digit", minute: "2-digit", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
  const part = t => rome.find(p => p.type === t)?.value;
  // alle 8:30: promemoria per le squadre seguite che giocano oggi
  if (part("hour") === "08" && part("minute") === "30") {
    const day = `${part("year")}-${part("month")}-${part("day")}`;
    const today = (idx.events || []).filter(e => !e.final && e.sport !== "f1" && new Date(e.date).toLocaleDateString("en-CA", { timeZone: "Europe/Rome" }) === day && new Date(e.date) > new Date())
      .map(e => ({ id: e.id, date: e.date, home: e.home, away: e.away, main: e.main, league: e.league, league_name: e.league_name }));
    await pushObject(env).fetch("https://push/api/push/matchday", { method: "POST", body: JSON.stringify({ events: today, day }) });
  }
  // domenica alle 21: riepilogo della settimana del modello dall'archivio (ultimi 7 giorni)
  if (part("hour") === "21" && part("minute") === "00" && new Date().toLocaleDateString("en-US", { timeZone: "Europe/Rome", weekday: "short" }) === "Sun") {
    const day = `${part("year")}-${part("month")}-${part("day")}`;
    const a = await env.ASSETS.fetch(new Request("https://assets.local/data/archive.json")).then(r => r.ok ? r.json() : {}).catch(() => ({}));
    const from = new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 16);
    const rows = (a.rows || []).filter(r => r.d >= from && r.p?.length && r.r?.length >= 2 && r.r[0] != null);
    const out = r => r.p.length === 3 ? (r.r[0] > r.r[1] ? 0 : r.r[0] === r.r[1] ? 1 : 2) : (r.r[0] > r.r[1] ? 0 : 1);
    const best = r => r.p.indexOf(Math.max(...r.p));
    const strong = rows.filter(r => Math.max(...r.p) >= 0.7);
    const stats = { n: rows.length, hit: rows.filter(r => best(r) === out(r)).length, sn: strong.length, sh: strong.filter(r => best(r) === out(r)).length };
    await pushObject(env).fetch("https://push/api/push/week", { method: "POST", body: JSON.stringify({ stats, day }) });
  }
  // salute dei dati, una volta all'ora: avviso se l'ultimo aggiornamento è vecchio di oltre 12 ore o se una fonte dà errore
  if (part("minute") === "07") {
    const m = await env.ASSETS.fetch(new Request("https://assets.local/data/meta.json")).then(r => r.ok ? r.json() : null).catch(() => null);
    const problems = [];
    const age = m?.updated ? (Date.now() - Date.parse(m.updated)) / 36e5 : null;
    if (!m) problems.push("non riesco a leggere lo stato dei dati");
    else if (age > 12) problems.push(`dati fermi da ${Math.round(age)} ore (l'aggiornamento su GitHub non parte o fallisce)`);
    const errs = [];
    const walk = (o, path) => {
      if (typeof o === "string" && /^errore/i.test(o)) errs.push(path.join(" › "));
      else if (o && typeof o === "object") for (const [k, v] of Object.entries(o)) walk(v, [...path, k]);
    };
    walk(m?.status || {}, []);
    if (errs.length) problems.push(`errori in: ${errs.slice(0, 4).join(", ")}${errs.length > 4 ? ` e altri ${errs.length - 4}` : ""}`);
    if (problems.length) await pushObject(env).fetch("https://push/api/push/health", { method: "POST", body: JSON.stringify({ problems, day: `${part("year")}-${part("month")}-${part("day")}` }) });
  }
  if (part("hour") === "09" && part("minute") === "00") {
    const day = `${part("year")}-${part("month")}-${part("day")}`;
    const m = await env.ASSETS.fetch(new Request("https://assets.local/data/migliori.json")).then(r => r.ok ? r.json() : {}).catch(() => ({}));
    const seen = new Set();
    // le «Equilibrate» di oggi (come balancedPicks in app.js): miglior rapporto probabilità/quota, una per partita
    const items = (m.categories || []).flatMap(c => c.items || [])
      .filter(x => { const d = new Date(x.date); return d.toLocaleDateString("en-CA", { timeZone: "Europe/Rome" }) === day && d > new Date() && !x.player && !(x.rot >= 2)
        && !(x.book != null && Math.abs(x.p - x.book) >= 0.12); })
      .map(x => { const pp = x.book != null ? (x.p + x.book) / 2 : x.p, q = x.book != null && x.book > 0.02 ? 1 / x.book : 1 / x.p; return { ...x, pp, q, sc: pp * pp * Math.log(q) }; })
      .filter(x => x.pp >= 0.58 && x.q >= 1.15)
      .sort((a, b) => b.sc - a.sc).filter(x => !seen.has(x.event) && seen.add(x.event)).slice(0, 3);
    await pushObject(env).fetch("https://push/api/push/daily", { method: "POST", body: JSON.stringify({ items, day }) });
  }
}

/* Assistente (/api/ask): risponde con un modello aperto di Workers AI (gratis entro 10.000 neuron al giorno,
   circa 50 domande con il 70B). Il telefono manda la conversazione e i dati dell'app (public/assistant.js). */
const AI_MODELS = ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/meta/llama-3.1-8b-instruct-fp8-fast"];
const AI_SYSTEM = `Sei l'assistente dell'app «Pronostici», che stima probabilità per calcio, NBA, tennis e Formula 1.
Rispondi sempre in italiano, in modo breve e chiaro (si legge su un telefono): poche frasi o un elenco corto, niente tabelle.
Usa SOLO i dati dell'app che trovi sotto: non inventare infortuni, notizie, formazioni o quote che non ci sono; se un dato manca, dillo.
Le probabilità sono stime del modello, mai certezze: non dire mai che una giocata è sicura. Quota equa = 1 / probabilità.
Se il modello e i bookmaker sono lontani, ricorda che spesso il mercato sa cose che il modello non vede.
Per le multiple ricorda che le probabilità si moltiplicano. Se l'utente parla di rifarsi delle perdite o di puntare molto,
consiglia con garbo di giocare solo cifre che può permettersi di perdere.`;
async function ask(request, env) {
  const out = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
  if (request.method !== "POST") return out({ error: "Usa POST." }, 405);
  if (!env.AI) return out({ error: "Assistente non ancora attivo sul Worker." }, 503);
  let b;
  try { b = await request.json(); } catch { return out({ error: "Richiesta non valida." }, 400); }
  const msgs = (Array.isArray(b?.messages) ? b.messages : []).slice(-8)
    .filter(m => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
    .map(m => ({ role: m.role, content: m.content.slice(0, 1500) }));
  if (!msgs.length || msgs[msgs.length - 1].role !== "user") return out({ error: "Manca la domanda." }, 400);
  const ctx = String(b.context || "").slice(0, 11000);
  const messages = [{ role: "system", content: AI_SYSTEM + (ctx ? `\n\nDATI DELL'APP:\n${ctx}` : "") }, ...msgs];
  let last = null;
  for (const model of AI_MODELS) {
    try {
      const r = await env.AI.run(model, { messages, max_tokens: 700, temperature: 0.4 });
      const text = typeof r?.response === "string" ? r.response.trim() : r?.response ? JSON.stringify(r.response) : "";
      if (text) return out({ text, model: model.split("/").pop() });
    } catch (e) { last = e; }
  }
  const m = String(last?.message || "");
  return out({ error: /4006|neuron|daily|limit|quota/i.test(m) ? "Per oggi l'assistente ha finito le risposte gratuite: riprova domani." : "L'assistente non risponde ora, riprova tra poco." }, 503);
}

export default {
  // Il sito resta fatto di soli file statici: qui arriva solo ciò che non esiste in public/.
  fetch(request, env) {
    const url = new URL(request.url);
    if ((url.pathname.startsWith("/api/push/") && !/\/(tick|daily|matchday|week|health)$/.test(url.pathname)) || url.pathname.startsWith("/api/live/")) return pushObject(env).fetch(request);
    if (url.pathname === "/api/ask") return ask(request, env);
    return env.ASSETS.fetch(request);
  },
  scheduled(event, env, ctx) {
    const d = new Date(event.scheduledTime);
    if (UPDATE.some(([h, m]) => d.getUTCHours() === h && d.getUTCMinutes() === m)) ctx.waitUntil(avvia(env));
    if (NBA_UPDATE.some(([h, m]) => d.getUTCHours() === h && d.getUTCMinutes() === m)) ctx.waitUntil(avvia(env, "nba"));
    ctx.waitUntil(notifiche(env).catch(e => console.log("Notifiche:", e?.message || e)));
  },
};
