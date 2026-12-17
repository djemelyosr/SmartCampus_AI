import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import AdminShell from "../../components/AdminShell";
import Icon from "../../components/Icon";
import { api, ApiError, type AssistantState, type SettingDoc } from "../../lib/api";
import { fmtDayMonth, fmtStamp, fmtTime } from "../../lib/dates";

interface Assistant {
  languages: { fr: boolean; tn: boolean; arabizi: boolean }; default_language: string; style: string; depth: string;
  toggles: { detect: boolean; stt: boolean; review_transcript: boolean; keep_raw_audio: boolean; justify: boolean; cite: boolean; roles: boolean; mask: boolean };
  sources_scope: string; handoff_team: string; note: string;
}
type T = keyof Assistant["toggles"];
const LANG: Record<string, string> = { fr: "Français", tn: "Tounsi", arabizi: "Arabizi", "?": "Non détectée" };

const Tog = ({ on, onClick, label, locked }: { on: boolean; onClick: () => void; label: string; locked?: boolean }) => <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={locked} className={`tog ${on ? "on" : ""}`} style={locked ? { opacity: 0.45, cursor: "not-allowed" } : undefined} onClick={onClick}><i /></button>;
function Sel({ label, value, options, onChange }: { label: string; value: string; options: string[]; onChange: (v: string) => void }) {
  const opts = options.includes(value) ? options : [value, ...options];
  return <label className="fld" style={{ fontSize: 12 }}>{label}<select className="sel" value={value} onChange={(e) => onChange(e.target.value)}>{opts.map((o) => <option key={o}>{o}</option>)}</select></label>;
}
const pc = (a: number, b: number) => (b ? Math.round((100 * a) / b) : 0);

