// Printkosten - front-end (geen frameworks nodig)
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const euro = (x) => (x === null || x === undefined || isNaN(x)) ? "-" :
  "€ " + Number(x).toLocaleString("nl-NL", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pct = (x) => (x === null || x === undefined) ? "-" :
  Number(x).toLocaleString("nl-NL", { maximumFractionDigits: 1 }) + "%";
const num = (v, d = 0) => { const n = parseFloat(String(v).replace(",", ".")); return isNaN(n) ? d : n; };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function api(method, url, data) {
  const opt = { method, headers: { "X-PK": "1" } };
  if (data !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(data); }
  const r = await fetch(url, opt);
  const j = await r.json().catch(() => ({}));
  if (r.status === 401 && j.login) { location.href = "/login?terug=/app"; throw new Error("niet ingelogd"); }
  if (!r.ok) { toast(j.error || `Fout ${r.status}`); throw new Error(j.error || r.status); }
  return j;
}

let toastTimer;
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
}

const state = { settings: null, bedrijf: null, app: null, slices: [], products: [], docs: [], doc: null, productId: null };

// ====================================================================== tabs
$$("header nav button").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  $$("header nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach(t => t.classList.toggle("active", t.id === "tab-" + name));
  if (name === "products") loadProducts();
  if (name === "docs") loadDocs();
  if (name === "account") loadAccount();
  history.replaceState(null, "", name === "calc" ? location.pathname : "#" + name);
}

// ====================================================================== account & profielen
async function loadMe() {
  state.me = await api("GET", "/api/me");
  const sel = $("#profiel-keuze");
  sel.innerHTML = state.me.profielen.map(p => `<option value="${p.id}">${esc(p.naam)}</option>`).join("");
  sel.value = state.me.profiel;
  sel.classList.toggle("hidden", state.me.profielen.length < 2 || state.me.gast);
  $("#gast-pil").classList.toggle("hidden", !state.me.gast);
  $$(".alleen-gast").forEach(e => e.classList.toggle("hidden", !state.me.gast));
  $$(".alleen-account").forEach(e => e.classList.toggle("hidden", !!state.me.gast));
  return state.me;
}
$("#profiel-keuze").addEventListener("change", async e => {
  await api("POST", `/api/profielen/${e.target.value}/kies`); location.reload();
});
$("#gast-stop").onclick = async () => { await api("POST", "/api/auth/uitloggen"); location.href = "/login"; };
async function loadAccount() {
  const me = await loadMe();
  $("#sleutel-download").href = `/download/api_key.txt?profiel=${me.profiel}`;
  if (me.gast) return;
  $("#acc-email").textContent = me.email;
  $("#admin-link").classList.toggle("hidden", !me.admin);
  $("#tfa-uit").classList.toggle("hidden", me.tweefa);
  $("#tfa-aan-blok").classList.toggle("hidden", !me.tweefa);
  $("#tfa-admin").classList.toggle("hidden", !me.admin || me.tweefa);
  $("#sleutel-download").href = `/download/api_key.txt?profiel=${me.profiel}`;
  $("#profiel-table tbody").innerHTML = me.profielen.map(p => `
    <tr data-id="${p.id}"><td><input class="pr-naam" value="${esc(p.naam)}"></td>
      <td class="r">${p.id === me.profiel ? '<span class="tag">actief</span>' : `<button class="ghost pr-kies" type="button">Openen</button>`}
        <button class="x pr-weg" title="Profiel verwijderen" type="button">✕</button></td></tr>`).join("");
  $$("#profiel-table tbody tr").forEach(tr => {
    const id = tr.dataset.id;
    $(".pr-naam", tr).addEventListener("change", async e => { await api("POST", `/api/profielen/${id}/naam`, { naam: e.target.value }); loadMe(); toast("Naam opgeslagen"); });
    const kies = $(".pr-kies", tr);
    if (kies) kies.onclick = async () => { await api("POST", `/api/profielen/${id}/kies`); location.href = "/app"; };
    $(".pr-weg", tr).onclick = async () => {
      if (!confirm(`Profiel '${$(".pr-naam", tr).value}' verwijderen? Alle instellingen, slices, producten en offertes van dit profiel gaan weg.`)) return;
      await api("DELETE", `/api/profielen/${id}`); location.href = "/app#account"; location.reload();
    };
  });
}
$("#profiel-nieuw").onclick = async () => {
  await api("POST", "/api/profielen", { naam: $("#profiel-nieuw-naam").value });
  location.href = "/app#settings"; location.reload();
};
$("#sleutel-nieuw").onclick = async () => {
  if (!confirm("Nieuwe sleutel maken? De oude werkt dan niet meer; download daarna api_key.txt opnieuw voor je pc.")) return;
  await api("POST", `/api/profielen/${state.me.profiel}/sleutel`); toast("Nieuwe sleutel gemaakt");
};
$("#uitloggen").onclick = async () => { await api("POST", "/api/auth/uitloggen"); location.href = "/login"; };
$("#pw-opslaan").onclick = async () => {
  await api("POST", "/api/account/wachtwoord", { huidig: $("#pw-huidig").value, nieuw: $("#pw-nieuw").value });
  $("#pw-huidig").value = $("#pw-nieuw").value = ""; toast("Wachtwoord gewijzigd");
};
$("#tfa-start").onclick = async () => {
  const j = await api("POST", "/api/account/2fa/start");
  $("#tfa-qr").innerHTML = j.qr; $("#tfa-geheim").textContent = j.geheim.replace(/(.{4})/g, "$1 ").trim();
  $("#tfa-setup").classList.remove("hidden"); $("#tfa-start").classList.add("hidden"); $("#tfa-code").focus();
};
$("#tfa-aan").onclick = async () => {
  await api("POST", "/api/account/2fa/aan", { code: $("#tfa-code").value }); toast("2FA staat aan"); loadAccount();
};
$("#tfa-uitzetten").onclick = async () => {
  await api("POST", "/api/account/2fa/uit", { wachtwoord: $("#tfa-uit-pw").value, code: $("#tfa-uit-code").value });
  toast("2FA staat uit"); loadAccount();
};

// ====================================================================== toebehoren
// Instellingen: per categorie eigen velden (lagermodel, M/inch + maat, vorm + maat, vrije naam);
// de naam wordt daaruit opgebouwd. Prijs per 1/10/100/1000 -> prijs per stuk.
// Calculatie: onbeperkt toebehoren kiezen met een aantal per stuk.
const NIEUWE_CAT = "__nieuw", ANDER_MODEL = "__ander";
const euro4 = v => "€ " + (+v || 0).toLocaleString("nl-NL", { minimumFractionDigits: 2, maximumFractionDigits: Math.abs(+v || 0) < 0.1 ? 5 : 3 });
const stukprijs = t => (+t.prijs || 0) / ((+t.per || 1) > 0 ? +t.per : 1);
const STANDAARD_CATS = ["Magneten", "Sleutelhangerringen", "Lagers", "Draadinserts", "Bouten", "Moeren", "Overig"];
const LAGERS = [
  ["608ZZ", "8 × 22 × 7 mm"], ["608-2RS", "8 × 22 × 7 mm"], ["623ZZ", "3 × 10 × 4 mm"], ["624ZZ", "4 × 13 × 5 mm"],
  ["625ZZ", "5 × 16 × 5 mm"], ["626ZZ", "6 × 19 × 6 mm"], ["688ZZ", "8 × 16 × 5 mm"], ["6000ZZ", "10 × 26 × 8 mm"],
  ["6001ZZ", "12 × 28 × 8 mm"], ["6002ZZ", "15 × 32 × 9 mm"], ["6200ZZ", "10 × 30 × 9 mm"], ["6201ZZ", "12 × 32 × 10 mm"],
  ["MR63ZZ", "3 × 6 × 2,5 mm"], ["MR85ZZ", "5 × 8 × 2,5 mm"], ["MR105ZZ", "5 × 10 × 4 mm"], ["MR115ZZ", "5 × 11 × 4 mm"],
  ["F623ZZ", "3 × 10 × 4 mm, flens"], ["F625ZZ", "5 × 16 × 5 mm, flens"], ["F688ZZ", "8 × 16 × 5 mm, flens"],
  ["LM8UU", "lineair, 8 mm as"], ["LM10UU", "lineair, 10 mm as"], ["LM12UU", "lineair, 12 mm as"], ["51100", "axiaal, 10 × 24 × 9 mm"],
];
const MAG_VORMEN = { "Rond": "Ø × dikte, bijv. 10 × 2 mm", "Rechthoek": "l × b × h, bijv. 20 × 10 × 2 mm",
                     "Vierkant": "zijde × dikte, bijv. 10 × 3 mm" };
