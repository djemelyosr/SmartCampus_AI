import { useEffect, useState } from "react";
import AdminShell from "../../components/AdminShell";
import Icon from "../../components/Icon";
import { api, ApiError, type SettingDoc } from "../../lib/api";
import { fmtStamp } from "../../lib/dates";
import { frDate } from "../../lib/candidature";

interface Campaign {
  name: string; institutions: string; contact_email: string; opens_on: string; closes_on: string; status: string; reminder_active: boolean;
  auto: { reception: boolean; qcm: boolean; espace: boolean };
  reminders: { documents: string; followup: string; appointment: string; escalation: string };
  templates: { qcm: string; confirmation: string; reminder: string; notification: string; reminder_subject: string };
}

const Tog = ({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) => <button type="button" role="switch" aria-checked={on} aria-label={label} className={`tog ${on ? "on" : ""}`} onClick={onClick}><i /></button>;
const STAGES: [string, string, boolean, string][] = [["1 →", "Orientation", false, "Assistant, sans choisir à la place"], ["2 →", "Pré-inscription", false, "Consentement reçu"], ["3 →", "QCM", false, "Repère pédagogique"], ["4 →", "Entretien", false, "Compte rendu relu"], ["5 · HUMAINE", "Décision humaine", true, "Personne habilitée"]];
const MODELS = ["QCM", "Confirmation", "Rappel", "Notification"] as const;
const AUTO: [keyof Campaign["auto"], string, string][] = [["reception", "Confirmations de réception", "Après dépôt et consentement explicite"], ["qcm", "Invitation QCM et rappels", "Modèles relus et autorisés par l’équipe"], ["espace", "Notifications dans l’espace candidat", "Sans exposer de document confidentiel"]];

function Sel({ label, value, options, onChange }: { label: string; value: string; options: string[]; onChange: (v: string) => void }) {
  const opts = options.includes(value) ? options : [value, ...options];
  return <label className="fld" style={{ fontSize: 12 }}>{label}<select className="sel" value={value} onChange={(e) => onChange(e.target.value)}>{opts.map((o) => <option key={o}>{o}</option>)}</select></label>;
}

/** Campaign settings, saved server-side (GET/PUT /api/admin/settings/campaign). Dates and contact are shown to candidates. */
export default function Campagnes() {
  const [doc, setDoc] = useState<SettingDoc<Campaign> | null>(null);
  const [f, setF] = useState<Campaign | null>(null);
  const [model, setModel] = useState<(typeof MODELS)[number]>("Rappel");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { api.getSetting<Campaign>("campaign").then((d) => { setDoc(d); setF(d.value); }).catch((e) => setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable.")); }, []);
  if (err && !f) return <AdminShell title="Un parcours fluide, une décision humaine" sub="Campagne"><p className="errbox">{err}</p></AdminShell>;
  if (!f || !doc) return <AdminShell title="Un parcours fluide, une décision humaine" sub="Chargement…"><p className="small">Chargement…</p></AdminShell>;

  const dirty = JSON.stringify(f) !== JSON.stringify(doc.value);
  const set = <K extends keyof Campaign>(k: K, v: Campaign[K]) => setF({ ...f, [k]: v });
  const setIn = <K extends "reminders" | "templates">(k: K, sub: keyof Campaign[K], v: string) => setF({ ...f, [k]: { ...f[k], [sub]: v } });
  async function save(patch: Partial<Campaign> = {}, ok = "Paramètres enregistrés.") {
    setBusy(true); setErr(""); setMsg("");
    try { const d = await api.putSetting<Campaign>("campaign", { ...f!, ...patch }); setDoc(d); setF(d.value); setMsg(ok); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."); }
    finally { setBusy(false); }
  }
  const active = f.status === "active";

  return (
    <AdminShell title="Un parcours fluide, une décision humaine" sub={`${f.name} · Règles, modèles et relances · ${doc.saved && doc.updated_at ? `Enregistré le ${fmtStamp(doc.updated_at)}${doc.updated_by ? ` par ${doc.updated_by}` : ""}` : "Valeurs par défaut, jamais enregistrées"}`}
      action={<button className="b dark" style={{ background: "var(--blue2)", borderColor: "var(--blue2)" }} disabled={busy || !dirty} onClick={() => save()}>Enregistrer <Icon name="save" size={14} color="#fff" /></button>}>
      {msg && <p className="okbox" role="status">{msg}</p>}
      {err && <p className="errbox" role="alert">{err}</p>}
      <div className="panel" style={{ gap: 12 }}>
        <div className="rowb">
          <h2 style={{ fontSize: 17 }}>{f.name}</h2>
          <div className="rowg" style={{ gap: 8 }}>
            <span className="chip2 hl line" style={{ fontSize: 11 }}>{active ? "Campagne active" : "Configuration · Brouillon"}</span>
            <button className="b" style={{ fontSize: 12.5 }} disabled={busy} onClick={() => save({ status: active ? "draft" : "active" }, active ? "Campagne repassée en brouillon." : "Campagne activée.")}>{active ? "Repasser en brouillon" : "Activer la campagne"}</button>
          </div>
        </div>
        <div className="grid g3" style={{ gap: 14 }}>
          <label className="fld" style={{ fontSize: 12 }}>Nom de la campagne<input className="sel" value={f.name} onChange={(e) => set("name", e.target.value)} /></label>
          <Sel label="Établissements" value={f.institutions} options={["IIT et ISB", "IIT", "ISB"]} onChange={(v) => set("institutions", v)} />
          <label className="fld" style={{ fontSize: 12 }}>E-mail de contact (candidats)<input className="sel" type="email" value={f.contact_email} onChange={(e) => set("contact_email", e.target.value)} placeholder="admissions@…" /></label>
          <label className="fld" style={{ fontSize: 12 }}>Ouverture<input className="sel" type="date" value={f.opens_on} onChange={(e) => set("opens_on", e.target.value)} /></label>
          <label className="fld" style={{ fontSize: 12 }}>Clôture<input className="sel" type="date" value={f.closes_on} onChange={(e) => set("closes_on", e.target.value)} /></label>
        </div>
        <p className="small" style={{ fontSize: 11 }}>Affiché aux candidats : candidatures du {frDate(f.opens_on)} au {frDate(f.closes_on)}. Sans e-mail de contact, le bouton « Contacter » ouvre l’assistant, qui peut passer le relais à un conseiller.</p>
        <div className="grid" style={{ gridTemplateColumns: "repeat(5, minmax(0, 1fr))", gap: 8 }}>
          {STAGES.map(([n, t, h, sub]) => <div key={t} className="prev" style={{ borderRadius: 6, padding: 12, gap: 4, background: h ? "#f6e7b8" : "#f5f8fc", borderColor: h ? "#ecd48a" : "var(--line)" }}><small style={{ fontSize: 11, color: h ? "#8d6417" : "var(--link)", fontWeight: 600 }}>{n}</small><b style={{ fontSize: 12.5 }}>{t}</b><span style={{ fontSize: 11 }}>{sub}</span></div>)}
        </div>
      </div>

      <div className="layout" id="regles">
        <div className="panel" style={{ flex: "1 1 460px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Relances et escalade</h2>
          <Sel label="Dossier incomplet · Première relance" value={f.reminders.documents} options={["Après 48 heures sans nouvelle pièce", "Après 24 heures sans nouvelle pièce", "Après 72 heures sans nouvelle pièce"]} onChange={(v) => setIn("reminders", "documents", v)} />
          <Sel label="Deuxième relance" value={f.reminders.followup} options={["5 jours après la première · 2 maximum", "3 jours après la première · 2 maximum", "7 jours après la première · 1 maximum"]} onChange={(v) => setIn("reminders", "followup", v)} />
          <Sel label="Rendez-vous · Rappel" value={f.reminders.appointment} options={["24 heures avant · Heure de Tunis", "48 heures avant · Heure de Tunis", "2 heures avant · Heure de Tunis"]} onChange={(v) => setIn("reminders", "appointment", v)} />
          <Sel label="Escalade vers un conseiller" value={f.reminders.escalation} options={["Après 7 jours ou demande du candidat", "Après 3 jours ou demande du candidat", "Sur demande du candidat uniquement"]} onChange={(v) => setIn("reminders", "escalation", v)} />
          <p className="small" style={{ fontSize: 11 }}>Relances suspendues dès qu’un conseiller prend en charge le dossier.</p>
        </div>
        <div className="panel" style={{ flex: "1 1 400px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Périmètre d’automatisation</h2>
          {AUTO.map(([k, t, d]) => <div className="rowb" key={k} style={{ flexWrap: "nowrap" }}><div className="kvx"><b style={{ fontSize: 13 }}>{t}</b><small>{d}</small></div><Tog on={f.auto[k]} onClick={() => set("auto", { ...f.auto, [k]: !f.auto[k] })} label={t} /></div>)}
          <div className="notice" style={{ borderRadius: 8 }}><Icon name="shield" size={15} color="var(--blue2)" /><span style={{ fontSize: 12.5, color: "var(--ink2)" }}>Décision officielle obligatoirement humaine. Aucune admission, aucun refus ni avis académique définitif ne peut être envoyé par un agent IA.</span></div>
          <div><span className="chip2 hl line" style={{ fontSize: 11 }}>Garde-fou verrouillé</span></div>
        </div>
      </div>

      <div className="panel" style={{ gap: 12 }} id="emails">
        <h2 style={{ fontSize: 17 }}>Modèles du parcours</h2>
        <div className="tabs2" id="qcm">{MODELS.map((m) => <button key={m} className={model === m ? "on" : ""} onClick={() => setModel(m)}>{m}</button>)}</div>
        <div className="layout">
          <div className="col" style={{ flex: "1 1 380px", gap: 12 }}>
            {model === "QCM" && <><label className="fld" style={{ fontSize: 12 }}>Modèle QCM<input className="sel" value={f.templates.qcm} onChange={(e) => setIn("templates", "qcm", e.target.value)} /></label>
              <small className="small" style={{ fontSize: 11 }}>Les questions sont générées selon l’établissement et le niveau de la formation choisie, sans seuil d’admission.</small></>}
            {model === "Confirmation" && <label className="fld" style={{ fontSize: 12 }}>Confirmation de rendez-vous<input className="sel" value={f.templates.confirmation} onChange={(e) => setIn("templates", "confirmation", e.target.value)} /></label>}
            {model === "Rappel" && <>
              <label className="fld" style={{ fontSize: 12 }}>Modèle de rappel<input className="sel" value={f.templates.reminder} onChange={(e) => setIn("templates", "reminder", e.target.value)} /></label>
              <label className="fld" style={{ fontSize: 12 }}>Objet du rappel<input className="sel" value={f.templates.reminder_subject} onChange={(e) => setIn("templates", "reminder_subject", e.target.value)} /></label>
              <label className={`cbx ${f.reminder_active ? "on" : ""}`} style={{ fontSize: 12.5 }}><input type="checkbox" checked={f.reminder_active} onChange={() => set("reminder_active", !f.reminder_active)} /><i>{f.reminder_active && <Icon name="check" size={12} color="#fff" />}</i>Activer le rappel dans l’espace candidat</label>
            </>}
            {model === "Notification" && <label className="fld" style={{ fontSize: 12 }}>Notification associée<input className="sel" value={f.templates.notification} onChange={(e) => setIn("templates", "notification", e.target.value)} /></label>}
          </div>
          <div className="panel" style={{ flex: "1 1 420px", background: "#f5f9fe", gap: 10 }}>
            <div className="rowg" style={{ gap: 8 }}><span className="chip2 hl line" style={{ fontSize: 11 }}>Aperçu · Variables remplacées à l’envoi</span></div>
            <b style={{ fontSize: 15, color: "var(--ink2)" }}>{f.templates.reminder_subject}</b>
            <div className="p-body" style={{ fontSize: 12.5, lineHeight: 1.55, color: "var(--ink2)" }}>Bonjour {"{prénom}"},<br /><br />Votre entretien d’orientation est confirmé le {"{date}"} à {"{heure}"}, heure de Tunis (UTC+1), avec {"{conseiller}"}, {"{établissement}"}.<br /><br />Si une pièce demandée n’est pas encore disponible, vous pouvez le signaler au conseiller depuis votre espace.</div>
            <small className="small" style={{ fontSize: 10.5 }}>Cet échange prépare la suite de votre projet. Il ne vaut pas décision d’admission.</small>
            <hr className="hr" />
            <b style={{ fontSize: 12 }}>Notification dans l’espace candidat</b>
            <span style={{ fontSize: 12.5, color: "var(--ink2)" }}>{f.templates.notification} · {"{date}"} à {"{heure}"}.</span>
          </div>
        </div>
        <div className="rowb"><small className="small" style={{ fontSize: 11 }}>{dirty ? "Modifications non enregistrées." : "Tout est enregistré."}</small><button className="b" style={{ fontSize: 12.5 }} disabled={busy || !dirty} onClick={() => save()}>Enregistrer les modèles</button></div>
      </div>
    </AdminShell>
  );
}
