import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Chat } from "../Chat";
import { api, type Profile, type ProfileVersion } from "../api";
import { ErrorMessage, useAssessments } from "../components";
import { capitalize, formatDateTime } from "../format";

const SENIORITIES = ["junior", "semi_senior", "senior", "staff", "principal"];
const PROFICIENCIES = ["basic", "proficient", "expert"];
const LANGUAGE_LEVELS = ["basic", "intermediate", "advanced", "native"];
const WORK_LIFE_BALANCES = ["high", "moderate", "low", "poor"];
const FILLED_IN = "Filled in by the Agent. Review it, then save.";
const label = (value: string) => capitalize(value.replace("_", " "));

export function ProfilePage() {
  const current = useQuery({
    queryKey: ["profile"],
    queryFn: api.profile,
    // A refetch must never compete with what is being typed.
    staleTime: Infinity,
  });
  return (
    <>
      <div className="heading">
        <h1>Profile</h1>
      </div>
      <ErrorMessage error={current.error} />
      {current.isPending && <p className="muted">Loading Profile…</p>}
      {current.data && <ProfileEditor saved={current.data} />}
    </>
  );
}

function ProfileEditor({ saved }: { saved: ProfileVersion }) {
  const queryClient = useQueryClient();
  const [profile, setProfile] = useState(saved.profile);
  const [notice, setNotice] = useState("");
  // Inputs that keep their own text start over when the whole Profile is replaced.
  const [generation, setGeneration] = useState(0);
  const dirty = JSON.stringify(profile) !== JSON.stringify(saved.profile);

  const replace = (next: Profile, why: string) => {
    setProfile(next);
    setGeneration((n) => n + 1);
    setNotice(why);
  };
  const save = useMutation({
    mutationFn: api.saveProfile,
    onSuccess: (version) => {
      queryClient.setQueryData(["profile"], version);
      // A new version makes Evaluations outdated.
      for (const key of ["profile-versions", "assessments", "jobs", "job"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
      replace(version.profile, "");
    },
  });

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  return (
    <div className="profile">
      <ReEvaluate />
      <section className="draft">
        <h2>Build it with the Agent</h2>
        <Chat
          channel="profile"
          hint="Paste your CV or say what you are looking for. The Agent asks about the rest and fills in the form below; nothing is saved until you save."
          form={{
            profile,
            // What was typed while the Agent answered wins over what it proposes.
            fill: (proposed, changed, sent) => {
              const free = changed.filter(
                (field) => JSON.stringify(profile[field]) === JSON.stringify(sent[field]),
              );
              const filled = Object.fromEntries(free.map((field) => [field, proposed[field]]));
              replace(
                { ...profile, ...filled },
                free.length === changed.length
                  ? FILLED_IN
                  : "Filled in by the Agent, except for what you were editing. Review it, then save.",
              );
            },
            load: (proposed) => replace(proposed, FILLED_IN),
          }}
        />
      </section>
      <DraftFromText current={profile} disabled={save.isPending} apply={replace} />
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(profile);
        }}
      >
        <fieldset disabled={save.isPending} className="profile plain" key={generation}>
          <ProfileFields profile={profile} change={(part) => setProfile({ ...profile, ...part })} />
        </fieldset>
        <div className="savebar">
          <button className="primary" disabled={!dirty || save.isPending}>
            {save.isPending ? "Saving…" : "Save Profile"}
          </button>
          <span className="muted" role="status">
            {dirty
              ? notice || "Unsaved changes"
              : saved.created_at
                ? `Version ${saved.id}, saved ${formatDateTime(saved.created_at)}`
                : "Not saved yet"}
          </span>
          <ErrorMessage error={save.error} />
        </div>
      </form>
      <Versions currentId={saved.id} load={replace} />
    </div>
  );
}

/** Offers to assess again the Jobs that an older Profile Version decided. */
function ReEvaluate() {
  const queryClient = useQueryClient();
  const assessments = useAssessments();
  const reEvaluate = useMutation({
    mutationFn: api.reEvaluate,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["assessments"] }),
  });
  const { outdated = 0, outdated_older: older = 0, pending = 0 } = assessments.data ?? {};
  if (outdated === 0 && older === 0 && pending === 0) return <ErrorMessage error={assessments.error} />;
  return (
    <section className="draft" aria-label="Evaluations">
      <p role="status">
        {outdated > 0 &&
          `${outdated.toLocaleString("en")} open ${outdated === 1 ? "Job was" : "Jobs were"} assessed against an older Profile Version. `}
        {older > 0 &&
          `${older.toLocaleString("en")} ${outdated > 0 ? "more " : ""}posted over 14 days ago ${older === 1 ? "was" : "were"} assessed against an older Profile Version. `}
        {pending > 0 && `${pending.toLocaleString("en")} waiting for Evaluation.`}
      </p>
      {outdated > 0 && (
        <button disabled={reEvaluate.isPending} onClick={() => reEvaluate.mutate(false)}>
          Re-evaluate
        </button>
      )}
      {older > 0 && (
        <button disabled={reEvaluate.isPending} onClick={() => reEvaluate.mutate(true)}>
          Re-evaluate older Jobs
        </button>
      )}
      <ErrorMessage error={reEvaluate.error} />
    </section>
  );
}

