import { ApiError } from "./errors";

const TOKEN_KEY = "sc_token";

export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (t: string | null) =>
  t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY);

export { ApiError } from "./errors";

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`/api${path}`, { ...init, headers });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch { /* keep statusText */ }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export type RoleName = "candidate" | "iit_head" | "isb_head" | "interviewer" | "direction" | "admin";
export type ApprovalStatus = "pending" | "approved" | "rejected";
/** Roles a visitor can ask for when signing up (never the administrator). A team role waits for an administrator. */
export type SignUpRole = Exclude<RoleName, "admin">;
export interface User {
  id: number; email: string; full_name: string; role: string; is_active?: boolean;
  approval_status?: ApprovalStatus; requested_role?: RoleName | null;
}
export interface AdminUser extends User {
  role: RoleName; is_active: boolean; approval_status: ApprovalStatus; requested_role: RoleName | null;
  reviewed_at: string | null; review_note: string | null;
  is_blocked: boolean; blocked_reason: string | null; blocked_at: string | null;
}
/** Account state set by an administrator: inactive = switched off (reactivable), blocked = refused with a reason. */
export type AccountStatus = "active" | "inactive" | "blocked";
export interface Profile {
  id: number; user_id: number; phone: string | null; school_level: string | null;
  favorite_subjects: string[]; interests: string[]; career_goal: string | null;
  constraints: Record<string, unknown>; consent_given: boolean;
}
export interface Message { id: number; role: string; content: string; modality: string; meta: Record<string, unknown>; created_at: string }
export interface Conversation { id: number; language: string | null; created_at: string; messages: Message[] }
export interface Program {
  id: number; institution: "IIT" | "ISB"; level: string; name: string; description: string;
  admission_requirements: string; duration_years: number | null; career_outcomes: string[]; active?: boolean;
}

/** Academic catalogue managed by the academic heads (GET/POST/PATCH/DELETE on each resource). */
export type CatalogResource = "programs" | "specialties" | "curricula" | "subjects" | "admission-conditions" | "fees" | "payment-terms";
export interface Specialty { id: number; program_id: number; name: string; description: string; active: boolean }
export interface Curriculum { id: number; program_id: number; specialty_id: number | null; name: string; academic_year: string | null; description: string; active: boolean }
export interface Subject {
  id: number; curriculum_id: number; code: string | null; name: string; semester: number | null; credits: number | null;
  coefficient: number | null; hours: number | null; description: string; active: boolean;
}
/** Official information (fees, payment terms, admission conditions): publication status + validity period.
 *  Candidates and the AI agent only get items that are published AND valid today (`official`). */
export type PublicationStatus = "draft" | "published" | "archived";
export type OfficialAction = "publish" | "archive" | "draft";
export interface Official {
  status: PublicationStatus; valid_from: string | null; valid_until: string | null; academic_year: string | null;
  published_at: string | null; official: boolean;
}
export interface AdmissionCondition extends Official {
  id: number; program_id: number; specialty_id: number | null; kind: string; title: string; description: string;
  required: boolean; threshold: number | null; active: boolean;
}
export type FeePeriod = "annual" | "semester" | "one_time";
export interface Fee extends Official {
  id: number; program_id: number; specialty_id: number | null; label: string; amount: number; currency: string;
  period: FeePeriod; description: string; active: boolean;
}
export type PaymentMethod = "bank_transfer" | "cash" | "cheque" | "card" | "online" | "other";
export interface PaymentTerm extends Official {
  id: number; program_id: number; specialty_id: number | null; fee_id: number | null; method: PaymentMethod; title: string;
  description: string; installments: number; down_payment_percent: number | null; due_date: string | null; active: boolean;
}
export type CatalogRow = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
export interface OfficialInfo {
  program_id: number; program_name: string; institution: "IIT" | "ISB"; as_of: string;
  fees: Fee[]; payment_terms: PaymentTerm[]; admission_conditions: AdmissionCondition[];
  complete: { fees: boolean; payment_terms: boolean; admission_conditions: boolean };
}
export interface ProgramCatalog {
  specialties: Specialty[]; curricula: Curriculum[]; subjects: Subject[];
  conditions: AdmissionCondition[]; fees: Fee[]; paymentTerms: PaymentTerm[]; asOf: string; complete: OfficialInfo["complete"];
}
export type CatalogQuery = Record<string, string | number | boolean | null | undefined>;

