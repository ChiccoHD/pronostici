// Notifiche delle partite: un Durable Object (gratuito, con archivio SQLite) tiene gli abbonamenti dei telefoni,
// ogni minuto legge da ESPN il tabellone delle sole competizioni con partite seguite in corso,
// confronta con il minuto prima e manda gol, espulsioni, fine tempo/quarto/set/game e fine partita.
import { newVapidKeys, sendPush } from "./webpush.js";
import { judge } from "./judge.js";
import { liveChance } from "./risk.js";
import { lineupNote } from "./lineup.js";

const ESPN = "https://site.api.espn.com/apis/site/v2/sports";
const MAX_BOARDS = 30;              // tabelloni letti al massimo per minuto
const MAX_SUBS = 200;

export const DEFAULT_PREFS = {
  soccer: { on: true, mode: "mine", start: false, goal: true, red: true, yellow: true, corner: false, ht: true, second: true, end: true },
  nba: { on: true, mode: "mine", start: false, quarter: true, qstart: false, end: true },
  tennis: { on: true, mode: "mine", start: false, game: false, set: true, setstart: false, end: true },
  f1: { on: true, mode: "mine", start: true, quali: true, end: true },
  general: { slips: true, lineup: true, gap: true, daily: false, risk: false, riskp: 0.3, matchday: true, move: true, week: true, health: true },
};
const gen = s => ({ ...DEFAULT_PREFS.general, ...(s.prefs?.general || {}) });

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
const num = v => { const n = parseInt(v, 10); return isNaN(n) ? 0 : n; };
const norm = s => String(s || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
/* partita di una squadra seguita (per nome): le squadre femminili hanno lo stesso nome ma sono un'altra squadra
   (es. Inter e Inter femminile), quindi le competizioni femminili non contano (come WOMEN_LEAGUES in teams.js) */
const WOMEN_LEAGUES = new Set(["champions-femminile"]);
const teamGame = (teams, e) => !WOMEN_LEAGUES.has(e.league) && (teams.has(norm(e.home)) || teams.has(norm(e.away)));
async function hashId(s) {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
  return [...d.slice(0, 12)].map(x => x.toString(16).padStart(2, "0")).join("");
}

/* ------------------------------------------------------------------ istantanee da ESPN */
/* «post» solo per partite concluse davvero: sospesa (completed false o STATUS_SUSPENDED) = ancora in corso,
   rinviata/annullata/abbandonata = nessun esito (come espnState in public/live.js) */
function espnState(ty) {
  const st = ty?.state || "pre", nm = String(ty?.name || "");
  if (/POSTPON|CANCEL|ABANDON/.test(nm)) return "pre";
  if (/SUSPEND|DELAY|INTERRUPT/.test(nm)) return st === "pre" ? "pre" : "in";
  if (st === "post" && ty.completed === false) return "in";
  return st;
}

function teamSnap(ev) {
  const c = (ev.competitions || [])[0] || {};
  const st = c.status || ev.status || {}, ty = st.type || {};
  const side = {};
  for (const x of c.competitors || []) side[x.homeAway] = x;
  if (!side.home || !side.away) return null;
  const tn = x => x.team?.shortDisplayName || x.team?.displayName || "";
  const ids = { [side.home.team?.id]: "h", [side.away.team?.id]: "a" };
  const det = c.details || [];
  const goals = det.filter(d => d.scoringPlay).map(d => ({ m: d.clock?.displayValue || "", s: ids[d.team?.id] || "", who: d.athletesInvolved?.[0]?.displayName || d.athletesInvolved?.[0]?.shortName || "", og: !!d.ownGoal, pen: !!d.penaltyKick }));
  const reds = det.filter(d => d.redCard).map(d => ({ m: d.clock?.displayValue || "", s: ids[d.team?.id] || "", who: d.athletesInvolved?.[0]?.displayName || "" }));
  const yellows = det.filter(d => d.yellowCard && !d.redCard).map(d => ({ m: d.clock?.displayValue || "", s: ids[d.team?.id] || "", who: d.athletesInvolved?.[0]?.displayName || "" }));
  const stat = (x, name) => { const v = (x.statistics || []).find(s => s.name === name); return v ? num(v.displayValue ?? v.value) : null; };
  const ch = stat(side.home, "wonCorners"), ca = stat(side.away, "wonCorners");
  const pair = n => { const x = stat(side.home, n), y = stat(side.away, n); return x == null || y == null ? null : [x, y]; };
  const stats = Object.fromEntries(["wonCorners", "totalShots", "shotsOnTarget"].map(n => [n, pair(n)]).filter(([, v]) => v));
  return {
    st: espnState(ty), nm: ty.name || "", p: st.period || 0, det: ty.shortDetail || "",
    min: parseInt(String(st.displayClock || "").replace(/[^0-9].*$/, ""), 10) || 0,
    h: num(side.home.score), a: num(side.away.score), hn: tn(side.home), an: tn(side.away),
    ls: [side.home, side.away].map(x => (x.linescores || []).map(l => num(l.value))), goals, reds, yellows,
    corners: ch == null || ca == null ? null : [ch, ca], stats,
  };
}

function tennisSnap(c) {
  const ps = [...(c.competitors || [])].sort((a, b) => (a.order || 0) - (b.order || 0));
  if (ps.length !== 2) return null;
  const ty = c.status?.type || {};
  const sets = ps.map(p => (p.linescores || []).map(x => num(x.value)));
  return {
    st: espnState(ty), nm: ty.name || "", det: ty.shortDetail || "",
    hn: ps[0].athlete?.displayName || ps[0].athlete?.shortName || "", an: ps[1].athlete?.displayName || ps[1].athlete?.shortName || "",
    sets, w: ps[0].winner ? 0 : ps[1].winner ? 1 : null,
    gt: sets[0].reduce((x, y) => x + y, 0) + (sets[1] || []).reduce((x, y) => x + y, 0),
  };
}

function snapsFromBoard(sport, board, wanted) {
  const out = {};
  for (const ev of board.events || []) {
    if (sport === "tennis") {
      for (const g of ev.groupings || []) for (const c of g.competitions || [])
        if (wanted.has(String(c.id))) { const s = tennisSnap(c); if (s) out[String(c.id)] = { ...s, comp: ev.name || "" }; }
    } else if (wanted.has(String(ev.id))) {
      const s = teamSnap(ev);
      if (s) out[String(ev.id)] = s;
    }
  }
  return out;
}

/* ------------------------------------------------------------------ cosa è cambiato rispetto al minuto prima */
const last = n => String(n || "").split(" ").slice(-1)[0];
const setsTxt = (s, upto = s.sets[0].length) => s.sets[0].slice(0, upto).map((g, i) => `${g}-${s.sets[1][i] ?? 0}`).join(" ");
const qName = (q, sport) => sport === "nba" ? (q <= 4 ? `${q}° quarto` : `${q - 4}° supplementare`) : `${q}° tempo`;

export function diff(sport, prev, cur, ev) {
  const out = [];         // [tipo, titolo, testo]
  if (!prev || !cur) return out;
  const score = `${cur.hn} ${cur.h}-${cur.a} ${cur.an}`;
  const where = ev.league_name ? ` · ${ev.league_name}` : "";
  if (prev.st === "pre" && cur.st === "in") out.push(["start", sport === "tennis" ? `Si comincia: ${last(cur.hn)} – ${last(cur.an)}` : `Si comincia: ${cur.hn} – ${cur.an}`, `In corso adesso${where}`]);
  if (sport === "soccer") {
    const g0 = prev.h + prev.a, g1 = cur.h + cur.a;
    if (g1 > g0) {
      const news = cur.goals.slice(prev.goals?.length || 0);
      const gs = news.length ? news : [{}];
      // come cambia il pronostico dopo il gol (stessa stima della giocata a rischio, dal punteggio e dal tempo che resta)
      let now = "";
      try {
        const ch = ["1", "X", "2"].map(l => liveChance(l, ev, cur));
        if (ch.every(x => x != null)) now = ` · ora 1 ${Math.round(ch[0] * 100)}% X ${Math.round(ch[1] * 100)}% 2 ${Math.round(ch[2] * 100)}%`;
      } catch { now = ""; }
      for (const g of gs.slice(0, 3)) {
        const team = g.s === "h" ? cur.hn : g.s === "a" ? cur.an : "";
        const who = g.who ? `${g.who}${g.og ? " (autogol)" : g.pen ? " (rigore)" : ""}` : "";
        out.push(["goal", `⚽ Gol${team ? ` ${team}` : ""}! ${score}`, [who, g.m].filter(Boolean).join(" · ") + now + where]);
      }
    } else if (g1 < g0 && cur.st === "in") out.push(["goal", `Gol annullato: ${score}`, `Il punteggio è stato corretto${where}`]);
    for (const r of (cur.reds || []).slice(prev.reds?.length || 0)) {
      const team = r.s === "h" ? cur.hn : r.s === "a" ? cur.an : "";
      out.push(["red", `🟥 Espulsione${team ? ` (${team})` : ""}`, [r.who, r.m, score].filter(Boolean).join(" · ")]);
    }
    // l'intervallo: il tabellone ESPN a volte lo segna con minuti di ritardo, il commento della partita no (cur.htFlag)
    for (const y of (cur.yellows || []).slice(prev.yellows?.length || 0)) {
      const team = y.s === "h" ? cur.hn : y.s === "a" ? cur.an : "";
      out.push(["yellow", `🟨 Ammonizione${team ? ` (${team})` : ""}`, [y.who, y.m, score].filter(Boolean).join(" · ")]);
    }
    if (cur.corners && prev.corners) {
      for (const [k, nm] of [[0, cur.hn], [1, cur.an]]) if (cur.corners[k] > prev.corners[k])
        out.push(["corner", `⛳ Calcio d'angolo ${nm}`, `Angoli ${cur.corners[0]}-${cur.corners[1]} · ${score}`]);
    }
    if (cur.p >= 2 && (prev.p || 0) <= 1 && prev.st === "in" && cur.st === "in" && !/HALFTIME/.test(cur.nm))
      out.push(["second", `Inizia il secondo tempo: ${score}`, `Si riparte${where}`]);
    if ((cur.nm === "STATUS_HALFTIME" || cur.htFlag) && !prev.htDone && prev.nm !== "STATUS_HALFTIME" && (prev.p || 1) <= 1)
      out.push(["ht", `Fine primo tempo: ${score}`, `Intervallo${where}`]);
  }
  if (sport === "nba") {
    const endish = /END_PERIOD|HALFTIME/.test(cur.nm);
    const done = cur.st === "post" ? cur.p - 1 : endish ? cur.p : cur.p - 1;
    for (let q = (prev.qn ?? Math.max(0, (/END_PERIOD|HALFTIME/.test(prev.nm) ? prev.p : prev.p - 1))) + 1; q <= done; q++) {
      const hq = cur.ls[0].slice(0, q).reduce((x, y) => x + y, 0), aq = cur.ls[1].slice(0, q).reduce((x, y) => x + y, 0);
      out.push(["quarter", `Fine ${qName(q, "nba")}: ${cur.hn} ${hq}-${aq} ${cur.an}`, `Parziale del quarto ${cur.ls[0][q - 1] ?? "–"}-${cur.ls[1][q - 1] ?? "–"}${where}`]);
    }
    // inizio di un quarto (dal 2° in poi): era fermo a fine periodo, ora si gioca
    if (cur.st === "in" && prev.st === "in" && cur.p >= 2 && !/END_PERIOD|HALFTIME/.test(cur.nm) && (cur.p > prev.p || /END_PERIOD|HALFTIME/.test(prev.nm)))
      out.push(["qstart", `Inizia il ${qName(cur.p, "nba")}: ${score}`, `Si riparte${where}`]);
  }
  if (sport === "tennis") {
    const n = cur.sets[0].length, doneNow = cur.st === "post" ? n : Math.max(0, n - 1);
    const pn = prev.sets?.[0]?.length || 0, donePrev = prev.st === "post" ? pn : Math.max(0, pn - 1);
    let setEnded = false;
    for (let k = donePrev + 1; k <= doneNow && !(cur.st === "post" && k === n); k++) {
      const a = cur.sets[0][k - 1], b = cur.sets[1][k - 1];
      out.push(["set", `Set a ${last(a > b ? cur.hn : cur.an)} ${Math.max(a, b)}-${Math.min(a, b)}`, `${last(cur.hn)} – ${last(cur.an)}: ${setsTxt(cur, k)}${cur.comp ? ` · ${cur.comp}` : ""}`]);
      setEnded = true;
    }
    if (cur.st === "in" && prev.st === "in" && n > pn && n >= 2)
      out.push(["setstart", `Inizia il ${n}° set: ${last(cur.hn)} – ${last(cur.an)}`, `${setsTxt(cur, n - 1)}${cur.comp ? ` · ${cur.comp}` : ""}`]);
    if (!setEnded && cur.st === "in" && cur.gt > (prev.gt || 0) && prev.st === "in") {
      out.push(["game", `${last(cur.hn)} – ${last(cur.an)}: ${setsTxt(cur)}`, `Game concluso${cur.comp ? ` · ${cur.comp}` : ""}`]);
    }
  }
  if ((cur.st === "post" || cur.ftFlag) && prev.st !== "post" && !prev.ftDone) {
    if (sport === "tennis") {
      const w = cur.w ?? 0;
      out.push(["end", `${last(w === 0 ? cur.hn : cur.an)} batte ${last(w === 0 ? cur.an : cur.hn)}`, `${setsTxt(cur)}${/RET/i.test(cur.nm + cur.det) ? " (ritiro)" : ""}${cur.comp ? ` · ${cur.comp}` : ""}`]);
    } else {
      out.push(["end", `Finita: ${score}`, `${/OT|AET|PEN/i.test(cur.det) ? `${cur.det} · ` : ""}Tocca per il confronto con il pronostico${where}`]);
    }
  }
  return out;
}

/* ------------------------------------------------------------------ cronaca del tennis, game per game
   (ESPN dà solo i game di ogni set: confrontando ogni minuto si ricostruisce chi ha vinto ogni game) */
export function tennisLogStep(log, prev, cur, now) {
  const add = x => log.push({ ...x, t: now });
  const n = cur.sets[0].length;
  if (!prev) {       // prima volta: i game già giocati restano un blocco unico
    for (let k = 0; k < n; k++) {
      const g = [cur.sets[0][k] ?? 0, cur.sets[1]?.[k] ?? 0];
      if (g[0] + g[1] > 0) add({ k, g, pre: true });
    }
    return log;
  }
  for (let k = 0; k < n; k++) {
    const a0 = prev.sets?.[0]?.[k] ?? 0, b0 = prev.sets?.[1]?.[k] ?? 0, a1 = cur.sets[0][k] ?? 0, b1 = cur.sets[1]?.[k] ?? 0;
    const da = a1 - a0, db = b1 - b0;
    if (da < 0 || db < 0) { add({ k, g: [a1, b1], fix: true }); continue; }     // punteggio corretto da ESPN
    if (da + db === 0) continue;
    if (da && db) { add({ k, g: [a1, b1], w: null, n: da + db }); continue; }   // più game in un minuto, ordine ignoto
    for (let i = 1; i <= da + db; i++) add({ k, g: da ? [a0 + i, b1] : [a1, b0 + i], w: da ? 0 : 1 });
  }
  return log.slice(-150);
}

/* ------------------------------------------------------------------ Durable Object */
export class Push {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.store = ctx.storage;
  }

  async keys() {
    let k = await this.store.get("vapid");
    if (!k) { k = await newVapidKeys(); await this.store.put("vapid", k); }
    return k;
  }

  async fetch(request) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/^\/api\/push\/?/, "");
    try {
      if (url.pathname.startsWith("/api/live/")) {
        const id = decodeURIComponent(url.pathname.slice("/api/live/".length));
        const [log, st] = await Promise.all([this.store.get("log:" + id), this.store.get("st:" + id)]);
        return json({ log: log || [], sets: st?.sets || null, st: st?.st || null, t: st?.t || null });
      }
      if (path === "key") return json({ key: (await this.keys()).publicKey });
      if (path === "status") return json(await this.store.get("status") || {});
      if (path === "tick" && request.method === "POST") return json(await this.tick(await request.json()));
      if (path === "daily" && request.method === "POST") return json(await this.daily(await request.json()));
      if (path === "matchday" && request.method === "POST") return json(await this.matchday(await request.json()));
      if (path === "week" && request.method === "POST") return json(await this.week(await request.json()));
      if (path === "health" && request.method === "POST") return json(await this.health(await request.json()));
      if (request.method !== "POST") return json({ error: "metodo" }, 405);
      const body = JSON.parse((await request.text()).slice(0, 100000) || "{}");
      if (!body.sub?.endpoint || !(/^https:\/\//.test(body.sub.endpoint) || this.env.ALLOW_HTTP)) return json({ error: "abbonamento non valido" }, 400);
      const id = "sub:" + await hashId(body.sub.endpoint);
      if (path === "sub") {
        const subs = await this.store.list({ prefix: "sub:" });
        if (!subs.has(id) && subs.size >= MAX_SUBS) return json({ error: "troppi abbonamenti" }, 429);
        const mine = body.mine || {};
        await this.store.put(id, {
          sub: { endpoint: body.sub.endpoint, keys: body.sub.keys },
          prefs: body.prefs || DEFAULT_PREFS,
          mine: { events: (mine.events || []).slice(0, 600).map(String), teams: (mine.teams || []).slice(0, 100).map(norm).filter(Boolean),
            slips: (mine.slips || []).slice(0, 30).map(sl => ({ id: String(sl.id), name: String(sl.name || "Schedina").slice(0, 40), odds: sl.odds ?? null,
              legs: (sl.legs || []).slice(0, 20).map(l => ({ event: String(l.event), label: String(l.label).slice(0, 80) })) })) },
          origin: url.origin, updated: Date.now(),
        });
        await this.store.put("origin", url.origin);
        return json({ ok: true });
      }
      if (path === "unsub") { await this.store.delete(id); return json({ ok: true }); }
      if (path === "test") {
        const s = await this.store.get(id);
        if (!s) return json({ error: "non iscritto" }, 404);
        const code = await sendPush(s.sub, { title: "Notifiche attive ✓", body: "Riceverai qui gli avvisi delle partite che hai scelto.", tag: "prova", url: "#/tu" }, await this.keys(), s.origin);
        return json({ ok: code < 300, code });
      }
      return json({ error: "sconosciuto" }, 404);
    } catch (e) {
      return json({ error: String(e?.message || e) }, 500);
    }
  }

  /* avvisi prima della partita: formazioni ufficiali e modello lontano dalle quote (solo partite seguite) */
  async extras(subs, events, live, followers, outbox, now, status) {
    const base = this.env.ESPN_BASE || ESPN;
    const subMap = new Map(subs);
    const soon = live.filter(e => followers.has(e.id) && Date.parse(e.date) > now - 10 * 60e3);
    for (const e of soon) {
      const fol = (followers.get(e.id) || []).map(k => [k, subMap.get(k)]);
      // il modello contro le quote: una volta per partita, se su un esito c'è una distanza di almeno 12 punti
      if (e.book && e.main && !(await this.store.get("gap:" + e.id))) {
        const gaps = e.main.map((p, i) => p - (e.book[i] ?? p));
        const i = gaps.reduce((b, g, k) => Math.abs(g) > Math.abs(gaps[b]) ? k : b, 0);
        if (Math.abs(gaps[i]) >= 0.12) {
          const lab = e.main.length === 3 ? [`vittoria ${e.home}`, "il pareggio", `vittoria ${e.away}`][i] : `vittoria ${[e.home, e.away][i]}`;
          for (const [key, s] of fol) if (gen(s).gap) outbox.push({ key, s, payload: { title: `📊 Modello e quote non sono d'accordo`, body: `${e.home} – ${e.away}: ${lab} al ${Math.round(e.main[i] * 100)}% per il modello, ${Math.round(e.book[i] * 100)}% per i bookmaker`, tag: `${e.id}-gap`, url: `#/e/${e.id}` } });
          await this.store.put("gap:" + e.id, now);
        }
      }
      // quote in movimento (dalla prima quota vista): avviso da 8 punti, di nuovo solo se si muovono di altri 5
      if (e.move && Date.parse(e.date) > now && Math.abs(e.move.to - e.move.from) >= 0.08) {
        const last = await this.store.get("mv:" + e.id);
        if (last == null || Math.abs(e.move.to - last) >= 0.05) {
          const i = e.move.i, lab = e.main?.length === 3 ? [`vittoria ${e.home}`, "il pareggio", `vittoria ${e.away}`][i] : `vittoria ${[e.home, e.away][i]}`;
          const up = e.move.to > e.move.from;
          for (const [key, s] of fol) if (gen(s).move) outbox.push({ key, s, payload: { title: `${up ? "📈" : "📉"} Quote in movimento`,
            body: `${e.home} – ${e.away}: ${lab} passa dal ${Math.round(e.move.from * 100)}% al ${Math.round(e.move.to * 100)}% per i bookmaker. Di solito vuol dire una notizia (infortuni, formazioni).`, tag: `${e.id}-move`, url: `#/e/${e.id}` } });
          await this.store.put("mv:" + e.id, e.move.to);
        }
      }
      // formazioni ufficiali (calcio): da 75 minuti prima, ogni 3 minuti finché escono
      if (e.sport === "soccer" && Date.parse(e.date) - now <= 75 * 60e3 && Date.parse(e.date) - now > -10 * 60e3 && new Date(now).getUTCMinutes() % 3 === 0 && !(await this.store.get("lu:" + e.id))) {
        try {
          const r = await fetch(`${base}/${e.espn}/summary?event=${e.id.split("-").pop()}`, { cf: { cacheTtl: 0 } });
          const s = r.ok ? await r.json() : {};
          const starters = (s.rosters || []).map(t => (t.roster || []).filter(p => p.starter).length);
          if (starters.length === 2 && starters.every(n => n >= 11)) {
            await this.store.put("lu:" + e.id, now);
            // chi manca e quanto cambia il pronostico (file della partita dal sito)
            let note = null;
            try {
              const fr = this.env.ASSETS ? await this.env.ASSETS.fetch(new Request(`https://assets.local/data/events/${encodeURIComponent(e.id)}.json`)) : null;
              if (fr?.ok) note = lineupNote(await fr.json(), s);
            } catch { note = null; }
            for (const [key, sub] of fol) if (gen(sub).lineup) outbox.push({ key, s: sub, payload: { title: `📋 Formazioni ufficiali: ${e.home} – ${e.away}`, body: note || "Nessun titolare importante fuori. Tocca per vedere le formazioni e le percentuali aggiornate", tag: `${e.id}-lineup`, url: `#/e/${e.id}` } });
          }
        } catch (err) { status.errors.push(`formazioni: ${err.message || err}`); }
      }
    }
  }

  /* esito delle schedine salvate: appena una giocata è persa, oppure quando sono finite tutte */
  /* giocata a rischio: durante la partita la probabilità di una giocata di una schedina salvata scende sotto la soglia scelta */
  async slipRisk(subs, events, snaps, outbox) {
    const byId = new Map(events.map(e => [e.id, e]));
    for (const [key, s] of subs) {
      const g = gen(s);
      if (!g.risk) continue;
      const thr = Math.min(0.6, Math.max(0.1, Number(g.riskp) || 0.3));
      for (const sl of s.mine?.slips || []) for (const l of sl.legs) {
        const e = byId.get(l.event), snap = snaps[l.event];
        if (!e || !snap || snap.st !== "in") continue;
        const p = liveChance(l.label, e, snap);
        if (p == null || p >= thr || p <= 0.001) continue;      // già persa: ci pensa l'avviso di fine schedina
        const k = `rk:${key.slice(4)}:${sl.id}:${l.event}:${l.label}`.slice(0, 500);
        if (await this.store.get(k)) continue;
        await this.store.put(k, { t: Date.now() });
        const when = e.sport === "soccer" ? `${snap.min}'` : snap.det || "";
        outbox.push({ key, s, payload: { title: `⚠️ ${sl.name}: giocata a rischio`, body: `"${l.label}" ora è al ${Math.round(p * 100)}% · ${snap.hn} ${snap.h}-${snap.a} ${snap.an}${when ? `, ${when}` : ""}`,
          tag: `risk-${sl.id}-${l.event}`, url: `#/e/${l.event}` } });
      }
    }
  }

  async slipResults(subs, events, snaps, outbox, now) {
    const byId = new Map(events.map(e => [e.id, e]));
    for (const [key, s] of subs) {
      if (!gen(s).slips) continue;
      for (const sl of s.mine?.slips || []) {
        const sentKey = `sd:${key.slice(4)}:${sl.id}`;
        if (await this.store.get(sentKey)) continue;
        const res = await Promise.all(sl.legs.map(async l => {
          const e = byId.get(l.event);
          if (!e) return { l, r: "gone" };
          let f = e.final && typeof e.final === "object" ? e.final : null;
          const snap = snaps[l.event] || (!f ? await this.store.get("st:" + l.event) : null);
          if (!f && snap?.st === "post") f = e.sport === "tennis" ? { h: (snap.sets?.[0] || []).filter((g, i) => g > (snap.sets[1]?.[i] ?? 0)).length, a: (snap.sets?.[1] || []).filter((g, i) => g > (snap.sets[0]?.[i] ?? 0)).length, w: snap.w, games: snap.gt }
            : (e.sport === "soccer" && snap.ls?.[0]?.length > 2 && snap.ls?.[1]?.length > 2)      // calcio, supplementari: le giocate valgono sui 90'
              ? { h: snap.ls[0][0] + snap.ls[0][1], a: snap.ls[1][0] + snap.ls[1][1], periods: [[snap.ls[0][0]], [snap.ls[1][0]]], stats: snap.stats }
              : { h: snap.h, a: snap.a, periods: snap.ls?.[0]?.length ? [[snap.ls[0][0]], [snap.ls[1][0]]] : null, stats: snap.stats };
          if (!f) return { l, r: "open" };
          return { l, e, r: judge(l.label, f, e) ?? "unknown" };
        }));
        const lost = res.find(x => x.r === "lose");
        const open = res.some(x => x.r === "open");
        let payload = null;
        if (lost) payload = { title: `✗ ${sl.name}: persa`, body: `Non è uscita "${lost.l.label}" (${lost.e.home} – ${lost.e.away})`, tag: `slip-${sl.id}`, url: "#/tu" };
        else if (!open && res.length) {
          const won = res.filter(x => x.r === "win").length, unk = res.filter(x => x.r === "unknown" || x.r === "gone").length, rb = res.filter(x => x.r === "void").length;
          payload = unk ? { title: `${sl.name}: partite finite`, body: `${won} giocate prese, ${unk} da controllare nell'app`, tag: `slip-${sl.id}`, url: "#/tu" }
            : { title: rb && !won ? `↺ ${sl.name}: rimborsata` : `✓ ${sl.name}: vinta!`, body: rb ? `${won} ${won === 1 ? "giocata presa" : "giocate prese"}, ${rb} rimborsata${rb > 1 ? "e" : ""} (quota 1)` : `${won === 1 ? "La giocata è uscita" : `Tutte le ${won} giocate sono uscite`}${sl.odds ? ` · quota ${String(sl.odds).replace(".", ",")}` : ""}`, tag: `slip-${sl.id}`, url: "#/tu" };
        }
        if (payload) { outbox.push({ key, s, payload }); await this.store.put(sentKey, now); }
      }
    }
  }

  /* le migliori del giorno, alle 9 (chiamato dal timer con le giocate di migliori.json) */
  async daily({ items = [], day }) {
    if (!items.length || (await this.store.get("daily")) === day) return { sent: 0 };
    await this.store.put("daily", day);
    const subs = [...(await this.store.list({ prefix: "sub:" })).entries()].filter(([, s]) => gen(s).daily);
    const body = items.slice(0, 3).map(x => `${x.label} ${Math.round(x.p * 100)}%${x.q ? ` a ${x.q.toFixed(2).replace(".", ",")}` : ""} (${x.match})`).join(" · ");
    const outbox = subs.map(([key, s]) => ({ key, s, payload: { title: "⚖️ Le equilibrate di oggi", body, tag: `daily-${day}`, url: "#/migliori" } }));
    return this.finish(outbox, await this.keys(), { sent: 0, errors: [] }, Date.now(), Date.now(), false);
  }

  /* avviso «l'app ha un problema»: al massimo una volta al giorno per lo stesso problema (preferenza general.health) */
  async health({ problems = [], day }) {
    const sig = `${day}|${problems.map(p => p.replace(/\d+/g, "")).join("|")}`;
    if (!problems.length || (await this.store.get("health")) === sig) return { sent: 0 };
    await this.store.put("health", sig);
    const body = problems.join("; ") + ". Dettagli in Info → Aggiornamenti.";
    const subs = [...(await this.store.list({ prefix: "sub:" })).entries()].filter(([, s]) => gen(s).health);
    const outbox = subs.map(([key, s]) => ({ key, s, payload: { title: "⚠️ Pronostici: c'è un problema con i dati", body, tag: `health-${day}`, url: "#/info/dati" } }));
    return this.finish(outbox, await this.keys(), { sent: 0, errors: [] }, Date.now(), Date.now(), false);
  }

  /* domenica sera (21 ora italiana): com'è andata la settimana del modello, con il link a «La tua settimana» in Tu */
  async week({ stats, day }) {
    if (!stats?.n || (await this.store.get("week")) === day) return { sent: 0 };
    await this.store.put("week", day);
    const p = x => Math.round(x * 100) + "%";
    const body = `Il modello ha preso il risultato più probabile in ${stats.hit} partite su ${stats.n} (${p(stats.hit / stats.n)})`
      + (stats.sn ? `; giocate da almeno il 70%: ${stats.sh} su ${stats.sn}` : "") + ". Tocca per la tua settimana.";
    const subs = [...(await this.store.list({ prefix: "sub:" })).entries()].filter(([, s]) => gen(s).week);
    const outbox = subs.map(([key, s]) => ({ key, s, payload: { title: "📊 La settimana", body, tag: `week-${day}`, url: "#/tu" } }));
    return this.finish(outbox, await this.keys(), { sent: 0, errors: [] }, Date.now(), Date.now(), false);
  }

  /* giorno della partita (8:30 ora italiana): promemoria con orario e pronostico per le squadre seguite */
  async matchday({ events = [], day }) {
    if (!events.length || (await this.store.get("matchday")) === day) return { sent: 0 };
    await this.store.put("matchday", day);
    const hhmm = d => new Date(d).toLocaleTimeString("it-IT", { timeZone: "Europe/Rome", hour: "2-digit", minute: "2-digit" });
    const sign = e => {
      if (!e.main?.length) return "";
      const i = e.main.indexOf(Math.max(...e.main)), lab = e.main.length === 3 ? ["1", "X", "2"][i] : i ? e.away : e.home;
      return ` · ${lab} ${Math.round(e.main[i] * 100)}%`;
    };
    const outbox = [];
    for (const [key, s] of (await this.store.list({ prefix: "sub:" })).entries()) {
      if (!gen(s).matchday) continue;
      const teams = new Set(s.mine?.teams || []);
      if (!teams.size) continue;
      const mine = events.filter(e => teamGame(teams, e)).sort((a, b) => a.date.localeCompare(b.date));
      if (!mine.length) continue;
      const body = mine.slice(0, 3).map(e => `${e.home} – ${e.away} alle ${hhmm(e.date)}${sign(e)}`).join("\n");
      outbox.push({ key, s, payload: { title: mine.length === 1 ? "📅 Oggi gioca la tua squadra" : `📅 Oggi giocano ${mine.length} delle tue squadre`, body,
        tag: `matchday-${day}`, url: mine.length === 1 ? `#/e/${encodeURIComponent(mine[0].id)}` : "#/calendario" } });
    }
    return this.finish(outbox, await this.keys(), { sent: 0, errors: [] }, Date.now(), Date.now(), false);
  }

  /* commento della partita (summary ESPN): "First Half ends" / "Match ends" arrivano subito */
  async periodEnds(e, base) {
    const r = await fetch(`${base}/${e.espn}/summary?event=${e.id.split("-").pop()}`, { cf: { cacheTtl: 0 } });
    if (!r.ok) return {};
    const s = await r.json();
    const ke = (s.keyEvents || []).map(k => String(k.type?.type || ""));
    const txt = (s.commentary || []).slice(-6).map(c => String(c.text || "")).join(" | ");
    return { ht: ke.includes("halftime") || /First Half ends/i.test(txt), ft: ke.some(t => /full-time|end-regular-time|match-end/.test(t)) || /Match ends/i.test(txt) };
  }

  /* Formula 1: partenza della gara, pole e ordine d'arrivo (tabellone racing/f1 di ESPN, una "competition" per sessione).
     Letto solo se qualcuno segue un GP con una sessione in corso. */
  async f1Step(subs, events, outbox, now, status) {
    const inWin = s => { const t = Date.parse(s.date); return now > t - 5 * 60e3 && now < t + 3 * 3600e3; };
    const evs = events.filter(e => e.sport === "f1" && !e.final && (e.f1?.sessions || []).some(s => ["Q", "Sprint", "Race"].includes(s.k) && inWin(s)));
    if (!evs.length) return;
    const fol = new Map();
    for (const [key, s] of subs) {
      const p = { ...DEFAULT_PREFS.f1, ...(s.prefs?.f1 || {}) };
      if (!p.on) continue;
      const mine = new Set(s.mine?.events || []);
      for (const e of evs) if (p.mode === "all" || mine.has(e.id)) { if (!fol.has(e.id)) fol.set(e.id, []); fol.get(e.id).push([key, s, p]); }
    }
    if (!fol.size) return;
    const base = this.env.ESPN_BASE || ESPN;
    const r = await fetch(`${base}/racing/f1/scoreboard`, { cf: { cacheTtl: 0 } });
    status.boards++;
    if (!r.ok) throw new Error(`tabellone ${r.status}`);
    const comps = ((await r.json()).events || []).flatMap(ev => ev.competitions || []);
    for (const e of evs) {
      for (const s of e.f1.sessions) {
        if (!["Q", "Sprint", "Race"].includes(s.k) || !inWin(s) || !fol.has(e.id)) continue;
        const t = Date.parse(s.date);
        const c = comps.filter(c => Math.abs(Date.parse(c.date || c.startDate) - t) < 90 * 60e3)
          .sort((a, b) => Math.abs(Date.parse(a.date || a.startDate) - t) - Math.abs(Date.parse(b.date || b.startDate) - t))[0];
        if (!c) continue;
        const st = c.status?.type ? espnState(c.status.type) : null, k = `st:${e.id}:${s.k}`, prev = await this.store.get(k);
        if (!st || prev?.st === st) continue;
        await this.store.put(k, { st, t: now });
        const order = (c.competitors || []).map((x, i) => ({ o: x.order ?? x.position ?? i + 1, n: last(x.athlete?.displayName || x.athlete?.shortName || "") }))
          .sort((a, b) => a.o - b.o).map(x => x.n).filter(Boolean);
        let type = null, title = "", body = "";
        const nm = s.k === "Q" ? "qualifica" : s.k === "Sprint" ? "Sprint" : "gara";
        if (st === "in" && s.k !== "Q" && now - t < 20 * 60e3) { type = "start"; title = `🏁 ${e.home}: si parte`; body = `È iniziata la ${nm}`; }
        if (st === "post" && order.length && now - t < 4 * 3600e3) {
          if (s.k === "Q") { type = "quali"; title = `⏱️ ${e.home}: pole per ${order[0]}`; body = order[1] ? `In prima fila con ${order[1]}` : "Qualifica finita"; }
          else { type = "end"; title = `🏆 ${e.home}: vince ${order[0]}${s.k === "Sprint" ? " la Sprint" : ""}`; body = `Podio: ${order.slice(0, 3).map((n, i) => `${i + 1}. ${n}`).join(", ")}`; }
        }
        if (!type) continue;
        for (const [key, sub, p] of fol.get(e.id)) if (p[type]) outbox.push({ key, s: sub, payload: { title, body, tag: `${e.id}-${s.k}-${type}`, url: `#/e/${e.id}` } });
      }
    }
  }

  /* chiamato ogni minuto dal timer, con l'elenco delle partite (index.json del sito) */
  async tick({ events = [] }) {
    const t0 = Date.now();
    const status = { tick: new Date().toISOString(), subs: 0, watched: 0, boards: 0, sent: 0, errors: [] };
    const subs = [...(await this.store.list({ prefix: "sub:" })).entries()];
    status.subs = subs.length;
    const now = Date.now();
    // partite in finestra: da 5 minuti prima del via fino a 4 ore dopo (10 nel tennis, gli orari sono indicativi)
    const live = events.filter(e => e.espn && !e.final && (() => {
      const t = Date.parse(e.date);
      return t <= now + (e.sport === "soccer" ? 80 : 5) * 60e3 && t >= now - (e.sport === "tennis" ? 10 : 4) * 3600e3;
    })());
    // chi segue cosa
    const followers = new Map();       // id partita -> [chiave abbonamento]
    for (const [key, s] of subs) {
      const mine = new Set(s.mine?.events || []), teams = new Set(s.mine?.teams || []);
      for (const e of live) {
        const p = (s.prefs || DEFAULT_PREFS)[e.sport];
        if (!p?.on) continue;
        if (p.mode === "all" || mine.has(e.id) || teamGame(teams, e)) {
          if (!followers.has(e.id)) followers.set(e.id, []);
          followers.get(e.id).push(key);
        }
      }
    }
    // partite delle schedine salvate: si leggono per sapere l'esito (gli avvisi di gol ecc. solo se seguite)
    const slipPoll = new Set();
    for (const [, s] of subs) if (gen(s).slips || gen(s).risk) for (const sl of s.mine?.slips || []) for (const l of sl.legs) slipPoll.add(l.event);
    // il tennis si segue sempre (per la cronaca game per game); il resto solo se qualcuno lo segue
    const watched = live.filter(e => (followers.has(e.id) || slipPoll.has(e.id) || e.sport === "tennis") && (e.sport === "soccer" ? Date.parse(e.date) <= now + 5 * 60e3 || followers.has(e.id) : true));
    status.watched = watched.length;
    const outbox = [];
    const subMap = new Map(subs);
    const keys = await this.keys();
    await this.extras(subs, events, live, followers, outbox, now, status);
    await this.f1Step(subs, events, outbox, now, status).catch(err => status.errors.push(`f1: ${err?.message || err}`));
    if (!watched.length) { await this.slipResults(subs, events, {}, outbox, now); return this.finish(outbox, keys, status, now, t0); }
    // un tabellone per competizione
    const groups = new Map();
    for (const e of watched) {
      if (!groups.has(e.espn)) groups.set(e.espn, []);
      groups.get(e.espn).push(e);
    }
    const paths = [...groups.keys()].slice(0, MAX_BOARDS);
    status.boards = paths.length;
    const base = this.env.ESPN_BASE || ESPN;
    // calcio e NBA: il tabellone del giorno ESPN (ora di New York) di ogni partita, senza "dates" le partite
    // del mattino italiano (Giappone, Australia) finivano nel giorno dopo
    const nyDay = iso => new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(iso)).replaceAll("-", "");
    const getBoard = url => fetch(url, { cf: { cacheTtl: 0 } }).then(r => r.ok ? r.json() : Promise.reject(new Error(`${url.split("/sports/").pop()}: ${r.status}`)));
    const boards = await Promise.all(paths.map(async p => {
      try {
        const evs = groups.get(p);
        if (evs[0].sport === "tennis") return await getBoard(`${base}/${p}/scoreboard`);
        const days = [...new Set(evs.map(e => nyDay(e.date)))];
        const js = await Promise.all(days.map(d => getBoard(`${base}/${p}/scoreboard?dates=${d}`)));
        const byId = new Map();
        for (const j of js) for (const ev of j.events || []) byId.set(String(ev.id), ev);
        return { ...js[0], events: [...byId.values()] };
      } catch (err) { status.errors.push(String(err.message || err)); return null; }
    }));
    const snaps = {};
    paths.forEach((p, i) => {
      if (!boards[i]) return;
      const evs = groups.get(p), sport = evs[0].sport;
      const espnId = e => e.id.split("-").pop();
      const got = snapsFromBoard(sport, boards[i], new Set(evs.map(espnId)));
      for (const e of evs) if (got[espnId(e)]) snaps[e.id] = got[espnId(e)];
    });
    const ids = Object.keys(snaps);
    const prevMap = ids.length ? await this.store.get(ids.map(id => "st:" + id)) : new Map();
    const byId = new Map(watched.map(e => [e.id, e]));
    const logs = {};
    for (const id of ids) {
      const e = byId.get(id), cur = snaps[id], prev = prevMap.get("st:" + id);
      if (e.sport === "nba") {
        const endish = /END_PERIOD|HALFTIME/.test(cur.nm);
        cur.qn = Math.max(prev?.qn ?? 0, cur.st === "post" ? cur.p - 1 : endish ? cur.p : cur.p - 1);
      }
      cur.t = now;
      if (e.sport === "soccer") {
        // vicino alla fine di un tempo, per le partite seguite si legge anche il commento (arriva prima del tabellone)
        const nearHT = cur.st === "in" && cur.p === 1 && cur.min >= 44 && !prev?.htDone && cur.nm !== "STATUS_HALFTIME";
        const nearFT = cur.st === "in" && cur.p >= 2 && cur.min >= 88 && !prev?.ftDone;
        if ((nearHT || nearFT) && (followers.get(id) || []).length) {
          const flags = await this.periodEnds(e, base).catch(() => ({}));
          if (nearHT && flags.ht) cur.htFlag = true;
          if (nearFT && flags.ft) cur.ftFlag = true;
        }
        cur.htDone = !!(prev?.htDone || cur.htFlag || cur.nm === "STATUS_HALFTIME" || cur.p >= 2);
        cur.ftDone = !!(prev?.ftDone || cur.ftFlag || cur.st === "post");
      }
      if (e.sport === "tennis") {
        const changed = !prev || JSON.stringify(prev.sets) !== JSON.stringify(cur.sets);
        if (changed) logs["log:" + id] = tennisLogStep((await this.store.get("log:" + id)) || [], prev, cur, now);
      }
      // gol arrivato ma ESPN non ha ancora scritto chi ha segnato: si aspetta fino a 2 minuti e mezzo (il punteggio
      // nuovo resta in sospeso), così la notifica arriva con il nome; a fine partita o dopo l'attesa parte comunque
      if (e.sport === "soccer" && prev && cur.st === "in" && cur.h + cur.a > prev.h + prev.a) {
        const news = (cur.goals || []).slice(prev.goals?.length || 0);
        const since = prev.waitG || now;
        if ((!news.length || news.some(g => !g.who)) && now - since < 150e3) {
          cur.h = prev.h; cur.a = prev.a; cur.goals = prev.goals; cur.waitG = since;
        }
      }
      for (const [k, [type, title, body]] of diff(e.sport, prev, cur, e).entries()) {
        for (const key of followers.get(id) || []) {
          const s = subMap.get(key);
          const p = (s.prefs || DEFAULT_PREFS)[e.sport] || {};
          if (!p[type]) continue;
          outbox.push({ key, s, payload: { title, body, tag: type === "game" ? `${id}-game` : `${id}-${type}-${now}-${k}`, url: `#/e/${id}` } });
        }
      }
    }
    await this.store.put({ ...Object.fromEntries(ids.map(id => ["st:" + id, snaps[id]])), ...logs });
    await this.slipResults(subs, events, snaps, outbox, now);
    await this.slipRisk(subs, events, snaps, outbox).catch(err => status.errors.push(`rischio: ${err?.message || err}`));
    return this.finish(outbox, keys, status, now, t0);
  }

  async finish(outbox, keys, status, now, t0, save = true) {
    // invio (al massimo 40 per minuto: il resto lo coprirebbe il minuto dopo, ma qui conta la diretta)
    const origin = await this.store.get("origin") || "https://pronostici.pages.dev";
    // in ordine (gol prima del fischio finale), un telefono alla volta in parallelo
    const perSub = new Map();
    for (const o of outbox.slice(0, 40)) { if (!perSub.has(o.key)) perSub.set(o.key, []); perSub.get(o.key).push(o); }
    const results = (await Promise.all([...perSub.values()].map(async list => {
      const out = [];
      for (const o of list) out.push(await sendPush(o.s.sub, o.payload, keys, o.s.origin || origin).then(code => ({ o, code })).catch(err => ({ o, code: 0, err })));
      return out;
    }))).flat();
    for (const { o, code, err } of results) {
      if (code === 404 || code === 410) await this.store.delete(o.key);      // il telefono ha disattivato le notifiche
      else if (code >= 300 || err) status.errors.push(`invio: ${code || err?.message}`);
      else status.sent++;
    }
    // pulizia: istantanee delle partite vecchie (una volta l'ora)
    if (new Date().getUTCMinutes() === 7) {
      const old = [...(await this.store.list({ prefix: "st:" })).entries()].filter(([, v]) => now - (v.t || 0) > 2 * 86400e3).map(([k]) => k);
      if (old.length) await this.store.delete([...old, ...old.map(k => "log:" + k.slice(3))].slice(0, 128));
    }
    status.ms = Date.now() - t0;
    status.errors = status.errors.slice(0, 10);
    if (save) await this.store.put("status", status);
    return status;
  }
}
