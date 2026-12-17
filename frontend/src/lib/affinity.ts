import { useEffect, useState } from "react";
import { api } from "./api";
import { useAuth } from "./auth";
import type { Formation } from "./catalog";

const norm = (s: string) => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
// a few synonyms so that "maths" matches "mathématiques", "informatique" matches "logiciel"...
const ALIASES: Record<string, string[]> = {
  maths: ["math", "mathemat", "analyse", "algebre"], informatique: ["informat", "logiciel", "programm", "developpe", "code"],
  "ia / data": ["donnee", "data", "intelligence artificielle", "ia "], gestion: ["gestion", "management", "entreprise", "commerce"],
  finance: ["financ", "comptab", "banque"], physique: ["physique", "electron"], ingenierie: ["ingenier", "ingenieur"],
  "voie preparatoire": ["prepa", "preparatoire"], licence: ["licence"],
};

/** Interests of the signed-in candidate (profile + what the assistant learnt), [] for visitors and team accounts. */
export function useMyInterests(): { terms: string[]; shortlist: number[]; goal: string | null; loaded: boolean } {
  const { user } = useAuth();
  const [st, setSt] = useState({ terms: [] as string[], shortlist: [] as number[], goal: null as string | null, loaded: false });
  useEffect(() => {
    if (user?.role !== "candidate") { setSt((s) => ({ ...s, loaded: true })); return; }
    api.dossier().then((d) => {
      const o = d.orientation;
      const terms = [...new Set([...o.subjects, ...o.interests, ...o.tracks, ...o.goals, ...d.profile.favorite_subjects, ...d.profile.interests])];
      setSt({ terms, shortlist: o.shortlist.map((x) => x.id), goal: d.profile.career_goal || o.goals[0] || null, loaded: true });
    }).catch(() => setSt((s) => ({ ...s, loaded: true })));
  }, [user]);
  return st;
}

/** Indicative affinity between a formation and the candidate's interests (text match, never an admission criterion). */
export function affinity(f: Formation, terms: string[], shortlisted = false): { label: string; matched: string[] } {
  const text = norm(`${f.name} ${f.tagline} ${f.keywords} ${f.level} ${f.domain}`);
  const matched = terms.filter((t) => [norm(t), ...(ALIASES[norm(t)] ?? [])].some((k) => k.length > 2 && text.includes(k)));
  const score = matched.length + (shortlisted ? 1 : 0);
  return { label: !terms.length ? "Affinité à découvrir" : score >= 2 ? "Affinité élevée" : score === 1 ? "Affinité à explorer" : "Alternative à explorer", matched };
}