export interface QcmQuestion { section: string; text: string; code?: string[]; options: string[] }
export interface QcmView { id: number; questions: QcmQuestion[]; answers: Record<number, number>; finished: boolean }
export interface QcmResults {
  good: number; total: number; pct: number; summary: string; finished_at: string | null;
  by_section: { section: string; good: number; total: number; pct: number; advice: string }[];
}
export interface Slot { slot: string; available: boolean }
export interface Appointment {
  id: number; scheduled_at: string; ends_at: string; status: string; mode?: string; interviewer?: string | null;
  notes?: string | null; reschedule_of_id?: number | null; proposed_by_team?: boolean;
}
export interface PlanningAppointment {
  id: number; pre_registration_id: number; reference: string; candidate: string; program: string; institution: string;
  interviewer: { id: number; name: string } | null; scheduled_at: string; ends_at: string; status: string; mode: string;
  notes: string | null; reschedule_of_id: number | null;
}
export interface PlanningWeek {
  start: string; end: string; timezone: string; slot_minutes: number; slot_times: string[];
  appointments: PlanningAppointment[]; slots: { slot: string; free: boolean }[];
  queue: { pre_registration_id: number; reference: string; candidate: string; program: string; institution: string; status: string }[];
  modes: string[];
}
/** SA-75: a slot as the team manages it (default grid or registered by the team). */
export interface TeamSlot { slot: string; ends_at: string; open: boolean; source: "grid" | "team"; in_grid: boolean; booked: boolean }
/** SA-74: a pre-registration and the check of its mandatory fields. */
export interface PreReg { id: number; user_id: number; program_id: number; status: string }
export interface PreCheck { id: number; status: string; ready: boolean; missing: { field: string; label: string }[] }
export interface Doc { id: number; kind: string; filename: string; content_type: string; size: number; status: string; created_at?: string | null }