function DraftFromText(props: {
  current: Profile;
  disabled: boolean;
  apply: (profile: Profile, why: string) => void;
}) {
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [text, setText] = useState("");
  const draft = useMutation({
    mutationFn: () => api.draftProfile(text, props.current),
    onSuccess: (profile) => {
      setText("");
      props.apply(profile, FILLED_IN);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["spending"] }),
  });
  const configured = settings.data?.agent_configured;
  return (
    <section className="draft">
      <h2>Fill in from text</h2>
      <label>
        Paste your CV or notes. The Agent updates the form below; nothing is saved until you save.
        <textarea
          rows={5}
          maxLength={100_000}
          value={text}
          disabled={draft.isPending}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      <button
        disabled={!configured || !text.trim() || draft.isPending || props.disabled}
        onClick={() => draft.mutate()}
      >
        {draft.isPending ? "Reading your text…" : "Fill in Profile"}
      </button>
      {configured === false && (
        <p className="muted">Set OPENROUTER_API_KEY in .env and restart to use this.</p>
      )}
      <ErrorMessage error={draft.error} />
    </section>
  );
}

function ProfileFields(props: { profile: Profile; change: (part: Partial<Profile>) => void }) {
  const { profile, change } = props;
  const { eligibility } = profile;
  return (
    <>
      <section>
        <h2>About you</h2>
        <label>
          Summary
          <textarea
            rows={4}
            value={profile.summary}
            onChange={(e) => change({ summary: e.target.value })}
          />
        </label>
        <div className="fields">
          <label>
            Years of experience
            <input
              type="number"
              min="0"
              max="70"
              step="1"
              value={profile.years_of_experience ?? ""}
              onChange={(e) =>
                change({ years_of_experience: e.target.value ? Number(e.target.value) : null })
              }
            />
          </label>
          <Choice
            name="Seniority"
            options={SENIORITIES}
            value={profile.seniority}
            change={(seniority) => change({ seniority })}
          />
        </div>
      </section>
      <section>
        <h2>Experience</h2>
        <p className="muted">Add one entry for each company you have worked at.</p>
        <Rows
          items={profile.work_history}
          change={(work_history) => change({ work_history })}
          blank={{ company: "", title: "", period: "", description: "" }}
          add="Add company"
          render={(item, update, remove) => (
            <div className="experience" role="group" aria-label={item.company || "New company"}>
              <div className="heading">
                <h3>{item.company || "New company"}</h3>
                {remove}
              </div>
              <div className="fields">
                <label>
                  Company
                  <input required autoFocus={!item.company} value={item.company} onChange={(e) => update({ company: e.target.value })} />
                </label>
                <label>
                  Title
                  <input required value={item.title} onChange={(e) => update({ title: e.target.value })} />
                </label>
                <label>
                  Period
                  <input placeholder="2021 - present" value={item.period} onChange={(e) => update({ period: e.target.value })} />
                </label>
              </div>
              <label>
                What you did and with which technologies
                <textarea rows={4} value={item.description} onChange={(e) => update({ description: e.target.value })} />
              </label>
            </div>
          )}
        />
      </section>
      <section>
        <h2>Skills</h2>
        <h3>Technologies</h3>
        <NamedLevels
          items={profile.technologies.map(({ name, proficiency }) => ({ name, level: proficiency }))}
          levels={PROFICIENCIES}
          blankLevel="proficient"
          noun="technology"
          change={(items) =>
            change({ technologies: items.map(({ name, level }) => ({ name, proficiency: level })) })
          }
        />
        <h3>Languages</h3>
        <NamedLevels
          items={profile.languages}
          levels={LANGUAGE_LEVELS}
          blankLevel="intermediate"
          noun="language"
          change={(languages) => change({ languages })}
        />
      </section>
      <section>
        <h2>What you want</h2>
        <p className="muted">In the list fields, write one entry per line.</p>
        <div className="fields">
          <Lines name="Target roles" value={profile.target_roles} change={(target_roles) => change({ target_roles })} />
          <Lines name="Dealbreakers" value={profile.dealbreakers} change={(dealbreakers) => change({ dealbreakers })} />
          <Lines
            name="Preferred domains"
            value={profile.preferred_domains}
            change={(preferred_domains) => change({ preferred_domains })}
          />
          <Lines
            name="Excluded domains"
            value={profile.excluded_domains}
            change={(excluded_domains) => change({ excluded_domains })}
          />
          <label>
            Company stage and size
            <input
              value={profile.company_preferences}
              onChange={(e) => change({ company_preferences: e.target.value })}
            />
          </label>
          <label>
            Salary expectations (amount, currency, period)
            <input
              value={profile.salary_expectations}
              onChange={(e) => change({ salary_expectations: e.target.value })}
            />
          </label>
          <Choice
            name="Lowest Work-Life Balance you accept"
            options={WORK_LIFE_BALANCES}
            value={profile.min_work_life_balance}
            change={(min_work_life_balance) => change({ min_work_life_balance })}
          />
        </div>
      </section>
      <section>
        <h2>Eligibility</h2>
        <p className="muted">Which Jobs you can actually take.</p>
        <div className="fields">
          <Lines
            name="Remote, open to"
            value={eligibility.remote_regions}
            change={(remote_regions) => change({ eligibility: { ...eligibility, remote_regions } })}
          />
          <Lines
            name="Company origins"
            value={eligibility.company_origins}
            change={(company_origins) => change({ eligibility: { ...eligibility, company_origins } })}
          />
          <label>
            Hybrid in
            <input
              value={eligibility.hybrid_city}
              onChange={(e) => change({ eligibility: { ...eligibility, hybrid_city: e.target.value } })}
            />
          </label>
        </div>
      </section>
    </>
  );
}

