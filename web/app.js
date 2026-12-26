import { $, $$, h, ic, lien, lire, agir, dire, avecBouton, euros, nombre, ilya, etat, largeurs } from "./base.js";

const SITES = { vinted: "Vinted", ebay: "eBay", leboncoin: "Leboncoin" };
const PAS = 60;
let reglages = null;
let limite = PAS;
let dernierPassage;
let actif = false;

/* --- Annonces --- */

function annonce(o, seuil) {
  const url = lien(o.url);
  const photo = lien(o.photo);
  const infos = [
    SITES[o.source] || o.source, o.condition, o.location,
    o.rating == null ? "" : o.reviews ? `vendeur ${String(o.rating).replace(".", ",")}/5, ${nombre(o.reviews)} avis` : "vendeur sans avis",
    ilya(o.posted_at || o.found_at),
  ].filter(Boolean).map(h).join(" · ");
  const decote = o.reference == null
    ? "pas encore de cote"
    : o.discount > 0
      ? `${Math.round(o.discount)} % sous ${euros(o.reference)}`
      : `${Math.abs(Math.round(o.discount))} % au-dessus de ${euros(o.reference)}`;

  return `<li data-uid="${h(o.uid)}">
    <div class="note ${o.score >= seuil ? "haute" : ""}"><b>${o.score}</b><span class="lecteur">sur 100</span><span class="jauge"><i data-largeur="${o.score}"></i></span></div>
    <div class="photo">${photo ? `<img src="${photo}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ic("package")}</div>
    <div class="corps">
      <h3>${url ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${h(o.title)}</a>` : h(o.title)}</h3>
      <p class="infos">${infos}</p>
      ${o.flags.length ? `<ul class="drapeaux">${o.flags.map((f) => `<li>${ic("triangle-alert")}${h(f)}</li>`).join("")}</ul>` : ""}
      <details><summary>Pourquoi cette note</summary>
        <ul>${(o.reasons.length ? o.reasons : ["aucun point fort relevé"]).map((r) => `<li>${h(r)}</li>`).join("")}</ul>
        ${o.description ? `<p>${h(o.description)}</p>` : ""}
      </details>
    </div>
    <div class="prix">
      <b>${euros(o.total_price)}</b>
      <span class="decote ${o.discount >= 10 && !o.flags.length ? "bonne" : ""}">${decote}</span>
      <div class="outils">
        <button class="bouton carre" type="button" data-champ="kept" aria-pressed="${o.kept ? "true" : "false"}" aria-label="Garder cette annonce" title="Garder">${ic("star")}</button>
        <button class="bouton carre" type="button" data-champ="hidden" aria-label="Masquer cette annonce" title="Masquer">${ic("eye-off")}</button>
      </div>
    </div>
  </li>`;
}

async function chargerAnnonces() {
  const champs = new URLSearchParams(new FormData($("#filtres")));
  champs.set("limite", limite);
  const { total, offres } = await lire(`/api/offres?${champs}`);
  const ouverts = new Set($$("#annonces details[open]").map((d) => d.closest("li").dataset.uid));
  const filtre = ["texte", "source", "gardees"].some((c) => champs.get(c)) || champs.get("min") !== "0";
  $("#compte").textContent = total ? `${nombre(total)} annonce${total > 1 ? "s" : ""}` : "";
  $("#annonces").innerHTML = offres.length
    ? offres.map((o) => annonce(o, reglages?.min_score ?? 55)).join("")
    : `<div class="vide"><h2>${filtre ? "Aucune annonce avec ces filtres" : "Aucune annonce pour l'instant"}</h2><p>${filtre ? "Élargissez la recherche ou baissez la note minimale." : "Cliquez sur « Un passage » pour lire les annonces une fois, ou sur « Surveiller » pour recommencer tout seul."}</p></div>`;
  for (const li of $$("#annonces > li")) if (ouverts.has(li.dataset.uid)) $("details", li).open = true;
  for (const img of $$("#annonces img")) img.addEventListener("error", () => { img.parentElement.innerHTML = ic("package"); }, { once: true });
  largeurs($("#annonces"));
  $("#plus").hidden = total <= offres.length;
}

/* --- État général --- */

async function chargerEtat() {
  let e;
  try { e = await lire("/api/etat"); } catch (err) {
    $("#etat").innerHTML = etat("grave", err.message);
    return;
  }
  actif = e.actif;
  $("#demo").hidden = !e.demo;
  $("#etat").innerHTML = e.en_cycle ? etat("neutre", "Lecture des annonces en cours")
    : e.erreur ? etat("grave", e.erreur)
    : e.actif ? etat("bon", `Surveillance active, toutes les ${e.periode} s`)
    : etat("neutre", "En pause");
  const marche = $("#marche");
  marche.innerHTML = e.actif ? `${ic("square")}Arrêter` : `${ic("play")}Surveiller`;
  marche.classList.toggle("plein", !e.actif);
  $("#passage").disabled = e.en_cycle;

  $("#c-vues").textContent = nombre(e.chiffres.vues_24h);
  $("#c-bonnes").textContent = nombre(e.chiffres.bonnes_24h);
  $("#c-gardees").textContent = nombre(e.chiffres.gardees);
  $("#c-cotes").textContent = nombre(e.chiffres.cotes);
  $("#c-dernier").textContent = ilya(e.dernier);

  const c = e.canaux;
  $("#canaux").innerHTML = [
    ["Discord", c.discord], ["Téléphone (ntfy)", c.ntfy], ["Mail", c.mail],
    ["Source eBay", c.ebay], ["Source Leboncoin", c.leboncoin],
  ].map(([nom, ok]) => `<li><span>${nom}</span>${ok ? etat("bon", "configuré") : etat("neutre", "non configuré")}</li>`).join("");

  const journal = $("#journal");
  const enBas = journal.scrollHeight - journal.scrollTop - journal.clientHeight < 30;
  journal.textContent = e.journal.join("\n") || "Rien pour l'instant.";
  if (enBas) journal.scrollTop = journal.scrollHeight;

  if (e.dernier !== dernierPassage) {
    dernierPassage = e.dernier;
    await Promise.all([chargerAnnonces(), chargerCotes()]);
  }
}

async function chargerCotes() {
  const { cotes } = await lire("/api/cotes");
  $("#cotes").innerHTML = cotes.length
    ? `<table><thead><tr><th>Modèle</th><th class="nombre">Médiane</th><th class="nombre">Vues</th></tr></thead><tbody>${cotes.map((c) =>
      `<tr><td>${h(c.modele.split("|").slice(1).join(" ").replaceAll("-", " "))}<span class="discret"> ${euros(c.mini)} à ${euros(c.maxi)}</span></td><td class="nombre">${euros(c.mediane)}</td><td class="nombre">${c.annonces}</td></tr>`).join("")}</tbody></table>`
    : `<p class="discret">Il faut au moins 5 annonces d'un même modèle pour calculer une médiane.</p>`;
}

/* --- Réglages --- */

function dessinerReglages() {
  const mots = reglages.keywords;
  $("#n-recherches").textContent = `${mots.filter((k) => k.enabled).length} actives`;
  $("#recherches").innerHTML = mots.map((k, i) => {
    const bornes = [k.min_price != null ? `dès ${euros(k.min_price)}` : "", k.budget_max != null ? `jusqu'à ${euros(k.budget_max)}` : ""].filter(Boolean).join(", ");
    return `<li class="${k.enabled ? "" : "pause"}" data-i="${i}">
      <input type="checkbox" ${k.enabled ? "checked" : ""} aria-label="Activer la recherche ${h(k.keyword)}">
      <span><b>${h(k.keyword)}</b><span class="discret">${k.sources.map((s) => SITES[s]).join(", ")}${bornes ? ` · ${bornes}` : ""}</span></span>
      <button class="bouton carre" type="button" aria-label="Supprimer la recherche ${h(k.keyword)}">${ic("trash-2")}</button></li>`;
  }).join("") || `<li><span></span><span class="discret">Aucune recherche : ajoutez-en une ci-dessous.</span></li>`;
  const f = $("#seuils");
  for (const nom of ["min_score", "min_score_push", "min_score_mail", "seller_min_rating"]) f[nom].value = reglages[nom] ?? "";
  f.alerts_enabled.checked = reglages.alerts_enabled;
}

async function enregistrer(changement, message) {
  const r = await agir("/api/reglages", changement);
  reglages = r.reglages;
  dessinerReglages();
  dire(message || r.message);
}

$("#recherches").addEventListener("click", (ev) => {
  const bouton = ev.target.closest("button");
  if (!bouton) return;
  const i = +bouton.closest("li").dataset.i;
  const nom = reglages.keywords[i].keyword;
  avecBouton(bouton, () => enregistrer({ keywords: reglages.keywords.filter((_, j) => j !== i) }, `« ${nom} » supprimée.`));
});
$("#recherches").addEventListener("change", async (ev) => {
  const i = +ev.target.closest("li").dataset.i;
  try {
    await enregistrer({ keywords: reglages.keywords.map((k, j) => (j === i ? { ...k, enabled: ev.target.checked } : k)) });
  } catch (e) { dire(e.message, true); dessinerReglages(); }
});
$("#ajout").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const d = new FormData(f);
  avecBouton(ev.submitter, async () => {
    await enregistrer({ keywords: [...reglages.keywords, {
      keyword: d.get("keyword"), min_price: d.get("min_price"), budget_max: d.get("budget_max"),
      sources: d.getAll("sources"), enabled: true,
    }] }, "Recherche ajoutée, prise en compte au prochain passage.");
    f.reset();
  });
});
$("#seuils").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = ev.target;
  avecBouton(ev.submitter, () => enregistrer({
    alerts_enabled: f.alerts_enabled.checked, min_score: f.min_score.value, min_score_push: f.min_score_push.value,
    min_score_mail: f.min_score_mail.value, seller_min_rating: f.seller_min_rating.value,
  }).then(chargerAnnonces));
});

