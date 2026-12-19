import { useQueryClient } from "@tanstack/react-query";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { useNavigate } from "react-router";
import type { Profile } from "./api";

type Turn = {
  question: string;
  answer: string; // or why there is none
  failed: boolean;
  profile: Profile | null; // as the Agent proposed it
};
type Pending = { question: string; text: string; skill: string | null };
type Message =
  | { type: "conversation"; turns: Turn[] }
  | { type: "text"; text: string }
  | { type: "skill"; skill: string }
  | { type: "profile"; profile: Profile; changed: (keyof Profile)[] }
  | { type: "answer"; answer: string }
  | { type: "error"; detail: string };

const RECONNECT_MS = 2000;
const MAX_SHOWN_TURNS = 100; // the server sends no more
// Text formatting and links only.
const ANSWER_TAGS = [
  "a", "b", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i",
  "li", "ol", "p", "pre", "strong", "table", "tbody", "td", "th", "thead", "tr", "ul",
];
const DOING: Record<string, string> = {
  searching: "Looking at Jobs…",
  companies: "Looking at Companies…",
  adding: "Adding the Job…",
  tracking: "Changing Application Statuses…",
  collecting: "Checking Collection Runs…",
  profile: "Filling in the Profile…",
};

/** A conversation with the Agent. It goes on where it was left, also after losing connection. */
export function Chat(props: {
  channel: "dashboard" | "profile";
  hint: string;
  form?: {
    profile: Profile;
    /** The Agent changed these fields of the Profile that was `sent`. */
    fill: (proposed: Profile, changed: (keyof Profile)[], sent: Profile) => void;
    /** The owner wants all of a Profile proposed before. */
    load: (proposed: Profile) => void;
  };
}) {
  const { channel } = props;
  const queryClient = useQueryClient();
  const socket = useRef<WebSocket | null>(null);
  const [connected, setConnected] = useState(false);
  const [turns, setTurns] = useState<Turn[] | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [text, setText] = useState("");
  const sentProfile = useRef<Profile | null>(null);
  const proposed = useRef<Profile | null>(null);

  const receive = (message: Message) => {
    switch (message.type) {
      case "conversation": {
        // A question that got lost, as when the server restarts, goes back to be sent again.
        const added = message.turns.length > (turns?.length ?? 0);
        const full = message.turns.length >= MAX_SHOWN_TURNS;
        const answered = message.turns.at(-1)?.question === pending?.question && (added || full);
        if (pending && !answered) setText((typed) => typed || pending.question);
        setTurns(message.turns);
        setPending(null);
        break;
      }
      case "text":
        setPending((now) => now && { ...now, text: now.text + message.text, skill: null });
        break;
      case "skill":
        setPending((now) => now && { ...now, text: "", skill: message.skill });
        break;
      case "profile":
        proposed.current = message.profile;
        if (sentProfile.current) {
          props.form?.fill(message.profile, message.changed, sentProfile.current);
        }
        break;
      case "answer":
      case "error": {
        const failed = message.type === "error";
        const answer = message.type === "error" ? message.detail : message.answer;
        if (pending) {
          const turn = { question: pending.question, answer, failed, profile: proposed.current };
          setTurns((before) => [...(before ?? []), turn]);
          if (failed) setText((typed) => typed || pending.question);
        }
        setPending(null);
        // The Agent may have changed anything. The Profile in the form is only the owner's.
        void queryClient.invalidateQueries({
          predicate: (query) => query.queryKey[0] !== "profile",
        });
      }
    }
  };
  const latestReceive = useRef(receive);
  useLayoutEffect(() => {
    latestReceive.current = receive;
  });

  useEffect(() => {
    let retry: number | undefined;
    let left = false;
    const connect = () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      const opened = new WebSocket(`${scheme}://${location.host}/api/chat/${channel}`);
      socket.current = opened;
      opened.onmessage = (event) => {
        if (left) return;
        setConnected(true);
        latestReceive.current(JSON.parse(event.data));
      };
      opened.onclose = () => {
        if (left) return;
        setConnected(false);
        retry = window.setTimeout(connect, RECONNECT_MS);
      };
    };
    connect();
    return () => {
      left = true;
      window.clearTimeout(retry);
      socket.current?.close();
    };
  }, [channel]);

  const ready = connected && turns !== null && !pending;
  const send = () => {
    const question = text.trim();
    if (!ready || !question) return;
    sentProfile.current = props.form ? withoutUnfinished(props.form.profile) : null;
    proposed.current = null;
    socket.current?.send(
      JSON.stringify({ type: "ask", text: question, profile: sentProfile.current }),
    );
    setPending({ question, text: "", skill: null });
    setText("");
  };

  return (
    <div className="chat">
      <Log turns={turns} pending={pending} hint={props.hint} load={props.form?.load} />
      <form
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        <textarea
          aria-label="Message to the Agent"
          placeholder="Write to the Agent"
          rows={2}
          maxLength={100_000}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            // On a phone Enter starts a new line, since there is no Shift to hold.
            const sends = event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing;
            if (sends && !matchMedia("(pointer: coarse)").matches) {
              event.preventDefault();
              send();
            }
          }}
        />
        <button className="primary" disabled={!ready || !text.trim()}>
          Send
        </button>
        <button
          type="button"
          className="quiet"
          disabled={!ready || turns.length === 0}
          onClick={() => socket.current?.send(JSON.stringify({ type: "new" }))}
        >
          New conversation
        </button>
        {!connected && (
          <span className="muted" role="status">
            Connecting…
          </span>
        )}
      </form>
    </div>
  );
}

