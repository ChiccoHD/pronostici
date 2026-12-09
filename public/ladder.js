/* Scalata (#/scalata): una giocata singola alla volta, nella fascia di quota scelta, la più probabile per il modello.
   Se vince, la vincita diventa la puntata del passo dopo; se perde, la scalata finisce.
   Ogni passo è salvato come schedina (p_slips, giocata con quota e puntata), così l'esito lo controlla l'app da sola
   e il passo compare anche nel conto in Tu. Stato della scalata in p_ladder, quelle chiuse in p_ladders. L'app non scommette. */

const LD_BANDS = [["a", "1,20 – 1,40", 1.2, 1.4], ["b", "1,40 – 1,70", 1.4, 1.7], ["c", "1,50 – 2,00", 1.5, 2.0], ["d", "2,00 – 3,00", 2.0, 3.0]];
const LD_WHEN = [["1", "Oggi"], ["2", "Oggi e domani"], ["all", "Prossimi giorni"]];
const LD_STEPS = [3, 4, 5, 6, 8, 0];   // 0 = senza traguardo
const LD_GAP = 0.07;   // modello e bookmaker più lontani di 7 punti: giocata scartata (in una scalata conta la solidità)

function ldGet() { try { return JSON.parse(localStorage.getItem("p_ladder") || "null"); } catch { return null; } }
function ldSet(L) {
  try { L ? localStorage.setItem("p_ladder", JSON.stringify(L)) : localStorage.removeItem("p_ladder"); } catch { /* niente */ }
  if (typeof notifySync === "function") notifySync();
}
function ldHistory() { try { return JSON.parse(localStorage.getItem("p_ladders") || "[]"); } catch { return []; } }
function ldArchive(L, end) {
  const h = ldHistory();
  h.push({ ...L, end, closed: new Date().toISOString(), steps: ldSteps(L).map(s => ({ ...s.step, result: s.res, match: s.leg?.match, label: s.leg?.label })) });
  try { localStorage.setItem("p_ladders", JSON.stringify(h.slice(-20))); } catch { /* niente */ }
  ldSet(null);
}
const ldOdds = v => { const x = Number(String(v || "").replace(",", ".").trim()); return x > 1 && x < 1000 ? x : null; };
const eur2 = x => `${num(x, 2)} €`;

/* i passi con l'esito preso dalla schedina salvata */
function ldSteps(L) {
  const slips = mySlips();
  return (L?.steps || []).map(step => {
    const sl = slips.find(s => s.id === step.slip), leg = sl?.legs?.[0];
    const res = !sl ? "gone" : leg?.result || null;
    return { step, sl, leg, res };
  });
}

/* giocate possibili: dalla classifica Migliori, partite non iniziate, quota nella fascia (quota dei bookmaker se c'è,
   altrimenti quella equa del modello), escluse le partite già usate e quelle dove modello e mercato sono troppo lontani */
function ldCandidates(prefs, usedEvents = new Set()) {
  const band = LD_BANDS.find(b => b[0] === prefs.band) || LD_BANDS[1];
  const now = Date.now(), endDay = prefs.when === "all" ? Infinity : (() => {
    const d = new Date(); d.setHours(23, 59, 59, 999); d.setDate(d.getDate() + Number(prefs.when) - 1); return d.getTime();
  })();
  const seen = new Set(), out = [];
  for (const c of BEST?.categories || []) for (const it of c.items) {
    const t = new Date(it.date).getTime();
    if (t < now + 10 * 60e3 || t > endDay || usedEvents.has(it.event)) continue;
    if (it.low || (it.rot && it.rot >= 2)) continue;
    if (it.book != null && Math.abs(it.p - it.book) > LD_GAP) continue;
    const q = it.book != null && it.book > 0.05 ? 1 / it.book : 1 / it.p;
    if (q < band[2] || q > band[3]) continue;
    const k = `${it.event}|${it.label}`;
    if (seen.has(k)) continue;
    seen.add(k);
    // probabilità per la scelta: media tra modello e bookmaker (il mercato sa cose che il modello non vede:
    // assenti, stanchezza, motivazioni); senza quote di confronto solo il modello, un po' penalizzato
    const ps = it.book != null ? (it.p + it.book) / 2 : it.p - 0.04;
    out.push({ ...it, cat: c.name, q, est: it.book == null, ps });
  }
  return out.sort((a, b) => b.ps - a.ps);
}

function ldPrefs() {
  return { band: load("ld_band", "c"), when: load("ld_when", "1"), steps: Number(load("ld_steps", "5")), start: ldOdds(load("ld_start", "5")) || 5 };
}

