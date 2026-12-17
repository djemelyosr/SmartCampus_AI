import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { api } from "../lib/api";

let cached: Promise<string> | null = null;
/** Contact address set by the administrator in the campaign settings ("" when none). */
const contactEmail = () => (cached ??= api.campaign().then((c) => c.contact_email || "").catch(() => ""));

/** "Contact the team": the admissions e-mail configured by the administrator, otherwise the assistant (which can hand off to a human). */
export default function ContactLink({ className, style, children }: { className?: string; style?: CSSProperties; children: ReactNode }) {
  const [email, setEmail] = useState("");
  useEffect(() => { void contactEmail().then(setEmail); }, []);
  if (email) return <a className={className} style={style} href={`mailto:${email}`}>{children}</a>;
  return (
    <button type="button" className={className} style={{ ...style, cursor: "pointer" }} onClick={() => document.querySelector<HTMLButtonElement>(".fab")?.click()}>
      {children}
    </button>
  );
}
