# Taratura dei modelli (11 novembre 2026)

Le previsioni sono state rifatte partita per partita usando solo i dati disponibili prima di ciascuna,
con impostazioni diverse. Le impostazioni si scelgono su un periodo e si controllano su un altro mai usato
per sceglierle, così non si "impara a memoria" il passato. Misura: perdita logaritmica media (più bassa è meglio).

## Calcio (12 campionati con dati football-data: Serie A, Premier, LaLiga, Bundesliga, Ligue 1, Portogallo,
Serie B, Championship, Eredivisie, Süper Lig, Scozia, Belgio)

Scelta sulla stagione 2025-26, controllo sulla 2026-27 fino a novembre.

| | 1X2 scelta | O/U 2,5 scelta | 1X2 controllo | O/U 2,5 controllo |
|---|---|---|---|---|
| Prima | 1,0090 | 0,6972 | 0,9966 | 0,6811 |
| Dopo | 1,0045 | 0,6874 | 0,9944 | 0,6739 |
| Bookmaker (senza margine) | 0,9873 | 0,6785 | 0,9736 | 0,6639 |

Cosa è cambiato:
- **Tiri in porta** come segnale in più insieme a gol ed xG (convertiti in gol con la media del campionato):
  dicono quante occasioni crea una squadra anche quando non segna. È il cambiamento che rende di più.
- Più prudenza con le squadre con pochi dati (PRIOR 2,5 → 4) e correzione dei punteggi bassi (RHO −0,07 → −0,11).
- Provati e scartati: memoria più corta o più lunga, una correzione in più per i pareggi.

Il divario con i bookmaker sull'Over/Under si è quasi dimezzato; sull'1X2 è sceso di circa un quinto.
J1, MLS e Norvegia non hanno i tiri in porta nella fonte: per loro cambiano solo prudenza e RHO.

## Tennis (Elo)

Scelta sugli incontri fino a maggio 2026, controllo da giugno 2026.

| | ATP scelta | ATP controllo | WTA scelta | WTA controllo |
|---|---|---|---|---|
| Prima | 0,6389 | 0,6509 | 0,6402 | 0,6412 |
| Dopo | 0,6350 | 0,6480 | 0,6375 | 0,6387 |

Cosa è cambiato: l'Elo si muove di più nei primi incontri di un giocatore e si stabilizza più in fretta
(K 300, forma 0,5), e l'Elo sulla superficie pesa il 30% invece del 50%.

## Da rifare

Ogni tanto (per esempio a fine stagione) conviene ripetere la prova con i dati nuovi.

## Nazionali (11 novembre 2026)

Storico: partite internazionali dal 2012 (dataset pubblico `martj42/international_results`). Previsioni rifatte mese per
mese con i soli dati precedenti; parametri scelti sul 2023-24, controllati sul 2025-26 (1.798 partite).

| Scelta | Log loss 1X2 2023-24 | Log loss 1X2 2025-26 |
|---|---|---|
| Emivita 540 giorni, prior 3 (come i club, più lungo) | 0,892 | 0,856 |
| **Emivita 1200 giorni, prior 0,3, amichevoli a peso pieno** | 0,861 | **0,830** |
| Riferimento: frequenze fisse 1/X/2 | – | 1,046 |

- Le amichevoli pesate meno (0,6) peggioravano le previsioni: tenute a peso pieno.
- Campo neutro: niente vantaggio casa. Fasi finali pesano 1,2, qualificazioni e Nations League 1,0.
- Per tipo (2025-26): qualificazioni 0,756, amichevoli 0,866, Nations League 0,923 (gironi equilibrati).
- Calibrazione: errore medio 2,3 punti; i favoriti netti vincono un po' più spesso di quanto stimato.

## Tennis: riposo, stanchezza e cambio di superficie (novembre 2026)

