import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../../components/Icon";
import { api, ApiError, type NotifFeed, type Notif } from "../../lib/api";
import { fmtDayLong, fmtDayMonth, fmtTime, tunisDate } from "../../lib/dates";
import { useDossier } from "../../lib/dossier";

type IconName = Parameters<typeof Icon>[0]["name"];
const ICONS: Record<string, IconName> = { user: "users", folder: "folder", clipboard: "clipboard", calendar: "calendar", bell: "bell", filePlus: "filePlus", msg: "msg", check: "check" };
const FILTERS = ["Toutes", "Non lues", "À compléter", "Rendez-vous"] as const;
const CHANNELS: [string, string][] = [["espace", "Espace candidat"], ["email", "E-mail"], ["sms", "SMS"]];
const TOPICS: [string, string, string?][] = [["confirmations", "Confirmations de candidature"], ["rappels", "Rappels de rendez-vous"], ["complements", "Demandes de complément"], ["actus", "Actualités et invitations", "Facultatif"]];
const openChat = () => document.querySelector<HTMLButtonElement>(".fab")?.click();

function Sw({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} onClick={onClick}
      style={{ width: 34, height: 20, borderRadius: 20, border: 0, padding: 3, display: "flex", justifyContent: on ? "flex-end" : "flex-start", background: on ? "var(--link)" : "var(--line)", flex: "none" }}>
      <span style={{ width: 14, height: 14, borderRadius: 14, background: "#fff" }} />
    </button>
  );
}