/** Assistant settings (saved server-side) + live supervision of the model, the languages and the human handoffs. */
export default function IA() {
  const [doc, setDoc] = useState<SettingDoc<Assistant> | null>(null);
  const [f, setF] = useState<Assistant | null>(null);
  const [live, setLive] = useState<AssistantState | null>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.getSetting<Assistant>("assistant").then((d) => { setDoc(d); setF(d.value); }).catch((e) => setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
    api.assistantState().then(setLive).catch(() => setLive(null));
  }, []);
  if (!f || !doc) return <AdminShell title="Une IA encadrée, à votre écoute" sub="Chargement…">{err ? <p className="errbox">{err}</p> : <p className="small">Chargement…</p>}</AdminShell>;

  const dirty = JSON.stringify(f) !== JSON.stringify(doc.value);
  const flip = (k: T) => setF({ ...f, toggles: { ...f.toggles, [k]: !f.toggles[k] } });
  const Row = ({ t, d, k, locked }: { t: string; d: string; k: T; locked?: boolean }) => <div className="rowb" style={{ flexWrap: "nowrap" }}><div className="kvx"><b style={{ fontSize: 13 }}>{t}</b><small>{d}</small></div><Tog on={f.toggles[k]} onClick={() => flip(k)} label={t} locked={locked} /></div>;
  async function save() {
    setBusy(true); setErr(""); setMsg("");
    try { const d = await api.putSetting<Assistant>("assistant", f!); setDoc(d); setF(d.value); setMsg("Paramètres de l’assistant enregistrés."); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."); }
    finally { setBusy(false); }
  }
  const u = live?.usage;
  const totalConv = Object.values(live?.languages ?? {}).reduce((a, b) => a + b, 0);

  return (
    <AdminShell title="Une IA encadrée, à votre écoute" sub={`Conversation, langues et supervision · ${doc.saved && doc.updated_at ? `Enregistré le ${fmtStamp(doc.updated_at)}${doc.updated_by ? ` par ${doc.updated_by}` : ""}` : "Valeurs par défaut"}`}
      action={<button className="b gold" disabled={busy || !dirty} onClick={save}>Enregistrer <Icon name="save" size={14} /></button>}>
      <div className="notice" style={{ borderRadius: 8 }}><Icon name="shield" size={15} color="var(--blue2)" /><span style={{ fontSize: 13, color: "var(--ink2)" }}>Les agents assistent l’orientation et le suivi. Toute décision officielle d’admission exige une personne habilitée ; cette règle ne peut pas être désactivée.</span></div>
      {msg && <p className="okbox" role="status">{msg}</p>}
      {err && <p className="errbox" role="alert">{err}</p>}

      <div className="layout">
        <div className="panel" style={{ flex: "1 1 420px", gap: 12 }} id="audio">
          <h2 style={{ fontSize: 17 }}>Audio & langues</h2>
          <span className="small" style={{ fontSize: 12 }}>Langues proposées dans l’espace candidat</span>
          {([["fr", "Français"], ["tn", "Tunisien · Tounsi"], ["arabizi", "Arabizi · Tunisien translittéré"]] as const).map(([k, l]) => (
            <label key={k} className={`cbx ${f.languages[k] ? "on" : ""}`} style={{ fontSize: 13 }}><input type="checkbox" checked={f.languages[k]} onChange={() => setF({ ...f, languages: { ...f.languages, [k]: !f.languages[k] } })} /><i>{f.languages[k] && <Icon name="check" size={12} color="#fff" />}</i>{l}</label>
          ))}
          <Sel label="Langue par défaut" value={f.default_language} options={["Français · Choix candidat prioritaire", "Tounsi", "Arabizi"]} onChange={(v) => setF({ ...f, default_language: v })} />
          <Row t="Détection de langue" d="Proposer un changement, sans l’imposer" k="detect" />
          <Row t="Transcription audio" d="Avec accord préalable du candidat" k="stt" />
          <Row t="Relire avant envoi" d="Le candidat peut corriger la transcription" k="review_transcript" />
          <Row t="Conserver l’audio brut" d="Désactivé : l’audio n’est jamais conservé" k="keep_raw_audio" locked />
          <p className="small" style={{ fontSize: 11 }}>En cas d’incertitude : demander une reformulation ou proposer un relais humain, sans déduire une réponse.</p>
        </div>

        <div className="panel" style={{ flex: "1 1 420px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Conversation & sources</h2>
          <Sel label="Style conversationnel" value={f.style} options={["Clair, rassurant, non prescriptif", "Concis et factuel", "Chaleureux et détaillé"]} onChange={(v) => setF({ ...f, style: v })} />
          <Sel label="Profondeur des réponses" value={f.depth} options={["Courte · Approfondir sur demande", "Détaillée d’emblée"]} onChange={(v) => setF({ ...f, depth: v })} />
          <Row t="Justifier les recommandations" d="Relier les pistes au profil déclaré" k="justify" />
          <Row t="Citer les sources disponibles" d="Formation et information officielle utilisées" k="cite" />
          <Sel label="Périmètre des sources" value={f.sources_scope} options={["Sources IIT / ISB validées uniquement", "Toutes les sources indexées"]} onChange={(v) => setF({ ...f, sources_scope: v })} />
          <div className="warnbox"><Icon name="shield" size={14} color="#8d6417" />Si une information n’est pas sourcée ou validée : l’indiquer et demander une vérification humaine. Ne pas inventer de conditions ni de frais.</div>
          <div><Link className="b" style={{ fontSize: 12.5 }} to="/admin">Consulter les sources <Icon name="db" size={14} /></Link></div>
        </div>
      </div>

      <div className="panel" style={{ gap: 12 }}>
        <h2 style={{ fontSize: 17 }}>Supervision en direct</h2>
        {!live ? <p className="small">Chargement…</p> : (
          <>
            <div className="grid g4" style={{ gap: 14 }}>
              <div className="stat"><span className="l">Réponses</span><span className="v">{u!.messages}</span><small className="small">2 000 dernières au plus</small></div>
              <div className="stat"><span className="l">Avec source</span><span className="v">{pc(u!.with_sources, u!.messages)} %</span><small className="small">{u!.with_sources} réponses</small></div>
              <div className="stat"><span className="l">Reformulées par le LLM</span><span className="v">{u!.llm_used}</span><small className="small">{u!.llm_fallback} retours à la réponse sûre</small></div>
              <div className="stat"><span className="l">Relais humains</span><span className="v">{u!.handoffs}</span><small className="small">Vers {f.handoff_team}</small></div>
            </div>
            <div className="layout">
              <div className="col" style={{ flex: "1 1 300px", gap: 8 }}>
                <b style={{ fontSize: 13 }}>Langues des conversations</b>
                {Object.entries(live.languages).map(([k, n]) => <div key={k} className="col" style={{ gap: 4 }}><div className="rowb" style={{ fontSize: 12.5 }}><span>{LANG[k] ?? k}</span><b>{n}</b></div><div className="hbar"><i style={{ width: `${pc(n, totalConv)}%` }} /></div></div>)}
                {totalConv === 0 && <p className="p-muted" style={{ fontSize: 12.5 }}>Aucune conversation enregistrée.</p>}
              </div>
              <div className="col" style={{ flex: "1 1 360px", gap: 8 }}>
                <b style={{ fontSize: 13 }}>Derniers relais humains</b>
                {live.recent_handoffs.length === 0 && <p className="p-muted" style={{ fontSize: 12.5 }}>Aucun relais demandé.</p>}
                {live.recent_handoffs.map((h, i) => <div key={i} className="rowb" style={{ fontSize: 12.5 }}><span>{h.summary}</span><small className="small">{fmtDayMonth(h.at)} · {fmtTime(h.at)}</small></div>)}
                <Link to="/admin/journal" style={{ fontSize: 12.5, fontWeight: 600, color: "var(--navy)" }}>Consulter le journal →</Link>
              </div>
            </div>
          </>
        )}
      </div>

      <div className="layout" id="integrations">
        <div className="panel" style={{ flex: "1 1 460px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Intégrations & sécurité</h2>
          <div className="rowb"><span className="rowg" style={{ gap: 8 }}><Icon name="bot" size={16} color="var(--blue2)" /><b style={{ fontSize: 13 }}>Modèle de langue</b></span>
            <span className="chip2" style={live?.model.enabled ? { background: "var(--panel)", color: "var(--blue2)", fontSize: 11 } : { background: "#fff4de", color: "#8d6417", fontSize: 11 }}>{live ? (live.model.enabled ? "Activé" : "Désactivé") : "…"}</span></div>
          {live && <p className="small" style={{ fontSize: 11.5 }}>{live.model.name}{live.model.host ? ` · hôte ${live.model.host}` : ""} · langues reformulées : {live.model.languages.map((l) => LANG[l] ?? l).join(", ") || "aucune"} · délai {live.model.timeout_s} s. Le français reste déterministe.</p>}
          <div className="rowb"><span className="rowg" style={{ gap: 8 }}><Icon name="clock" size={16} color="var(--blue2)" /><b style={{ fontSize: 13 }}>Mémoire de session</b></span><span className="chip2 hl" style={{ fontSize: 11 }}>Active</span></div>
          {live && <p className="small" style={{ fontSize: 11.5 }}>{live.memory.max_turns} derniers échanges · expiration après {live.memory.ttl_minutes} min d’inactivité, {Math.round(live.memory.max_age_minutes / 60)} h au maximum.</p>}
          <div className="rowb"><span className="rowg" style={{ gap: 8 }}><Icon name="mail" size={16} color="var(--blue2)" /><b style={{ fontSize: 13 }}>E-mail & calendrier</b></span><span className="chip2" style={{ background: "#fff4de", color: "#8d6417", fontSize: 11 }}>Non connectés</span></div>
          <p className="small" style={{ fontSize: 11.5 }}>Les confirmations et rappels sont affichés dans l’espace candidat. Aucun e-mail n’est envoyé tant qu’un service d’envoi n’est pas configuré.</p>
          <hr className="hr" />
          <Row t="Accès selon les rôles" d="Périmètres IIT / ISB et journalisation" k="roles" />
          <Row t="Masquer les données sensibles" d="E-mails et téléphones masqués dans la mémoire de session" k="mask" />
          <small className="small" style={{ fontSize: 11 }}>Les clés d’accès restent dans la configuration du serveur. Aucun secret n’est affiché sur cet écran.</small>
        </div>

        <div className="panel" style={{ flex: "1 1 400px", gap: 12 }}>
          <h2 style={{ fontSize: 17 }}>Note de configuration</h2>
          <p className="small" style={{ fontSize: 12 }}>Consignes pour l’équipe (relecture, évaluation à prévoir, points de vigilance). Enregistrée avec les paramètres.</p>
          <textarea rows={6} className="sel" style={{ width: "100%" }} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Ex. : relire les réponses en Arabizi sur les frais avant la rentrée…" aria-label="Note de configuration" />
          <Sel label="Équipe de relais" value={f.handoff_team} options={["Équipe admissions IIT / ISB", "Équipe admissions IIT", "Équipe admissions ISB"]} onChange={(v) => setF({ ...f, handoff_team: v })} />
          <div><button className="b" style={{ fontSize: 12.5 }} disabled={busy || !dirty} onClick={save}>Enregistrer <Icon name="save" size={13} /></button></div>
        </div>
      </div>
    </AdminShell>
  );
}
