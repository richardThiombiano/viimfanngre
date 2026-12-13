(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  // menu mobile
  var mb = $("#menu-btn");
  if (mb) mb.addEventListener("click", function () { document.body.classList.toggle("menu-open"); });
  document.addEventListener("click", function (e) {
    if (document.body.classList.contains("menu-open") && !e.target.closest(".sidebar") && !e.target.closest("#menu-btn"))
      document.body.classList.remove("menu-open");
  });

  // retire la bordure rouge dès que le champ est corrigé
  ["input", "change"].forEach(function (ev) {
    document.addEventListener(ev, function (e) { if (e.target.classList) e.target.classList.remove("invalid"); });
  });

  // confirmations : fenêtre stylée. Options sur le formulaire : data-confirm (message),
  // data-confirm-title, data-confirm-ok (texte du bouton), data-confirm-kind="danger" | "primary"
  var ICONS = {
    danger: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.4 6.6a9 9 0 1 1-12.8 0M12 2v10"/></svg>',
    primary: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6L9 17l-5-5"/></svg>'
  };
  var dlg = null, lastFocus = null, onOk = null;
  function buildDialog() {
    dlg = document.createElement("div");
    dlg.className = "dlg";
    dlg.hidden = true;
    dlg.innerHTML = '<div class="dlg-backdrop" data-dlg="cancel"></div>' +
      '<div class="dlg-box" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title" aria-describedby="dlg-text">' +
      '<div class="dlg-icon"></div><h3 id="dlg-title"></h3><p id="dlg-text"></p>' +
      '<div class="dlg-actions"><button type="button" class="btn" data-dlg="cancel">Annuler</button>' +
      '<button type="button" class="btn" data-dlg="ok"></button></div></div>';
    document.body.appendChild(dlg);
    dlg.addEventListener("click", function (e) {
      var t = e.target.closest("[data-dlg]");
      if (!t) return;
      var ok = t.getAttribute("data-dlg") === "ok", run = onOk;
      closeDialog();
      if (ok && run) run();
    });
    document.addEventListener("keydown", function (e) {
      if (dlg.hidden) return;
      if (e.key === "Escape") { e.preventDefault(); closeDialog(); }
      if (e.key === "Tab") {  // le focus reste dans la fenêtre
        var b = $$(".dlg-actions .btn", dlg), i = b.indexOf(document.activeElement);
        e.preventDefault();
        b[(i + (e.shiftKey ? b.length - 1 : 1)) % b.length].focus();
      }
    });
  }
  function closeDialog() {
    dlg.hidden = true; onOk = null;
    document.body.classList.remove("dlg-open");
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  function askConfirm(form, done) {
    if (!dlg) buildDialog();
    var kind = form.getAttribute("data-confirm-kind") === "primary" ? "primary" : "danger";
    $(".dlg-icon", dlg).className = "dlg-icon " + kind;
    $(".dlg-icon", dlg).innerHTML = ICONS[kind];
    $("#dlg-title", dlg).textContent = form.getAttribute("data-confirm-title") || "Confirmer l'action";
    $("#dlg-text", dlg).textContent = form.getAttribute("data-confirm");
    var ok = $('[data-dlg="ok"]', dlg);
    ok.textContent = form.getAttribute("data-confirm-ok") || "Confirmer";
    ok.className = "btn " + (kind === "danger" ? "danger solid" : "primary");
    lastFocus = document.activeElement; onOk = done;
    dlg.hidden = false;
    document.body.classList.add("dlg-open");
    $('[data-dlg="cancel"].btn', dlg).focus();  // le bouton le plus sûr est sélectionné par défaut
  }
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (!f.getAttribute || !f.getAttribute("data-confirm") || f.__confirmed) return;
    e.preventDefault();
    askConfirm(f, function () { f.__confirmed = true; f.submit(); });
  });

  // impression ciblée : data-print="sticker" | "receipt"
  $$("[data-print]").forEach(function (b) {
    b.addEventListener("click", function () {
      document.body.setAttribute("data-print", b.getAttribute("data-print"));
      window.print();
    });
  });

  // âge calculé à partir de la date de naissance
  var ageOf = function (iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    if (!m) return null;
    var t = new Date(), a = t.getFullYear() - +m[1];
    if (t.getMonth() + 1 < +m[2] || (t.getMonth() + 1 === +m[2] && t.getDate() < +m[3])) a--;
    return a < 0 ? null : a;
  };
  var ageText = function (iso) { var a = ageOf(iso); return a === null ? "" : a + (a > 1 ? " ans" : " an"); };
  $$("input[type=date][name=birth_date]").forEach(function (inp) {
    var out = inp.parentNode.querySelector(".age-hint");
    var upd = function () { if (out) out.textContent = ageText(inp.value) ? "Âge : " + ageText(inp.value) : ""; };
    inp.addEventListener("input", upd); inp.addEventListener("change", upd); upd();
  });

  // aperçu de la photo choisie
  $$("input[type=file][data-preview]").forEach(function (inp) {
    inp.addEventListener("change", function () {
      var box = $(inp.getAttribute("data-preview")), f = inp.files && inp.files[0];
      if (!box || !f) return;
      if (["image/jpeg", "image/png", "image/webp"].indexOf(f.type) < 0) {
        window.alert("Format non pris en charge. Choisissez une photo JPEG, PNG ou WebP."); inp.value = ""; return;
      }
      if (f.size > 5 * 1024 * 1024) { window.alert("Photo trop lourde (5 Mo maximum)."); inp.value = ""; return; }
      var rd = new FileReader();
      rd.onload = function () {
        box.textContent = "";
        var img = document.createElement("img");
        img.alt = "Aperçu de la photo"; img.src = rd.result; box.appendChild(img);
      };
      rd.onerror = function () { window.alert("Impossible de lire cette photo."); };
      rd.readAsDataURL(f);
    });
  });

  // lignes de contacts d'urgence
  var list = $("#contacts"), tpl = $("#contact-tpl");
  if (list && tpl) {
    var max = parseInt(list.getAttribute("data-max"), 10) || 5;
    var addBtn = $("#add-contact");
    var refresh = function () {
      var rows = $$(".contact", list);
      rows.forEach(function (r) { $(".rm", r).hidden = rows.length === 1; });
      if (addBtn) addBtn.disabled = rows.length >= max;
      var c = $("#contact-count");
      if (c) c.textContent = rows.length + " / " + max;
    };
    var add = function () {
      if ($$(".contact", list).length >= max) return;
      list.appendChild(tpl.content.cloneNode(true));
      refresh();
      var last = $$(".contact", list).pop();
      if (last) $("input", last).focus();
    };
    if (addBtn) addBtn.addEventListener("click", add);
    list.addEventListener("click", function (e) {
      var rm = e.target.closest(".rm");
      if (rm) { rm.closest(".contact").remove(); refresh(); }
    });
    if (!$$(".contact", list).length) add(); else refresh();
  }

  // assistant d'enregistrement
  var wiz = $("#wizard");
  if (!wiz) return;
  var steps = $$(".wizard-step", wiz), marks = $$("#stepper li");
  var cur = 0;

  var show = function (i) {
    cur = i;
    steps.forEach(function (s, k) { s.classList.toggle("current", k === i); });
    marks.forEach(function (m, k) {
      m.classList.toggle("current", k === i);
      m.classList.toggle("done", k < i);
    });
    if (i === 2) recap();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  var valid = function (i) {
    var ok = true;
    $$("input, select", steps[i]).forEach(function (el) {
      if (!el.willValidate || el.disabled) return;
      if (!el.checkValidity()) { if (ok) el.reportValidity(); el.classList.add("invalid"); ok = false; }
      else el.classList.remove("invalid");
    });
    return ok;
  };

  var li = function (parent, text) {
    var l = document.createElement("li"); l.textContent = text; parent.appendChild(l);
  };
  var recap = function () {
    var v = function (n) { var el = wiz.elements[n]; return el ? el.value.trim() : ""; };
    var who = $("#recap-who"), cts = $("#recap-contacts");
    who.textContent = ""; cts.textContent = "";
    li(who, v("first_name") + " " + v("last_name"));
    li(who, "Téléphone : " + v("phone"));
    li(who, "Né(e) le : " + (v("birth_date") ? v("birth_date").split("-").reverse().join("/") + " (" + ageText(v("birth_date")) + ")" : "—"));
    li(who, "Pièce d'identité : " + (v("id_number") || "non renseignée"));
    var ph = $("#photo"), rp = $("#recap-photo");
    if (ph && ph.files[0]) { var pv = $("#photo-preview img"); if (pv) { rp.src = pv.src; rp.hidden = false; } else { rp.hidden = true; } } else { rp.hidden = true; }
    li(who, "Groupe sanguin : " + (v("blood_group") || "non renseigné"));
    li(who, "Allergie : " + (v("allergy") || "non renseignée"));
    $$(".contact", list).forEach(function (r) {
      var f = $$("input, select", r).map(function (x) { return x.value.trim(); });
      li(cts, f[0] + " (" + f[1] + ") · " + f[2]);
    });
  };

  $$("[data-next]", wiz).forEach(function (b) {
    b.addEventListener("click", function () { if (valid(cur)) show(cur + 1); });
  });
  $$("[data-prev]", wiz).forEach(function (b) {
    b.addEventListener("click", function () { show(cur - 1); });
  });

  // mode de paiement : opérateur et référence requis pour Mobile Money
  var mmBox = $("#mm-box"), ref = $("#reference");
  var syncPay = function () {
    var mm = !!(wiz.elements.method && wiz.elements.method.value === "mobile_money");
    mmBox.hidden = !mm; ref.required = mm; ref.disabled = !mm;
    $$("input[name=provider]", wiz).forEach(function (r) { r.required = mm; r.disabled = !mm; });
  };
  $$("input[name=method]", wiz).forEach(function (r) { r.addEventListener("change", syncPay); });
  syncPay();

  wiz.addEventListener("submit", function (e) {
    if (!valid(3)) { e.preventDefault(); return; }
    var b = $("#submit-btn");
    if (b) { b.disabled = true; b.lastChild.textContent = " Génération en cours…"; }
  });

  show(0);
})();
