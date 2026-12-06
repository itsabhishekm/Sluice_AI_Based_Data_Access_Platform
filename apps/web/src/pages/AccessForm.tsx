import { useEffect, useState } from "react";
import { api, explain } from "../api";
import { pretty } from "../format";
import { DEV_TOOLS, SAMPLE_PROFILE, sampleAnswers } from "../demo";

export const GOALS = ["publication", "thesis", "internal_analysis", "model_training", "benchmark", "commercial_product", "other"] as const;
export const OUTPUTS = ["aggregates", "row_level", "export"] as const;
export const ROLES = ["student", "postdoc", "faculty", "industry", "independent"] as const;

export type Part = {
  tables: string[]; months: number; interest: string; why: string; purpose: string; goal: string; outputs: string[]; topic: string;
  detail: string; links: string; indirect: boolean; supervisor: string; supervisorEmail: string; collaborators: string;
};
export const EMPTY: Part = { tables: [], months: 3, interest: "", why: "", purpose: "", goal: "publication", outputs: ["aggregates"], topic: "", detail: "", links: "", indirect: false, supervisor: "", supervisorEmail: "", collaborators: "" };

export type Profile = { email: string; full_name: string; phone: string | null; person_role: string | null; affiliation_org: string | null; affiliation_dept: string | null; orcid: string | null; profile_url: string | null };
export type Dataset = { table_id: string; database: string; name: string; description: string | null; record_grain: string | null; row_estimate: number | null; sensitivity: string };

/** What is still missing before the form can be sent. The server checks again; this only saves a round trip. */
export function problems(f: Part): string[] {
  const out: string[] = [];
  if (f.tables.length === 0) out.push("Choose at least one table.");
  if (!f.interest.trim()) out.push("Say what you research.");
  if (!f.why.trim()) out.push("Say why you need this data.");
  if (!f.purpose.trim()) out.push("Describe the purpose of the work.");
  if (f.outputs.length === 0) out.push("Pick at least one kind of output.");
  if (f.links.split("\n").filter((s) => s.trim()).length > 3) out.push("Give at most 3 links to earlier work.");
  return out;
}

/** Contact details are collected, not verified. We only check that they look like an email or a phone number. */
export const looksLikePhone = (s: string) => s.trim() === "" || /^[+\d][\d\s().-]{6,}$/.test(s.trim());

export function toBody(f: Part) {
  const opt = (s: string) => (s.trim() ? s.trim() : null);
  return {
    table_ids: f.tables, months: f.months, consent_version: "c1", form_version: "f3",
    answers: {
      domain_topic_id: f.topic || null,
      research_interest: f.interest.trim(), why_data: f.why.trim(), research_purpose: f.purpose.trim(), goal_type: f.goal, intended_outputs: f.outputs,
      goal_detail: opt(f.detail), recent_work_links: f.links.split("\n").map((s) => s.trim()).filter(Boolean), works_indirect: f.indirect,
      supervisor_name: opt(f.supervisor), supervisor_email: opt(f.supervisorEmail),
      collaborator_emails: f.collaborators.split(/[,\n]/).map((x) => x.trim()).filter(Boolean),
    },
  };
}

const STEPS = ["You", "Datasets", "Your work", "Goal and outputs", "Review"] as const;

