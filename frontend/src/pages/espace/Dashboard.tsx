import { Link } from "react-router-dom";
import Journey from "../../components/Journey";
import { initials } from "../../components/CandidateLayout";
import { useAuth } from "../../lib/auth";
import { FORMATIONS } from "../../lib/catalog";
import { LEVEL_LABEL, useDossier } from "../../lib/dossier";
import { fmtDayMonth, fmtTime } from "../../lib/dates";
import sparkles from "../../assets/d-sparkles.svg";
import arrowRight from "../../assets/d-arrow-right.svg";
import arrowUpRight from "../../assets/d-arrow-up-right.svg";
import message from "../../assets/d-message.svg";
import compare from "../../assets/d-compare.svg";
import clipboard from "../../assets/clipboard-list.svg";
import code from "../../assets/d-code.svg";
import calc from "../../assets/d-calc.svg";
import briefcase from "../../assets/briefcase.svg";
import messages from "../../assets/d-messages.svg";

const ICON: Record<string, string> = { licence: code, prepa: calc, ingenierie: code, other: briefcase };
const NEXT: Record<number, [string, string, string]> = {
  1: ["Parlons de vos envies", "Racontez à l’assistant vos matières préférées et vos projets : il vous propose des formations de l’IIT et de l’ISB, sans choisir à votre place.", "chat"],
  2: ["Comparez vos pistes", "L’assistant vous a proposé des formations. Comparez-les, puis envoyez votre pré-inscription quand vous êtes prêt.", "/comparaison"],
  4: ["Passez votre QCM", "Un court QCM prépare l’échange avec le conseiller. Il ne décide pas de l’admission.", "/espace/qcm"],
  5: ["Votre entretien IA", "Répondez par écrit à 6 questions posées par l’assistant (environ 15 minutes, vous pouvez reprendre plus tard). Il prépare votre rendez-vous.", "/espace/entretien-ia"],
  6: ["Votre entretien", "Réservez ou consultez votre entretien d’orientation avec un conseiller.", "/espace/entretien"],
};