Provate come correzioni dell'Elo sullo storico ESPN (ATP 7.748 incontri, WTA 12.431):
penalità per il rientro dopo più di 45 giorni, per più di 3 incontri in 7 giorni e per il primo incontro su una superficie diversa.
Sull'ultimo anno la scelta migliore (rientro: ATP 70, WTA 40 punti Elo; stanchezza ATP 10) migliora la log loss di meno di 0,001
(ATP 0,6411 → 0,6403; WTA 0,6377 → 0,6372); su un periodo diverso (maggio–novembre 2025) il guadagno sparisce
(ATP 0,6570 → 0,6571; WTA 0,6622 → 0,6621). Non le usiamo: nella scheda si vedono come informazione ("Condizione").

## Calcio: riposo corto tra due partite (novembre 2026)
Prova su 3.802 partite di 8 campionati (Premier, Championship, Serie A, LaLiga, Bundesliga, Ligue 1, Eredivisie, Portogallo), stagione 2025/26 e inizio 2026/27, ogni partita prevista con i soli dati di prima. Riposo contato tra due partite di campionato (le coppe non sono nei dati storici).
- Squadre con 3 giorni di riposo o meno (719 casi): 1.023 gol fatti contro 966 attesi (rapporto 1,06); con riposo normale 1,02. Nessun calo.
- Correggere i gol attesi con poco riposo non migliora il 1X2 (log-loss 0,9977 senza correzione, 0,9976 con +4%, peggiora con correzioni negative).
- Decisione: nessuna correzione per la fatica nel modello. Da rifare se si aggiungono le partite di coppa allo storico.

## F1: prove libere nel pronostico della gara (novembre 2026)
Prova su 17 GP del 2026 (Verifica fonti, modo `f1pratica`): rating di gara spostato in base al passo nelle prove libere del weekend (scarto dal migliore sul giro secco e, con peso 1,5, nelle serie lunghe), punteggio standard × peso × 0,1.
- Log-loss del vincitore: 1,885 senza prove; 1,841 (peso 0,5), 1,809 (1), 1,783 (1,5), 1,774 (2), 1,790 (3), 1,815 (4). Brier del podio da 0,0829 a 0,0798.
- Decisione: peso 1,5 (`PRACTICE_W` in `models/f1.py`), un po' sotto l'ottimo per non adattarsi troppo a 17 gare. Le prove si usano solo prima della gara; dopo la qualifica conta anche la griglia.

## Meteo e gol nel calcio (novembre 2026)

Verifica fonti, modo `meteo`: 2.435 partite di questa stagione in 18 campionati, città dello stadio da ESPN e meteo
all'ora della partita dall'archivio di Open-Meteo; gol confrontati con la media del proprio campionato.

- Pioggia (≥1 mm nelle due ore) contro asciutto: 196 contro 2.239 partite, **+0,14 gol** a partita (errore ±0,12): non significativa.
- Vento forte (≥30 km/h) contro calmo: 41 contro 2.394 partite, **−0,24 gol** (errore ±0,25): non significativa.

Il meteo resta solo un'informazione nella scheda della partita (`weather`), fuori dal modello. Da riprovare a fine stagione con più partite.

## F1: passo in qualifica (novembre 2026)

Verifica fonti, modo `f1quali`: 17 GP del 2026, simulazione con la griglia vera e le prove libere (peso 1,5), più il
passo sul giro secco della qualifica con pesi diversi. Log-loss del vincitore / Brier del podio:
0 → 1,588 / 0,0721; 1 → 1,549 / 0,0713; 2 → 1,528 / 0,0709; 3 → 1,518 / 0,0707; 4 → 1,518 / 0,0706; 6 → 1,549 / 0,0709.
Scelto **3** (`QPACE_W`), il più prudente del tratto migliore. Il peso della griglia resta quello del circuito.

## Novembre 2026 — prove di precisione

**NBA, riposo e viaggi oltre al back-to-back** (partite 2025-26 e 2026-27, 1.391): differenza tra margine vero e
margine del modello contro km e fusi degli ospiti, riposo di 2+ giorni, 3 partite in 4 notti. Solo «casa riposata»
esce dal rumore (+2,1 ± 1,0 punti), e applicato alla seconda metà peggiora la previsione (log-loss 0,584 → 0,595).
Non aggiunto: resta solo il back-to-back già nel modello.