/* --- Actions --- */

$("#marche").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => {
  dire((await agir(actif ? "/api/arreter" : "/api/demarrer")).message);
  await chargerEtat();
}));
$("#passage").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => {
  await agir("/api/passage");
  await chargerEtat();
}));
$("#tester").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => {
  const { resultats } = await agir("/api/tester");
  for (const [canal, ok] of Object.entries(resultats)) dire(`${canal} : ${ok ? "message envoyé" : "échec, voir le journal"}`, !ok);
}));
$("#annonces").addEventListener("click", (ev) => {
  const bouton = ev.target.closest("button[data-champ]");
  if (!bouton) return;
  const { champ } = bouton.dataset;
  const valeur = champ === "hidden" || bouton.getAttribute("aria-pressed") !== "true";
  avecBouton(bouton, async () => {
    await agir("/api/marquer", { uid: bouton.closest("li").dataset.uid, champ, valeur });
    await Promise.all([chargerAnnonces(), chargerEtat()]);
  });
});
let attente;
$("#filtres").addEventListener("input", () => {
  clearTimeout(attente);
  limite = PAS;
  attente = setTimeout(() => chargerAnnonces().catch((e) => dire(e.message, true)), 200);
});
$("#filtres").addEventListener("submit", (ev) => ev.preventDefault());
$("#plus").addEventListener("click", (ev) => { limite += PAS; avecBouton(ev.currentTarget, chargerAnnonces); });

reglages = (await lire("/api/reglages")).reglages;
dessinerReglages();
await chargerEtat();
setInterval(() => { if (!document.hidden) chargerEtat(); }, 3000);