export default function Dashboard() {
  const { user } = useAuth();
  const name = user?.full_name || user?.email || "";
  const first = name.split(/\s+/)[0] ?? "";
  const { d, error } = useDossier();
  const o = d?.orientation;
  const p = d?.profile;
  const step = d?.journey ?? 1;
  const [title, text, target] = NEXT[step] ?? NEXT[1]!;
  const shortlist = o?.shortlist ?? [];
  // Suggestions: the formations the assistant shortlisted, otherwise the first formations of the catalogue.
  const previews = (shortlist.length ? shortlist.map((x) => ({ id: String(x.id), inst: x.institution, level: x.level, t: x.name, d: LEVEL_LABEL[x.level] ?? "" }))
    : FORMATIONS.slice(0, 3).map((f) => ({ id: f.id, inst: f.institution, level: f.level.toLowerCase().replace("é", "e").replace("prépa", "prepa"), t: f.name, d: f.level }))).slice(0, 3);
  const goNext = () => (target === "chat" ? document.querySelector<HTMLButtonElement>(".fab")?.click() : undefined);
  const interests = [...(o?.subjects ?? []), ...(o?.interests ?? []), ...(p?.favorite_subjects ?? []), ...(p?.interests ?? [])];

  return (
    <div className="ws" style={{ gap: 22 }}>
      <div className="rowb" style={{ padding: "8px 0" }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Bonjour {first}, dessinons la suite.</h1>
          <p className="p-muted" style={{ margin: "6px 0 0", fontSize: 14, color: "var(--muted2)" }}>Votre orientation prend forme. Avancez une étape à la fois, en toute confiance.</p>
        </div>
        <Link className="b" to="/espace/profil" style={{ color: "var(--navy)" }}>Voir mon profil <img src={arrowUpRight} alt="" /></Link>
      </div>

      <Journey current={step} chevrons />
      {error && <p className="errbox" role="alert">{error}</p>}

      <div className="detail">
        <div className="l">
          <section className="nba">
            <div className="eb"><img src={sparkles} alt="" />VOTRE PROCHAINE ÉTAPE</div>
            <h2>{title}</h2>
            <p>{text}</p>
            <div className="rowb">
              {target === "chat"
                ? <button className="go" onClick={goNext}>{o?.conversations ? "Reprendre mon orientation" : "Commencer mon orientation"} <img src={arrowRight} alt="" /></button>
                : <Link className="go" to={target}>Continuer <img src={arrowRight} alt="" /></Link>}
              <span style={{ color: "var(--cyan)", fontSize: 13.5 }}>{o?.last_message_at ? `Dernier échange · ${fmtDayMonth(o.last_message_at)}, ${fmtTime(o.last_message_at)}` : "Aucun échange pour le moment"}</span>
            </div>
          </section>

          <div className="panel">
            <h2 style={{ color: "var(--navy)" }}>Votre parcours, en clair</h2>
            <div className="rowg" style={{ gap: 18, alignItems: "flex-start", flexWrap: "nowrap" }}>
              <div className="metric"><img src={message} alt="" /><b>{String(o?.conversations ?? 0).padStart(2, "0")}</b><span>{(o?.conversations ?? 0) > 1 ? "Conversations" : "Conversation"}</span></div>
              <div className="metric"><img src={compare} alt="" /><b>{String(shortlist.length).padStart(2, "0")}</b><span>Pistes à explorer</span></div>
              <div className="metric"><img src={clipboard} alt="" /><b>{d?.has_preinscription ? "Envoyée" : "À venir"}</b><span>Pré-inscription</span></div>
            </div>
            <hr className="hr" />
            <p className="p-muted" style={{ fontSize: 14, color: "var(--muted2)" }}>
              {d?.has_preinscription
                ? <>Dossier {d.reference} · {d.program?.name}, {d.program?.institution}. <Link to="/espace/suivi" style={{ color: "var(--navy)" }}>Suivre ma candidature →</Link></>
                : "Aucun dossier envoyé pour le moment. Prenez le temps de comparer vos possibilités."}
            </p>
          </div>

          <div className="panel">
            <h2 style={{ color: "var(--navy)" }}>{shortlist.length ? "Les pistes proposées par l’assistant" : "À explorer ensemble"}</h2>
            <div className="grid g3" style={{ gap: 14 }}>
              {previews.map((x) => (
                <div className="prev" key={x.id}>
                  <div className="rowb"><span className="chip2 hl line" style={{ color: "var(--navy)" }}>{x.inst}</span><img src={ICON[x.level] ?? code} alt="" /></div>
                  <b>{x.t}</b>
                  <span>{x.d}</span>
                  <Link to={`/formations/${x.id}`} style={{ fontSize: 13.5, fontWeight: 600, color: "var(--navy)" }}>Découvrir →</Link>
                </div>
              ))}
              {!previews.length && <p className="p-muted">Le catalogue est vide pour le moment.</p>}
            </div>
          </div>
        </div>

        <div className="r">
          <div className="panel">
            <h2 style={{ color: "var(--navy)" }}>Votre profil se précise</h2>
            <div className="rowg" style={{ gap: 12, flexWrap: "nowrap" }}>
              <div className="avatar">{initials(name)}</div>
              <div className="kv" style={{ gap: 3 }}><b>{name}</b><small>{p?.school_level || o?.level || "Niveau non renseigné"}</small></div>
            </div>
            <div className="rowb" style={{ fontSize: 14, color: "var(--navy)" }}><span>Profil enrichi</span><span>{p?.pct ?? 0} %</span></div>
            <div className="prog"><i style={{ width: `${p?.pct ?? 0}%` }} /></div>
            <hr className="hr" />
            <div className="kv"><small>Intérêts</small>{interests.length ? [...new Set(interests)].join(", ") : "À découvrir avec l’assistant"}</div>
            <div className="kv"><small>Projet</small>{p?.career_goal || o?.goals.join(", ") || "Non renseigné"}</div>
            <div className="kv"><small>Préférence</small>{o?.style.length ? o.style.join(", ") : "Non renseignée"}</div>
            {!(p && Object.keys(p.constraints).length) && <div><Link to="/espace/profil" className="chip2 amber" style={{ background: "#fff4de", border: 0 }}>À préciser · contraintes et mobilité</Link></div>}
          </div>
          <div className="panel" style={{ background: "#f5f8fc", borderRadius: 16 }}>
            <h2 style={{ color: "var(--navy)" }}>Une équipe à vos côtés</h2>
            <img src={messages} alt="" width={26} height={26} />
            <p className="p-body" style={{ fontSize: 14 }}>Une question sur votre futur parcours ? Le service admissions peut prendre le relais à tout moment.</p>
            <div><button className="b" style={{ color: "var(--navy)" }} onClick={() => document.querySelector<HTMLButtonElement>(".fab")?.click()}>Contacter un conseiller</button></div>
          </div>
        </div>
      </div>
    </div>
  );
}
