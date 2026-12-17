import { useEffect, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Journey from "../../components/Journey";
import { api, ApiError, type PreReg } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { FORMATIONS } from "../../lib/catalog";
import { frDate } from "../../lib/candidature";
import { useDossier } from "../../lib/dossier";
import sparkle from "../../assets/sparkle-s.svg";
import check from "../../assets/check.svg";
import arrowRight from "../../assets/arrow-right.svg";

const LEVELS = ["Seconde", "Première", "Terminale", "Bac obtenu", "Études supérieures"];
const BACS = ["Mathématiques", "Sciences expérimentales", "Informatique", "Économie et gestion", "Lettres", "Technique"];

const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <label className="fld" style={{ fontSize: 13.5, color: "var(--ink2)" }}>{label}{children}</label>
);

export default function Preinscription() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const { d, reload: reloadDossier } = useDossier();
  // SA-74: the candidate's latest pre-registration (draft until it is submitted, then read-only)
  const [pre, setPre] = useState<PreReg | null>(null);
  const loadPre = () => api.myPreinscriptions().then((l) => setPre([...l].sort((a, b) => b.id - a.id)[0] ?? null)).catch(() => setPre(null));
  useEffect(() => { void loadPre(); }, []);
  const locked = !!pre && pre.status !== "draft";
  // The formation shown: the submitted request's one (read-only), else the one in the address, else the draft's, else the guidance shortlist.
  const formationId = (locked ? String(pre!.program_id) : null) ?? params.get("formation") ?? (pre ? String(pre.program_id) : undefined)
    ?? (d?.orientation.shortlist[0] ? String(d.orientation.shortlist[0].id) : undefined);
  const f = FORMATIONS.find((x) => x.id === formationId) ?? FORMATIONS[0]!;
  const [campaign, setCampaign] = useState<{ name: string; opens_on: string; closes_on: string } | null>(null);
  useEffect(() => { api.campaign().then(setCampaign).catch(() => setCampaign(null)); }, []);
  const parts = (user?.full_name ?? "").split(/\s+/);
  const [v, setV] = useState({
    first: parts[0] ?? "", last: parts.slice(1).join(" "), phone: "", city: "", birth: "",
    level: "Terminale", bac: "Mathématiques", lycee: "", moyenne: "",
  });
  const [consent, setConsent] = useState(false);
  const [news, setNews] = useState(false);
  const [msg, setMsg] = useState("");
  const [ok, setOk] = useState("");
  const [missing, setMissing] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV((s) => ({ ...s, [k]: e.target.value }));

  useEffect(() => {
    api.getProfile().then((p) => {
      const c = (p.constraints ?? {}) as Record<string, string>;
      setV((s) => ({ ...s, phone: p.phone ?? s.phone, level: p.school_level ?? s.level, bac: c.bac ?? s.bac, lycee: c.lycee ?? s.lycee, moyenne: c.moyenne ?? s.moyenne, city: c.city ?? s.city, birth: c.birth ?? s.birth }));
      setConsent(p.consent_given);
    }).catch(() => { /* no backend: keep empty form */ });
  }, []);
  const profileBody = () => ({ phone: v.phone || null, school_level: v.level, favorite_subjects: d?.profile.favorite_subjects ?? [], interests: d?.profile.interests ?? [],
    career_goal: d?.profile.career_goal ?? null, consent_given: consent,
    constraints: { ...(d?.profile.constraints ?? {}), bac: v.bac, lycee: v.lycee, moyenne: v.moyenne, city: v.city, birth: v.birth, news: news ? "1" : "0" } });
  /** Save the profile, then create or update the server draft with the chosen formation (SA-74). */
  async function saveServerDraft(consentGiven: boolean): Promise<PreReg> {
    await api.saveProfile({ ...profileBody(), consent_given: consentGiven } as never);
    const programId = Number(f.id);
    if (pre && pre.status === "draft") {
      const p = pre.program_id === programId ? pre : await api.updatePreinscription(pre.id, programId);
      setPre(p);
      return p;
    }
    const created = await api.createPreinscription(programId);
    const p: PreReg = { id: created.id, user_id: user?.id ?? 0, program_id: programId, status: "draft" };
    setPre(p);
    return p;
  }
  const reset = () => { setMsg(""); setOk(""); setMissing([]); };
  const fail = (e: unknown) => setMsg(e instanceof ApiError ? e.message : "Le serveur est injoignable.");

  async function saveDraft() {
    reset();
    if (!consent) {  // without consent, only the profile is kept (a pre-registration needs it)
      try { await api.saveProfile(profileBody() as never); setOk("Brouillon enregistré dans votre profil. Cochez le consentement pour l’associer à la formation choisie."); }
      catch (e) { fail(e); }
      return;
    }
    setBusy(true);
    try {
      const p = await saveServerDraft(true);
      const c = await api.checkPreinscription(p.id);
      setMissing(c.missing.map((m) => m.label));
      setOk(c.ready ? `Brouillon enregistré · ${f.name}. Votre demande est complète : vous pouvez l’envoyer.` : `Brouillon enregistré · ${f.name}.`);
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  }

  async function send() {
    reset();
    if (!consent) return setMsg("Le consentement est nécessaire pour envoyer votre pré-inscription.");
    setBusy(true);
    try {
      const p = await saveServerDraft(true);
      const c = await api.checkPreinscription(p.id);  // the server checks the mandatory fields
      if (!c.ready) {
        setMissing(c.missing.map((m) => m.label));
        setMsg("Votre demande n’a pas été envoyée : complétez les champs obligatoires ci-dessous.");
        return;
      }
      setPre(await api.submitPreinscription(p.id));
      reloadDossier();  // the banner then shows the file reference
      setOk(`Votre pré-inscription à « ${f.name} » est soumise. L’équipe des admissions l’a reçue ; elle ne peut plus être modifiée.`);
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  }

  return (
    <div className="ws" style={{ gap: 22 }}>
      <div>
        <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Une première étape vers votre projet</h1>
        <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 14, color: "var(--muted3)" }}>Vérifiez vos informations avant d’envoyer votre pré-inscription. Votre choix n’est pas une admission.</p>
      </div>
      <Journey current={3} chevrons />
      {locked && ok && <p className="okbox" role="status" style={{ fontSize: 14, fontWeight: 600 }}>✓ {ok}</p>}
      {locked && (
        <div className="notice" role="status" style={{ borderRadius: 9 }}><span style={{ fontSize: 13.5, color: "var(--ink2)" }}><b>Demande soumise</b>{d?.reference ? ` · dossier ${d.reference}` : ""}{d?.program?.name ? ` · ${d.program.name}` : ""}. Elle a été transmise à l’équipe des admissions et ne peut plus être modifiée. <Link to="/espace/qcm" style={{ color: "var(--blue2)", fontWeight: 600 }}>Passer au QCM →</Link></span></div>
      )}
      {!locked && pre && (
        <div className="notice" style={{ borderRadius: 9 }}><span style={{ fontSize: 13.5, color: "var(--ink2)" }}><b>Brouillon en cours</b> · vous pouvez encore modifier vos informations et votre formation avant l’envoi.</span></div>
      )}

      <div className="detail">
        <fieldset disabled={locked || busy} className="l" style={{ gap: 18, border: 0, padding: 0, margin: 0, minWidth: 0, display: "flex", flexDirection: "column", opacity: locked ? 0.6 : 1, filter: locked ? "grayscale(1)" : "none" }}>
          <div className="panel">
            <h2>Vos informations personnelles</h2>
            <div className="notice" style={{ padding: 11, borderRadius: 8 }}><img src={sparkle} alt="" style={{ width: 16, height: 16 }} /><span style={{ fontSize: 12.5, color: "var(--ink2)" }}>Prérempli à partir de nos échanges. Vous pouvez tout modifier.</span></div>
            <div className="grid g2" style={{ gap: 16 }}>
              <Field label="Prénom *"><input value={v.first} onChange={set("first")} /></Field>
              <Field label="Nom *"><input value={v.last} onChange={set("last")} /></Field>
              <Field label="Adresse e-mail *"><input value={user?.email ?? ""} readOnly style={{ background: "#f5f8fc" }} /></Field>
              <Field label="Téléphone *"><input value={v.phone} onChange={set("phone")} placeholder="+216 …" /></Field>
              <Field label="Ville de résidence *"><input value={v.city} onChange={set("city")} /></Field>
              <Field label="Date de naissance *"><input type="date" value={v.birth} onChange={set("birth")} /></Field>
            </div>
          </div>
          <div className="panel">
            <h2>Votre parcours académique</h2>
            <div className="grid g2" style={{ gap: 16 }}>
              <Field label="Niveau actuel *"><select value={v.level} onChange={set("level")}>{LEVELS.map((o) => <option key={o}>{o}</option>)}</select></Field>
              <Field label="Section du baccalauréat *"><select value={v.bac} onChange={set("bac")}>{BACS.map((o) => <option key={o}>{o}</option>)}</select></Field>
              <Field label="Lycée"><input value={v.lycee} onChange={set("lycee")} /></Field>
              <Field label="Moyenne annuelle déclarée"><input value={v.moyenne} onChange={set("moyenne")} placeholder="15,20 / 20" /></Field>
            </div>
            <p className="small" style={{ color: "var(--muted3)", fontSize: 12.5 }}>Résultat déclaré par le candidat, non vérifié. Le relevé pourra être demandé par le service admissions.</p>
          </div>
          <div className="panel">
            <h2>Vos choix, vos données</h2>
            <label className={`cbx ${consent ? "on" : ""}`} style={{ alignItems: "flex-start" }}>
              <input type="checkbox" checked={consent} onChange={() => setConsent(!consent)} /><i>{consent && <img src={check} alt="" />}</i>
              <span>J’accepte le traitement de mes informations pour l’orientation et le suivi de ma candidature par les équipes IIT / ISB. *</span>
            </label>
            <label className={`cbx ${news ? "on" : ""}`} style={{ alignItems: "flex-start" }}>
              <input type="checkbox" checked={news} onChange={() => setNews(!news)} /><i>{news && <img src={check} alt="" />}</i>
              <span>Je souhaite recevoir les actualités et invitations des établissements. (Facultatif)</span>
            </label>
            <p className="small" style={{ color: "var(--muted3)", fontSize: 12.5 }}>Consulter la politique de confidentialité · Demander la rectification ou la suppression de mes données.</p>
          </div>
          {msg && <p className="errbox" role="alert">{msg}</p>}
          {missing.length > 0 && (
            <div className="panel" role="alert" style={{ gap: 6, borderColor: "#f3c7c7", background: "#fdf3f3" }}>
              <b style={{ fontSize: 13.5, color: "#8a1c1c" }}>Champs obligatoires à compléter avant l’envoi</b>
              <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, color: "#8a1c1c" }}>{missing.map((m) => <li key={m}>{m}</li>)}</ul>
            </div>
          )}
          {ok && !locked && <p className="okbox" role="status" style={{ fontSize: 13.5 }}>{ok}</p>}
          {!locked && (
            <div className="rowb">
              <button className="b" onClick={saveDraft}>Enregistrer le brouillon</button>
              <button className="b pri" style={{ borderRadius: 9 }} onClick={send} disabled={busy}>Envoyer ma pré-inscription <img src={arrowRight} alt="" /></button>
            </div>
          )}
        </fieldset>

        <div className="r" style={{ gap: 18 }}>
          <div className="panel tint" style={{ borderColor: "var(--line2)" }}>
            <h2>Votre parcours retenu</h2>
            <div><span className="chip2 hl">{f.institution} · Votre préférence</span></div>
            <p style={{ fontSize: 23, fontWeight: 600, color: "var(--ink2)", lineHeight: 1.45 }}>{f.name}</p>
            <p className="p-body" style={{ fontSize: 14, color: "var(--ink2)" }}>{f.tagline || `${f.level} · ${f.institution}`}{d?.profile.career_goal ? ` · Votre projet : ${d.profile.career_goal}.` : ""}</p>
            <hr className="hr" />
            <b style={{ fontSize: 13.5, color: "var(--ink2)" }}>Rentrée visée</b>
            <p className="p-body" style={{ fontSize: 14, color: "var(--ink2)" }}>{campaign ? `${campaign.name} · Candidatures du ${frDate(campaign.opens_on)} au ${frDate(campaign.closes_on)}` : "Campagne en cours"}</p>
            {!locked && (
              <label className="fld" style={{ fontSize: 13.5, color: "var(--ink2)" }}>Formation choisie
                <select value={f.id} onChange={(e) => { setParams({ formation: e.target.value }, { replace: true }); reset(); }}>
                  {FORMATIONS.map((x) => <option key={x.id} value={x.id}>{x.institution} · {x.name}</option>)}
                </select>
              </label>
            )}
            {!locked && pre && pre.program_id !== Number(f.id) && (
              <p className="small" role="status" style={{ fontSize: 12.5, color: "var(--blue2)" }}>Formation modifiée : cliquez sur « Enregistrer le brouillon » pour garder ce choix.</p>
            )}
            {!locked && <div><Link className="b" to="/comparaison" style={{ borderRadius: 9 }}>Comparer les formations</Link></div>}
          </div>
          <div className="panel">
            <h2>Et après l’envoi ?</h2>
            {[["Pré-inscription reçue", "Une notification vous confirme la réception."], ["QCM personnalisé", "Des questions pour mieux comprendre vos acquis."], ["Échange avec un conseiller", "Votre dossier et vos attentes seront étudiés ensemble."]].map(([t, d], i) => (
              <div className="rowg" key={t} style={{ alignItems: "flex-start", flexWrap: "nowrap", gap: 12 }}>
                <span className="avatar" style={{ width: 25, height: 25, fontSize: 12.5, background: "var(--panel)", border: 0 }}>{i + 1}</span>
                <div className="kv" style={{ gap: 4 }}><b style={{ color: "var(--ink2)" }}>{t}</b><small style={{ color: "var(--muted3)" }}>{d}</small></div>
              </div>
            ))}
            <hr className="hr" />
            <p className="small" style={{ color: "var(--muted3)", fontSize: 12.5 }}>Aucun paiement à cette étape. L’admission sera décidée par l’établissement après examen humain.</p>
          </div>
        </div>
      </div>
    </div>
  );
}