// Soort velden bij een categorie (op naam, zodat eigen categorieën 'vrij' zijn)
function tbSoort(cat) {
  const c = (cat || "").toLowerCase();
  if (c.includes("lager")) return "lager";
  if (c.includes("insert")) return "insert";
  if (c.includes("moer")) return "moer";
  if (c.includes("bout")) return "bout";
  if (c.includes("magne")) return "magneet";
  if (c.includes("sleutelhanger")) return "ring";
  return "vrij";
}
// Naam die overal getoond wordt, opgebouwd uit de velden van de categorie
function tbLabel(t) {
  const maat = (t.afmeting || "").trim(), inch = t.systeem === "inch" ? " (inch)" : "";
  switch (tbSoort(t.categorie)) {
    case "lager": return `Lager ${t.model || "?"}`;
    case "bout": return `Bout ${maat}${inch}`.trim();
    case "moer": return `Moer ${maat}${inch}`.trim();
    case "insert": return `Draadinsert ${maat}${inch}`.trim();
    case "magneet": return `Magneet ${(t.vorm || "").toLowerCase()} ${maat}`.replace(/\s+/g, " ").trim();
    case "ring": return [t.naam || "Sleutelhangerring", maat].filter(Boolean).join(" ");
    default: return [t.naam || t.categorie || "Toebehoren", maat].filter(Boolean).join(" · ");
  }
}
let tbCats = [];
function catOpties(gekozen) {
  return tbCats.map(c => `<option${c === gekozen ? " selected" : ""}>${esc(c)}</option>`).join("") +
         `<option value="${NIEUWE_CAT}">+ Nieuwe categorie…</option>`;
}
// De velden die bij de gekozen categorie horen
function tbsSpecHtml(soort, t) {
  const veld = (label, html) => `<label class="tbs-veld">${label}${html}</label>`;
  const systeem = veld("Maatsysteem", `<select class="tbs-systeem"><option value="M"${t.systeem !== "inch" ? " selected" : ""}>Metrisch (M)</option>
                                       <option value="inch"${t.systeem === "inch" ? " selected" : ""}>Inch</option></select>`);
  const maatPh = { bout: ["bijv. M3 x 30", 'bijv. #6-32 x 1/2"'], moer: ["bijv. M3", 'bijv. #6-32'],
                   insert: ["bijv. M3 x 5,7", 'bijv. #4-40 x 1/8"'] };
  const ph = maatPh[soort] ? maatPh[soort][t.systeem === "inch" ? 1 : 0] : "";
  switch (soort) {
    case "lager": {
      const bekend = LAGERS.some(([m]) => m === t.model);
      return veld("Lagermodel", `<select class="tbs-model"><option value="">– kies –</option>` +
          LAGERS.map(([m, d]) => `<option value="${m}"${m === t.model ? " selected" : ""}>${m} (${d})</option>`).join("") +
          `<option value="${ANDER_MODEL}"${t.model && !bekend ? " selected" : ""}>Ander model (zelf invullen)</option></select>
          <input class="tbs-model-eigen${t.model && !bekend ? "" : " hidden"}" placeholder="bijv. 6803ZZ" value="${esc(bekend ? "" : t.model || "")}">`);
    }
    case "bout": case "moer": case "insert":
      return systeem + veld("Maat", `<input class="tbs-afm" placeholder="${esc(ph)}" value="${esc(t.afmeting || "")}">`);
    case "magneet":
      return veld("Vorm", `<select class="tbs-vorm">${Object.keys(MAG_VORMEN).map(v => `<option${v === (t.vorm || "Rond") ? " selected" : ""}>${v}</option>`).join("")}</select>`) +
             veld("Maat", `<input class="tbs-afm" placeholder="${esc(MAG_VORMEN[t.vorm || "Rond"])}" value="${esc(t.afmeting || "")}">`);
    case "ring":
      return veld("Naam <i>(niet verplicht)</i>", `<input class="tbs-naam" placeholder="bijv. Splitring zilver" value="${esc(t.naam || "")}">`) +
             veld("Formaat <i>(niet verplicht)</i>", `<input class="tbs-afm" placeholder="bijv. 25 mm" value="${esc(t.afmeting || "")}">`);
    default:
      return veld("Naam", `<input class="tbs-naam" placeholder="bijv. Rubberen voetje" value="${esc(t.naam || "")}">`) +
             veld("Afmeting <i>(niet verplicht)</i>", `<input class="tbs-afm" placeholder="bijv. 8 × 2 mm" value="${esc(t.afmeting || "")}">`);
  }
}
function tbsUitRij(tr) {
  const v = cls => { const e = $(cls, tr); return e ? e.value.trim() : ""; };
  const model = v(".tbs-model") === ANDER_MODEL ? v(".tbs-model-eigen") : v(".tbs-model");
  const cat = $(".tbs-cat", tr).value === NIEUWE_CAT ? ($(".tbs-cat", tr).dataset.vorige || "Overig") : $(".tbs-cat", tr).value;
  const t = { id: tr.dataset.id, categorie: cat, naam: v(".tbs-naam"), afmeting: v(".tbs-afm"),
              systeem: v(".tbs-systeem"), vorm: v(".tbs-vorm"), model,
              prijs: num($(".tbs-prijs", tr).value), per: num($(".tbs-per", tr).value) || 1 };
  Object.keys(t).forEach(k => { if (t[k] === "") delete t[k]; });
  return t;
}
function tbsBijwerken(tr) {
  const t = tbsUitRij(tr);
  $(".tbs-stuk", tr).textContent = euro4(stukprijs(t));
  $(".tbs-label", tr).textContent = tbLabel(t);
}
function tbsSpec(tr, t) {
  const soort = tbSoort(t.categorie);
  tr.dataset.soort = soort;
  $(".tbs-spec", tr).innerHTML = tbsSpecHtml(soort, t);
  const model = $(".tbs-model", tr);
  if (model) model.addEventListener("change", () => {
    $(".tbs-model-eigen", tr).classList.toggle("hidden", model.value !== ANDER_MODEL);
    if (model.value === ANDER_MODEL) $(".tbs-model-eigen", tr).focus();
  });
  // maatsysteem of vorm veranderd: voorbeeld in het maatveld aanpassen
  ["tbs-systeem", "tbs-vorm"].forEach(c => { const e = $("." + c, tr); if (e) e.addEventListener("change", () => {
    const huidig = tbsUitRij(tr); tbsSpec(tr, huidig); tbsBijwerken(tr); }); });
  $$(".tbs-spec input, .tbs-spec select", tr).forEach(i => i.addEventListener("input", () => tbsBijwerken(tr)));
}
function addTbsRow(t = {}) {
  const tr = document.createElement("tr");
  tr.dataset.id = t.id || ("t" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6));
  const cat = t.categorie || tbCats[0] || "Overig";
  if (!tbCats.includes(cat)) tbCats.push(cat);
  tr.innerHTML = `<td><label class="tbs-veld">Categorie<select class="tbs-cat">${catOpties(cat)}</select></label></td>
    <td class="tbs-spec"></td>
    <td><label class="tbs-veld">Prijs (€)<input class="tbs-prijs" type="number" step="0.01" min="0" value="${esc(t.prijs ?? "")}"></label></td>
    <td><label class="tbs-veld">Aantal stuks voor die prijs<input class="tbs-per" type="number" min="1" step="1"
          placeholder="bijv. 1, 100 of 1000" value="${t.per ? esc(t.per) : ""}"></label></td>
    <td class="tbs-uitkomst"><span class="tbs-label"></span><span class="tbs-stuk"></span></td>
    <td><button class="x" title="Verwijderen" type="button">✕</button></td>`;
  const catSel = $(".tbs-cat", tr);
  catSel.dataset.vorige = cat;
  catSel.addEventListener("change", () => {
    if (catSel.value !== NIEUWE_CAT) {
      catSel.dataset.vorige = catSel.value;
      tbsSpec(tr, { ...tbsUitRij(tr), categorie: catSel.value }); tbsBijwerken(tr); return;
    }
    const naam = (prompt("Naam van de nieuwe categorie:") || "").trim();
    if (naam && !tbCats.includes(naam)) tbCats.push(naam);
    // alle keuzelijsten bijwerken, met behoud van ieders keuze
    $$("#tbs-table .tbs-cat").forEach(s => { const v = s === catSel ? (naam || s.dataset.vorige) : s.value; s.innerHTML = catOpties(v); s.dataset.vorige = v; });
    tbsSpec(tr, { ...tbsUitRij(tr), categorie: catSel.value }); tbsBijwerken(tr);
  });
  tbsSpec(tr, t);
  $$(".tbs-prijs, .tbs-per", tr).forEach(i => i.addEventListener("input", () => tbsBijwerken(tr)));
  $(".tbs-per", tr).addEventListener("change", () => tbsBijwerken(tr));
  $(".x", tr).onclick = () => tr.parentNode.removeChild(tr);
  $("#tbs-table tbody").appendChild(tr);
  tbsBijwerken(tr);
  return tr;
}
$("#tbs-add").onclick = () => $(".tbs-cat", addTbsRow()).focus();
function tbsLaden(s) {
  // oude categorie 'Bouten & moeren' is gesplitst in 'Bouten' en 'Moeren'
  tbCats = (s.toebehoren_categorieen || STANDAARD_CATS).flatMap(c => c === "Bouten & moeren" ? ["Bouten", "Moeren"] : [c]);
  $("#tbs-table tbody").innerHTML = "";
  (s.toebehoren || []).forEach(t => addTbsRow(t.categorie === "Bouten & moeren"
    ? { ...t, categorie: /moer/i.test(t.naam || "") ? "Moeren" : "Bouten" } : t));
  tbVulKeuzes();
}
function tbsUitTabel() {
  const lijst = $$("#tbs-table tbody tr").map(tbsUitRij)
    .filter(t => t.model || t.afmeting || t.naam || tbSoort(t.categorie) === "ring");
  return { toebehoren: lijst, toebehoren_categorieen: [...new Set([...tbCats, ...lijst.map(t => t.categorie)])] };
}