function Choice(props: {
  name: string;
  options: string[];
  value: string | null;
  change: (value: string | null) => void;
}) {
  return (
    <label>
      {props.name}
      <select value={props.value ?? ""} onChange={(e) => props.change(e.target.value || null)}>
        <option value="">Not set</option>
        {props.options.map((option) => (
          <option key={option} value={option}>
            {label(option)}
          </option>
        ))}
      </select>
    </label>
  );
}

/** A list edited as text, one entry per line. Keeps the raw text so blank lines can be typed. */
function Lines(props: { name: string; value: string[]; change: (value: string[]) => void }) {
  const [text, setText] = useState(props.value.join("\n"));
  return (
    <label>
      {props.name}
      <textarea
        rows={4}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          props.change(event.target.value.split("\n").map((line) => line.trim()).filter(Boolean));
        }}
      />
    </label>
  );
}

function Rows<Item>(props: {
  items: Item[];
  change: (items: Item[]) => void;
  blank: Item;
  add: string;
  render: (item: Item, update: (part: Partial<Item>) => void, remove: React.ReactNode) => React.ReactNode;
}) {
  const { items, change } = props;
  return (
    <>
      {items.map((item, index) => (
        // Rows are controlled and never reordered, so the index identifies them.
        <div key={index}>
          {props.render(
            item,
            (part) => change(items.map((other, i) => (i === index ? { ...other, ...part } : other))),
            <button
              type="button"
              className="quiet"
              onClick={() => change(items.filter((_, i) => i !== index))}
            >
              Remove
            </button>,
          )}
        </div>
      ))}
      <button type="button" onClick={() => change([...items, props.blank])}>
        {props.add}
      </button>
    </>
  );
}

type NamedLevel = { name: string; level: string };

function NamedLevels(props: {
  items: NamedLevel[];
  levels: string[];
  blankLevel: string;
  noun: string;
  change: (items: NamedLevel[]) => void;
}) {
  return (
    <Rows
      items={props.items}
      change={props.change}
      blank={{ name: "", level: props.blankLevel }}
      add={`Add ${props.noun}`}
      render={(item, update, remove) => (
        <div className="row">
          <input
            required
            aria-label={`Name of the ${props.noun}`}
            value={item.name}
            onChange={(e) => update({ name: e.target.value })}
          />
          <select
            aria-label={`Level of ${item.name || `the ${props.noun}`}`}
            value={item.level}
            onChange={(e) => update({ level: e.target.value })}
          >
            {props.levels.map((level) => (
              <option key={level} value={level}>
                {label(level)}
              </option>
            ))}
          </select>
          {remove}
        </div>
      )}
    />
  );
}

function Versions(props: {
  currentId: number | null;
  load: (profile: Profile, why: string) => void;
}) {
  const versions = useQuery({ queryKey: ["profile-versions"], queryFn: api.profileVersions });
  if (!versions.data?.length) return <ErrorMessage error={versions.error} />;
  return (
    <section>
      <h2>Profile Versions</h2>
      <ul className="versions">
        {versions.data.map((version) => (
          <li key={version.id}>
            <span>
              Version {version.id}
              {version.created_at && `, ${formatDateTime(version.created_at)}`}
            </span>
            {version.id === props.currentId ? (
              <span className="muted">Current</span>
            ) : (
              <button
                className="quiet"
                onClick={() =>
                  props.load(version.profile, `Loaded from version ${version.id}. Save to make it current.`)
                }
              >
                Load into form
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