export interface Stats {
  scope: string;
  totals: { conversations: number; orientations: number; preinscriptions: number; interviews: number; enrollments: number; pending: number; conversion: number };
  funnel: { label: string; value: number }[];
  programs: { institution: "IIT" | "ISB"; name: string; orientations: number; preinscriptions: number; validated: number; interest: number }[];
  pending: { candidate: string; institution: string | null; step: string; action: string }[];
  agents: { handoffs: number; sourced_pct: number | null; messages: number };
  by_institution?: Record<"IIT" | "ISB", Stats["totals"]>;
}
export interface InterviewItem {
  id: number; reference: string; name: string; program: string; institution: string; level: string; status: string; stage: string;
  tone: "ok" | "warn" | ""; created_at: string | null; decision: string | null;
  qcm: { good: number; total: number } | null;
  appointment: { id: number; scheduled_at: string; status: string; mode: string; interviewer: string | null } | null;
}
// ---- Interactive interview led by the agent (SA-79) -------------------------------------------------------------------
export interface AiInterviewStep { position: number; kind: "question" | "relance"; text: string; category: string; difficulty: string }
export interface AiInterviewView {
  id: number; status: "in_progress" | "completed"; total: number; answered: number;
  program: { id: number; name: string; institution: string } | null;
  current: AiInterviewStep | null; started_at: string | null; completed_at: string | null;
  history: { position: number; kind: "question" | "relance"; question: string; answer: string; at: string | null }[];
}
export interface AiInterviewProgress {
  eligible: boolean; reason: string | null; interview: AiInterviewView | null;
  program?: { id: number; name: string; institution: string } | null; questions?: number;
}
export interface AiInterviewTeam {
  id: number; status: string; total: number; answered: number; followups: number; started_at: string | null; completed_at: string | null; note: string;
  items: { position: number; category: string; difficulty: string; question: string; reference_answer: string; source: string;
    chosen_by: string | null; reason: string | null;
    exchanges: { kind: "question" | "relance"; question: string; answer: string; at: string | null; followup_by: string | null; followup_reason: string | null }[] }[];
}
/** SA-80 - evaluation of the AI interview (team only): Gemma's levels with their proof, the interviewer's validation. */
export interface EvaluationCriterionView {
  name: string; description: string; weight: number; levels: string[]; questions: number[];
  llm_level: number | null; llm_label: string; quote: string; justification: string; refused: string[];
  human_level: number | null; human_note: string | null; human_label: string | null;
}
export interface InterviewEvaluationView {
  id: number; interview_id: number; status: "running" | "done" | "pending" | "failed"; error: string | null;
  score_llm: number | null; score_final: number | null; criteria: EvaluationCriterionView[];
  score_basis?: { criteria: number; llm: number; final: number | null };
  answers: { position: number; question: string; category: string; pertinence: number | null; coverage: number | null;
    present: string[]; missing: string[]; judged: boolean;
    followups?: number; first_answer?: string | null; first_pertinence?: number | null; first_coverage?: number | null }[];
  report: { strengths?: { text: string; proof: string }[]; to_check?: { text: string; proof: string }[]; source?: "llm" | "rule" };
  qcm: { good: number; total: number; sections: { section: string; good: number; total: number }[] } | null;
  metrics: { quotes?: number; invented_quotes?: number; hallucination_rate?: number | null; faithfulness?: number | null;
    stability?: number | null; agreement_exact?: number | null; agreement_within_one?: number | null; corrected?: number };
  runs: number; llm: string | null; evaluated_at: string | null; validated_by: string | null; validated_at: string | null; note: string;
}
export interface InterviewDetail extends InterviewItem {
  language: string | null; summary: string; school_level: string | null; career_goal: string | null;
  recommendation: { chosen: string; shortlist: string[]; validated_by_human: boolean };
  qcm_result: { good: number; total: number; pct: number; by_section: { section: string; good: number; total: number; pct: number }[] } | null;
  points: string[]; disclaimer: string; qcm_finished_at: string | null; phone: string | null;
  favorite_subjects: string[]; interests: string[]; constraints: Record<string, unknown>;
  documents: { id: number; kind: string; filename: string; status: string; size: number; created_at: string | null }[];
  requested_documents: DocRequest[];
  interview: { prep: string | null; report: string | null; outcome: string | null; outcome_note: string | null; reported_at: string | null; reported_by: string | null };
  decision_detail: { decision: string | null; note: string | null; at: string | null; by: string | null };
  conversation: { role: string; content: string; at: string | null }[];
  history: { at: string; summary: string; actor: string; action: string }[];
  ai_interview: AiInterviewTeam | null;
  ai_evaluation: InterviewEvaluationView | null;
}


