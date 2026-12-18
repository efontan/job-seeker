import { useQuery } from "@tanstack/react-query";
import DOMPurify from "dompurify";
import { useMemo } from "react";
import { Link, useLocation, useParams } from "react-router";
import { api } from "../api";
import { ErrorMessage, StatusSelect } from "../components";
import { formatDate, formatDateTime } from "../format";

const DESCRIPTION_TAGS = [
  "a", "b", "blockquote", "br", "code", "div", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
  "i", "li", "ol", "p", "pre", "span", "strong", "table", "tbody", "td", "th", "thead", "tr",
  "u", "ul",
];

/** Descriptions are HTML written by third parties: keep text formatting and links only. */
function sanitize(html: string): string {
  const template = document.createElement("template");
  template.innerHTML = DOMPurify.sanitize(html, {
    ALLOWED_TAGS: DESCRIPTION_TAGS,
    ALLOWED_ATTR: ["href"],
  });
  for (const link of template.content.querySelectorAll("a")) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  return template.innerHTML;
}

export function JobPage() {
  const { id = "" } = useParams();
  const search = (useLocation().state as { search?: string } | null)?.search ?? "";
  const job = useQuery({ queryKey: ["job", id], queryFn: () => api.job(id) });
  const description = useMemo(() => sanitize(job.data?.description ?? ""), [job.data?.description]);

  return (
    <article className="job">
      <Link to={{ pathname: "/jobs", search }}>Back to Jobs</Link>
      <ErrorMessage error={job.error} />
      {job.isPending && <p className="muted">Loading Job…</p>}
      {job.data && (
        <>
          <h1>{job.data.title}</h1>
          <p className="lead">
            {job.data.company.name}, {job.data.location}
          </p>
          <div className="job-columns">
            <aside>
              <h2>Application Status</h2>
              <StatusSelect job={job.data} />
              <h2>Listings</h2>
              <ul className="listings">
                {job.data.listings.map((listing) => (
                  <li key={listing.id}>
                    <a href={listing.url} target="_blank" rel="noopener noreferrer">
                      Open on {listing.source.name}
                    </a>
                    <span className="muted">
                      {listing.gone_at
                        ? `Gone since ${formatDate(listing.gone_at)}`
                        : `Last seen ${formatDateTime(listing.last_seen_at)}`}
                    </span>
                  </li>
                ))}
              </ul>
              <h2>Dates</h2>
              <dl>
                <dt>Posted</dt>
                <dd>{formatDate(job.data.posted_at)}</dd>
                <dt>Found</dt>
                <dd>{formatDate(job.data.first_seen_at)}</dd>
                {job.data.closed_at && (
                  <>
                    <dt>Closed</dt>
                    <dd>{formatDate(job.data.closed_at)}</dd>
                  </>
                )}
              </dl>
            </aside>
            {description ? (
              <div className="description" dangerouslySetInnerHTML={{ __html: description }} />
            ) : (
              <p className="muted">This Job has no description. Open a Listing to read it.</p>
            )}
          </div>
        </>
      )}
    </article>
  );
}
