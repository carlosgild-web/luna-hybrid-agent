import { type ReactNode, useRef, useState } from "react";
import { Building2, CheckCircle2, Database, Download, ExternalLink, FolderOpen, Globe, Loader2, MessageSquare, RefreshCw, Sparkles, Trash2, Upload, Wrench, XCircle } from "lucide-react";
import { API_BASE } from "@/api/client";
import { Link } from "react-router-dom";
import { GlossaryNotice } from "@/components/GlossaryNotice";
import { useTroubleshooter } from "@/components/TroubleshooterContext";
import type { ComponentHealth } from "@/api/types";
import { ErrorNote, JOB_LABEL, JobStatusBadge, PageHeader } from "@/components/common";
import { ConfirmDangerDialog } from "@/components/ConfirmDangerDialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import {
  isActiveJob,
  useBusinessDb,
  useCollections,
  useDemo,
  useDemoFiles,
  useFeedbackSummary,
  useDocuments,
  useHealth,
  useJobs,
  useLoadDemoBusinessDb,
  usePortalSessions,
  useProfiles,
  usePurgeAll,
  usePurgePreview,
  useSeedDemo,
  useSessions,
  useUploadBusinessDb,
} from "@/hooks/queries";
import { formatBytes, formatDate } from "@/lib/utils";

const COMPONENTS = [
  ["ollama", "Ollama"],
  ["sqlite", "SQLite"],
  ["vector_store", "Vector store"],
  ["job_worker", "Job worker"],
] as const;