// ---- Candidate file (/api/dossier) ------------------------------------------------------------------------------------
export interface DossierAppt {
  id: number; scheduled_at: string; ends_at: string; status: string; mode: string; interviewer: string | null;
  notes: string | null; reschedule_of_id: number | null; created_at: string | null;
}
export interface DocRequest { kind: string; note: string | null; at: string; by: string; fulfilled_at: string | null }
export interface Dossier {
  has_preinscription: boolean; reference?: string; created_at?: string; status?: string;
  program?: { id: number; name: string; institution: string; level: string } | null;
  profile: { complete: boolean; consent: boolean; school_level: string | null; favorite_subjects: string[]; interests: string[];
    career_goal: string | null; constraints: Record<string, unknown>; pct: number };
  orientation: { conversations: number; last_message_at: string | null; subjects: string[]; interests: string[]; goals: string[];
    style: string[]; tracks: string[]; level: string | null; shortlist: { id: number; name: string; institution: string; level: string }[] };
  qcm?: { status: "todo" | "in_progress" | "done"; id: number | null; answered: number; total: number | null; good: number | null; pct: number | null; finished_at: string | null };
  appointment?: DossierAppt | null; proposals?: DossierAppt[];
  documents: { id: number; kind: string; filename: string; status: string; size: number; created_at: string | null }[];
  requested_documents?: DocRequest[]; missing_documents?: DocRequest[];
  follow_up?: { interview_done: boolean; outcome: string | null; outcome_at: string | null; decision: string | null; decision_note: string | null; decided_at: string | null };
  history: { at: string; summary: string; action: string }[];
  steps: { key: string; label: string; done: boolean; at: string | null; planned?: boolean }[];
  journey: number;
}
export interface Notif { id: string; icon: string; kind: string; title: string; body: string; at: string | null; cta: [string, string]; todo: boolean; rdv: boolean; read: boolean }
export interface NotifFeed { reference: string | null; email: string; phone: string | null; items: Notif[]; prefs: Record<string, boolean>; unread: number }

// ---- Admin console --------------------------------------------------------------------------------------------------
export interface AuditItem { id: number; at: string; actor: string; action: string; category: string; summary: string; institution: string | null;
  pre_registration_id: number | null; target_type: string | null; target_id: number | null; detail: Record<string, unknown> }
export interface SettingDoc<T> { key: string; value: T; saved: boolean; updated_at: string | null; updated_by: string | null }
export interface AssistantState {
  model: { enabled: boolean; name: string; host: string; languages: string[]; timeout_s: number };
  memory: { ttl_minutes: number; max_age_minutes: number; max_turns: number };
  usage: { messages: number; llm_used: number; llm_fallback: number; with_sources: number; handoffs: number };
  languages: Record<string, number>; top_actions: [string, number][];
  recent_handoffs: { at: string; summary: string; actor: string }[];
}
/** Assistant permissions of one institution. `requires_one_of`: sources a tool needs to be useful. */
export interface AgentEntry { key: string; label: string; description: string; enabled: boolean; locked: boolean;
  writes?: boolean; requires_confirmation?: boolean; requires_one_of?: string[]; usable?: boolean }
export interface AgentConfig { institution: string; sources: AgentEntry[]; tools: AgentEntry[]; updated_at: string | null; updated_by: string | null }
export interface SourceRow { id: number; name: string; institution: string; level: string; active: boolean; has_description: boolean;
  has_admission_text: boolean; items: Record<string, { total: number; official: number; draft: number; expired: number }> }

