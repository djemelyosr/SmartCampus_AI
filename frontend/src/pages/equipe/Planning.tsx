import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../../components/Icon";
import { api, ApiError, type InterviewDetail, type PlanningAppointment, type PlanningWeek, type TeamSlot } from "../../lib/api";
import { useAuth } from "../../lib/auth";

const TZ = "Africa/Tunis";
const dayKey = (iso: string) => new Date(iso).toLocaleDateString("fr-CA", { timeZone: TZ }); // YYYY-MM-DD in Tunis
const hourKey = (iso: string) => new Date(iso).toLocaleTimeString("fr-FR", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
const dayLabel = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString("fr-FR", { weekday: "short", day: "2-digit" });
const longDate = (iso: string) => new Date(iso).toLocaleDateString("fr-FR", { timeZone: TZ, weekday: "long", day: "numeric", month: "long", year: "numeric" });
const slotLabel = (iso: string) => `${new Date(iso).toLocaleDateString("fr-FR", { timeZone: TZ, weekday: "short", day: "numeric", month: "long" })} · ${hourKey(iso)}`;
const addDays = (d: string, n: number) => { const x = new Date(`${d}T12:00:00`); x.setDate(x.getDate() + n); return x.toLocaleDateString("fr-CA"); };
const STATUS_LABEL: Record<string, string> = { confirmed: "Confirmé", proposed: "En attente du candidat" };
const REASONS = ["Empêchement du candidat", "Indisponibilité du conseiller", "Autre motif"];
const sel = { padding: "8px 12px", fontSize: 12.5, borderRadius: 8, cursor: "pointer" } as const;
// SA-75: a slot the team opens starts on the hour or half hour, between 08:00 and 18:00 (Tunis time).
const HOURS = Array.from({ length: 21 }, (_, i) => `${String(8 + Math.floor(i / 2)).padStart(2, "0")}:${i % 2 ? "30" : "00"}`);
const isoAt = (d: string, h: string) => `${d}T${h}:00+01:00`;

export default function Planning() {
  const { user } = useAuth();
  const scope = user?.role === "iit_head" ? "IIT" : user?.role === "isb_head" ? "ISB" : null;
  const [start, setStart] = useState<string | undefined>(undefined);
  const [fInst, setFInst] = useState("");
  const [fAdv, setFAdv] = useState("");
  const [fStatus, setFStatus] = useState("");
  const [week, setWeek] = useState<PlanningWeek | null>(null);
  const [advisors, setAdvisors] = useState<{ id: number; name: string }[]>([]);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  // selection
  const [pickSlot, setPickSlot] = useState<string | null>(null);
  const [selAppt, setSelAppt] = useState<PlanningAppointment | null>(null);
  const [brief, setBrief] = useState<InterviewDetail | null>(null);
  // invitation form
  const [cand, setCand] = useState<number | "">("");
  const [adv, setAdv] = useState<number | "">("");
  const [mode, setMode] = useState("Visioconférence");
  // rescheduling form
  const [newSlot, setNewSlot] = useState("");
  const [reason, setReason] = useState(REASONS[0]);
  // SA-75: slots managed by the team (open / close)
  const [teamSlots, setTeamSlots] = useState<TeamSlot[]>([]);
  const [mDay, setMDay] = useState("");
  const [mHour, setMHour] = useState("10:00");
  const [slotMsg, setSlotMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(() => {
    setError("");
    api.planning({ start, days: 7, institution: fInst || undefined, interviewer_id: fAdv ? Number(fAdv) : undefined, status: fStatus || undefined })
      .then((w) => {
        setWeek(w); if (!start) setStart(w.start);
        api.teamSlots(w.start, 7).then((r) => setTeamSlots(r.slots)).catch(() => setTeamSlots([]));
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
  }, [start, fInst, fAdv, fStatus]);

  useEffect(load, [load]);
  useEffect(() => { api.interviewers().then(setAdvisors).catch(() => setAdvisors([])); }, []);
  useEffect(() => {
    setBrief(null);
    if (selAppt) api.interviewCandidate(selAppt.pre_registration_id).then(setBrief).catch(() => setBrief(null));
  }, [selAppt]);
  useEffect(() => { if (week && cand === "" && week.queue.length) setCand(week.queue[0].pre_registration_id); }, [week, cand]);

  // Monday to Friday, plus Saturday / Sunday when the team opened a slot there or an appointment falls on it (SA-75).
  const days = useMemo(() => {
    if (!week) return [];
    const used = new Set([...week.slots.map((x) => dayKey(x.slot)), ...week.appointments.map((a) => dayKey(a.scheduled_at)), ...teamSlots.map((t) => dayKey(t.slot))]);
    return Array.from({ length: 7 }, (_, i) => addDays(week.start, i)).filter((d, i) => i < 5 || used.has(d));
  }, [week, teamSlots]);
  // Default hours plus the hours the team added (e.g. 15:30), in order.
  const rows = useMemo(() => {
    if (!week) return [];
    const hs = new Set([...week.slot_times, ...week.slots.map((x) => hourKey(x.slot)), ...week.appointments.map((a) => hourKey(a.scheduled_at)), ...teamSlots.map((t) => hourKey(t.slot))]);
    return [...hs].sort();
  }, [week, teamSlots]);
  const closedAt = (d: string, h: string) => teamSlots.find((t) => !t.open && dayKey(t.slot) === d && hourKey(t.slot) === h);
  const closedSlots = teamSlots.filter((t) => !t.open);
  const cell = (d: string, h: string) => {
    const appts = (week?.appointments ?? []).filter((a) => dayKey(a.scheduled_at) === d && hourKey(a.scheduled_at) === h);
    const slot = (week?.slots ?? []).find((s) => dayKey(s.slot) === d && hourKey(s.slot) === h);
    return { appts, slot };
  };
  const freeSlots = (week?.slots ?? []).filter((s) => s.free);
  const today = new Date().toLocaleDateString("fr-CA", { timeZone: TZ });
  const filtered = !!(fInst || fAdv || fStatus);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setBusy(true); setMsg("");
    try { await fn(); setMsg(ok); load(); } catch (e) { setMsg(`Impossible : ${e instanceof ApiError ? e.message : "le serveur est injoignable."}`); }
    finally { setBusy(false); }
  }
  const invite = () => {
    if (!pickSlot || cand === "") return;
    const who = week?.queue.find((q) => q.pre_registration_id === cand)?.candidate ?? "";
    void act(() => api.invite({ pre_registration_id: Number(cand), slot: pickSlot, interviewer_id: adv === "" ? null : Number(adv), mode }),
      `Invitation envoyée à ${who} pour ${slotLabel(pickSlot)} (${mode}). Le candidat la confirme depuis son espace.`)
      .then(() => { setPickSlot(null); setCand(""); });
  };
  const reschedule = () => {
    if (!selAppt || !newSlot) return;
    void act(() => api.reschedule(selAppt.id, { slot: newSlot, reason }),
      `Replanification proposée : ${slotLabel(newSlot)} (${reason}). Le rendez-vous actuel est conservé jusqu’à l’accord du candidat.`)
      .then(() => setNewSlot(""));
  };
  async function manage(open: boolean, iso?: string) {
    const slot = iso ?? (mDay ? isoAt(mDay, mHour) : "");
    if (!slot) return setSlotMsg({ ok: false, text: "Choisissez un jour et une heure." });
    setBusy(true); setSlotMsg(null);
    try {
      await (open ? api.openSlot(slot) : api.closeSlot(slot));
      setSlotMsg({ ok: true, text: `Créneau ${open ? "ouvert" : "fermé"} : ${slotLabel(slot)}. ${open ? "Les candidats le voient dès maintenant." : "Il n’est plus proposé aux candidats."}` });
      if (!open) setPickSlot(null);
      load();
    } catch (e) { setSlotMsg({ ok: false, text: `Impossible : ${e instanceof ApiError ? e.message : "le serveur est injoignable."}` }); }
    finally { setBusy(false); }
  }
  const cancel = () => {
    if (!selAppt) return;
    void act(() => api.cancelPlanned(selAppt.id), selAppt.status === "proposed" ? "Proposition retirée." : "Rendez-vous annulé : le candidat revient dans la file à planifier.")
      .then(() => setSelAppt(null));
  };

  return (
    <div className="ws" style={{ gap: 18 }}>
      <div className="rowb">
        <div>
          <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Planning des entretiens</h1>
          <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 13, color: "var(--muted3)" }}>
            Planning {scope ?? "IIT / ISB"}{week && ` · Semaine du ${new Date(`${week.start}T12:00:00`).toLocaleDateString("fr-FR", { day: "numeric", month: "long" })} au ${new Date(`${days.at(-1) ?? addDays(week.start, 4)}T12:00:00`).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" })}`} · Heure de Tunis (UTC+1)
          </p>
        </div>
      </div>

      <div className="rowg" style={{ gap: 8 }}>
        {scope ? <span className="b" style={sel}>{scope}</span> : (
          <select className="b" aria-label="Établissement" value={fInst} onChange={(e) => setFInst(e.target.value)} style={sel}>
            <option value="">IIT &amp; ISB</option><option value="IIT">IIT</option><option value="ISB">ISB</option>
          </select>
        )}
        <select className="b" aria-label="Conseiller" value={fAdv} onChange={(e) => setFAdv(e.target.value)} style={sel}>
          <option value="">Tous les conseillers</option>
          {advisors.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className="b" aria-label="Statut" value={fStatus} onChange={(e) => setFStatus(e.target.value)} style={sel}>
          <option value="">Tous les statuts</option><option value="confirmed">Confirmé</option><option value="proposed">En attente du candidat</option><option value="free">Libre</option>
        </select>
        {filtered && <button type="button" className="b" style={{ ...sel, padding: "6px 10px" }} onClick={() => { setFInst(""); setFAdv(""); setFStatus(""); }}>Réinitialiser</button>}
        {week && <span className="small" style={{ fontSize: 12 }}>{week.appointments.length} rendez-vous · {freeSlots.length} créneau(x) libre(s) · {week.queue.length} candidat(s) à planifier</span>}
      </div>
      {error && <p className="okbox" role="alert" style={{ background: "#fdecec", color: "#8a1c1c" }}>{error}</p>}

      <div className="layout">
        <div className="main" style={{ gap: 14, flex: "1 1 700px" }}>
          <div className="panel">
            <h2 style={{ fontSize: 16 }}>Calendrier de l’équipe</h2>
            <div className="rowb">
              <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--ink2)" }}>{week ? `${dayLabel(week.start)} – ${dayLabel(days.at(-1) ?? addDays(week.start, 4))}` : "Chargement…"}</span>
              <span className="rowg" style={{ gap: 6 }}>
                <button className="b" style={{ padding: "4px 10px" }} aria-label="Semaine précédente" disabled={!week} onClick={() => week && setStart(addDays(week.start, -7))}>‹</button>
                <button className="b" style={{ padding: "6px 12px", fontSize: 12.5 }} onClick={() => setStart(today)}>Aujourd’hui</button>
                <button className="b" style={{ padding: "4px 10px" }} aria-label="Semaine suivante" disabled={!week} onClick={() => week && setStart(addDays(week.start, 7))}>›</button>
              </span>
            </div>
            {week && (
              <div style={{ display: "grid", gridTemplateColumns: `44px repeat(${days.length}, minmax(0, 1fr))`, gap: 8 }}>
                <small style={{ fontSize: 10, color: "var(--muted3)" }}>UTC+1</small>
                {days.map((d) => <b key={d} style={{ fontSize: 12, textAlign: "center", padding: 6, borderRadius: 6, background: d === today ? "var(--panel)" : "none", color: "var(--ink2)", textTransform: "capitalize" }}>{dayLabel(d)}</b>)}
                {rows.map((h) => (
                  <FragmentRow key={h} h={h}>
                    {days.map((d) => {
                      const { appts, slot } = cell(d, h);
                      const k = `${d}-${h}`;
                      if (appts.length) {
                        const a = appts[0]!;
                        const on = selAppt?.id === a.id;
                        return (
                          <button key={k} className={`slot ${a.status === "confirmed" ? "conf" : "busy"} ${on ? "pick" : ""}`} onClick={() => { setSelAppt(a); setPickSlot(null); setNewSlot(""); setMDay(d); setMHour(h); }}>
                            <b>{a.candidate}</b>
                            <span>{a.interviewer?.name ?? "Conseiller à définir"} · {STATUS_LABEL[a.status] ?? a.status}{appts.length > 1 ? ` · +${appts.length - 1}` : ""}</span>
                          </button>
                        );
                      }
                      if (slot?.free && fStatus !== "confirmed" && fStatus !== "proposed") {
                        const picked = pickSlot === slot.slot;
                        return (
                          <button key={k} className={`slot ${picked ? "pick" : ""}`} onClick={() => { setPickSlot(slot.slot); setSelAppt(null); setMDay(d); setMHour(h); }}>
                            {picked ? <><b>Créneau sélectionné</b><span>{h} · {week.slot_minutes} min · Libre</span></> : "Disponible"}
                          </button>
                        );
                      }
                      const closed = closedAt(d, h);
                      if (closed && fStatus !== "confirmed" && fStatus !== "proposed") {
                        return (
                          <button key={k} className="slot" title="Créneau fermé par l’équipe" style={{ background: "#f6f6f6", borderStyle: "dashed", color: "var(--muted3)" }}
                            onClick={() => { setMDay(d); setMHour(h); setPickSlot(null); setSelAppt(null); }}>Fermé</button>
                        );
                      }
                      return <div key={k} className="slot" aria-hidden="true" style={{ opacity: 0.35, background: "none", borderStyle: "dashed" }} />;
                    })}
                  </FragmentRow>
                ))}
              </div>
            )}
            <div className="rowg" style={{ gap: 10 }}>
              <span className="chip2 hl">Confirmé</span>
              <span className="chip2 hl line" style={{ background: "#fff" }}>En attente du candidat</span>
              <span className="small" style={{ fontSize: 11.5 }}>Créneaux de {week?.slot_minutes ?? 30} min{pickSlot ? ` · Créneau sélectionné : ${slotLabel(pickSlot)}` : " · Cliquez sur un créneau « Disponible » pour inviter un candidat"}</span>
            </div>
          </div>

          <div className="panel">
            <h2 style={{ fontSize: 16 }}>File des candidats · À planifier</h2>
            {week && week.queue.length === 0 && <p className="p-muted" style={{ fontSize: 12.5 }}>Aucun candidat à planifier pour ce filtre.</p>}
            {week && week.queue.length > 0 && <div className="row-tbl head" style={{ gridTemplateColumns: "1fr 1.2fr 24px" }}><span>Candidat / parcours</span><span style={{ textAlign: "right" }}>Étape du dossier</span><span /></div>}
            {week?.queue.map((q) => (
              <button key={q.pre_registration_id} className="row-tbl" style={{ gridTemplateColumns: "1fr 1.2fr 24px", background: cand === q.pre_registration_id ? "var(--panel)" : "none", border: 0, borderBottom: "1px solid #eef3f8", textAlign: "left" }} onClick={() => setCand(q.pre_registration_id)}>
                <span><b style={{ display: "block", fontSize: 13 }}>{q.candidate}</b><small style={{ fontSize: 11.5, color: "var(--muted3)" }}>{q.reference} · {q.institution} · {q.program}</small></span>
                <span style={{ textAlign: "right", fontSize: 12, color: "var(--muted3)" }}>{q.status === "qcm_pending" ? "QCM en cours ou terminé" : "Pré-inscription reçue"}<br />Entretien à planifier</span><span>›</span>
              </button>
            ))}
          </div>
        </div>

        <aside className="side" style={{ width: 330, gap: 14 }}>
          {selAppt && (
            <div className="panel tint" style={{ borderRadius: 12, gap: 10 }}>
              <h2 style={{ fontSize: 15 }}>{selAppt.status === "confirmed" ? "Rendez-vous confirmé" : "Proposition en attente du candidat"}</h2>
              <div><span className="chip2 hl line" style={{ fontSize: 11 }}>{selAppt.candidate} · {selAppt.reference}</span></div>
              <p style={{ fontSize: 20, fontWeight: 600, color: "var(--ink2)", lineHeight: 1.3, textTransform: "capitalize" }}>{longDate(selAppt.scheduled_at)}<br />{hourKey(selAppt.scheduled_at)} – {hourKey(selAppt.ends_at)}</p>
              <p className="p-muted" style={{ fontSize: 12, lineHeight: 1.5 }}>{selAppt.interviewer?.name ?? "Conseiller à définir"} · {selAppt.institution}<br />{selAppt.mode} · Heure de Tunis (UTC+1)</p>
              {selAppt.notes && <p className="small" style={{ fontSize: 11.5 }}>{selAppt.notes}</p>}
              <hr className="hr" />
              <div className="kvx"><small>FORMATION CHOISIE</small><b>{selAppt.program} · {selAppt.institution}</b></div>
              {brief ? (
                <>
                  <p className="p-muted" style={{ fontSize: 12 }}>{brief.summary}</p>
                  <div className="grid g2" style={{ gap: 10 }}>
                    <div className="kvx"><small>QCM</small><b>{brief.qcm_result ? `${brief.qcm_result.good} / ${brief.qcm_result.total}` : "Pas encore passé"}</b></div>
                    <div className="kvx"><small>NIVEAU DÉCLARÉ</small><b>{brief.school_level ?? "Non renseigné"}</b></div>
                  </div>
                  {brief.qcm_result && <p className="small" style={{ fontSize: 11 }}>{brief.qcm_result.by_section.map((s) => `${s.section} ${s.good}/${s.total}`).join(" · ")}. Aucun résultat d’admission.</p>}
                </>
              ) : <p className="small" style={{ fontSize: 11 }}>Chargement de la synthèse…</p>}
              <Link className="b" style={{ fontSize: 12.5, borderRadius: 8 }} to={`/equipe/entretien?id=${selAppt.pre_registration_id}`}>Ouvrir le dossier entretien <Icon name="ur" size={13} /></Link>
              {selAppt.status === "confirmed" && (
                <>
                  <label className="fld" style={{ fontSize: 12 }}>Nouveau créneau proposé
                    <select className="sel" value={newSlot} onChange={(e) => setNewSlot(e.target.value)}>
                      <option value="">Choisir un créneau libre…</option>
                      {freeSlots.map((s) => <option key={s.slot} value={s.slot}>{slotLabel(s.slot)}</option>)}
                    </select>
                  </label>
                  {freeSlots.length === 0 && <p className="small" style={{ fontSize: 11 }}>Aucun créneau libre cette semaine : changez de semaine avec ‹ ›.</p>}
                  <label className="fld" style={{ fontSize: 12 }}>Motif de replanification
                    <select className="sel" value={reason} onChange={(e) => setReason(e.target.value)}>{REASONS.map((o) => <option key={o}>{o}</option>)}</select>
                  </label>
                  <button className="b" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy || !newSlot} onClick={reschedule}>Proposer une replanification <Icon name="calendar" size={13} /></button>
                  <p className="small" style={{ fontSize: 11 }}>Le créneau confirmé reste inchangé tant que le nouveau rendez-vous n’est pas accepté.</p>
                </>
              )}
              <button className="b" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy} onClick={cancel}>{selAppt.status === "proposed" ? "Retirer la proposition" : "Annuler le rendez-vous"}</button>
            </div>
          )}

          <div className="panel" style={{ gap: 12 }}>
            <h2 style={{ fontSize: 16 }}>Gérer les créneaux</h2>
            <p className="small" style={{ fontSize: 11.5 }}>Ouvrez un créneau supplémentaire (samedi, autre heure) ou fermez-en un (absence, jour férié). Un créneau réservé ne peut pas être fermé.</p>
            <div className="grid g2" style={{ gap: 8 }}>
              <label className="fld" style={{ fontSize: 12 }}>Jour<input className="sel" type="date" value={mDay} onChange={(e) => setMDay(e.target.value)} /></label>
              <label className="fld" style={{ fontSize: 12 }}>Heure
                <select className="sel" value={mHour} onChange={(e) => setMHour(e.target.value)}>{HOURS.map((h) => <option key={h}>{h}</option>)}</select>
              </label>
            </div>
            <div className="rowg" style={{ gap: 8 }}>
              <button className="b pri" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy || !mDay} onClick={() => void manage(true)}>Ouvrir ce créneau</button>
              <button className="b" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy || !mDay} onClick={() => void manage(false)}>Fermer ce créneau</button>
            </div>
            {slotMsg && <p className={slotMsg.ok ? "okbox" : "errbox"} role={slotMsg.ok ? "status" : "alert"}>{slotMsg.text}</p>}
            {closedSlots.length > 0 && (
              <div className="kv" style={{ gap: 6 }}>
                <small style={{ fontSize: 11.5, color: "var(--muted3)" }}>Créneaux fermés cette semaine</small>
                {closedSlots.map((t) => (
                  <div key={t.slot} className="rowb" style={{ fontSize: 12.5 }}>
                    <span>{slotLabel(t.slot)}</span>
                    <button className="b" style={{ padding: "4px 10px", fontSize: 12 }} disabled={busy} onClick={() => void manage(true, t.slot)}>Rouvrir</button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="panel" style={{ gap: 12 }}>
            <h2 style={{ fontSize: 16 }}>Inviter un candidat</h2>
            <div><span className="chip2 hl line" style={{ fontSize: 11 }}>{pickSlot ? "Créneau libre sélectionné" : "Sélectionnez un créneau libre"}</span></div>
            <label className="fld" style={{ fontSize: 12 }}>Candidat
              <select className="sel" value={cand} onChange={(e) => setCand(e.target.value ? Number(e.target.value) : "")}>
                {!week?.queue.length && <option value="">Aucun candidat à planifier</option>}
                {week?.queue.map((q) => <option key={q.pre_registration_id} value={q.pre_registration_id}>{q.candidate} - {q.institution}</option>)}
              </select>
            </label>
            <label className="fld" style={{ fontSize: 12 }}>Conseiller
              <select className="sel" value={adv} onChange={(e) => setAdv(e.target.value ? Number(e.target.value) : "")}>
                <option value="">À définir</option>
                {advisors.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            </label>
            <label className="fld" style={{ fontSize: 12 }}>Créneau · Heure de Tunis<input className="sel" readOnly value={pickSlot ? `${slotLabel(pickSlot)} (${week?.slot_minutes ?? 30} min)` : "Cliquez sur « Disponible » dans le calendrier"} /></label>
            <label className="fld" style={{ fontSize: 12 }}>Mode
              <select className="sel" value={mode} onChange={(e) => setMode(e.target.value)}>{(week?.modes ?? ["Visioconférence"]).map((o) => <option key={o}>{o}</option>)}</select>
            </label>
            <div><button className="b pri" style={{ fontSize: 12.5, borderRadius: 8 }} disabled={busy || !pickSlot || cand === ""} onClick={invite}>Envoyer l’invitation <Icon name="mail" size={14} color="#fff" /></button></div>
            <p className="small" style={{ fontSize: 11 }}>Le candidat accepte ou refuse l’invitation depuis son espace « Mes rendez-vous ».</p>
          </div>
        </aside>
      </div>
      {msg && <p className="okbox" role="status">{msg}</p>}
      <div className="notice" style={{ borderRadius: 9 }}><Icon name="shield" size={16} color="var(--blue2)" /><span style={{ fontSize: 13, color: "var(--ink2)" }}>Les créneaux et les scores servent à préparer l’échange. L’avis d’entretien et la décision officielle restent du ressort des personnes habilitées.</span></div>
    </div>
  );
}

function FragmentRow({ h, children }: { h: string; children: React.ReactNode }) {
  return <><small style={{ fontSize: 11, color: "var(--muted3)", paddingTop: 10 }}>{h}</small>{children}</>;
}