/** The form can have entries that were added and not named yet, which are not valid. */
function withoutUnfinished(profile: Profile): Profile {
  return {
    ...profile,
    work_history: profile.work_history.filter((job) => job.company.trim() && job.title.trim()),
    technologies: profile.technologies.filter((technology) => technology.name.trim()),
    languages: profile.languages.filter((language) => language.name.trim()),
  };
}

function Log(props: {
  turns: Turn[] | null;
  pending: Pending | null;
  hint: string;
  load?: (proposed: Profile) => void;
}) {
  const { turns, pending } = props;
  const log = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const asked = pending?.question;
  const lastProposal = turns?.findLastIndex((turn) => turn.profile);
  useLayoutEffect(() => {
    if (asked !== undefined) atEnd.current = true; // what was just sent must be seen
  }, [asked]);
  useLayoutEffect(() => {
    // Follow the answer, unless the owner scrolled up to read something.
    if (log.current && atEnd.current) log.current.scrollTop = log.current.scrollHeight;
  }, [turns, pending]);
  return (
    <div
      ref={log}
      className="log"
      role="log"
      aria-label="Conversation"
      aria-busy={pending !== null}
      tabIndex={0}
      onScroll={({ currentTarget: { scrollHeight, scrollTop, clientHeight } }) => {
        atEnd.current = scrollHeight - scrollTop - clientHeight < 40;
      }}
    >
      {turns?.length === 0 && !pending && <p className="muted">{props.hint}</p>}
      {turns?.map((turn, index) => (
        // Turns are only added at the end, so the index identifies them.
        <div key={index} className="turn">
          <p className="question">{turn.question}</p>
          {turn.failed ? (
            <p role="alert" className="error">
              {turn.answer}
            </p>
          ) : (
            <Markdown text={turn.answer} />
          )}
          {/* It was filled in already, unless the owner was away. */}
          {index === lastProposal && turn.profile && props.load && (
            <button type="button" className="quiet" onClick={() => props.load!(turn.profile!)}>
              Load this Profile into the form
            </button>
          )}
        </div>
      ))}
      {pending && (
        <div className="turn">
          <p className="question">{pending.question}</p>
          {pending.text ? (
            <Markdown text={pending.text} />
          ) : (
            <p className="muted">{DOING[pending.skill ?? ""] ?? "Thinking…"}</p>
          )}
        </div>
      )}
    </div>
  );
}

/** What the Agent writes. It can quote Jobs, so its HTML is not to be trusted. */
function Markdown({ text }: { text: string }) {
  const navigate = useNavigate();
  const html = useMemo(
    () =>
      DOMPurify.sanitize(marked.parse(text, { async: false, gfm: true, breaks: true }), {
        ALLOWED_TAGS: ANSWER_TAGS,
        ALLOWED_ATTR: ["href"],
      }),
    [text],
  );
  const follow = (event: MouseEvent) => {
    const link = (event.target as Element).closest("a");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    if (link.origin === location.origin) void navigate(link.pathname + link.search);
    else window.open(link.href, "_blank", "noopener");
  };
  return <div className="answer" onClick={follow} dangerouslySetInnerHTML={{ __html: html }} />;
}