export default function AccessForm({ token, mode = "initial", onDone }: { token: string; mode?: "initial" | "redeclare"; onDone: () => void }) {
  const [step, setStep] = useState(0);
  const [f, setF] = useState<Part>(EMPTY);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [topics, setTopics] = useState<{ topic_id: string; name: string }[]>([]);
  const [consent, setConsent] = useState(false);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof Part>(k: K, v: Part[K]) => setF((p) => ({ ...p, [k]: v }));
  const setP = <K extends keyof Profile>(k: K, v: Profile[K]) => setProfile((p) => (p ? { ...p, [k]: v } : p));

  useEffect(() => {
    api<Profile>("/v1/me/profile", { token }).then(setProfile).catch((e) => setMsg(explain(e)));
    api<{ datasets: Dataset[]; topics: { topic_id: string; name: string }[] }>("/v1/catalog/datasets", { token }).then((r) => { setDatasets(r.datasets); setTopics(r.topics); }).catch((e) => setMsg(explain(e)));
  }, [token]);

  const fillSample = () => {
    setF(sampleAnswers(datasets, topics));
    setProfile((p) => (p ? { ...p, ...SAMPLE_PROFILE } : p));
    setMsg("");
  };
  const bad = problems(f);
  const profileBad = !profile?.full_name?.trim() ? "Your name is required." : !looksLikePhone(profile?.phone ?? "") ? "That phone number does not look right." : "";
  const chosen = datasets.filter((d) => f.tables.includes(d.table_id));
  const text = (k: "interest" | "why" | "purpose" | "detail", label: string, rows = 2, optional = false) => (
    <div className="field"><label htmlFor={`f-${k}`}>{label}{optional ? <span className="op">Optional</span> : <span className="rq">Required</span>}</label>
      <textarea id={`f-${k}`} className="textarea" rows={rows} value={f[k]} onChange={(e) => set(k, e.target.value)} /></div>);
  const inp = (k: keyof Profile, label: string, opt = true, ro = false) => (
    <div className="field"><label htmlFor={`p-${k}`}>{label}{opt ? <span className="op">Optional</span> : <span className="rq">Required</span>}</label>
      <input id={`p-${k}`} className="input" readOnly={ro} value={(profile?.[k] as string | null) ?? ""} onChange={(e) => setP(k, e.target.value)} /></div>);

  async function submit() {
    setMsg(""); setBusy(true);
    try {
      if (profile) await api("/v1/me/profile", { token, method: "PUT", body: { full_name: profile.full_name, phone: profile.phone, person_role: profile.person_role, affiliation_org: profile.affiliation_org, affiliation_dept: profile.affiliation_dept, orcid: profile.orcid, profile_url: profile.profile_url } });
      const body = toBody(f);
      if (mode === "redeclare") await api("/v1/me/access-request/redeclare", { token, body: { table_ids: body.table_ids, months: body.months, consent_version: body.consent_version, form_version: body.form_version, answers: body.answers } });
      else await api("/v1/access-requests", { token, idempotencyKey: crypto.randomUUID(), body });
      onDone();
    } catch (e) { setMsg(explain(e)); } finally { setBusy(false); }
  }

  const stepOk = [!profileBad, f.tables.length > 0, !!(f.interest.trim() && f.why.trim() && f.purpose.trim()), f.outputs.length > 0 && bad.every((b) => !b.startsWith("Give at most")), bad.length === 0 && !profileBad && consent];
  return (
    <section className="card stack lg" aria-label="Access request form">
      {DEV_TOOLS && <div className="row"><button type="button" className="btn sm" onClick={fillSample} disabled={!profile || datasets.length === 0}>Fill with sample answers</button>
        <span className="muted small">Demo helper: fills every step. You still tick the consent box yourself.</span></div>}
      <div className="stepper" role="tablist">{STEPS.map((s, i) => (
        <button key={s} type="button" role="tab" aria-current={i === step ? "step" : undefined} className={i < step ? "done" : ""} onClick={() => setStep(i)}><span className="n">{i < step ? "✓" : i + 1}</span>{s}</button>))}</div>

      {step === 0 && profile && (<div className="stack">
        <h2>About you</h2><p className="muted">We keep your contact details so reviewers can reach you. They are not verified.</p>
        <div className="grid2">{inp("full_name", "Full name", false)}{inp("email", "Email", false, true)}</div>
        <div className="grid2">{inp("phone", "Phone")}
          <div className="field"><label htmlFor="p-role">Role<span className="op">Optional</span></label>
            <select id="p-role" className="select" value={profile.person_role ?? ""} onChange={(e) => setP("person_role", e.target.value || null)}>
              <option value="">Choose</option>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></div></div>
        <div className="grid2">{inp("affiliation_org", "Organisation")}{inp("affiliation_dept", "Department")}</div>
        <div className="grid2">{inp("orcid", "ORCID")}{inp("profile_url", "Profile or lab page")}</div>
        {profileBad && <p className="err" role="alert">{profileBad}</p>}
      </div>)}

      {step === 1 && (<div className="stack">
        <h2>Which data do you need?</h2>
        {datasets.length === 0 && <p className="muted">No tables are available yet.</p>}
        {datasets.map((d) => (
          <label key={d.table_id} className={`opt ${f.tables.includes(d.table_id) ? "on" : ""}`}>
            <input type="checkbox" checked={f.tables.includes(d.table_id)} onChange={(e) => set("tables", e.target.checked ? [...f.tables, d.table_id] : f.tables.filter((x) => x !== d.table_id))} />
            <div><div className="t">{pretty(d.database)} · {pretty(d.name)}</div>
              <div className="d">{d.description}{d.record_grain ? ` One row is ${d.record_grain}.` : ""}</div></div></label>))}
        <div className="field"><label htmlFor="f-months">How long do you need access?</label>
          <select id="f-months" className="select" value={f.months} onChange={(e) => set("months", Number(e.target.value))}>{[1, 3, 6, 12].map((m) => <option key={m} value={m}>{m} month{m > 1 ? "s" : ""}</option>)}</select></div>
      </div>)}

      {step === 2 && (<div className="stack">
        <h2>Your work</h2>
        {topics.length > 0 && <div className="field"><label htmlFor="f-topic">Closest research area<span className="op">Optional</span></label>
          <select id="f-topic" className="select" value={f.topic} onChange={(e) => set("topic", e.target.value)}><option value="">Choose</option>{topics.map((t) => <option key={t.topic_id} value={t.topic_id}>{t.name}</option>)}</select></div>}
        {text("interest", "What do you research?")}{text("why", "Why do you need this data?")}{text("purpose", "What is the purpose of this work?", 3)}
      </div>)}

      {step === 3 && (<div className="stack">
        <h2>Goal and outputs</h2>
        <div className="grid2">
          <div className="field"><label htmlFor="f-goal">Goal</label>
            <select id="f-goal" className="select" value={f.goal} onChange={(e) => set("goal", e.target.value)}>{GOALS.map((g) => <option key={g}>{g}</option>)}</select></div>
          <div className="field"><span className="lbl">What will you produce?<span className="rq">Required</span></span>
            <div className="row">{OUTPUTS.map((o) => (
              <label key={o} className={`opt ${f.outputs.includes(o) ? "on" : ""}`} style={{ padding: "6px 12px" }}>
                <input type="checkbox" checked={f.outputs.includes(o)} onChange={(e) => set("outputs", e.target.checked ? [...f.outputs, o] : f.outputs.filter((x) => x !== o))} /><span>{o}</span></label>))}</div></div>
        </div>
        {text("detail", "Anything more about the goal", 2, true)}
        <div className="field"><label htmlFor="f-links">Links to your recent related work<span className="op">Up to 3, one per line</span></label>
          <textarea id="f-links" className="textarea" rows={3} value={f.links} onChange={(e) => set("links", e.target.value)} /></div>
        <label className="row small"><input type="checkbox" checked={f.indirect} onChange={(e) => set("indirect", e.target.checked)} /> I work on this indirectly, for someone else</label>
        <div className="grid2">
          <div className="field"><label htmlFor="f-sn">Supervisor name<span className="op">Optional</span></label><input id="f-sn" className="input" value={f.supervisor} onChange={(e) => set("supervisor", e.target.value)} /></div>
          <div className="field"><label htmlFor="f-se">Supervisor email<span className="op">Optional</span></label><input id="f-se" className="input" value={f.supervisorEmail} onChange={(e) => set("supervisorEmail", e.target.value)} /></div>
        </div>
        <div className="field"><label htmlFor="f-col">Collaborators on this work, by email<span className="op">Optional, comma separated</span></label>
          <input id="f-col" className="input" value={f.collaborators} onChange={(e) => set("collaborators", e.target.value)} /></div>
      </div>)}

      {step === 4 && (<div className="stack">
        <h2>Review and send</h2>
        <div className="card">
          <div className="sumrow"><span>Name</span><b>{profile?.full_name}</b></div>
          <div className="sumrow"><span>Contact</span><b>{profile?.email}{profile?.phone ? `, ${profile.phone}` : ""}</b></div>
          <div className="sumrow"><span>Datasets</span><b>{chosen.map((d) => pretty(d.name)).join(", ") || "none"}</b></div>
          <div className="sumrow"><span>Access for</span><b>{f.months} month{f.months > 1 ? "s" : ""}</b></div>
          <div className="sumrow"><span>Goal</span><b>{f.goal}</b></div>
          <div className="sumrow"><span>Outputs</span><b>{f.outputs.join(", ")}</b></div>
        </div>
        {bad.length > 0 && <div className="banner warn" aria-label="Missing"><ul style={{ margin: 0, paddingLeft: 18 }}>{bad.map((b) => <li key={b}>{b}</li>)}</ul></div>}
        <label className="opt"><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /><div><div className="t">I agree to the terms of use</div>
          <div className="d">My answers will be used to review this request and to watch for use that does not match it. Free-text answers are deleted when the request expires.</div></div></label>
      </div>)}

      {msg && <p className="err" role="alert">{msg}</p>}
      <div className="row">
        {step > 0 && <button type="button" className="btn" onClick={() => setStep(step - 1)}>Back</button>}
        <span className="grow" />
        {step < 4
          ? <button type="button" className="btn primary" disabled={!stepOk[step]} onClick={() => setStep(step + 1)}>Next</button>
          : <button type="button" className="btn primary" disabled={!stepOk[4] || busy} onClick={() => void submit()}>{mode === "redeclare" ? "Send new declaration" : "Submit request"}</button>}
      </div>
    </section>
  );
}