// --- calculatie
function tbOpties(gekozen) {
  const lijst = state.settings?.toebehoren || [];
  const cats = [...new Set(lijst.map(t => t.categorie || "Overig"))];
  return `<option value="">– kies –</option>` + cats.map(c => `<optgroup label="${esc(c)}">` +
    lijst.filter(t => (t.categorie || "Overig") === c).map(t =>
      `<option value="${esc(t.id)}"${t.id === gekozen ? " selected" : ""}>${esc(tbLabel(t))} (${euro4(stukprijs(t))}/st)</option>`).join("") +
    `</optgroup>`).join("");
}
function tbKosten(tr) {
  const t = (state.settings?.toebehoren || []).find(x => x.id === $(".tb-keuze", tr).value);
  const stuk = t ? stukprijs(t) : (+tr.dataset.prijsStuk || 0);
  $(".tb-kosten", tr).textContent = euro4(stuk * num($(".tb-aantal", tr).value));
}
function addTbRow(r = {}) {
  const tr = document.createElement("tr");
  tr.dataset.naam = r.naam || ""; tr.dataset.prijsStuk = r.prijs_stuk || "";
  tr.innerHTML = `<td><select class="tb-keuze">${tbOpties(r.id)}</select></td>
    <td><input class="tb-aantal" type="number" min="0" step="1" value="${esc(r.aantal ?? 1)}"></td>
    <td class="r tb-kosten"></td>
    <td><button class="x" title="Verwijderen" type="button">✕</button></td>`;
  // bestaat het toebehoren niet meer in Instellingen? toon dan de bewaarde naam
  if (r.id && !(state.settings?.toebehoren || []).some(t => t.id === r.id))
    $(".tb-keuze", tr).insertAdjacentHTML("beforeend", `<option value="${esc(r.id)}" selected>${esc(r.naam || "verwijderd toebehoren")} (niet meer in Instellingen)</option>`);
  $(".tb-keuze", tr).addEventListener("change", () => { tbKosten(tr); recalc(); });
  $(".tb-aantal", tr).addEventListener("input", () => { tbKosten(tr); recalc(); });
  $(".x", tr).onclick = () => { tr.parentNode.removeChild(tr); recalc(); };
  $("#tb-table tbody").appendChild(tr);
  tbKosten(tr);
  return tr;
}
$("#tb-add").onclick = () => {
  if (!(state.settings?.toebehoren || []).length) { toast("Voeg eerst toebehoren toe bij Instellingen → Toebehoren"); return; }
  $(".tb-keuze", addTbRow()).focus();
};
function tbVulKeuzes() {          // na het wijzigen van Instellingen de keuzelijsten verversen
  $$("#tb-table tbody tr").forEach(tr => { const v = $(".tb-keuze", tr).value; $(".tb-keuze", tr).innerHTML = tbOpties(v); tbKosten(tr); });
  $("#tb-leeg").textContent = (state.settings?.toebehoren || []).length ? "" : "Nog geen toebehoren. Voeg ze toe bij Instellingen → Toebehoren.";
}
function tbUitCalc() {
  return $$("#tb-table tbody tr").map(tr => {
    const id = $(".tb-keuze", tr).value, t = (state.settings?.toebehoren || []).find(x => x.id === id);
    return { id, aantal: num($(".tb-aantal", tr).value),
             naam: t ? tbLabel(t) : tr.dataset.naam,
             prijs_stuk: t ? stukprijs(t) : (+tr.dataset.prijsStuk || 0) };
  }).filter(r => r.id);
}
function tbNaarCalc(lijst) {
  $("#tb-table tbody").innerHTML = "";
  (lijst || []).forEach(r => addTbRow(r));
}

// ====================================================================== instellingen
// Printers (Instellingen). Per printer een blok met merk/model (kiezen uit static/printers.json
// of zelf typen), aanschafprijs, gebruik (uren per week, terugverdienjaren), levensduur en
// verbruik. Bij een zelf getypte printer lichten verbruik en levensduur oranje op.
let PRINTERS = null;
const nlNum = n => Number(n).toLocaleString("nl-NL");
async function loadPrinters() {
  if (PRINTERS) return PRINTERS;
  try { PRINTERS = await (await fetch("/static/printers.json")).json(); }
  catch { PRINTERS = { printers: [], gebruik: {} }; }
  return PRINTERS;
}
// Keuzelijst printer (net als 'Gebruik'): per merk gegroepeerd, met als laatste 'zelf invullen'
const ANDERS = "__anders";
function printerOpties() {
  const merken = [...new Set(PRINTERS.printers.map(p => p.merk))];
  return `<option value="">– kies je printer –</option>` +
    merken.map(m => `<optgroup label="${esc(m)}">` + PRINTERS.printers.filter(p => p.merk === m)
      .map(p => `<option value="${esc(p.merk + " " + p.model)}">${esc(p.merk + " " + p.model)} · technisch ± ${nlNum(p.max_uur)} uur</option>`).join("") + `</optgroup>`).join("") +
    `<option value="${ANDERS}">Andere printer (zelf invullen)</option>`;
}
const profielOpties = () => `<option value="">– kies –</option>` +
  Object.entries(PRINTERS.gebruik).map(([k, g]) => `<option value="${k}">${esc(g.label)}</option>`).join("");