/** Notifications derived from the candidate's real file (GET /api/dossier/notifications); read state and channels are saved server-side. */
export default function Notifications() {
  const [feed, setFeed] = useState<NotifFeed | null>(null);
  const [err, setErr] = useState("");
  const [prefs, setPrefs] = useState<Record<string, boolean>>({});
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("Toutes");
  const [saved, setSaved] = useState(false);
  const { d } = useDossier();

  const load = useCallback(() => {
    api.notifications().then((f) => { setFeed(f); setPrefs(f.prefs); }).catch((e) => setErr(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
  }, []);
  useEffect(load, [load]);

  if (err) return <p className="ws errbox" role="alert">{err}</p>;
  if (!feed) return <p className="ws small">Chargement…</p>;

  const items = feed.items;
  const visible = items.filter((n) => filter === "Toutes" || (filter === "Non lues" && !n.read) || (filter === "À compléter" && n.todo) || (filter === "Rendez-vous" && n.rdv));
  const counts = { Toutes: items.length, "Non lues": items.filter((n) => !n.read).length, "À compléter": items.filter((n) => n.todo).length, "Rendez-vous": items.filter((n) => n.rdv).length };
  const mark = async (ids: string[]) => {
    if (!ids.length) return;
    setFeed((f) => f && { ...f, items: f.items.map((n) => (ids.includes(n.id) ? { ...n, read: true } : n)) });
    try { await api.markRead(ids); } catch { load(); }
  };
  const toggle = (k: string) => { setPrefs((p) => ({ ...p, [k]: !p[k] })); setSaved(false); };
  const savePrefs = async () => { try { setPrefs(await api.savePrefs(prefs)); setSaved(true); } catch (e) { setErr(e instanceof ApiError ? e.message : "Erreur"); } };
  const today = tunisDate(Date.now());
  const group = (n: Notif) => (n.at && tunisDate(n.at) === today ? "today" : "before");
  const appt = d?.appointment;
  const channelDetail: Record<string, string> = { espace: "Confirmations et suivi du dossier", email: feed.email, sms: feed.phone || "Numéro à renseigner dans votre profil" };

  return (
    <div className="ws" style={{ gap: 22 }}>
      <div className="rowb">
        <div>
          <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Gardez le fil de votre candidature</h1>
          <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 14, color: "var(--muted3)" }}>{feed.reference ? `Dossier ${feed.reference} · ` : ""}Vos confirmations, rappels et informations à compléter.</p>
        </div>
        <button className="b" disabled={!counts["Non lues"]} onClick={() => mark(items.filter((n) => !n.read).map((n) => n.id))}>Tout marquer comme lu <Icon name="checks" size={16} /></button>
      </div>
      <div className="rowg" style={{ gap: 10 }}>
        {FILTERS.map((f) => <button key={f} className={`b ${filter === f ? "pri" : ""}`} onClick={() => setFilter(f)}>{f} · {counts[f]}</button>)}
      </div>

      <div className="detail">
        <div className="l" style={{ gap: 12, width: 850 }}>
          {(["today", "before"] as const).map((g) => {
            const list = visible.filter((n) => group(n) === g);
            if (!list.length) return null;
            return (
              <div key={g} className="col" style={{ gap: 14 }}>
                <span className="small" style={{ letterSpacing: 0.3, textTransform: "uppercase" }}>{g === "today" ? `${fmtDayLong(new Date().toISOString())} · Aujourd’hui` : "Précédemment"}</span>
                {list.map((n) => (
                  <article key={n.id} className="notif" style={!n.read ? { background: "var(--panel)" } : undefined}>
                    <div className="rowb" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
                      <div className="rowg" style={{ gap: 14, flexWrap: "nowrap", alignItems: "flex-start" }}>
                        <Icon name={ICONS[n.icon] ?? "bell"} size={18} color="var(--blue2)" />
                        <div className="kv" style={{ gap: 8 }}>
                          <b style={{ fontSize: 15, color: "var(--ink2)" }}>{n.title}</b>
                          <span style={{ fontSize: 14, color: "var(--ink2)", lineHeight: 1.45 }}>{n.body}</span>
                          <small style={{ fontSize: 12 }}>{n.at ? `${fmtDayMonth(n.at)} · ${fmtTime(n.at)}` : "À faire"} · Espace candidat</small>
                        </div>
                      </div>
                      <span style={{ fontSize: 12.5, fontWeight: 600, whiteSpace: "nowrap", color: !n.read ? "var(--blue2)" : "var(--muted3)" }}>{!n.read ? "● Non lue" : "✓ Lue"}</span>
                    </div>
                    <div className="rowb" style={{ paddingLeft: 32 }}>
                      <Link to={n.cta[1]} onClick={() => mark([n.id])} style={{ color: "var(--blue2)", fontWeight: 600, fontSize: 14 }}>{n.cta[0]} →</Link>
                      <div className="rowg" style={{ gap: 16 }}>
                        <span className={`chip2 ${n.kind === "Information à compléter" ? "warn" : "hl"}`} style={n.kind === "Information à compléter" ? { background: "#fff4de", color: "#8d6417" } : { background: "#fff" }}>{n.kind}</span>
                        {!n.read && <button className="lnk" style={{ color: "var(--muted3)", fontWeight: 400 }} onClick={() => mark([n.id])}>Marquer comme lue</button>}
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            );
          })}
          {visible.length === 0 && <p className="p-muted">Aucune notification dans cette catégorie.</p>}
        </div>

        <div className="r" style={{ gap: 20 }}>
          <div className="panel">
            <h2 style={{ fontSize: 18 }}>Vos canaux de notification</h2>
            <p className="p-muted" style={{ fontSize: 14 }}>Choisissez comment recevoir les messages de suivi.</p>
            {CHANNELS.map(([k, t]) => (
              <div className="rowb" key={k} style={{ flexWrap: "nowrap" }}><div className="kv" style={{ gap: 4 }}><b style={{ fontSize: 14 }}>{t}</b><small style={{ fontSize: 13 }}>{channelDetail[k]}</small></div><Sw on={!!prefs[k]} onClick={() => toggle(k)} label={t} /></div>
            ))}
            <hr className="hr" />
            <b style={{ fontSize: 14, color: "var(--ink2)" }}>Ce que vous souhaitez recevoir</b>
            {TOPICS.map(([k, t, dsc]) => (
              <div className="rowb" key={k} style={{ flexWrap: "nowrap" }}><div className="kv" style={{ gap: 4 }}><b style={{ fontSize: 14 }}>{t}</b>{dsc && <small style={{ fontSize: 13 }}>{dsc}</small>}</div><Sw on={!!prefs[k]} onClick={() => toggle(k)} label={t} /></div>
            ))}
            <hr className="hr" />
            <div><button className="b pri" style={{ borderRadius: 9 }} onClick={savePrefs}>Enregistrer mes préférences</button></div>
            <p className="small" style={{ fontSize: 12.5 }}>{saved ? "Préférences enregistrées." : "Le suivi reste consultable dans votre espace, quels que soient les canaux choisis."}</p>
          </div>
          <div className="panel tint" style={{ borderRadius: 16 }}>
            <h2 style={{ fontSize: 18 }}>Votre prochain rendez-vous</h2>
            {appt ? (
              <>
                <div><span className="chip2 hl" style={{ background: "none" }}>Confirmé</span></div>
                <p style={{ fontSize: 22, fontWeight: 600, color: "var(--ink2)", lineHeight: 1.45 }}>{fmtDayLong(appt.scheduled_at)}<br />{fmtTime(appt.scheduled_at)} – {fmtTime(appt.ends_at)}</p>
                <p className="p-body" style={{ fontSize: 14, color: "var(--ink2)", lineHeight: 1.45 }}>{appt.interviewer ? `Avec ${appt.interviewer} · ` : ""}{d?.program?.institution}<br />{appt.mode} · Heure de Tunis (UTC+1)</p>
              </>
            ) : <p className="p-muted" style={{ fontSize: 14 }}>{(d?.proposals ?? []).length ? "Une proposition de l’équipe attend votre réponse." : "Aucun rendez-vous confirmé pour le moment."}</p>}
            <div><Link className="b" style={{ borderRadius: 9 }} to="/espace/entretien">{appt ? "Voir les détails" : "Mes rendez-vous"} <Icon name="calendar" size={16} /></Link></div>
          </div>
          <div className="notice" style={{ borderRadius: 9, border: 0 }}><Icon name="shield" size={17} color="var(--blue2)" /><span style={{ fontSize: 14, color: "var(--ink2)" }}>Ces messages concernent le suivi du dossier. Seule une décision officielle de l’établissement peut confirmer une admission.</span></div>
          <div className="panel">
            <h2 style={{ fontSize: 18 }}>Besoin de préciser un point ?</h2>
            <p className="p-body" style={{ color: "var(--ink2)", fontSize: 14 }}>Une pièce indisponible ou un empêchement ? Prévenez le conseiller pour préparer la suite.</p>
            <div><button className="b" style={{ borderRadius: 9 }} onClick={openChat}>Contacter l’équipe</button></div>
          </div>
        </div>
      </div>
    </div>
  );
}
