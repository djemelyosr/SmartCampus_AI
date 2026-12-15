/** Period filters of the statistics pages: label → number of days (null = whole campaign). */
export const RANGES: [string, number | null][] = [["Campagne complète", null], ["30 derniers jours", 30], ["7 derniers jours", 7]];

export const sinceDays = (days: number | null): string | undefined => {
  if (days === null) return undefined;
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
};

export const fr = (n: number) => n.toLocaleString("fr-FR");
export const pct = (n: number) => `${String(n).replace(".", ",")} %`;