function bekendePrinter(blk) {
  const naam = $(".p-naam", blk).value.trim().toLowerCase();
  return (PRINTERS?.printers || []).find(p => (p.merk + " " + p.model).toLowerCase() === naam) || null;
}
function printerBlokBijwerken(blk) {
  const p = bekendePrinter(blk), eigen = $(".p-keuze", blk).value === ANDERS;
  const uw = num($(".p-uw", blk).value), jr = num($(".p-jr", blk).value);
  const watt = num($(".p-watt", blk).value), lev = num($(".p-lev", blk).value);
  const delen = [];
  if (p) delen.push(`${p.merk} ${p.model}: ruim geschat ± ${p.watt} W tijdens printen.`);
  if (uw > 0 && jr > 0) {
    const uur = Math.round(uw * 52 * jr);
    delen.push(`Afschrijven over: ${nlNum(uw)} uur/week × 52 weken × ${nlNum(jr)} jaar = ${nlNum(uur)} printuren` +
               (p && p.max_uur < uur ? `, maar de printer gaat technisch maar ± ${nlNum(p.max_uur)} uur mee, dus dat wordt het.` : "."));
  }
  // technische limiet van deze printer tonen bij het afschrijvingsveld
  $(".p-techniek", blk).textContent = p ? `Technische levensduur ${p.merk} ${p.model}: ± ${nlNum(p.max_uur)} printuren.`
    : eigen ? "Technische levensduur van deze printer: onbekend." : "";
  $(".p-uitleg", blk).textContent = delen.join(" ") + (delen.length ? " Dit zijn schattingen; je kunt elke waarde zelf aanpassen." : "");
  $(".p-afschr", blk).textContent = "€ " + (lev > 0 ? num($(".p-prijs", blk).value) / (lev * 60) : 0).toFixed(4).replace(".", ",");
  // oranje velden bij een zelf getypte printer
  const lw = $(".lbl-watt", blk), ll = $(".lbl-lev", blk);
  lw.classList.toggle("zelf-invullen", eigen);
  ll.classList.toggle("zelf-invullen", eigen);
  $(".veld-melding", lw).textContent = !eigen ? "" : watt > 0
    ? "Zelf ingevuld. Neem liever iets te veel dan te weinig."
    : "Onbekende printer: vul het verbruik zelf in. Staat op het typeplaatje of meet het met een energiemeter (neem dan ± 20% extra).";
  $(".veld-melding", ll).textContent = !eigen ? "" : lev > 0
    ? "Berekend uit je gebruik. Controleer of je printer zoveel printuren meegaat; de technische levensduur is niet bekend."
    : "Onbekende printer: vul zelf in over hoeveel printuren je de aanschafprijs wilt verdelen.";
}
// Levensduur = uren per week x 52 x jaren, nooit meer dan de technische levensduur
function levensduurBerekenen(blk) {
  const p = bekendePrinter(blk), uw = num($(".p-uw", blk).value), jr = num($(".p-jr", blk).value);
  if (uw > 0 && jr > 0) $(".p-lev", blk).value = p ? Math.min(Math.round(uw * 52 * jr), p.max_uur) : Math.round(uw * 52 * jr);
  printerBlokBijwerken(blk);
}
let printerTeller = 0;
function addPrinterBlok(pr = {}, standaard = false) {
  const blk = $("#printer-tpl").content.firstElementChild.cloneNode(true);
  blk.dataset.id = pr.id || ("p" + Date.now().toString(36) + (printerTeller++));
  $(".p-profiel", blk).innerHTML = profielOpties();
  $(".p-keuze", blk).innerHTML = printerOpties();
  const gp = PRINTERS.gebruik[pr.gebruik_profiel] || {};
  $(".p-naam", blk).value = pr.naam || "";
  // bekende printer: kiezen in de lijst; anders 'Andere printer' met de naam in het tekstveld
  const bekend = bekendePrinter(blk);
  $(".p-keuze", blk).value = bekend ? bekend.merk + " " + bekend.model : (pr.naam ? ANDERS : "");
  $(".p-naam", blk).classList.toggle("hidden", $(".p-keuze", blk).value !== ANDERS);
  $(".p-prijs", blk).value = pr.prijs ?? "";
  $(".p-profiel", blk).value = pr.gebruik_profiel || "";
  $(".p-uw", blk).value = pr.uur_per_week || gp.uur_per_week || "";
  $(".p-jr", blk).value = pr.jaren || gp.jaren || "";
  $(".p-lev", blk).value = pr.levensduur_uur ?? "";
  $(".p-watt", blk).value = pr.watt ?? "";
  $(".pb-std input", blk).checked = standaard;
  const bp = bekendePrinter(blk);
  blk.dataset.autoWatt = bp && bp.watt === +pr.watt ? pr.watt : "";
  $(".p-keuze", blk).addEventListener("change", () => {
    const k = $(".p-keuze", blk).value, naamVeld = $(".p-naam", blk);
    naamVeld.classList.toggle("hidden", k !== ANDERS);
    if (k === ANDERS) { if (bekendePrinter(blk)) naamVeld.value = ""; naamVeld.focus(); }
    else naamVeld.value = k;                                       // bekende printer of leeg
    naamVeld.dispatchEvent(new Event("input"));
  });
  $(".p-naam", blk).addEventListener("input", () => {
    const p = bekendePrinter(blk);
    if (p) { $(".p-watt", blk).value = p.watt; blk.dataset.autoWatt = p.watt; }
    else if (blk.dataset.autoWatt && num($(".p-watt", blk).value) === +blk.dataset.autoWatt) {
      $(".p-watt", blk).value = ""; blk.dataset.autoWatt = "";      // hoorde bij de vorige printer
    }
    levensduurBerekenen(blk);
  });
  $(".p-profiel", blk).addEventListener("change", () => {
    const g = PRINTERS.gebruik[$(".p-profiel", blk).value];
    if (g && g.uur_per_week) { $(".p-uw", blk).value = g.uur_per_week; $(".p-jr", blk).value = g.jaren; }
    else if (g) $(".p-uw", blk).focus();                          // eigen gebruik: zelf typen
    levensduurBerekenen(blk);
  });
  $$(".p-uw, .p-jr", blk).forEach(i => i.addEventListener("input", () => {
    const g = PRINTERS.gebruik[$(".p-profiel", blk).value];
    if (!g || g.uur_per_week !== num($(".p-uw", blk).value) || g.jaren !== num($(".p-jr", blk).value))
      $(".p-profiel", blk).value = PRINTERS.gebruik.eigen ? "eigen" : "";
    levensduurBerekenen(blk);
  }));
  $$(".p-prijs, .p-lev, .p-watt", blk).forEach(i => i.addEventListener("input", () => printerBlokBijwerken(blk)));
  $(".pb-del", blk).onclick = () => {
    const alle = $$("#printer-blokken .printer-blok");
    if (alle.length <= 1) { toast("Je hebt minstens één printer nodig"); return; }
    if (!confirm(`Printer '${$(".p-naam", blk).value || "zonder naam"}' verwijderen?`)) return;
    const wasStd = $(".pb-std input", blk).checked;
    blk.parentNode.removeChild(blk);
    if (wasStd) $(".pb-std input", $("#printer-blokken .printer-blok")).checked = true;
  };
  $("#printer-blokken").appendChild(blk);
  printerBlokBijwerken(blk);
  return blk;
}
$("#printer-add").onclick = () => {
  const blk = addPrinterBlok({}, !$("#printer-blokken .printer-blok"));
  $(".p-keuze", blk).focus();
};
function printersUitBlokken() {
  return $$("#printer-blokken .printer-blok").map(blk => ({
    id: blk.dataset.id, naam: $(".p-naam", blk).value.trim() || "Printer", prijs: num($(".p-prijs", blk).value),
    levensduur_uur: num($(".p-lev", blk).value), watt: num($(".p-watt", blk).value),
    gebruik_profiel: $(".p-profiel", blk).value, uur_per_week: num($(".p-uw", blk).value), jaren: num($(".p-jr", blk).value),
  }));
}
// Printerkeuze in de calculatie (standaardprinter vooraf gekozen)
function vulPrinterKeuze() {
  const sel = $("#printer_id"), prev = sel.value;
  sel.innerHTML = (state.printers || []).map(p =>
    `<option value="${esc(p.id)}">${esc(p.naam)}${p.id === state.standaardPrinter ? " (standaard)" : ""}</option>`).join("");
  sel.value = (state.printers || []).some(p => p.id === prev) ? prev : state.standaardPrinter;
}
$("#printer_id").addEventListener("change", () => recalc());

async function loadSettings() {
  const j = await api("GET", "/api/settings");
  Object.assign(state, { settings: j.settings, bedrijf: j.bedrijf, app: j.app });
  const s = j.settings;
  for (const k of ["kwh_prijs", "btw_pct", "standaard_filament_prijs"])
    $("#s-" + k).value = s[k];
  await loadPrinters();
  Object.assign(state, { printers: j.printers, standaardPrinter: j.standaard_printer });
  $("#printer-blokken").innerHTML = "";
  j.printers.forEach(p => addPrinterBlok(p, p.id === j.standaard_printer));
  vulPrinterKeuze();
  for (const k of ["offerte_geldig_dagen", "betaaltermijn_dagen", "offerte_prefix", "factuur_prefix"])
    $("#a-" + k).value = j.app[k];
  $$("[data-b]").forEach(i => i.value = j.bedrijf[i.dataset.b] || "");
  const fp = $("#filprice-table tbody"); fp.innerHTML = "";
  j.prijslijst.forEach(r => addPrijsRow(fp, r.merk, r.type, r.prijs));
  tbsLaden(s);
  // merken: bekende filamentmerken + wat je al gebruikt
  const merken = new Set(["Bambu Lab", "Polymaker", "Prusament", "eSun", "Elegoo", "Sunlu", "Jayo", "Creality",
                          "Overture", "Extrudr", "Fiberlogy", "Kingroon", "Anycubic", ...j.prijslijst.map(r => r.merk).filter(Boolean)]);
  $("#merk-namen").innerHTML = [...merken].sort().map(m => `<option value="${esc(m)}">`).join("");
  renderKleurTable();
  const st = $("#staffel-table tbody"); st.innerHTML = "";
  s.foutmarge_staffel.forEach(([g, p]) => addPairRow(st, g, p, "number"));
  $("#fil-names").innerHTML = [...new Set(j.prijslijst.map(r => r.type))].map(n => `<option value="${esc(n)}">`).join("");
  const lp = $("#logo-preview");
  if (j.bedrijf.logo) { lp.src = "/logo?t=" + Date.now(); lp.classList.remove("hidden"); } else lp.classList.add("hidden");
}