async function showLadder() {
  if (!BEST) { try { BEST = await getJSON("data/migliori.json"); } catch { BEST = { categories: [] }; } }
  if (!location.hash.startsWith("#/scalata")) return;
  if (typeof f1Settle === "function") f1Settle();
  if (typeof settleFromIndex === "function") settleFromIndex();
  const P = ldPrefs(), L = ldGet();
  const chip = (g, v, l, cur) => `<button data-ld="${g}" data-v="${v}" aria-pressed="${String(v) === String(cur)}">${esc(l)}</button>`;
  let html = backBtn("Schedina") + `<h1 class="page-h">Scalata</h1>
    <div class="mp-modes three"><a href="#/multipla">Per quota</a><a href="#/multipla/giornata">Per giornata</a><a class="on" href="#/scalata">Scalata</a></div>`;

  const settings = (stakeTxt) => `<section class="sec mp-ctrl">
      <div class="mp-lab">Quota di ogni passo</div><div class="mp-chips">${LD_BANDS.map(b => chip("band", b[0], b[1], P.band)).join("")}</div>
      <div class="mp-lab">Partite</div><div class="mp-chips">${LD_WHEN.map(([v, l]) => chip("when", v, l, P.when)).join("")}</div>
      ${stakeTxt}
    </section>`;

  if (!L) {
    html += `<p class="note ld-intro">Una giocata singola alla volta: l'app sceglie, nella fascia di quota che vuoi, la più probabile tra quelle dove modello e bookmaker sono d'accordo (se il mercato la vede molto diversa, spesso sa qualcosa che il modello non vede, come gli assenti). Se vince, la vincita diventa la puntata del passo dopo e l'app ti propone la giocata successiva. Se perde, la scalata finisce.</p>`;
    html += settings(`<div class="mp-lab">Puntata iniziale</div><div class="ld-in"><input id="ld-start" inputmode="decimal" value="${esc(num(P.start, 2))}"><span>€</span></div>
      <div class="mp-lab">Quanti passi vuoi fare</div><div class="mp-chips">${LD_STEPS.map(n => chip("steps", n, n ? String(n) : "Senza traguardo", P.steps)).join("")}</div>`);
    html += ldProposal(P, new Set(), P.start, 1, P.steps);
  } else {
    const S = ldSteps(L), last = S[S.length - 1], won = S.filter(s => s.res === "win").length;
    const goal = L.goal || 0;
    let cash = L.start;
    for (const s of S) if (s.res === "win") cash = s.step.stake * s.step.odds; else if (s.res === "void") cash = s.step.stake;
    const lost = S.some(s => s.res === "lose");
    const done = !lost && goal && won >= goal && last?.res === "win";
    const pending = last && !last.res;
    html += `<section class="sec ld-head"><div class="ld-nums">
        <div><b>${S.length ? (pending ? S.length : S.length + (lost || done ? 0 : 1)) : 1}${goal ? `<small>/${goal}</small>` : ""}</b><span>passo</span></div>
        <div><b>${eur2(L.start)}</b><span>puntata iniziale</span></div>
        <div class="${lost ? "bad" : "good"}"><b>${lost ? "0,00 €" : eur2(pending ? last.step.stake * last.step.odds : cash)}</b><span>${lost ? "persa" : pending ? "se vince questo passo" : "in cassa ora"}</span></div>
      </div>${goal ? `<div class="ld-bar">${Array.from({ length: goal }, (_, i) => `<i class="${S[i]?.res === "win" ? "w" : S[i]?.res === "lose" ? "l" : S[i] ? "p" : ""}"></i>`).join("")}</div>` : ""}</section>`;
    html += `<section class="sec"><h2>I passi</h2><div class="ld-steps">${S.map((s, i) => {
      const st = s.res === "win" ? ["win", "Vinto"] : s.res === "lose" ? ["lose", "Perso"] : s.res === "void" ? ["void", "Rimborsato"] : s.res === "gone" ? ["void", "Schedina eliminata"] : new Date(s.leg?.date).getTime() <= Date.now() ? ["on", "In corso"] : ["", "Da giocare"];
      return `<div class="ld-step ${st[0]}"><span class="ld-n">${i + 1}</span><div class="ld-b">
        ${s.leg ? `<a href="#/e/${encodeURIComponent(s.leg.event)}"><b>${esc(s.leg.label)}</b><small>${esc(s.leg.match)} · ${esc(fmtDay(s.leg.date).label)} ${esc(fmtTime(s.leg.date, s.leg.time_valid))}</small></a>` : `<b>Passo ${i + 1}</b>`}
        <small>${eur2(s.step.stake)} a quota ${num(s.step.odds, 2)} → ${eur2(s.step.stake * s.step.odds)} · modello ${s.leg ? pct(s.leg.p) : "–"}</small>
        ${s.leg && !s.res ? `<span class="slip-live" data-slip-event="${esc(s.leg.event)}" data-slip-label="${esc(s.leg.label)}"></span>` : ""}
      </div><span class="ld-st ${st[0]}">${st[1]}</span></div>`;
    }).join("")}</div></section>`;
    if (lost) {
      html += `<section class="sec ld-end lose"><h2>Scalata finita al passo ${S.findIndex(s => s.res === "lose") + 1}</h2><p class="note">Passi vinti: ${won}. Puntata persa: ${eur2(L.start)}.</p>
        <button class="btn-main" id="ld-archive" data-end="lose">Archivia e ricomincia</button></section>`;
    } else if (done) {
      html += `<section class="sec ld-end win"><h2>🎉 Traguardo raggiunto</h2><p class="note">${goal} passi su ${goal}: da ${eur2(L.start)} a <b>${eur2(cash)}</b>.</p>
        <button class="btn-main" id="ld-archive" data-end="done">Archivia la scalata</button></section>`;
    } else if (pending) {
      const started = new Date(last.leg?.date).getTime() <= Date.now();
      html += `<p class="note">Il passo ${S.length} è ${started ? "in corso" : "in attesa del via"}: quando finisce l'app controlla l'esito da sola e, se vince, ti propone il passo successivo.</p>
        ${started ? "" : `<button class="btn-main alt" id="ld-undo">Annulla questo passo</button>`}`;
    } else {
      html += settings("");
      html += ldProposal(P, new Set(S.map(s => s.leg?.event).filter(Boolean)), cash, S.length + 1, goal);
      if (S.some(s => s.res === "win")) html += `<button class="btn-main alt" id="ld-archive" data-end="cash">Incassa ${eur2(cash)} e chiudi</button>`;
    }
    if (!lost && !done) html += `<p class="ld-quit"><button class="linkbtn" id="ld-quit">Abbandona la scalata</button></p>`;
  }
  html += ldHistoryHtml();
  html += `<p class="note">La scelta resta una stima del modello: anche la giocata più probabile può perdere, e in una scalata basta un passo perso per chiudere tutto. Più passi vuol dire vincita più alta ma probabilità più bassa di arrivare in fondo (la vedi sopra). Il bookmaker paga un po' meno della quota mostrata: scrivi quella vera prima di confermare.</p>`;
  $app.innerHTML = html;
  ldWire();
  attachSlipStatus();
}

