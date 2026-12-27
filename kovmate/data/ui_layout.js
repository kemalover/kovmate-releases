// kovmate arayüzü, yerleşim katmanı (26.12). kovmate_setup.py bu dosyayı setup_ui.html'nin içine yazar.
//
// Kullanıcı: "genel yaklaşımımız 2 sayfa düzeni üzerine olacak. sekmeli/Tek Sayfa", "bir menü için iki düzene de geçebileceği
// şekilde oluşturulmalı. Menünün kendisini tasarlarken onun yerleşimi ayrı bir modülde ele alınarak oluşturulmalı".
// Üç katman:
//   1. İçerik (setup_ui.html, page… işlevleri): sayfa yalnız bölümlerini tanımlar, hangi düzende olduğunu bilmez.
//   2. Yerleşim (bu dosya): bölümleri tercihe göre sekme ya da alt alta dizer; sağ üstteki anahtar ve bölüme gitme buradadır.
//   3. Görünüm (setup_ui.html <style>, "Yerleşim katmanı" bölümü ve renk değişkenleri).
//
// Bölüm = [kimlik, ad, içeriği üreten işlev]. Yeni bir menü:
//   function pageOrnek() {
//     return menuPage({ id: "ornek", lead: açıklama, key: "ornekTab", sections: [
//       ["bir", ad1, birinciKart], ["iki", ad2, ikinciKart]] });
//   }
// S[key] = seçili bölüm. Birlikte görülmesi gerekenler (durum, uyarı, komut çıktısı) bölüm değil, before / after'dır.

// Seçim menü başına hatırlanır (kullanıcı: "her menuyu ayrı ayrı ele alacaktık"): { <menü>: "tabs" | "page" }; "*" = eski tek seçim,
// kendi seçimi olmayan menülerde geçerli
function layoutPrefs() { const l = (S.prefs || {}).page_layout; return typeof l === "string" ? { "*": l } : l || {}; }
function onePage() { const l = layoutPrefs(); return (l[navPage(S.page)] || l["*"]) === "page"; }
async function setPageLayout(v) {
  const l = Object.assign({}, layoutPrefs(), { [navPage(S.page)]: v });
  S.prefs = Object.assign({}, S.prefs, { page_layout: l }); renderPage();
  try { await api("/api/prefs", { prefs: { page_layout: l } }); } catch (e) { toast(e.message, 4000); }
}
// Kayan düğme, yalnız simgeler (kullanıcı: "kayan düğme sadece simge ... hem göze batmıyor hem de basınca ne olduğunu anlıyor"):
// tıklama ve Boşluk/Enter diğerine geçer, sürükleme ve ← → seçer. Sayfa yeniden çizildiği için kayma eski yerden başlatılır.
// o: cls (sınıf, sayfada tek), on, label (ekran okuyucu), icons ve tips ([sol, sağ]), set(sağ mı)
const slideWas = {};
function slideSwitch(o) {
  const on = o.on, W = 30, thumb = h("i"), at = (x) => { thumb.style.transform = `translateX(${x}px)`; };
  const pick = (v) => { if (v !== on) { slideWas[o.cls] = on; o.set(v); const n = document.querySelector("." + o.cls); if (n) n.focus({ preventScroll: true }); } else at(v ? W : 0); };
  let from = null, dx = 0;
  const el = h("button", { type: "button", class: "slidesw " + o.cls + (on ? " right" : ""), role: "switch", "aria-checked": String(on), "aria-label": o.label,
    onclick: () => { if (Math.abs(dx) > 3) dx = 0; else pick(!on); },
    onkeydown: (e) => { if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); pick(e.key === "ArrowRight"); } },
    onpointerdown: (e) => { if (e.button) return; from = e.clientX; dx = 0; el.setPointerCapture(e.pointerId); },
    onpointermove: (e) => { if (from == null) return; dx = e.clientX - from; if (Math.abs(dx) > 3) { el.classList.add("drag"); at(Math.max(0, Math.min(W, (on ? W : 0) + dx))); } },
    onpointerup: () => { if (from == null) return; from = null; el.classList.remove("drag"); if (Math.abs(dx) > 3) pick((on ? W : 0) + dx > W / 2); },
    onpointercancel: () => { from = null; dx = 0; el.classList.remove("drag"); at(on ? W : 0); } },
    thumb, o.icons.map((n, k) => h("span", { title: o.tips[k] }, icon(n, 16))));
  const start = slideWas[o.cls] == null ? on : slideWas[o.cls]; delete slideWas[o.cls];
  at(start ? W : 0);
  if (start !== on) requestAnimationFrame(() => requestAnimationFrame(() => at(on ? W : 0)));
  return el;
}
function layoutSwitch() {
  return slideSwitch({ cls: "layoutsw", on: onePage(), label: T("Tek sayfa"), icons: ["laytabs", "laypage"],
    tips: [T("Sekmeli: bölümler sekmelerde"), T("Tek sayfa: bölümler alt alta")], set: (v) => setPageLayout(v ? "page" : "tabs") });
}