**NBA, minuti di chi è fuori ai compagni** (box score 2026-27, 1.091 casi con un compagno da 20+ minuti assente):
senza ridistribuzione i punti sono sottostimati di 0,77; con il 35% dei minuti mancanti ai compagni lo sbaglio
sparisce (+0,05) e il Brier sugli over dei punti scende da 0,260 a 0,253 (assist 0,243 → 0,240, rimbalzi uguali).
Aggiunto (`MIN_SHARE` in `models/nba.py`, solo per assenti che giocavano davvero nelle ultime partite).

**Calcio, peso del tempo campionato per campionato** (12 campionati, partite dal 1° gennaio 2026, emivita 100-450
giorni): il valore di oggi, 200 giorni, è già il migliore in media (1X2 + Over 2,5: 1,6776); scegliere il migliore
per ogni campionato guadagna al massimo 0,002, dentro il rumore. Nessun cambio.

**Taratura di Over 2,5 e Goal dall'archivio** (333 partite, metà per stimare e metà per provare): la correzione
peggiora entrambe (Over 0,671 → 0,675; Goal 0,679 → 0,684). Nessun cambio: le due giocate sono già tarate.

**NBA, Over/Under dei punti** (94 partite con la linea dei bookmaker): il modello era troppo sicuro. Allargando
l'incertezza del 40% (`TOTAL_SPREAD`) il log-loss scende sulle due metà (0,692 → 0,688 e 0,799 → 0,762).

**Tennis, totale dei game** (8.000 incontri 2026): la catena di Markov prevedeva in media 2 game in più di quelli
giocati (ATP +2,0, WTA +2,3). Spostando il totale di 2 game (`GAMES_SHIFT`) l'errore sugli Over/Under scende
(ATP 0,684 → 0,654, WTA 0,671 → 0,630), uguale nelle due metà. Trovato anche un errore nei dati: le qualificazioni
degli Slam maschili erano trattate al meglio dei 5 set; ora al meglio dei 3.

**Fonti non provabili** (Verifica fonti, modo `precisione`, `pipeline/research.py`): ClubElo non risponde ai server di
GitHub (connessione scaduta; clubelo.com dà solo la pagina web) e l'archivio di Jeff Sackmann per servizio e risposta
del tennis non esiste più su GitHub. Le due prove restano pronte nel codice se le fonti tornano.

**Turnover (novembre 2026)**: Chapecoense–Palmeiras del 24/11 (3-0), modello Palmeiras 71%, bookmaker 46%: Palmeiras
aveva la finale di Libertadores 4 giorni dopo. Ora `rotation.py` lo segnala (solo come avviso). Prima di metterlo nel
modello serve un archivio di partite con e senza turnover per misurare l'effetto.


## Coppe europee: livello della nazione (26 novembre 2026)
Prova sulle partite di coppa dal settembre 2025 (746 partite, log-loss 1X2): il voto di partenza di ogni squadra = (coefficiente UEFA della nazione / 30)^b.
- solo squadre senza campionato: b 0 → 0,9872, b 0,2 → 0,9871 (nessun guadagno)
- tutte le squadre: b 0,3 → 0,949; 0,45 → 0,941; **0,6 → 0,9406**; 0,8 → 0,953; 1,0 → 0,982; 1,25 → 1,047
Il modello prima sottostimava le differenze fra campionati (taratura: previste 40-50% uscite 53%). Scelta automatica ogni settimana (`_prior_level`).

## Tennis: Elo di partenza per chi compare per la prima volta (dicembre 2026)