function ldProposal(P, used, stake, n, goal) {
  const cands = ldCandidates(P, used);
  if (!cands.length) return `<div class="empty"><b>Nessuna giocata in questa fascia di quota</b>Prova un'altra fascia o «Prossimi giorni»: le giocate arrivano dalla classifica Migliori, solo partite non ancora iniziate.</div>`;
  const pickI = Math.min(Number(sessionStorage.getItem("ld_pick") || 0), cands.length - 1);
  const c = cands[pickI];
  const left = goal ? goal - n + 1 : 0;
  const pathP = left ? c.ps ** left : null, pathEnd = left ? stake * c.q ** left : null;
  const alts = cands.slice(0, 5);
  return `<section class="sec mp-prop ld-prop"><h2>Passo ${n}: la più solida<small>${esc(SPORT_NAME[c.sport] || "")}</small></h2>
    <a class="ld-pick" href="#/e/${encodeURIComponent(c.event)}">${c.logo ? img(c.logo, "tlogo") : ""}<span><b>${esc(c.label)}</b><small>${esc(c.match)} · ${esc(c.league_name || "")}</small><small>${esc(fmtDay(c.date).label)}, ${esc(fmtTime(c.date, c.time_valid))}</small></span></a>
    <div class="slip-nums"><div>${ring(c.p, c.p >= .5)}<span>probabilità del modello${c.book != null ? ` (bookmaker ${pct(c.book)}, d'accordo)` : " (senza quote di confronto)"}</span></div>
      <div class="big-odd"><b>${num(c.q, 2)}</b><span>${c.est ? "quota equa del modello (niente quote di confronto)" : "quota circa dei bookmaker"}</span></div></div>
    <div class="ld-in"><label>Quota sul tuo sito</label><input id="ld-odds" inputmode="decimal" value="${esc(num(c.q, 2))}"></div>
    <div class="ld-in"><label>Puntata</label><input id="ld-stake" inputmode="decimal" value="${esc(num(stake, 2))}" ${n > 1 ? "readonly" : ""}><span>€</span></div>
    <p class="note" id="ld-win">Se vince: ${eur2(stake * c.q)}${left > 1 ? `. Se vincono tutti i ${left} passi che mancano a quote simili: circa ${eur2(pathEnd)}, con probabilità stimata ${pct(pathP)}` : ""}.</p>
    <button class="btn-main" id="ld-go" data-i="${pickI}">${n === 1 ? "Inizia la scalata con questa" : `Gioca il passo ${n}`}</button>
    ${alts.length > 1 ? `<div class="mp-lab">Oppure scegli un'altra</div><div class="ld-alts">${alts.map((a, i) => `<button data-ld-pick="${i}" aria-pressed="${i === pickI}"><b>${esc(a.label)}</b><small>${esc(a.match)}</small><span>${pct(a.p)}${a.book != null ? ` · book ${pct(a.book)}` : ""} · ${num(a.q, 2)}</span></button>`).join("")}</div>` : ""}
  </section>`;
}

function ldHistoryHtml() {
  const h = ldHistory().slice().reverse();
  if (!h.length) return "";
  const end = { lose: "Persa", done: "Traguardo", cash: "Incassata", quit: "Abbandonata" };
  return sec("Scalate chiuse", `<div class="rows">${h.slice(0, 8).map(L => {
    const won = L.steps.filter(s => s.result === "win").length;
    const lastWin = [...L.steps].reverse().find(s => s.result === "win");
    const out = L.end === "lose" ? 0 : lastWin ? lastWin.stake * lastWin.odds : L.start;
    return `<div class="r"><span class="l"><b>${esc(end[L.end] || L.end)}</b><small class="faint"> · ${won} pass${won === 1 ? "o" : "i"} vint${won === 1 ? "o" : "i"}, ${esc(new Date(L.closed).toLocaleDateString("it-IT", { day: "numeric", month: "short" }))}</small></span>
      <span class="v ${out > L.start ? "good" : out < L.start ? "bad" : ""}">${eur2(L.start)} → ${eur2(out)}</span></div>`;
  }).join("")}</div>`, `${h.length}`);
}

function ldWire() {
  document.querySelectorAll("[data-ld]").forEach(b => b.onclick = () => {
    save("ld_" + b.dataset.ld, b.dataset.v); sessionStorage.removeItem("ld_pick"); showLadder();
  });
  document.querySelectorAll("[data-ld-pick]").forEach(b => b.onclick = () => { sessionStorage.setItem("ld_pick", b.dataset.ldPick); showLadder(); });
  const st = document.getElementById("ld-start");
  if (st) st.onchange = () => { const v = ldOdds(st.value) || Number(String(st.value).replace(",", ".")); if (v > 0) { save("ld_start", String(v)); showLadder(); } };
  const go = document.getElementById("ld-go");
  if (go) go.onclick = async () => {
    const P = ldPrefs(), L = ldGet();
    const used = new Set(L ? ldSteps(L).map(s => s.leg?.event).filter(Boolean) : []);
    const c = ldCandidates(P, used)[Number(go.dataset.i)];
    const q = ldOdds(document.getElementById("ld-odds").value);
    const k = Number(String(document.getElementById("ld-stake").value).replace(",", "."));
    if (!c) return showLadder();
    if (!q) return toast("Scrivi la quota, per esempio 1,65");
    if (!(k > 0)) return toast("Scrivi la puntata");
    const n = (L?.steps.length || 0) + 1;
    const sl = saveAsSlip([{ ...c, key: `${c.event}|${c.label}` }], `Scalata · passo ${n}`);
    const list = mySlips(), me = list.find(s => s.id === sl.id);
    if (me) { Object.assign(me, { played: new Date().toISOString(), odds: q, stake: Math.round(k * 100) / 100, ladder: true }); saveMySlips(list); }
    const next = L || { id: Date.now().toString(36), created: new Date().toISOString(), start: Math.round(k * 100) / 100, goal: P.steps, band: P.band, steps: [] };
    next.steps.push({ slip: sl.id, stake: Math.round(k * 100) / 100, odds: q });
    ldSet(next);
    sessionStorage.removeItem("ld_pick");
    toast(n === 1 ? "Scalata iniziata: passo 1 salvato" : `Passo ${n} salvato`);
    showLadder();
  };
  const undo = document.getElementById("ld-undo");
  if (undo) undo.onclick = async () => {
    if (!await askConfirm("Il passo torna da scegliere e la sua schedina viene tolta.", { title: "Annullare questo passo?", ok: "Sì, annulla", danger: true })) return;
    const L = ldGet(), s = L.steps.pop();
    saveMySlips(mySlips().filter(x => x.id !== s.slip));
    if (L.steps.length) ldSet(L); else ldSet(null);
    showLadder();
  };
  const ar = document.getElementById("ld-archive");
  if (ar) ar.onclick = () => { if (ar.dataset.end === "done" && typeof confetti === "function") confetti(); ldArchive(ldGet(), ar.dataset.end); showLadder(); };
  const quit = document.getElementById("ld-quit");
  if (quit) quit.onclick = async () => {
    if (!await askConfirm("Le schedine dei passi già giocati restano in Tu.", { title: "Abbandonare la scalata?", ok: "Sì, abbandona", danger: true })) return;
    ldArchive(ldGet(), "quit"); showLadder();
  };
}