// Çerçeve türü: bölümün kendi çerçevesi ve başlığı var mı?
//   card  : her bölüm başlığı (h2) olan bir kart; sekmede kartın başlığının yerine sekmeler gelir
//   plain : bölüm kendi kart(lar)ını getirir, sekmeler üstte
//   box   : bölümlerin kartlarını ortak bir çerçeve toplar (sayfanın ana sekmeleri)
//   inner : bir kartın içindeki başlıksız parçalar
const SECTION_FRAMES = {
  card: {
    tab(bar, el) { const t = el.querySelector("h2"); if (t) t.remove(); el.classList.add("tabcard"); el.prepend(bar); return el; },
    page(l, el) { return el; }, stack: "cardstack" },
  plain: {
    tab(bar, el) { return h("div", {}, bar, el); },
    page(l, el) { const t = el.querySelector("h2"); return h("div", {}, t && t.textContent === l ? null : h("div", { class: "grouphead" }, l), el); } },
  box: {
    tab(bar, el) { bar.classList.add("dtabs"); return h("div", {}, bar, h("section", { class: "groupbox tabbox" }, el)); },
    page(l, el) { return h("section", { class: "groupbox" }, h("div", { class: "grouphead" }, l), el); } },
  inner: {
    tab(bar, el) { return h("div", {}, bar, el); },
    page(l, el) { return h("div", { class: "innersec" }, h("div", { class: "subhead" }, l), el); } },
};
// Adım adım (ilk kurulum): düzen tercihi ne olursa olsun tek bölüm görünür, altında Geri / İleri; son adımda finish() düğmesi.
// Kullanıcı: ilk kurulum hep sekmeli, "İleri / Geri" yalnız ilk kurulumda
function stepSections(key, list, finish) {
  const k = Math.max(0, list.findIndex((t) => t[0] === S[key])), el = list[k][2]();
  const to = (n) => { S[key] = list[n][0]; renderPage(); document.getElementById("main").scrollTop = 0; };
  const t = el.querySelector("h2"); if (t) t.textContent = (k + 1) + ". " + list[k][1];
  el.prepend(h("div", { class: "wsteps" }, list.map(([id, l], n) => h("button", { type: "button", class: "wstep" + (n < k ? " done" : n === k ? " cur" : ""),
    "aria-current": n === k ? "step" : null, onclick: () => to(n) }, (n < k ? "✓ " : "") + (n + 1) + ". " + l))));
  el.append(h("div", { class: "wfoot" }, h("button", { class: "btn", disabled: k ? null : "", onclick: () => to(k - 1) }, "← " + T("Geri")),
    k < list.length - 1 ? h("button", { class: "btn primary", onclick: () => to(k + 1) }, T("İleri") + " →") : finish()));
  return el;
}
// her sekme çubuğunda şu an görünen bölüm (S[key] hiç seçim yapılmadıysa boştur)
const tabNow = {};
// opts: finish (verilirse adım adım), frame (yoksa card), def (seçim yokken açılacak bölüm), stack (tek sayfada kartların dizilişi; ör. "cmdgrid")
function sections(key, list, opts) {
  const o = opts || {}, F = SECTION_FRAMES[o.frame || "card"];
  if (o.finish) return stepSections(key, list, o.finish);
  if (list.length === 1 && F === SECTION_FRAMES.card) return list[0][2]();
  if (onePage()) return h("div", { class: o.stack || F.stack || "", "data-tabs": "" },
    list.map(([id, l, make]) => { const el = F.page(l, make()); el.setAttribute("data-tab", id); return el; }));
  const cur = list.find((t) => t[0] === (S[key] || o.def)) || list[0];
  tabNow[key] = cur[0];
  const bar = h("div", { class: "tabs tabs-" + key, "data-tabs": "" }, list.map(([id, l]) => h("button", { class: id === cur[0] ? "on" : "", onclick: () => { S[key] = id; renderPage(); } }, l)));
  return F.tab(bar, cur[2]());
}
// hazır kartlardan bölüm listesi: ad kartın başlığından
function cardSections(cards) { return cards.map((c) => { const t = c.querySelector("h2").textContent; return [t, t, () => c]; }); }

// Bütün bir menü: başlık, her düzende görünenler (before / after) ve bölümler
function menuPage(p) {
  const many = (x) => (x == null ? [] : Array.isArray(x) ? x : [x]).filter((e) => e != null && e !== "");
  return h("div", {}, ...pageHeader(p.id, p.lead), ...many(p.before),
    p.sections && p.sections.length ? sections(p.key, p.sections, p) : null, ...many(p.after));
}

// başka yerden bir bölüme götürür: sekmeyi seçer, tek sayfada oraya kaydırır
function openTab(key, id) { S[key] = id; S.jump = id; }
// renderPage her çizimde çağırır: sekmelenen bölümü olan sayfada anahtar, beklenen bölüme kaydırma
function finishLayout(main, content) {
  if (content.querySelector("[data-tabs]")) content.prepend(layoutSwitch());
  if (!S.jump) return;
  const el = onePage() && content.querySelector(`[data-tab="${S.jump}"]`); S.jump = null;
  if (el) setTimeout(() => el.scrollIntoView({ block: "start" }), 0);
}