Caso: Podrez-Falkowska (WTA 125 Angers) al 47-53% contro una quota bet365 di 5,50 per Falkowska. Falkowska aveva
raccolto molte vittorie nelle qualificazioni contro esordienti, che partivano a 1500 (la media del circuito): batterle
valeva troppo. Prova sugli ultimi 12 mesi (tutti gli incontri completati, previsione prima dell'incontro):

| esordio (tabellone / qualificazioni) | WTA log-loss | ATP log-loss |
|---|---|---|
| 1500 / 1500 (prima) | 0,638 | 0,640 |
| −150 / −250 | 0,618 | **0,629** |
| −200 / −300 | **0,618** | 0,629 |

Scelti WTA −200/−300 e ATP −150/−250 (`NEW_OFF`), solo dopo i primi 120 giorni dello storico. Un bonus per le teste
di serie non migliora (provato da 0 a 120 punti). La classifica mondiale ESPN (prime 150) ora si salva ogni settimana
(`data/cache/tennis/rank_<circuito>.json`) e si mostra nel sito; per provarla nel modello serve qualche mese di storia
(una sola fotografia di oggi falserebbe la prova). Con il nuovo Elo Podrez-Falkowska resta vicina al 50%: la
differenza col mercato viene soprattutto dai tornei ITF, che ESPN non copre.

## Taratura automatica delle giocate sì/no e totali NBA (dicembre 2026)

`calibrate.py` ora corregge da sola anche Over/Under e Goal del calcio, il totale punti NBA e il totale game del tennis:
p' = σ(a + b·logit p), con a e b scelti sull'archivio e avvicinati a (0, 1) con poche partite (300 di fiducia nel
modello). Si applica solo se la correzione, scelta sul primo 60% dell'archivio, migliora il restante 40%. Al primo
giro (archivio di 90 giorni):

| giocata | partite | previsti Over | usciti | prova sul 40% più recente | applicata |
|---|---|---|---|---|---|
| Calcio Over 2,5 | 754 | 54% | 57% | 0,6635 → 0,6624 | sì (a +0,11, b 0,86) |
| Calcio Goal | 754 | 54% | 55% | 0,6739 → 0,6735 | no (guadagno troppo piccolo) |
| NBA totale | 176 | 48% | 50% | 0,6902 → 0,6919 | no |
| Tennis totale game | 172 | 48% | 29% | 0,6786 → 0,6507 | sì (a −0,33, b 0,78) |

Il modello grezzo resta nell'indice (`raw`) e l'archivio impara sempre da quello. NBA totali, prova settimanale sulla
stagione con la linea dei bookmaker (182 partite): log-loss 0,713 con `TOTAL_SPREAD` 1,4, 0,701 con 2,5, 0,698 con 3
— sempre sopra 0,693 (testa o croce). Emivita, peso della stagione scorsa e regolarizzazione non cambiano le cose
(errore sul totale ~18,4 punti in tutte le prove). Il modello sui totali NBA non ha un vantaggio sulla linea: `TOTAL_SPREAD`
2,5 tiene le percentuali vicine al 50% sulla linea invece di darle al 66%.

Calcio 1X2, prova sui 5 grandi campionati dal dicembre 2025 (1728 partite): emivita 120-500 giorni, regolarizzazione
0,5-4, pesi di xG e tiri in porta: log-loss fra 0,992 e 0,997, bookmaker 0,978. La distanza dai bookmaker non viene dai
parametri (al massimo 0,002) ma da ciò che il mercato sa e il modello no (formazioni, infortuni, motivazioni): parametri lasciati com'erano.


## Tiri e tiri in porta (dicembre 2026)
Attesi per squadra con `side_counts` (media di lega × tiri fatti × tiri concessi dall'avversario, ultime 12 partite), binomiale negativa.
Prova su 2.200 partite (10 campionati, da ottobre 2025), log-loss sulle linee Over/Under:
- tiri totali (20,5-26,5): dispersione 1,0 → 0,580, **1,3 → 0,577**, 1,6 → 0,579, 2,0 → 0,583; attesi 25,96 contro 26,28 osservati;
- tiri in porta (6,5-9,5): 1,0 → 0,6245, **1,3 → 0,6240**, 1,6 → 0,626; attesi 8,77 contro 8,93.
Per squadra la varianza osservata è più alta (1,81 tiri, 1,21 in porta): le due squadre sono un po' correlate al contrario, quindi il totale è meno disperso.

Tiri, controllo delle code (2.300 partite, 13 campionati): giocate al 90-100% → tiri totali 93,1% previsto, 91,1% uscito; per squadra 93,6 → 93,8; in porta totale 92,6 → 93,0; in porta per squadra 93,4 → 92,4. Fasce 60-90% entro 1-2 punti.