export default function Dashboard() {
  const health = useHealth();
  const { open: openTroubleshooter } = useTroubleshooter();
  const documents = useDocuments();
  const collections = useCollections();
  const sessions = useSessions();
  const jobs = useJobs();
  const profiles = useProfiles();
  const profile = profiles.data?.find((p) => p.name === "default") ?? profiles.data?.[0];

  const stats = [
    { label: "Documents", value: documents.data?.length },
    { label: "Collections", value: collections.data?.length },
    { label: "Chat sessions", value: sessions.data?.length },
    { label: "Jobs in progress", value: jobs.data?.filter(isActiveJob).length },
  ];

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Everything runs locally: Ollama for models, SQLite and Chroma for storage."
        actions={
          <>
            <Button variant="outline" asChild>
              <a href="/site" target="_blank" rel="noreferrer" title="Opens the Hilda & Luna public website in a new tab">
                <Globe /> Company site <ExternalLink className="size-3.5" />
              </a>
            </Button>
            <Button variant="outline" asChild>
              <a href="/intranet" target="_blank" rel="noreferrer" title="Opens the Hilda & Luna employee portal in a new tab">
                <Building2 /> Employee portal <ExternalLink className="size-3.5" />
              </a>
            </Button>
            <Button variant="outline" asChild>
              <Link to="/library">
                <Upload /> Upload
              </Link>
            </Button>
            <Button asChild>
              <Link to="/chat">
                <MessageSquare /> Ask a question
              </Link>
            </Button>
          </>
        }
      />
      <div className="space-y-6 px-8 py-6">
        <ErrorNote error={health.error} />

        <DemoCard onTroubleshoot={openTroubleshooter} />
        <BusinessDbCard />
        <GlossaryNotice dismissible />

        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {stats.map((s) => (
            <Card key={s.label}>
              <CardHeader>
                <CardDescription>{s.label}</CardDescription>
                <CardTitle className="text-3xl tabular-nums">{s.value ?? "–"}</CardTitle>
              </CardHeader>
            </Card>
          ))}
        </section>

        <section className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader className="flex-row items-start justify-between">
              <div className="space-y-1">
                <CardTitle>System health</CardTitle>
                <CardDescription>
                  {health.data ? `Overall: ${health.data.status}` : "Checking…"}
                </CardDescription>
              </div>
              <Button variant="outline" size="sm" onClick={openTroubleshooter}>
                <Wrench /> Troubleshoot
              </Button>
            </CardHeader>
            <CardContent>
              <ul className="divide-y">
                {COMPONENTS.map(([key, label]) => (
                  <HealthRow key={key} label={label} component={health.data?.[key]} />
                ))}
              </ul>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Answering with</CardTitle>
              <CardDescription>The active RAG profile used for new answers.</CardDescription>
            </CardHeader>
            <CardContent>
              {profile ? (
                <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
                  <dt className="text-muted-foreground">Profile</dt>
                  <dd>
                    {profile.name} v{profile.version}
                  </dd>
                  <dt className="text-muted-foreground">Chat model</dt>
                  <dd className="font-mono text-xs">{profile.chat_model}</dd>
                  <dt className="text-muted-foreground">Embedding model</dt>
                  <dd className="font-mono text-xs">{profile.embedding_model}</dd>
                  <dt className="text-muted-foreground">Top k</dt>
                  <dd>{profile.retrieval_top_k}</dd>
                  <dt className="text-muted-foreground">Temperature</dt>
                  <dd>{profile.temperature}</dd>
                </dl>
              ) : (
                <p className="text-sm text-muted-foreground">
                  Created automatically with the first question.
                </p>
              )}
            </CardContent>
          </Card>
        </section>

        <EmployeeQuestions />

        <AnswerFeedback />

        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle>Recent jobs</CardTitle>
            <Button variant="ghost" size="sm" asChild>
              <Link to="/queue">View all</Link>
            </Button>
          </CardHeader>
          <CardContent>
            {jobs.data?.length ? (
              <ul className="divide-y text-sm">
                {jobs.data.slice(0, 5).map((job) => (
                  <li key={job.id} className="flex items-center gap-3 py-2">
                    <JobStatusBadge status={job.status} />
                    <span>{JOB_LABEL[job.job_type] ?? job.job_type}</span>
                    <span className="truncate text-muted-foreground">
                      {job.subject ?? ""}
                    </span>
                    <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                      {formatDate(job.updated_at)}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">No jobs yet. Upload a document to start.</p>
            )}
          </CardContent>
        </Card>

        <DangerZone />
      </div>
    </>
  );
}

/** Purge everything for a fresh start (decision 0048). */
function DangerZone() {
  const [open, setOpen] = useState(false);
  const [resetSettings, setResetSettings] = useState(false);
  const purge = usePurgeAll();
  const preview = usePurgePreview(open);
  const jobs = useJobs();
  const running = jobs.data?.find((j) => j.job_type === "purge_all" && isActiveJob(j));
  const p = preview.data;
  const rows: [string, number | undefined][] = [
    ["Documents", p?.documents],
    ["Document versions", p?.versions],
    ["Collections", p?.collections],
    ["Chat sessions (admin chat and portal)", p?.chat_sessions],
    ["Agent traces", p?.agent_traces],
    ["Evaluation sets", p?.eval_sets],
    ["Evaluation runs", p?.eval_runs],
    ["Glossary terms", p?.glossary_terms],
    ["Watched folders", p?.watched_folders],
    ...(resetSettings ? ([["RAG profile versions", p?.rag_profiles]] as [string, number | undefined][]) : []),
  ];
  const businessDb =
    p?.business_db === "none"
      ? "There is no business database to remove."
      : p && !p.business_db_managed
        ? "The business database is set by BUSINESS_DB_PATH, so it is kept."
        : p?.business_db === "own"
          ? "Your own business database is taken away, with its .bak copies. Backup zips don't hold it: with \"Make a backup first\" it is moved to a business-before-purge folder in the backups folder, otherwise it is deleted."
          : "The demo business database is taken away (with any .bak copies of your own). Load it again from this dashboard afterwards.";
  const warnings: ReactNode[] = [
    <>
      <strong>Every document, version and collection</strong> is deleted, with the search index and the original
      files. The trash is emptied too.
    </>,
    "All chat history, agent traces, answer feedback, evaluation sets and runs, glossary terms and watched folders are deleted.",
    businessDb,
    resetSettings ? (
      <>
        <strong>Settings are reset too:</strong> every RAG profile version ({p?.rag_profiles ?? 0}) is deleted and a
        fresh default profile is made from the values in <code>.env</code> (models, chunking, top-k, temperature,
        prompt).
      </>
    ) : (
      "RAG profiles and settings are kept (tick \"Reset settings too\" below to reset them)."
    ),
    "Kept: the audit log (with an entry for this purge), the password, backups and the downloaded models.",
    "The only way back is restoring a backup, with the app stopped.",
  ];
  return (
    <Card className="border-destructive/40">
      <CardHeader>
        <CardTitle className="text-destructive">Danger zone</CardTitle>
        <CardDescription>Start fresh: delete all data and keep the settings.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="destructive" onClick={() => setOpen(true)} disabled={!!running || purge.isPending}>
            <Trash2 /> Purge everything…
          </Button>
          {running && (
            <span className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" /> Purging…
            </span>
          )}
          {purge.data && !running && (
            <span className="text-sm text-muted-foreground">
              Queued{purge.data.backup_job_id ? " after a backup" : ""}. Follow it in the{" "}
              <Link to="/queue" className="underline">
                queue
              </Link>
              .
            </span>
          )}
        </div>
        <ErrorNote error={purge.error} />
      </CardContent>
      {open && (
        <ConfirmDangerDialog
          title="Purge everything and start fresh?"
          warnings={warnings}
          confirmLabel="Purge everything permanently"
          busy={purge.isPending || preview.isLoading}
          onClose={() => {
            setOpen(false);
            setResetSettings(false);
          }}
          onConfirm={({ backup }) =>
            purge.mutate(
              { confirm: true, backup, reset_settings: resetSettings },
              {
                onSettled: () => {
                  setOpen(false);
                  setResetSettings(false);
                },
              },
            )
          }
          options={
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={resetSettings}
                onChange={(e) => setResetSettings(e.target.checked)}
              />
              <span>
                Reset settings too{" "}
                <span className="text-muted-foreground">
                  (RAG profiles back to the defaults in .env; unticked, your settings are kept)
                </span>
              </span>
            </label>
          }
        >
          <ErrorNote error={preview.error} />
          <div className="space-y-1.5">
            <p className="font-medium">{preview.isLoading ? "Counting…" : "What will be deleted:"}</p>
            {p && (
              <dl className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-0.5 rounded-md border bg-muted/30 px-3 py-2 text-xs">
                {rows.map(([label, value]) => (
                  <div key={label} className="contents">
                    <dt>{label}</dt>
                    <dd className="text-right tabular-nums">{value ?? 0}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        </ConfirmDangerDialog>
      )}
    </Card>
  );
}

/**
 * The demo company's documents (decision 0046). On an empty library it's the
 * first-run offer. With documents of your own it stays as a smaller card, and
 * loading the demo first moves yours to the trash, after a confirmation that
 * says what moves. Hidden once the library holds the demo alone.
 */
function DemoCard({ onTroubleshoot }: { onTroubleshoot: () => void }) {
  const demo = useDemo();
  const seed = useSeedDemo();
  // Keep the card up after loading, until the page is left, to show the links.
  const [startedHere, setStartedHere] = useState(false);
  const [showFiles, setShowFiles] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const businessDb = useBusinessDb();
  const status = demo.data;
  if (!status?.available) return null;

  const job = status.job;
  const active = job !== null && isActiveJob(job);
  const failed = startedHere && job?.status === "failed";
  const done = startedHere && job?.status === "completed";
  const own = status.own_documents;
  const idle = !active && !failed && !done;
  if (status.documents > 0 && own === 0 && idle) return null;
  const replacing = own > 0 && idle;

  const start = (replaceDocuments: boolean) => {
    setStartedHere(true);
    seed.mutate(replaceDocuments);
  };
  const result = job?.result as {
    ingested?: number;
    restored?: number;
    skipped?: number;
    business_db_created?: boolean;
  } | null;

  if (replacing) {
    return (
      <Card>
        <CardHeader className="flex-row items-start gap-3">
          <Sparkles className="mt-0.5 size-5 shrink-0 text-primary" />
          <div className="flex-1 space-y-1">
            <CardTitle className="text-base">Demo documents</CardTitle>
            <CardDescription>
              Your library has {plural(own, "document")} of your own. To try Luna on the fictional Hilda &amp; Luna
              Beadworks instead, load its 11 documents in their place.
            </CardDescription>
          </div>
          <div className="flex shrink-0 flex-wrap gap-2">
            <Button variant="outline" onClick={() => setShowFiles((v) => !v)} aria-expanded={showFiles}>
              <FolderOpen /> {showFiles ? "Hide" : "See them"}
            </Button>
            <Button onClick={() => setConfirming(true)} disabled={seed.isPending}>
              <RefreshCw /> Load the demo documents instead
            </Button>
          </div>
        </CardHeader>
        {(showFiles || seed.error) && (
          <CardContent className="space-y-3">
            <ErrorNote error={seed.error} />
            {showFiles && <DemoFiles loaded={false} />}
          </CardContent>
        )}
        <ConfirmDialog
          open={confirming}
          onClose={() => setConfirming(false)}
          title="Load the demo documents instead?"
          confirmLabel="Move mine to the trash and load the demo"
          onConfirm={() => start(true)}
        >
          <p>Luna will answer from the demo company's documents only.</p>
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Your {plural(own, "document")} {own === 1 ? "moves" : "move"} to the <strong>trash</strong>. You can
              restore {own === 1 ? "it" : "them"} from the Library for 30 days.
            </li>
            {status.watched_folders > 0 && (
              <li>
                {plural(status.watched_folders, "watched folder")} {status.watched_folders === 1 ? "stops" : "stop"}{" "}
                being watched, so new files don't mix back in. The files in {status.watched_folders === 1 ? "it" : "them"}{" "}
                aren't touched.
              </li>
            )}
            <li>
              {businessDb.data?.kind === "none"
                ? "Luna has no business database yet, so the demo company's is added too."
                : "Luna's business database stays as it is: it has its own card below."}
            </li>
          </ul>
        </ConfirmDialog>
      </Card>
    );
  }

  return (
    <Card className="border-primary/40 bg-primary/5">
      <CardHeader className="flex-row items-start gap-3">
        <Sparkles className="mt-0.5 size-5 shrink-0 text-primary" />
        <div className="space-y-1">
          <CardTitle>{done ? "The demo company is loaded" : "New here? Load the demo company"}</CardTitle>
          <CardDescription>
            {done
              ? `${result?.ingested ?? 0} documents indexed${result?.restored ? `, ${result.restored} brought back from the trash` : ""}${result?.skipped ? `, ${result.skipped} already there` : ""}${result?.business_db_created ? ", and the business data (stock, sales, purchases) is ready" : ""}. Open the company's website, sign in as an employee and ask Luna.`
              : "Hilda & Luna Beadworks is a fictional bead maker with 11 documents (a handbook, safety training, a catalog, prices, an FAQ and more) and a business database of stock, sales and purchases. Look through the documents first if you like; loading them takes a few minutes on a laptop."}
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {active && (
          <div className="space-y-1.5">
            <Progress value={job?.progress ?? 0} />
            <p className="text-xs text-muted-foreground">
              {job?.status === "pending" ? "Waiting to start…" : `Indexing… ${Math.round((job?.progress ?? 0) * 100)}%`}
            </p>
          </div>
        )}
        {failed && (
          <p className="text-sm text-destructive">
            Loading stopped: {job?.error ?? "unknown error"}. The troubleshooter can usually tell why, for example a
            missing model.
          </p>
        )}
        <ErrorNote error={seed.error} />
        <div className="flex flex-wrap gap-2">
          {done ? (
            <>
              <Button asChild>
                <a href="/site" target="_blank" rel="noreferrer">
                  <Globe /> Company website <ExternalLink className="size-3.5" />
                </a>
              </Button>
              <Button variant="outline" asChild>
                <a href="/intranet" target="_blank" rel="noreferrer">
                  <Building2 /> Employee portal <ExternalLink className="size-3.5" />
                </a>
              </Button>
            </>
          ) : (
            <Button onClick={() => start(false)} disabled={active || seed.isPending}>
              {active || seed.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
              {failed ? "Try again" : "Load the demo company"}
            </Button>
          )}
          {failed && (
            <Button variant="outline" onClick={onTroubleshoot}>
              <Wrench /> Troubleshoot
            </Button>
          )}
          <Button variant="outline" onClick={() => setShowFiles((v) => !v)} aria-expanded={showFiles}>
            <FolderOpen /> {showFiles ? "Hide the documents" : "See the documents"}
          </Button>
        </div>
        {showFiles && <DemoFiles loaded={done} />}
      </CardContent>
    </Card>
  );
}

const DB_ACCEPT = ".db,.sqlite,.sqlite3";
/** Hidden for now: the dashboard offers only the demo database. The upload API and
 *  BUSINESS_DB_PATH still work; set this to true to bring the upload button back. */
const OWN_DB_UPLOAD = false;

/**
 * The database Luna's SQL tools read (decision 0046): none yet, the demo
 * company's, or a SQLite file of yours. Switching never loses a database of
 * yours: it's kept next to the new one as a .bak file.
 */
function BusinessDbCard() {
  // Loading the demo documents also adds the demo database when there is none.
  const demoJob = useDemo().data?.job;
  const status = useBusinessDb(demoJob != null && isActiveJob(demoJob));
  const loadDemo = useLoadDemoBusinessDb();
  const upload = useUploadBusinessDb();
  const picker = useRef<HTMLInputElement>(null);
  const [confirming, setConfirming] = useState(false);
  const db = status.data;
  if (!db) return <ErrorNote error={status.error} />;

  const busy = loadDemo.isPending || upload.isPending;
  const pick = () => picker.current?.click();
  const fileName = db.path.split(/[\\/]/).pop() ?? db.path;

  let title: string;
  let description: ReactNode;
  if (db.kind === "none") {
    title = "Luna has no business database yet";
    description = OWN_DB_UPLOAD
      ? "Her SQL tools answer questions about stock, sales and other records from a SQLite database. Load the demo company's, or upload one of your own: she only ever reads it."
      : "Her SQL tools answer questions about stock, sales and purchases from the demo company's SQLite database, which she only ever reads.";
  } else if (db.kind === "demo") {
    title = "Business database: the demo company's";
    description = `Hilda & Luna Beadworks' stock, sales and purchases (${db.tables} tables).${OWN_DB_UPLOAD ? " Luna can also read a SQLite database of yours instead." : ""}`;
  } else {
    title = "Business database: your own";
    description = (
      <>
        <span className="font-mono">{db.source_name ?? fileName}</span>, {plural(db.tables, "table")}, {formatBytes(db.size)}
        {db.modified && `, added ${formatDate(db.modified)}`}. Luna reads it with one SQL tool and can't change it.
      </>
    );
  }

  return (
    <Card>
      <CardHeader className="flex-row items-start gap-3">
        <Database className="mt-0.5 size-5 shrink-0 text-primary" />
        <div className="flex-1 space-y-1">
          <CardTitle className="text-base">{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </div>
        {db.managed && (
          <div className="flex shrink-0 flex-wrap gap-2">
            {db.kind !== "demo" && (
              <Button
                variant={db.kind === "none" ? "default" : "outline"}
                disabled={busy}
                onClick={() => (db.kind === "own" ? setConfirming(true) : loadDemo.mutate())}
              >
                {loadDemo.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />} Load the demo database
              </Button>
            )}
            {OWN_DB_UPLOAD && (
              <>
                <Button variant="outline" disabled={busy} onClick={pick}>
                  {upload.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
                  {db.kind === "own" ? "Replace with another file" : db.kind === "demo" ? "Use my own database" : "Upload my database (.db)"}
                </Button>
                <input
                  ref={picker}
                  type="file"
                  accept={DB_ACCEPT}
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (file) upload.mutate(file);
                  }}
                />
              </>
            )}
          </div>
        )}
      </CardHeader>
      {(!db.managed || (OWN_DB_UPLOAD && db.backups.length > 0) || loadDemo.error || upload.error) && (
        <CardContent className="space-y-2 text-sm">
          <ErrorNote error={loadDemo.error ?? upload.error} />
          {!db.managed && (
            <p className="text-muted-foreground">
              Set by <span className="font-mono">BUSINESS_DB_PATH</span> to <span className="font-mono">{db.path}</span>.
              Change it in <span className="font-mono">.env</span> and restart, or remove it to manage the database here.
            </p>
          )}
          {OWN_DB_UPLOAD && db.managed && db.backups.length > 0 && (
            <p className="text-muted-foreground">
              Kept earlier: {db.backups.map((b) => <span key={b} className="mr-2 font-mono">{b}</span>)}(in{" "}
              <span className="font-mono">data/business</span>; rename one back to <span className="font-mono">{fileName}</span>{" "}
              to use it again).
            </p>
          )}
        </CardContent>
      )}
      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        title="Load the demo database instead?"
        confirmLabel="Keep mine as a backup and load the demo"
        onConfirm={() => loadDemo.mutate()}
      >
        <p>Luna's SQL tools will read the demo company's stock, sales and purchases.</p>
        <p>
          Your database isn't deleted: it's renamed to a <span className="font-mono">.bak</span> file in{" "}
          <span className="font-mono">data/business</span>, and listed on this card.
        </p>
      </ConfirmDialog>
    </Card>
  );
}

function ConfirmDialog({
  open,
  onClose,
  title,
  confirmLabel,
  onConfirm,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  confirmLabel: string;
  onConfirm: () => void;
  children: ReactNode;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      className="max-w-lg"
      title={title}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            onClick={() => {
              onConfirm();
              onClose();
            }}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="space-y-3 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm">{children}</div>
    </Dialog>
  );
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The demo company's original documents, grouped by the shelf each loads into. */
function DemoFiles({ loaded }: { loaded: boolean }) {
  const files = useDemoFiles(true);
  const shelves = new Map<string, NonNullable<typeof files.data>>();
  for (const f of files.data ?? []) shelves.set(f.shelf, [...(shelves.get(f.shelf) ?? []), f]);
  return (
    <div className="rounded-md border bg-background">
      <ErrorNote error={files.error} />
      {files.isLoading && <p className="p-3 text-sm text-muted-foreground">Loading the list…</p>}
      <ul className="divide-y text-sm">
        {[...shelves.entries()].map(([shelf, list]) => (
          <li key={shelf} className="px-3 py-2">
            <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Shelf: {shelf}</p>
            <ul className="space-y-1">
              {list.map((f) => {
                const href = `${API_BASE}/demo/files/${encodeURIComponent(f.shelf)}/${encodeURIComponent(f.name)}`;
                return (
                  <li key={f.name} className="flex items-center gap-3">
                    <span className="w-10 shrink-0 rounded bg-muted px-1.5 py-0.5 text-center font-mono text-[11px] uppercase">{f.type}</span>
                    <span className="truncate">{f.name}</span>
                    <span className="ml-auto shrink-0 text-xs text-muted-foreground">{formatBytes(f.size)}</span>
                    <Button variant="ghost" size="sm" asChild className="shrink-0">
                      {f.opens_in_browser ? (
                        <a href={href} target="_blank" rel="noreferrer">
                          Open <ExternalLink className="size-3.5" />
                        </a>
                      ) : (
                        <a href={href}>
                          Download <Download className="size-3.5" />
                        </a>
                      )}
                    </Button>
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ul>
      <p className="border-t px-3 py-2 text-xs text-muted-foreground">
        {loaded
          ? "These are the originals the answers come from. Each one also has an Open original button in the Library."
          : "PDFs and text files open in a new tab; Word files download. They're also in your copy of the project, in backend/demo/hilda-luna. Nothing is indexed until you click Load the demo company."}
      </p>
    </div>
  );
}

/** How answers were rated, and the latest "not helpful" ones: what the documents may be missing. */
function AnswerFeedback() {
  const summary = useFeedbackSummary();
  const s = summary.data;
  const total = s ? s.helpful + s.not_helpful : 0;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Answer feedback</CardTitle>
        <CardDescription>
          {total === 0
            ? "When people rate answers in Chat or in Luna, the ratings show up here."
            : `${Math.round((100 * (s?.helpful ?? 0)) / total)}% helpful · ${s?.helpful} helpful, ${s?.not_helpful} not helpful`}
        </CardDescription>
      </CardHeader>
      {s && s.recent_not_helpful.length > 0 && (
        <CardContent>
          <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">Latest "not helpful"</p>
          <ul className="divide-y text-sm">
            {s.recent_not_helpful.map((item) => (
              <li key={item.message_id} className="space-y-1 py-2">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{item.question || "(question not found)"}</span>
                  <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                    {item.channel === "intranet" ? "Luna" : "Chat"} · {formatDate(item.created_at)}
                  </span>
                </div>
                <p className="line-clamp-2 text-muted-foreground">{item.answer}</p>
                {item.comment && <p className="italic">“{item.comment}”</p>}
                <div className="flex flex-wrap items-center gap-1">
                  {item.sources.map((f) => (
                    <span key={f} className="rounded bg-muted px-1.5 py-0.5 text-xs">
                      {f}
                    </span>
                  ))}
                  <Link to={`/chat/${item.session_id}`} className="ml-auto text-xs underline">
                    Open the conversation
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        </CardContent>
      )}
    </Card>
  );
}

/** What employees asked Luna in the portal: shows what the documents need to cover. */
function EmployeeQuestions() {
  const sessions = usePortalSessions();
  const list = sessions.data ?? [];
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between">
        <div className="space-y-1">
          <CardTitle>Employee questions</CardTitle>
          <CardDescription>
            Asked to Luna in the employee portal. {list.length > 0 && `${list.length} conversation${list.length === 1 ? "" : "s"}.`}
          </CardDescription>
        </div>
        <Button variant="ghost" size="sm" asChild>
          <a href="/intranet/luna" target="_blank" rel="noreferrer">
            Try Luna <ExternalLink className="size-3.5" />
          </a>
        </Button>
      </CardHeader>
      <CardContent>
        {list.length ? (
          <ul className="divide-y text-sm">
            {list.slice(0, 5).map((s) => (
              <li key={s.id} className="flex items-center gap-3 py-2">
                <MessageSquare className="size-4 shrink-0 text-muted-foreground" />
                <span className="truncate">{s.title}</span>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                  {Math.ceil(s.message_count / 2)} question{s.message_count > 2 ? "s" : ""} · {formatDate(s.created_at)}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">
            No questions yet. Open the employee portal and ask Luna something about the documents.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function HealthRow({ label, component }: { label: string; component?: ComponentHealth }) {
  return (
    <li className="flex items-center gap-3 py-2 text-sm">
      {component === undefined ? (
        <span className="size-4 rounded-full bg-muted" />
      ) : component.ok ? (
        <CheckCircle2 className="size-4 text-success" />
      ) : (
        <XCircle className="size-4 text-destructive" />
      )}
      <span className="font-medium">{label}</span>
      <span className="ml-auto truncate text-muted-foreground">{component?.detail}</span>
    </li>
  );
}