export const api = {
  register: (email: string, password: string, full_name: string, role: SignUpRole = "candidate") =>
    request<User>("/auth/register", json("POST", { email, password, full_name, role })),
  login: async (email: string, password: string) => {
    const form = new URLSearchParams({ username: email, password });
    const r = await request<{ access_token: string }>("/auth/login", { method: "POST", body: form });
    setToken(r.access_token);
  },
  me: () => request<User>("/auth/me"),
  getProfile: () => request<Profile>("/auth/me/profile"),
  saveProfile: (p: Omit<Profile, "id" | "user_id">) => request<Profile>("/auth/me/profile", json("PUT", p)),
  programs: () => request<Program[]>("/programs"),
  createPreinscription: (program_id: number) => request<{ id: number }>("/preinscriptions", json("POST", { program_id })),
  // SA-74: draft, mandatory-field check, submission
  myPreinscriptions: () => request<PreReg[]>("/preinscriptions"),
  updatePreinscription: (id: number, program_id: number) => request<PreReg>(`/preinscriptions/${id}`, json("PATCH", { program_id })),
  checkPreinscription: (id: number) => request<PreCheck>(`/preinscriptions/${id}/check`),
  submitPreinscription: (id: number) => request<PreReg>(`/preinscriptions/${id}/submit`, { method: "POST" }),
  myConversations: () => request<Conversation[]>("/conversations"),
  getConversation: (id: number) => request<Conversation>(`/conversations/${id}`),
  startConversation: () => request<Conversation>("/conversations", { method: "POST" }),
  sendMessage: (id: number, content: string, modality = "text") =>
    request<Message>(`/conversations/${id}/messages`, json("POST", { content, modality })),
  // Visitor chat (no account, nothing stored on the server): the state goes back and forth with each message.
  guestMessage: (content: string, state: Record<string, unknown> | null, modality = "text") =>
    request<{ content: string; meta: Record<string, unknown>; state: Record<string, unknown> }>(
      "/conversations/guest/messages", json("POST", { content, modality, state }),
    ),
  // Attach the visitor conversation of this browser to the signed-in candidate (explicit consent + signed receipt).
  claimGuest: (body: { consent: boolean; claim: unknown; exchanges: { question: string; answer: string }[]; state: Record<string, unknown> | null }) =>
    request<{ conversation_id: number; messages: number; memory_kept: boolean }>("/conversations/claim", json("POST", body)),

  dossier: () => request<Dossier>("/dossier"),
  campaign: () => request<{ name: string; institutions: string; opens_on: string; closes_on: string; status: string; contact_email: string }>("/campaign"),
  reportUnavailable: (kind: string, message: string) => request<{ ok: boolean }>("/dossier/reports", json("POST", { kind, message })),
  notifications: () => request<NotifFeed>("/dossier/notifications"),
  markRead: (ids: string[]) => request<{ read: string[] }>("/dossier/notifications/read", json("POST", { ids })),
  savePrefs: (prefs: Record<string, boolean>) => request<Record<string, boolean>>("/dossier/notifications/preferences", json("PUT", { prefs })),

  // Team actions on a candidate file
  saveInterviewNotes: (id: number, body: { prep?: string; report?: string }) => request<{ prep: string | null; report: string | null }>(`/interviews/candidates/${id}/notes`, json("PUT", body)),
  submitOutcome: (id: number, body: { outcome: string; note?: string; reviewed: boolean }) => request<InterviewDetail>(`/interviews/candidates/${id}/outcome`, json("POST", body)),
  requestDocument: (id: number, body: { kind: string; note?: string }) => request<DocRequest[]>(`/interviews/candidates/${id}/document-requests`, json("POST", body)),
  decide: (id: number, body: { decision: "validated" | "adjusted"; note?: string }) => request<InterviewDetail>(`/interviews/candidates/${id}/decision`, json("POST", body)),
  // SA-80: evaluation of the AI interview (Gemma judges, the team validates)
  regenerateEvaluation: (id: number) => request<InterviewEvaluationView>(`/interviews/candidates/${id}/evaluation`, { method: "POST" }),
  validateEvaluation: (id: number, body: { criteria: { criterion: string; level: number | null; note: string | null }[] }) =>
    request<InterviewEvaluationView>(`/interviews/candidates/${id}/evaluation/validate`, json("POST", body)),
  /** CSV of all the evaluations (needs the Bearer token): fetched, then saved as a file. */
  exportEvaluations: async (): Promise<void> => {
    const token = getToken();
    const res = await fetch("/api/interviews/evaluations/export.csv", { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!res.ok) throw new ApiError(res.status, "Export indisponible");
    const url = URL.createObjectURL(await res.blob());
    const link = document.createElement("a");
    link.href = url; link.download = "evaluations_entretiens_ia.csv"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  },
  setDocumentStatus: (id: number, status: string, note?: string) => request<Doc>(`/documents/${id}/status`, json("PUT", { status, note })),

  // Admin console
  audit: (p: { category?: string; q?: string; institution?: string; limit?: number; offset?: number }) => {
    const q = new URLSearchParams();
    Object.entries(p).forEach(([k, v]) => { if (v !== undefined && v !== "") q.set(k, String(v)); });
    return request<{ total: number; counts: Record<string, number>; items: AuditItem[] }>(`/admin/audit?${q}`);
  },
  getSetting: <T,>(key: string) => request<SettingDoc<T>>(`/admin/settings/${key}`),
  putSetting: <T,>(key: string, value: T) => request<SettingDoc<T>>(`/admin/settings/${key}`, json("PUT", { value })),
  agentConfigs: () => request<AgentConfig[]>("/agent/config"),
  saveAgentConfig: (institution: string, body: { sources: Record<string, boolean>; tools: Record<string, boolean> }) =>
    request<AgentConfig>(`/agent/config/${institution}`, json("PATCH", body)),
  assistantState: () => request<AssistantState>("/admin/assistant"),
  sources: () => request<{ programs: SourceRow[]; as_of: string }>("/admin/sources"),

  getQcm: () => request<QcmView>("/qcm/current"),
  aiInterview: () => request<AiInterviewProgress>("/ai-interview/current"),
  startAiInterview: () => request<AiInterviewView>("/ai-interview/start", { method: "POST" }),
  answerAiInterview: (id: number, text: string) => request<AiInterviewView>(`/ai-interview/${id}/answer`, json("POST", { text })),
  saveAnswers: (id: number, answers: Record<number, number>, finish = false) =>
    request<QcmView>(`/qcm/${id}/answers`, json("PUT", { answers, finish })),
  qcmResults: (id: number) => request<QcmResults>(`/qcm/${id}/results`),

  slots: (start: string, days = 7) => request<Slot[]>(`/appointments/slots?start=${start}&days=${days}`),
  myAppointments: () => request<Appointment[]>("/appointments/me"),
  bookSlot: (slot: string) => request<Appointment>("/appointments", json("POST", { slot })),
  acceptAppointment: (id: number) => request<Appointment>(`/appointments/${id}/accept`, { method: "POST" }),
  declineAppointment: (id: number) => request<Appointment>(`/appointments/${id}/decline`, { method: "POST" }),

  // Team planning (/equipe/planning)
  planning: (p: { start?: string; days?: number; institution?: string; interviewer_id?: number; status?: string }) => {
    const q = new URLSearchParams();
    Object.entries(p).forEach(([k, v]) => { if (v !== undefined && v !== "") q.set(k, String(v)); });
    return request<PlanningWeek>(`/planning?${q}`);
  },
  interviewers: () => request<{ id: number; name: string }[]>("/planning/interviewers"),
  // SA-75: slots registered by the team
  teamSlots: (start: string, days = 7) => request<{ slots: TeamSlot[]; default_times: string[] }>(`/planning/slots?start=${start}&days=${days}`),
  openSlot: (slot: string) => request<TeamSlot>("/planning/slots", json("POST", { slot })),
  closeSlot: (slot: string) => request<TeamSlot>(`/planning/slots?slot=${encodeURIComponent(slot)}`, { method: "DELETE" }),
  invite: (body: { pre_registration_id: number; slot: string; interviewer_id?: number | null; mode: string; notes?: string }) =>
    request<PlanningAppointment>("/planning/invitations", json("POST", body)),
  reschedule: (id: number, body: { slot: string; reason: string; interviewer_id?: number | null; mode?: string }) =>
    request<PlanningAppointment>(`/planning/${id}/reschedule`, json("POST", body)),
  cancelPlanned: (id: number) => request<PlanningAppointment>(`/planning/${id}`, { method: "DELETE" }),
  cancelAppointment: (id: number) => request<Appointment>(`/appointments/${id}`, { method: "DELETE" }),

  stats: (institution?: string, since?: string) => {
    const q = new URLSearchParams();
    if (institution) q.set("institution", institution);
    if (since) q.set("since", since);
    return request<Stats>(`/stats/overview?${q}`);
  },
  interviewCandidates: () => request<InterviewItem[]>("/interviews/candidates"),
  interviewCandidate: (id: number) => request<InterviewDetail>(`/interviews/candidates/${id}`),

  listDocuments: () => request<Doc[]>("/documents"),
  uploadDocument: (kind: string, file: File) => {
    const form = new FormData();
    form.set("kind", kind);
    form.set("file", file);
    return request<Doc>("/documents", { method: "POST", body: form });
  },
  /** Administrator: accounts, roles and access (GET/POST/PATCH /api/admin/users). */
  adminUsers: () => request<AdminUser[]>("/admin/users"),
  /** Access requests: approve (optionally with another role than the requested one) or reject, with a note kept on the record. */
  adminSetStatus: (id: number, status: AccountStatus, reason?: string) => request<AdminUser>(`/admin/users/${id}/status`, json("PUT", { status, reason })),
  adminApprove: (id: number, body: { role?: RoleName; note?: string } = {}) => request<AdminUser>(`/admin/users/${id}/approve`, json("POST", body)),
  adminReject: (id: number, note?: string) => request<AdminUser>(`/admin/users/${id}/reject`, json("POST", { note })),
  adminCreateUser: (body: { email: string; password: string; full_name: string; role: RoleName }) =>
    request<AdminUser>("/admin/users", json("POST", body)),
  adminUpdateUser: (id: number, body: Partial<{ full_name: string; role: RoleName; is_active: boolean; password: string }>) =>
    request<AdminUser>(`/admin/users/${id}`, json("PATCH", body)),
  /** Academic heads (own institution) and administrator: formations, specialties, curricula, subjects, admission conditions. */
  catalogList: (resource: CatalogResource, query: CatalogQuery = {}) => {
    const qs = new URLSearchParams({ include_inactive: "true", limit: "200" });
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    return request<CatalogRow[]>(`/${resource}?${qs}`);
  },
  /** Public read of one formation: its catalogue plus the OFFICIAL information only (fees, payment terms, admission
   *  conditions that are published and valid today, `GET /programs/{id}/official-info`) — no team account needed. */
  programCatalog: async (programId: number): Promise<ProgramCatalog> => {
    const q = `program_id=${programId}&limit=200`;
    const [specialties, curricula, subjects, info] = await Promise.all([
      request<Specialty[]>(`/specialties?${q}`),
      request<Curriculum[]>(`/curricula?${q}`),
      request<Subject[]>(`/subjects?${q}`),
      request<OfficialInfo>(`/programs/${programId}/official-info`),
    ]);
    return {
      specialties, curricula, subjects, conditions: info.admission_conditions, fees: info.fees,
      paymentTerms: info.payment_terms, asOf: info.as_of, complete: info.complete,
    };
  },
  catalogCreate: (resource: CatalogResource, body: CatalogRow) => request<CatalogRow>(`/${resource}`, json("POST", body)),
  catalogUpdate: (resource: CatalogResource, id: number, body: CatalogRow) => request<CatalogRow>(`/${resource}/${id}`, json("PATCH", body)),
  catalogDelete: (resource: CatalogResource, id: number) => request<void>(`/${resource}/${id}`, { method: "DELETE" }),
  /** Publication workflow of fees, payment terms and admission conditions: draft → published → archived. */
  catalogAction: (resource: CatalogResource, id: number, action: OfficialAction) =>
    request<CatalogRow>(`/${resource}/${id}/${action}`, { method: "POST" }),
  /** Files need the Bearer token, so fetch the bytes and open them as a blob URL. */
  openDocument: async (id: number): Promise<void> => {
    const token = getToken();
    const res = await fetch(`/api/documents/${id}/file`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!res.ok) throw new ApiError(res.status, "Document indisponible");
    const url = URL.createObjectURL(await res.blob());
    window.open(url, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  },
};
