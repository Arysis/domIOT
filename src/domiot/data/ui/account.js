// The accounts of the online studio (ADR 0026): one dialog, whose fields and words change
// with what the person came for. After each of these commands the page connects again,
// with its new session: the server then gives it the projects of the account.
"use strict";

const ACCOUNTS = "accounts" in document.documentElement.dataset;
const SESSION = "domiot-account";
let member = null;         // the account's name, once connected
let saveWaits = false;     // the account does not have the last change yet

const session = () => localStorage.getItem(SESSION) || "";

// Each screen of the dialog: its command, its fields, the links to others
const ACCOUNT_SCREENS = {
  log_in: { title: T("Se connecter"), go: T("Se connecter"), fields: ["name", "password"], links: ["sign_up", "recover"] },
  sign_up: { title: T("Créer un compte"), go: T("Créer mon compte"), fields: ["name", "password"], links: ["log_in"],
    text: T("Tes projets seront enregistrés en ligne, celui-ci compris. On garde ton pseudo, ton mot de passe sous une forme illisible, tes projets et la date de ta dernière visite. Rien d'autre : pas d'adresse e-mail. Tu peux tout effacer quand tu veux.") },
  recover: { title: T("Mot de passe oublié"), go: T("Changer le mot de passe"), fields: ["name", "code", "new"], links: ["log_in"],
    text: T("Il faut le code de secours affiché à la création du compte.") },
  member: { title: "", links: ["change_password", "delete_account"], go: T("Se déconnecter"), fields: [],
    text: T("Tes projets s'enregistrent tout seuls dans ton compte.") },
  change_password: { title: T("Changer le mot de passe"), go: T("Changer le mot de passe"), fields: ["password", "new"], links: ["member"] },
  delete_account: { title: T("Effacer mon compte"), go: T("Tout effacer"), fields: ["password"], links: ["member"],
    text: T("Ton compte et tous ses projets seront effacés du serveur, pour toujours. Télécharge avant ceux que tu veux garder.") },
  code: { title: T("Note ton code de secours"), go: T("C'est noté"), fields: [], links: [],
    text: T("C'est le seul moyen de retrouver ton compte si tu oublies ton mot de passe. Il ne sera plus affiché.") },
};
let accountScreen = "";

function showAccount(which) {
  accountScreen = which;
  const s = ACCOUNT_SCREENS[which];
  $("account-title").textContent = which === "member" ? member : s.title;
  $("account-text").textContent = s.text || "";
  for (const field of ["name", "code", "password", "new"]) {
    const used = s.fields.includes(field);
    $(`account-${field}-label`).hidden = !used;
    $(`account-${field}`).required = used;
    if (field !== "name") $(`account-${field}`).value = "";
  }
  $("account-password-word").textContent = which === "sign_up" ? T("Mot de passe (10 caractères ou plus)") : T("Mot de passe");
  $("account-password").autocomplete = which === "sign_up" ? "new-password" : "current-password";
  $("account-error").textContent = "";
  $("account-secret").textContent = "";
  $("account-go").textContent = s.go;
  $("account-go").classList.toggle("danger", which === "delete_account");
  $("account-go").disabled = false;
  $("account-close").hidden = which === "code";
  $("account-links").replaceChildren(...s.links.map((to) => {
    const b = make("button", { type: "button", class: "link" }, to === "member" ? T("Retour") : ACCOUNT_SCREENS[to].title);
    b.addEventListener("click", () => showAccount(to));
    return b;
  }));
  if (!$("account-box").open) $("account-box").showModal();
  const first = s.fields[0];
  if (first) $(`account-${first}`).focus();
}

async function sendAccount(e) {
  e.preventDefault();
  if (accountScreen === "code") { $("account-box").close(); return; }
  const command = accountScreen === "member" ? "log_out" : accountScreen;
  const given = { session: session() };
  for (const field of ACCOUNT_SCREENS[accountScreen].fields) given[field] = $(`account-${field}`).value;
  if (accountScreen === "recover") given.password = given.new;
  // What is typed but not saved goes with the project, or stays in the page
  if (project && !over && unsaved()) {
    await save();
    if (unsaved()) { $("account-box").close(); return; }
  }
  $("account-go").disabled = true;
  call(command, given).then((r) => {
    if (command === "log_out" || command === "delete_account") { leaveAccount(); return; }
    localStorage.setItem(SESSION, r.session);
    if (r.code) {
      showAccount("code");
      $("account-secret").textContent = r.code;
    } else $("account-box").close();
    socket.close();  // and connect() again, as this member
  }, (err) => {
    $("account-error").textContent = `${err.message[0].toUpperCase()}${err.message.slice(1)}.`;
    $("account-go").disabled = false;
  });
}

// Nothing of the account stays on this computer
function leaveAccount() {
  localStorage.removeItem(SESSION);
  sessionStorage.removeItem("domiot-visitor");
  sessionStorage.removeItem("domiot-studio-open");
  moving = true;
  location.reload();
}

// What the visit's reply says of the account
function joined(reply) {
  if (!ACCOUNTS) return;
  if (member && !reply.account) {  // logged out from another page
    leaveAccount();
    return;
  }
  member = reply.account;
  saveWaits = false;
  if (member) toKeep = false;
  else localStorage.removeItem(SESSION);
  const shown = sessionStorage.getItem("domiot-studio-open");
  const moved = reply.moved?.[shown];
  if (moved) sessionStorage.setItem("domiot-studio-open", moved);
  $("account").hidden = false;
  $("account").textContent = member || T("Se connecter");
  $("visitor").hidden = !!member;
  $("visitor-account").hidden = false;
  $("save").textContent = member ? T("Enregistrer") : T("Appliquer");
  if (reply.refused) fail(fr(reply.refused));
}

// The account has everything, or says why not
function accountSaved(msg) {
  saveWaits = false;
  if (msg.error) fail(T`Pas enregistré dans ton compte : ${fr(msg.error)}`);
  else toKeep = false;
  showState();
}

function startAccounts() {
  if (!ACCOUNTS) return;
  $("account").addEventListener("click", () => showAccount(member ? "member" : "log_in"));
  $("visitor-account").addEventListener("click", () => showAccount("sign_up"));
  $("account-form").addEventListener("submit", sendAccount);
  $("account-close").addEventListener("click", () => $("account-box").close());
  // The recovery code is not closed by a stray Escape
  $("account-box").addEventListener("cancel", (e) => { if (accountScreen === "code") e.preventDefault(); });
}
