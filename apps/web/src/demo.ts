import { api } from "./api";

// Helpers that fill forms with made-up answers, for demos and testing. They only show in the dev server (`npm run dev`), never in a production build.
export const DEV_TOOLS = import.meta.env.DEV;

export type DemoLogin = { email: string; name: string; role: "researcher" | "admin"; password: string };

/** The demo accounts the mock-data seed saved in the backend. Fails (404) anywhere that is not a demo, dev or test system. */
export async function fetchDemoLogins(): Promise<DemoLogin[]> {
  return (await api<{ logins: DemoLogin[] }>("/v1/dev/demo-logins")).logins;
}

/** The first saved login for a role. Prefers the "ann" and "admin1" accounts so the fill is the same every time. */
export function pickLogin(logins: DemoLogin[], role: DemoLogin["role"]): DemoLogin | undefined {
  const of = logins.filter((l) => l.role === role);
  return of.find((l) => l.email.startsWith("elena.marquez@") || l.email.startsWith("priya.raman@")) ?? of[0];
}

/** A new made-up account each time, so creating accounts can be repeated. */
export function sampleNewAccount(n = Date.now()) {
  return { email: `demo.${n}@lakeshore-university.example`, password: "demo-password-123" };
}

export const SAMPLE_PROFILE = {
  full_name: "Jordan Ellis", phone: "+1 555 0142", person_role: "postdoc", affiliation_org: "Lakeshore University",
  affiliation_dept: "Public Health", orcid: "0000-0002-1825-0097", profile_url: "https://harborview-institute.example/jordan-ellis",
};

type Ds = { table_id: string; name: string };
type Topic = { topic_id: string; name: string };

/** Sample answers for the whole request form. Picks up to two of the tables on offer and a topic that fits, if any. */
export function sampleAnswers(datasets: Ds[], topics: Topic[]) {
  const wanted = datasets.filter((d) => ["isolates", "genomic_records"].includes(d.name)).slice(0, 2);
  const picked = (wanted.length ? wanted : datasets.slice(0, 1)).map((d) => d.table_id);
  const topic = topics.find((t) => t.name === "genomic surveillance") ?? topics[0];
  return {
    tables: picked, months: 6, topic: topic?.topic_id ?? "",
    interest: "Lineages of respiratory pathogens and how they change by year",
    why: "I need yearly counts by lineage to compare how the mix of lineages shifts between seasons.",
    purpose: "A paper on lineage turnover across seasons. I will work with aggregated counts only and publish no individual-level data.",
    goal: "publication", outputs: ["aggregates"], detail: "Target journal: a public health surveillance journal.",
    links: "https://harborview-institute.example/jordan-ellis/lineage-turnover-2024", indirect: false,
    supervisor: "Dr. Helen Brooks", supervisorEmail: "helen.brooks@lakeshore-university.example", collaborators: "",
  };
}
