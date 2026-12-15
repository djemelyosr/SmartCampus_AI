import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Dossier } from "./api";

/** The signed-in candidate's file, read from the API (`GET /api/dossier`). `d` is undefined while loading. */
export function useDossier() {
  const [d, setD] = useState<Dossier | undefined>(undefined);
  const [error, setError] = useState("");
  const reload = useCallback(() => {
    api.dossier().then((x) => { setD(x); setError(""); }).catch((e) => setError(e instanceof ApiError ? e.message : "Le serveur est injoignable."));
  }, []);
  useEffect(reload, [reload]);
  return { d, error, reload };
}

export const LEVEL_LABEL: Record<string, string> = { licence: "Licence", prepa: "Prépa", ingenierie: "Ingénierie", other: "Autre" };
