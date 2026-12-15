import { useEffect, useState } from "react";
import { api, ApiError, type Conversation } from "../../lib/api";

/** Event listened to by the chat widget: reopen one of the candidate's conversations and continue it. */
export const OPEN_CONVERSATION = "smartcampus:open-conversation";

const fmt = (iso: string) =>
  new Date(iso).toLocaleString("fr-FR", { day: "2-digit", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" });
const LANG: Record<string, string> = { fr: "Français", tn: "Tounsi", arabizi: "Arabizi" };

/** History of the signed-in candidate's conversations with the assistant (only their own, served by GET /api/conversations). */
export default function Conversations() {
  const [items, setItems] = useState<Conversation[] | null>(null);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);

  useEffect(() => {
    api.myConversations()
      .then((all) => {
        const used = all.filter((c) => c.messages.length > 0).sort((a, b) => b.id - a.id);
        setItems(used);
        if (used.length) setOpenId(used[0].id);
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
  }, []);

  const current = items?.find((c) => c.id === openId) ?? null;
  const resume = (id: number) => window.dispatchEvent(new CustomEvent(OPEN_CONVERSATION, { detail: { id } }));

  return (
    <div className="ws" style={{ gap: 22 }}>
      <div>
        <h1 style={{ margin: 0, fontSize: 28, fontWeight: 600, letterSpacing: -0.8, color: "var(--navy)" }}>Mes conversations</h1>
        <p className="p-muted" style={{ margin: "6px 0 0" }}>L’historique de vos échanges avec l’assistant SmartCampus. Vous seul y avez accès.</p>
      </div>
      {error && <div className="panel"><p className="p-muted">Impossible de charger l’historique : {error}</p></div>}
      {items && items.length === 0 && (
        <div className="panel"><p className="p-muted">Aucune conversation pour le moment. Ouvrez l’assistant en bas à droite pour commencer.</p></div>
      )}
      {items && items.length > 0 && (
        <div className="conv-hist">
          <nav className="panel conv-list" aria-label="Liste des conversations">
            {items.map((c) => {
              const first = c.messages.find((m) => m.role === "user")?.content ?? "Conversation";
              return (
                <button key={c.id} type="button" className={`conv-item ${c.id === openId ? "on" : ""}`} onClick={() => setOpenId(c.id)}>
                  <b>{first.length > 60 ? first.slice(0, 60) + "…" : first}</b>
                  <small>{fmt(c.created_at)} · {c.messages.length} messages{c.language ? ` · ${LANG[c.language] ?? c.language}` : ""}</small>
                </button>
              );
            })}
          </nav>
          {current && (
            <section className="panel conv-read" aria-label="Messages de la conversation">
              <div className="rowb" style={{ gap: 12, flexWrap: "wrap" }}>
                <h2>Conversation du {fmt(current.created_at)}</h2>
                <button type="button" className="btn btn-primary" style={{ padding: "10px 16px" }} onClick={() => resume(current.id)}>
                  Reprendre dans le chat
                </button>
              </div>
              {current.messages.map((m) => (
                <div key={m.id} className={m.role === "user" ? "conv-me" : "conv-bot"}>
                  <small>{m.role === "user" ? "Vous" : "SmartCampus AI"} · {new Date(m.created_at).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}</small>
                  <span style={{ whiteSpace: "pre-wrap" }}>{m.content}</span>
                </div>
              ))}
            </section>
          )}
        </div>
      )}
    </div>
  );
}