function renderKleurTable() {
  const tb = $("#kleur-table tbody"); tb.innerHTML = "";
  const entries = Object.entries(state.settings.kleur_namen || {});
  if (!entries.length) tb.innerHTML = `<tr><td colspan="4" class="hint">Nog geen kleurnamen.</td></tr>`;
  entries.sort((a, b) => a[1].localeCompare(b[1])).forEach(([hex, naam]) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><span class="swatch" style="--c:${esc(hex)}"></span></td><td>${esc(hex)}</td>
      <td><input value="${esc(naam)}"></td><td><button class="x" title="Verwijderen">✕</button></td>`;
    tr.dataset.hex = hex;
    $(".x", tr).onclick = () => tr.remove();
    tb.appendChild(tr);
  });
}

async function saveKleurNaam(hex, naam) {
  hex = (hex || "").toUpperCase();
  if (!/^#[0-9A-F]{6}$/.test(hex)) return;
  if ((state.settings.kleur_namen || {})[hex] === naam) return;
  const r = await api("POST", "/api/kleurnaam", { kleur: hex, naam });
  state.settings.kleur_namen = r.kleur_namen;
  renderKleurTable();
}

function addPairRow(tbody, a = "", b = "", typeA = "text") {
  const tr = document.createElement("tr");
  tr.innerHTML = `<td><input type="${typeA}" value="${esc(a)}"></td><td><input type="number" step="0.01" value="${esc(b)}"></td>
                  <td><button class="x" title="Verwijderen">✕</button></td>`;
  $(".x", tr).onclick = () => tr.remove();
  tbody.appendChild(tr);
}
function addPrijsRow(tbody, merk = "", type = "", prijs = "") {
  const tr = document.createElement("tr");
  tr.innerHTML = `<td><input class="fp-merk" list="merk-namen" placeholder="elk merk" value="${esc(merk)}"></td>
                  <td><input class="fp-type" list="fil-names" value="${esc(type)}"></td>
                  <td><input class="fp-prijs" type="number" step="0.01" value="${esc(prijs)}"></td>
                  <td><button class="x" title="Verwijderen">✕</button></td>`;
  $(".x", tr).onclick = () => tr.parentNode.removeChild(tr);
  tbody.appendChild(tr);
  return tr;
}
$("#filprice-add").onclick = () => $(".fp-merk", addPrijsRow($("#filprice-table tbody"))).focus();
$("#staffel-add").onclick = () => addPairRow($("#staffel-table tbody"), "", "", "number");

$("#settings-save").onclick = async () => {
  const s = { ...state.settings };
  for (const k of ["kwh_prijs", "btw_pct", "standaard_filament_prijs"])
    s[k] = num($("#s-" + k).value);
  s.printers = printersUitBlokken();
  const std = $$("#printer-blokken .printer-blok").find(b => $(".pb-std input", b).checked);
  s.standaard_printer = std ? std.dataset.id : (s.printers[0] || {}).id || "";
  s.filament_prijslijst = $$("#filprice-table tbody tr").map(tr => ({
    merk: $(".fp-merk", tr).value.trim(), type: $(".fp-type", tr).value.trim(), prijs: num($(".fp-prijs", tr).value),
  })).filter(r => r.type);
  Object.assign(s, tbsUitTabel());
  s.filament_prijzen = {};                               // oude vorm (alleen soort), voor terugval
  s.filament_prijslijst.forEach(r => { if (!(r.type in s.filament_prijzen)) s.filament_prijzen[r.type] = r.prijs; });
  s.foutmarge_staffel = $$("#staffel-table tbody tr").map(tr => $$("input", tr).map(i => num(i.value)))
    .filter(([g]) => g > 0).sort((a, b) => a[0] - b[0]);
  if (!s.foutmarge_staffel.length) s.foutmarge_staffel = [[999999, 0]];
  s.kleur_namen = {};
  $$("#kleur-table tbody tr[data-hex]").forEach(tr => {
    const n = $("input", tr).value.trim(); if (n) s.kleur_namen[tr.dataset.hex] = n;
  });
  const bedrijf = {}; $$("[data-b]").forEach(i => bedrijf[i.dataset.b] = i.value.trim());
  const app = {};
  for (const k of ["offerte_geldig_dagen", "betaaltermijn_dagen"]) app[k] = parseInt($("#a-" + k).value) || 1;
  for (const k of ["offerte_prefix", "factuur_prefix"]) app[k] = $("#a-" + k).value;
  await api("POST", "/api/settings", { settings: s, bedrijf, app });
  await loadSettings();
  recalc();
  toast("Instellingen opgeslagen");
};

$("#logo-file").onchange = async (e) => {
  const f = e.target.files[0]; if (!f) return;
  const fd = new FormData(); fd.append("logo", f);
  const r = await fetch("/api/logo", { method: "POST", body: fd, headers: { "X-PK": "1" } });
  if (!r.ok) { toast((await r.json()).error || "Upload mislukt"); return; }
  e.target.value = ""; await loadSettings(); toast("Logo opgeslagen");
};
$("#logo-del").onclick = async () => { await api("DELETE", "/api/logo"); await loadSettings(); };

// ====================================================================== calculatie
const calcFields = ["print_min", "stuks_per_plaat", "onderdelen_per_set", "foutmarge_pct", "ontwerp_min", "verwacht_aantal",
                    "testprint_min", "testprint_gram"];

function addFilRow(type = "", gram = 0, kleur = "", kleurNaam = "", afval = false, merk = "") {
  const tr = document.createElement("tr");
  const first = type || Object.keys(state.settings?.filament_prijzen || { "PLA Basic": 0 })[0];
  // #RRGGBB of #RRGGBBAA (doorschijnend filament, bijv. PLA Translucent)
  const hex = /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(kleur) ? kleur.toUpperCase() : "";
  const naam = kleurNaam || (hex && (state.settings.kleur_namen || {})[hex]) || "";
  tr.innerHTML = `<td>${hex ? `<span class="swatch" title="${hex}" style="--c:${hex}"></span>` : ""}</td>
                  <td>${afval ? '<span class="tag afval">Afval</span>' : ""}<input class="f-naam" value="${esc(naam)}" placeholder="${hex ? esc(hex) + " – vul naam in" : "kleurnaam"}"${afval ? ' style="width:calc(100% - 52px);display:inline-block"' : ""}></td>
                  <td><input class="f-type" list="fil-names" value="${esc(first)}">${merk ? `<div class="f-merk">${esc(merk)}</div>` : ""}</td>
                  <td><input class="f-gram" type="number" step="0.01" min="0" value="${gram}"></td>
                  <td><button class="x" title="Verwijderen">✕</button></td>`;
  tr.dataset.kleur = hex;
  tr.dataset.merk = merk;
  if (afval) { tr.dataset.afval = "1"; tr.classList.add("afval"); }
  $(".x", tr).onclick = () => { tr.remove(); recalc(); };
  $(".f-naam", tr).addEventListener("change", (e) => saveKleurNaam(tr.dataset.kleur, e.target.value.trim()));
  $$(".f-type, .f-gram", tr).forEach(i => i.addEventListener("input", recalc));
  $("#fil-table tbody").appendChild(tr);
}
$("#fil-add").onclick = () => { addFilRow(); recalc(); };

// Printtijd als uu:mm:ss (zoals Bambu Studio). Invoer mag ook "23:30" (mm:ss) of
// een los getal in minuten zijn.
function minNaarDuur(min) {
  const t = Math.round((+min || 0) * 60), p = n => String(n).padStart(2, "0");
  return `${p(Math.floor(t / 3600))}:${p(Math.floor(t / 60) % 60)}:${p(t % 60)}`;
}
function duurNaarMin(txt) {
  const s = String(txt || "").trim().replace(",", ".");
  if (!s.includes(":")) return num(s);
  const d = s.split(":").map(x => parseFloat(x) || 0);
  const [h, m, sec] = d.length === 3 ? d : [0, d[0], d[1]];
  return h * 60 + m + sec / 60;
}
$("#print_min").addEventListener("change", e => { e.target.value = minNaarDuur(duurNaarMin(e.target.value)); });
function currentInput() {
  const inp = { filaments: $$("#fil-table tbody tr").map(tr => ({
    type: $(".f-type", tr).value.trim(), gram: num($(".f-gram", tr).value),
    kleur: tr.dataset.kleur || "", kleur_naam: $(".f-naam", tr).value.trim(), merk: tr.dataset.merk || "", afval: false,
  })).concat(state.afval || []) };     // afval wordt niet getoond maar telt wel mee
  calcFields.forEach(k => inp[k] = num($("#" + k).value));
  inp.print_min = duurNaarMin($("#print_min").value);
  inp.printer_id = $("#printer_id").value || "";
  inp.toebehoren = tbUitCalc();
  inp.stuks_per_plaat = Math.max(1, Math.round(inp.stuks_per_plaat));
  inp.verwacht_aantal = Math.max(1, Math.round(inp.verwacht_aantal));
  inp.zelf_ontworpen = $("#zelf_ontworpen").checked;
  inp.eenheid = $("#eenheid").value;
  inp.onderdelen_per_set = Math.max(1, Math.round(inp.onderdelen_per_set));
  return inp;
}

function calcPayload() {
  return { naam: $("#naam").value.trim(), id: state.productId, input: currentInput(),
           aantal: Math.max(1, Math.round(num($("#aantal").value, 1))),
           winst_pct: num($("#winst_pct").value), vaste_prijs_stuk: num($("#vaste_prijs").value),
           prijs_bron: $("#prijs_bron").value };
}

function setInput(p) {
  const inp = p.input || {};
  $("#naam").value = p.naam || "";
  state.productId = p.id || null;
  calcFields.forEach(k => { if (inp[k] !== undefined) $("#" + k).value = inp[k]; });
  $("#print_min").value = minNaarDuur(inp.print_min || 0);
  tbNaarCalc(inp.toebehoren);
  // printer van het product, anders (of als die niet meer bestaat) de standaardprinter
  $("#printer_id").value = (state.printers || []).some(p => p.id === inp.printer_id) ? inp.printer_id : (state.standaardPrinter || "");
  $("#zelf_ontworpen").checked = !!inp.zelf_ontworpen;
  $("#eenheid").value = inp.eenheid || "stuk";
  updateUnits();
  $("#ontwerp-fields").classList.toggle("hidden", !inp.zelf_ontworpen);
  $("#fil-table tbody").innerHTML = "";
  state.afval = (inp.filaments || []).filter(f => f.afval);
  const zichtbaar = (inp.filaments || []).filter(f => !f.afval);
  zichtbaar.forEach(f => addFilRow(f.type, f.gram, f.kleur, f.kleur_naam, false, f.merk || ""));
  if (!zichtbaar.length) addFilRow();
  if (p.aantal !== undefined) $("#aantal").value = p.aantal;
  if (p.winst_pct !== undefined) $("#winst_pct").value = p.winst_pct;
  // B is een prijs per stuk; oudere producten bewaarden de totaalprijs voor het aantal
  if (p.vaste_prijs_stuk !== undefined) $("#vaste_prijs").value = p.vaste_prijs_stuk;
  else if (p.vaste_prijs !== undefined) $("#vaste_prijs").value = Math.round(p.vaste_prijs / Math.max(1, p.aantal || 1) * 100) / 100;
  if (p.prijs_bron) $("#prijs_bron").value = p.prijs_bron;
  recalc();
}

let calcTimer, lastCalc = null;
function recalc() { clearTimeout(calcTimer); calcTimer = setTimeout(doCalc, 150); }
async function doCalc() {
  const r = await api("POST", "/api/calc", calcPayload());
  lastCalc = r;
  const k = r.kost;
  const set = (id, v) => $(id).textContent = v;
  set("#r-filament", euro(k.filament)); set("#r-stroom", euro(k.stroom));
  set("#r-stroom-kwh", k.stroom_kwh ? `(${k.stroom_kwh.toLocaleString("nl-NL", { maximumFractionDigits: 3 })} kWh)` : "");
  set("#r-afval", euro(k.filament_afval));
  set("#r-afval-g", k.gram_afval ? `(${gram2(k.gram_afval)})` : "");
  set("#r-filament-g", k.gram_product ? `(${gram2(k.gram_product)})` : "");
  set("#r-afschrijving", euro(k.afschrijving));
  set("#r-printer", k.printer_naam ? `(${k.printer_naam})` : ""); set("#r-foutmarge", euro(k.foutmarge));
  set("#r-plaat", euro(k.plaat_totaal)); set("#r-perstuk", euro(k.per_stuk_print));
  set("#r-test", $("#zelf_ontworpen").checked ? euro(k.testprint_per_stuk) : "-");
  set("#r-toebehoren", k.toebehoren_per_stuk ? euro(k.toebehoren_per_stuk) : "-");
  const nTb = (k.toebehoren_regels || []).reduce((a, x) => a + x.aantal, 0);
  set("#r-toebehoren-n", nTb ? `(${nTb.toLocaleString("nl-NL")} st)` : "");
  set("#r-kostprijs", euro(k.kostprijs_per_stuk));
  const unk = [...new Set(k.onbekende_filamenten)];
  set("#r-warn", unk.length ? `Geen prijs bekend voor: ${unk.join(", ")}. Standaardprijs gebruikt — voeg ze toe bij Instellingen.` : "");
  set("#r-kosten-totaal", euro(r.kosten_totaal));
  set("#a-stuk", euro(r.a.prijs_per_stuk)); set("#a-totaal", euro(r.a.totaal)); set("#a-winst", euro(r.a.winst));
  if (r.b) {
    set("#b-totaal", euro(r.b.totaal)); set("#b-winst", euro(r.b.winst));
    set("#b-pct", pct(r.b.winst_pct_op_kosten)); set("#b-marge", pct(r.b.marge_pct_op_verkoop));
    ["#b-winst", "#b-pct"].forEach(id => $(id).classList.toggle("neg", r.b.winst < 0));
  } else ["#b-totaal", "#b-winst", "#b-pct", "#b-marge"].forEach(id => set(id, "-"));
  const nB = r.aantal || 1, eenhB = $("#eenheid").value === "set" ? (nB === 1 ? "set" : "sets") : (nB === 1 ? "stuk" : "stuks");
  set("#b-aantal", `(${nB} ${eenhB})`);
  $("#uur-card").classList.toggle("hidden", !r.uur);
  if (r.uur) {
    const u = (v) => v === null || v === undefined ? "vul ontwerptijd in" : euro(v) + " /uur";
    set("#u-a-best", u(r.uur.a.bestelling)); set("#u-a-verw", u(r.uur.a.verwacht));
    set("#u-b-best", r.uur.b ? u(r.uur.b.bestelling) : "-"); set("#u-b-verw", r.uur.b ? u(r.uur.b.verwacht) : "-");
  }
}

[...calcFields, "aantal", "winst_pct", "vaste_prijs", "naam"].forEach(id => $("#" + id).addEventListener("input", recalc));
$("#prijs_bron").addEventListener("change", recalc);
$("#zelf_ontworpen").addEventListener("change", () => {
  $("#ontwerp-fields").classList.toggle("hidden", !$("#zelf_ontworpen").checked); recalc();
});
$("#fout-auto").onclick = () => {
  const g = currentInput().filaments.reduce((a, f) => a + f.gram, 0);
  let v = 0;
  for (const [lim, p] of state.settings.foutmarge_staffel) { if (g <= lim) { v = p; break; } v = p; }
  $("#foutmarge_pct").value = v; recalc();
};
const EMPTY_INPUT = { print_min: 0, stuks_per_plaat: 1, eenheid: "stuk", onderdelen_per_set: 2, foutmarge_pct: 0, ontwerp_min: 0, verwacht_aantal: 1,
                      testprint_min: 0, testprint_gram: 0, zelf_ontworpen: false, filaments: [], toebehoren: [] };
$("#calc-clear").onclick = () => setInput({ input: EMPTY_INPUT, aantal: 1, winst_pct: 25, vaste_prijs_stuk: 0, prijs_bron: "A" });

$("#save-product").onclick = async () => {
  const p = calcPayload();
  if (!p.naam) { toast("Vul eerst een productnaam in"); return; }
  const r = await api("POST", "/api/products", p);
  state.productId = r.id;
  toast(`'${p.naam}' opgeslagen`);
};

$("#to-doc").onclick = async () => {
  await doCalc();
  if ($("#prijs_bron").value === "B" && !lastCalc.b) { toast("Vul bij B een prijs per stuk in"); return; }
  await addLineToDoc(omschrijving($("#naam").value.trim() || "Custom 3D print", currentInput()), lastCalc.aantal, lastCalc.prijs_per_stuk);
};

// ---------------------------------------------------------------------- slices
// "30-11 01:34 – Cosmic rune magneet 40mm2 – 0.20mm Standard – 00:23:31 – 6,35 g"
function sliceLabel(s) {
  const d = new Date(s.geexporteerd_op || s.ontvangen || ""), p = n => String(n).padStart(2, "0");
  let datum = "";
  if (!isNaN(d)) {
    datum = `${p(d.getDate())}-${p(d.getMonth() + 1)}`;
    if (d.getFullYear() !== new Date().getFullYear()) datum += `-${String(d.getFullYear()).slice(2)}`;
    datum += ` ${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  const profiel = (s.process_profiel || "").replace(/\s*exportlog\b/ig, "").trim();
  const secs = s.printtijd_totaal_s || s.printtijd_model_s;
  const delen = [datum, s.project || "onbekend", profiel,
                 secs ? minNaarDuur(secs / 60) : "", s.totaal_gram ? gram2(s.totaal_gram) : ""];
  return delen.filter(Boolean).join(" – ") + ((s.keer_gesliced || 1) > 1 ? ` (${s.keer_gesliced}×)` : "");
}
async function loadSlices(keep = true) {
  const sel = $("#slice-select"), prev = sel.value;
  state.slices = await api("GET", "/api/slices");
  sel.innerHTML = state.slices.length ? state.slices.map(s => {
    return `<option value="${s.id}">${esc(sliceLabel(s))}</option>`;
  }).join("") : `<option value="">(nog geen slices ontvangen)</option>`;
  if (keep && prev && state.slices.some(s => String(s.id) === prev)) sel.value = prev;
}
$("#slice-refresh").onclick = () => loadSlices();
let sliceObjecten = [], lastSelCount = 0, opsHandmatig = false;
function geselecteerd() { return $$("#obj-table input:checked").length; }
function perPlaatVoor(n, eenheid, ops, fallback) {
  if (!n) return fallback;                       // hele plaat: zelf invullen
  if (n === 1) return 1;
  return eenheid === "set" ? Math.max(1, Math.floor(n / Math.max(1, ops))) : n;
}
function updateUnits() {
  const set = $("#eenheid").value === "set";
  $("#lbl-set").classList.toggle("hidden", !set);
  $("#lbl-per-plaat").textContent = set ? "Sets per plaat" : "Stuks per plaat";
  $$(".u").forEach(e => e.textContent = set ? "set" : "stuk");
  $$(".u-mv").forEach(e => e.textContent = set ? "sets" : "stuks");
  const n = geselecteerd(), ops = Math.max(1, Math.round(num($("#onderdelen_per_set").value, 1)));
  let hint = "";
  if (n > 1) {
    const per = num($("#stuks_per_plaat").value, 1);
    hint = set ? `${n} objecten aangevinkt → ${per} ${per === 1 ? "set" : "sets"} van ${ops} per plaat`
               : `${n} objecten aangevinkt → ${per} stuks per plaat`;
    if (set && n % ops) hint += ` (${n % ops} onderdeel/onderdelen over)`;
  } else if (set) hint = `Set van ${ops} onderdelen.`;
  $("#set-hint").textContent = hint;
}
function unitChanged() {
  const n = geselecteerd();
  if (n > 1) $("#stuks_per_plaat").value = perPlaatVoor(n, $("#eenheid").value,
                                                        Math.round(num($("#onderdelen_per_set").value, 1)), 1);
  updateUnits(); recalc();
}
$("#eenheid").addEventListener("change", () => {
  if ($("#eenheid").value === "set" && geselecteerd() > 1 && num($("#onderdelen_per_set").value) > geselecteerd())
    $("#onderdelen_per_set").value = geselecteerd();
  unitChanged();
});
$("#onderdelen_per_set").addEventListener("input", () => { opsHandmatig = true; unitChanged(); });
$("#stuks_per_plaat").addEventListener("input", updateUnits);
function omschrijving(naam, inp) {
  return inp && inp.eenheid === "set" ? `${naam} (set van ${inp.onderdelen_per_set})` : naam;
}
async function applySlice(useSliceName) {
  const id = $("#slice-select").value; if (!id) return;
  let ids = $$("#obj-table input:checked").map(i => i.value);
  // Maar één object op de plaat: dat object is het product (naam van het object i.p.v. het project)
  const sl = (state.slices || []).find(s => String(s.id) === id);
  if (!ids.length && sl && (sl.objecten || []).length === 1) ids = [String(sl.objecten[0].id)];
  const j = await api("GET", `/api/slices/${id}/input` + (ids.length ? `?objecten=${ids.join(",")}` : ""));
  const naam = ids.length ? j.naam : ($("#naam").value.trim() && !useSliceName ? $("#naam").value.trim() : (j.project || ""));
  const sel = ((sl && sl.objecten) || sliceObjecten).filter(o => ids.includes(String(o.id)));
  const zelfde = sel.length > 1 && sel.every(o => o.naam === sel[0].naam);
  const cur = currentInput();
  let eenheid = cur.eenheid, ops = cur.onderdelen_per_set;
  if (sel.length > 1 && !zelfde && (eenheid !== "set" || !opsHandmatig)) { eenheid = "set"; ops = sel.length; }
  if (sel.length > 1 && zelfde && lastSelCount <= 1) eenheid = "stuk";
  if (sel.length <= 1) eenheid = sel.length ? "stuk" : eenheid;
  if (eenheid === "set" && ops > sel.length && sel.length > 1) ops = sel.length;
  lastSelCount = sel.length;
  const perPlaat = perPlaatVoor(sel.length, eenheid, ops, cur.stuks_per_plaat);
  setInput({ naam, input: { ...cur, ...j.input, printer_id: cur.printer_id, toebehoren: cur.toebehoren, eenheid, onderdelen_per_set: ops, stuks_per_plaat: perPlaat } });
  state.productId = null;
  return j;
}
// Gram altijd met 2 decimalen, zoals Bambu Studio: 4.1 -> "4,10 g"
function gram2(v) { return (Math.round((+v || 0) * 100) / 100).toFixed(2).replace(".", ",") + " g"; }
// "Purged 1,11 g · Tower 1,15 g" (zelfde namen als 'Slicing Result' in Bambu Studio)
function afvalLabel(afval) {
  const som = k => Math.round(afval.reduce((a, r) => a + (r[k] || 0), 0) * 100) / 100;
  if (!afval.some(r => "purged" in r)) return "purge, prime tower";   // oudere slices
  const g = gram2;
  return `Purged ${g(som("purged"))} · Tower ${g(som("tower"))}`;
}
function renderObjecten(objs, afval) {
  sliceObjecten = objs || [];
  // Geen namen ("Object 306")? Dan de tip opvallend maken: Ctrl+S in Bambu Studio vult ze aan.
  $("#slice-tip").classList.toggle("warn", sliceObjecten.some(o => String(o.naam).startsWith("Object ")));
  $("#obj-box").classList.toggle("hidden", sliceObjecten.length < 1);
  // Eén object: geen vinkje nodig, dat object is het product
  const enkel = sliceObjecten.length === 1;
  $("#obj-titel").textContent = enkel ? "Object op de plaat" : "Objecten op de plaat";
  $("#obj-uitleg").classList.toggle("hidden", enkel);
  $("#obj-table tbody").innerHTML = sliceObjecten.map(o => `
    <tr><td style="width:30px">${enkel ? "" : `<input type="checkbox" value="${esc(o.id)}">`}</td>
      <td>${esc(o.naam)}</td>
      <td>${o.filamenten.map(r => `<span class="swatch" title="${esc(r.kleur || "")} ${esc(r.gram)} g" style="--c:${esc(r.kleur || "#ccc")}"></span>`).join(" ")}</td>
      <td class="r">${gram2(o.gram)}</td></tr>`).join("") +
    ((afval || []).length ? `<tr class="afval-row"><td></td><td>Afval: ${afvalLabel(afval)}</td>
      <td>${afval.map(r => `<span class="swatch" title="${esc(r.kleur || "")} ${esc(r.gram)} g" style="--c:${esc(r.kleur || "#ccc")}"></span>`).join(" ")}</td>
      <td class="r">${gram2(afval.reduce((a, r) => a + (r.gram || 0), 0))}</td></tr>` : "") +
    // Totaal van de hele plaat (objecten + afval), zoals 'Total' in Bambu Studio
    `<tr class="totaal-row"><td></td><td>Totaal plaat</td><td></td>
      <td class="r">${gram2(sliceObjecten.reduce((a, o) => a + (+o.gram || 0), 0) +
                             (afval || []).reduce((a, r) => a + (+r.gram || 0), 0))}</td></tr>`;
  $$("#obj-table input").forEach(i => i.addEventListener("change", () => applySlice(false)));
}
// Objectnamen ontbreken (oranje tip)? Zodra de gebruiker naar Bambu Studio gaat om op Ctrl+S
// te drukken (pagina uit beeld), elke 3 s kijken of de namen binnen zijn, maximaal 1 minuut.
let naamPoll = null;
function stopNaamPoll() { clearInterval(naamPoll); naamPoll = null; }
function startNaamPoll() {
  const id = $("#slice-select").value;
  if (naamPoll || !id || !$("#slice-tip").classList.contains("warn")) return;
  const eind = Date.now() + 60000;
  naamPoll = setInterval(async () => {
    if (Date.now() > eind || $("#slice-select").value !== id || !$("#slice-tip").classList.contains("warn"))
      return stopNaamPoll();
    let s;
    try { s = (await api("GET", "/api/slices")).find(x => String(x.id) === id); } catch { return; }
    if (!s || !(s.objecten || []).length || s.objecten.some(o => String(o.naam).startsWith("Object "))) return;
    stopNaamPoll();
    await loadSlices();
    const ids = $$("#obj-table input:checked").map(i => i.value);
    renderObjecten(s.objecten, s.overig || []);
    $$("#obj-table input").forEach(i => { i.checked = ids.includes(i.value); });
    if (ids.length || s.objecten.length === 1) await applySlice(false);
    toast("Objectnamen bijgewerkt");
  }, 3000);
}
window.addEventListener("blur", startNaamPoll);
document.addEventListener("visibilitychange", () => { if (document.hidden) startNaamPoll(); });

$("#slice-use").onclick = async () => {
  const j = await applySlice(true);
  if (j) { renderObjecten(j.objecten, j.afval); toast("Slice geladen"); }
};
$("#slice-select").addEventListener("change", () => { renderObjecten([]); lastSelCount = 0; opsHandmatig = false; });
$("#slice-del").onclick = async () => {
  const id = $("#slice-select").value; if (!id || !confirm("Deze slice uit de lijst verwijderen?")) return;
  await api("DELETE", `/api/slices/${id}`); loadSlices(false);
};

// ====================================================================== producten
async function loadProducts() {
  state.products = await api("GET", "/api/products");
  const tb = $("#prod-table tbody");
  tb.innerHTML = state.products.length ? "" : `<tr><td colspan="6" class="hint">Nog geen producten opgeslagen.</td></tr>`;
  state.products.forEach(p => {
    const b = p.berekend, tr = document.createElement("tr");
    tr.innerHTML = `<td>${esc(p.naam)}</td><td class="r">${euro(b.kost.kostprijs_per_stuk)}</td><td class="r">${b.aantal}${p.input && p.input.eenheid === "set" ? " sets" : ""}</td>
      <td class="r">${euro(b.prijs_per_stuk)}</td><td class="r">${pct(b.winst_pct)}</td>
      <td class="r"><button class="ghost" data-a="open">Openen</button> <button class="ghost" data-a="doc">+ Document</button>
      <button class="x" data-a="del" title="Verwijderen">✕</button></td>`;
    $("[data-a=open]", tr).onclick = () => { setInput(p); showTab("calc"); };
    $("[data-a=doc]", tr).onclick = () => addLineToDoc(omschrijving(p.naam, p.input), b.aantal, b.prijs_per_stuk);
    $("[data-a=del]", tr).onclick = async () => {
      if (!confirm(`'${p.naam}' verwijderen?`)) return;
      await api("DELETE", `/api/products/${p.id}`); loadProducts();
    };
    tb.appendChild(tr);
  });
  $("#d-prod").innerHTML = state.products.map((p, i) => `<option value="${i}">${esc(p.naam)}</option>`).join("");
}

// ====================================================================== documenten
async function loadDocs(selectId) {
  state.docs = await api("GET", "/api/documents");
  const tb = $("#doc-table tbody");
  tb.innerHTML = state.docs.length ? "" : `<tr><td colspan="4" class="hint">Nog geen offertes of facturen.</td></tr>`;
  state.docs.forEach(d => {
    const tr = document.createElement("tr");
    const k = d.klant || {};
    tr.innerHTML = `<td><span class="tag ${d.soort}">${d.soort === "offerte" ? "O" : "F"}</span>${esc(d.nummer)}</td>
      <td>${d.datum.split("-").reverse().join("-")}</td><td>${esc(k.bedrijf || k.naam || "")}</td>
      <td class="r">${euro(d.totalen.totaal)}</td>`;
    tr.classList.toggle("selected", state.doc && state.doc.id === d.id);
    tr.onclick = () => openDoc(d);
    tb.appendChild(tr);
  });
  if (selectId) { const d = state.docs.find(x => x.id === selectId); if (d) openDoc(d); }
  if (!state.products.length) loadProducts();
}

function openDoc(d) {
  state.doc = JSON.parse(JSON.stringify(d));
  $("#doc-empty").classList.add("hidden"); $("#doc-form").classList.remove("hidden");
  $("#doc-title").textContent = (d.soort === "offerte" ? "Offerte " : "Factuur ") + d.nummer + (d.id ? "" : "  (nog niet opgeslagen)");
  $("#d-nummer").value = d.nummer; $("#d-datum").value = d.datum;
  $$("[data-k]").forEach(i => i.value = (d.klant || {})[i.dataset.k] || "");
  $("#line-table tbody").innerHTML = "";
  (d.regels || []).forEach(l => addDocLine(l.omschrijving, l.aantal, l.prijs));
  $("#d-aanpassingen").value = d.aanpassingen || 0; $("#d-korting").value = d.korting || 0;
  $("#d-opm").value = d.opmerkingen || "";
  $("#d-convert").classList.toggle("hidden", d.soort !== "offerte");
  $$("#doc-table tbody tr").forEach((tr, i) => tr.classList.toggle("selected", state.docs[i] && state.docs[i].id === d.id));
  docTotals();
}

function addDocLine(oms = "", aantal = 1, prijs = 0) {
  const tr = document.createElement("tr");
  tr.innerHTML = `<td><input value="${esc(oms)}"></td><td><input type="number" step="1" value="${aantal}"></td>
    <td><input type="number" step="0.01" value="${Number(prijs).toFixed(2)}"></td><td class="r"></td>
    <td><button class="x" title="Verwijderen">✕</button></td>`;
  $(".x", tr).onclick = () => { tr.remove(); docTotals(); };
  $$("input", tr).forEach(i => i.addEventListener("input", docTotals));
  $("#line-table tbody").appendChild(tr);
  docTotals();
}

function collectDoc() {
  const d = { ...state.doc };
  d.nummer = $("#d-nummer").value.trim(); d.datum = $("#d-datum").value;
  d.klant = {}; $$("[data-k]").forEach(i => d.klant[i.dataset.k] = i.value.trim());
  d.regels = $$("#line-table tbody tr").map(tr => {
    const [o, a, p] = $$("input", tr); return { omschrijving: o.value, aantal: num(a.value, 1), prijs: num(p.value) };
  }).filter(l => l.omschrijving.trim() || l.prijs);
  d.aanpassingen = num($("#d-aanpassingen").value); d.korting = num($("#d-korting").value);
  d.opmerkingen = $("#d-opm").value.trim();
  return d;
}

function docTotals() {
  if (!state.doc) return;
  let sub = 0;
  $$("#line-table tbody tr").forEach(tr => {
    const [, a, p] = $$("input", tr); const t = num(a.value) * num(p.value); sub += t;
    $("td.r", tr).textContent = euro(t);
  });
  const excl = sub + num($("#d-aanpassingen").value) - num($("#d-korting").value);
  const btwPct = state.settings.btw_pct || 0, btw = excl * btwPct / 100;
  $("#d-totals").innerHTML = `Subtotaal ${euro(sub)}` +
    (btwPct ? `<br>Excl. btw ${euro(excl)}<br>BTW ${pct(btwPct)} ${euro(btw)}` : "") +
    `<br><b>Totaal ${euro(excl + btw)}</b>`;
}
["#d-aanpassingen", "#d-korting"].forEach(id => $(id).addEventListener("input", docTotals));

async function newDoc(soort) {
  openDoc(await api("GET", `/api/documents/new/${soort}`));
}
$("#new-offerte").onclick = () => newDoc("offerte");
$("#new-factuur").onclick = () => newDoc("factuur");
$("#d-add-line").onclick = () => addDocLine();
$("#d-add-prod").onclick = () => {
  const p = state.products[$("#d-prod").value]; if (!p) return;
  addDocLine(omschrijving(p.naam, p.input), p.berekend.aantal, p.berekend.prijs_per_stuk);
};

async function saveDoc() {
  const d = collectDoc();
  const r = await api("POST", "/api/documents", d);
  d.id = r.id; state.doc = d;
  await loadDocs(r.id);
  return d;
}
$("#d-save").onclick = async () => { await saveDoc(); toast("Opgeslagen"); };
$("#d-print").onclick = async () => { const d = await saveDoc(); window.open(`/document/${d.id}`, "_blank"); };
$("#d-convert").onclick = async () => {
  const d = await saveDoc();
  const r = await api("POST", `/api/documents/${d.id}/factuur`);
  await loadDocs(r.id); toast("Factuur aangemaakt");
};
$("#d-delete").onclick = async () => {
  if (!state.doc) return;
  if (state.doc.id) {
    if (!confirm(`${state.doc.nummer} verwijderen?`)) return;
    await api("DELETE", `/api/documents/${state.doc.id}`);
  }
  state.doc = null; $("#doc-form").classList.add("hidden"); $("#doc-empty").classList.remove("hidden");
  loadDocs();
};

async function addLineToDoc(oms, aantal, prijs) {
  showTab("docs");
  if (!state.doc) await newDoc("offerte");
  addDocLine(oms, aantal, Math.round(prijs * 100) / 100);
  toast("Regel toegevoegd — vergeet niet op te slaan");
}

// ====================================================================== start
(async function init() {
  await loadMe();
  await loadSettings();
  setInput({ input: {} });
  await loadSlices();
  setInterval(() => { if ($("#tab-calc").classList.contains("active")) loadSlices(); }, 15000);
  const tab = location.hash.slice(1);
  if (["products", "docs", "settings", "account"].includes(tab)) showTab(tab);
})();
