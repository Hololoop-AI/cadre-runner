// GET /api/fleet, typed as the home page reads it (statusd.fleet_payload).
// Another machine's payload may be version-skewed, so the model reads every
// field defensively, the way statusd.py does.

/** A review page the runner registered (status.json surfaces), as collapse() leaves it. */
export interface Surface {
  kind?: string | null;
  /** "orchestrator" for a terminal session that runs others, else a free label */
  role?: string | null;
  path?: string | null;
  /** epoch seconds */
  opened?: number | null;
  project?: string | null;
  title?: string | null;
  task?: string | null;
  cwd?: string | null;
  artifact?: string | null;
  stranded?: string[] | null;
  ended?: boolean;
  /** added by collapse() */
  earlier?: Earlier[];
  /** side threads about this conversation's pages, newest first */
  threads?: Earlier[];
  page_title?: string;
  [k: string]: unknown;
}

/** An older round of a conversation, folded under its newest page. */
export interface Earlier {
  key: string;
  path: string;
  title: string;
  opened: number;
  /** set on a kept copy of a page's earlier round (tasks.archive_round): its round number */
  round?: number;
}

/** A kept copy of one of a page's earlier rounds, `<page>-r<N>.html` beside it. */
export interface KeptRound {
  round: number;
  file: string;
  title?: string;
  /** the copy's mtime: when that round was replaced */
  at?: number;
}

/** A page's live state from the page server's /api/<key>/agent-status. */
export interface SessionStatus {
  status?: string | null;
  presence?: string | null;
  pending_prompts?: number | null;
  updated_at?: string | null;
  last_agent_reply_at?: string | null;
  viewed_at?: string | null;
  /** null when the page server does not know */
  unseen?: boolean | null;
}

/** The page server's record of a page: its file, title, last update, whether it ended. */
export interface PageInfo {
  file?: string;
  title?: string;
  updated?: number;
  ended?: boolean;
  /** the kept copies of this page's earlier rounds, oldest first */
  rounds?: KeptRound[];
}

/** A link between two pages: one replaces the other, carries it on, or files under it. */
export interface LinkRecord {
  type: string;
  from: string;
  to: string;
}

/** A durable project (projects.json). */
export interface Project {
  /** a folder holding brief.md and decisions/ */
  context?: string;
  /** skills every task launched here is told to use */
  skills?: string[];
  /** the kind:name a launch here runs unless another is picked */
  launch?: string;
  id: string;
  name: string;
  dirs?: string[];
  group?: string | null;
  archived?: boolean;
}

/** A session in the launch tree (session_tree.load): what it is and who started it. */
export interface TreeNode {
  title?: string;
  project?: string;
  since?: number;
  parent?: string;
  working?: boolean;
  node?: string;
  round?: string;
  result?: string;
  /** the session that launched this one, when this machine does not know it as a task */
  launcher?: string;
  page?: string;
  [k: string]: unknown;
}

/** One agent turn running now, or waiting for a slot (statusd.running_agents). */
export interface RunningCard {
  task: string;
  title?: string;
  doing?: string;
  agents?: number;
  page?: string;
  page_title?: string;
  item?: string;
  item_title?: string;
  folder?: string;
  started?: number;
  deadline?: number;
  waiting?: boolean;
}

/** A launched task with no page yet (statusd.pageless_tasks). */
export interface Pageless {
  task: string;
  since?: number;
  project?: string;
  title?: string;
  cwd?: string;
  running?: boolean;
  ran?: boolean;
  started?: boolean;
  failed?: string;
}

/** A run that ended without leaving a page (statusd.bare_endings). */
export interface Ending {
  ended?: number;
  ok?: boolean;
  node?: string;
}

/** One card on the kanban board (runnerlib/kanban.py). */
export interface KanbanCard {
  id: string;
  title: string;
  note: string;
  column: string;
  /** the fleet item it was pulled from, '' for none */
  item: string;
  /** task ids of the runs done for it (launched from it, or attached) */
  runs: string[];
  /** who added it: an agent's task id, or 'driver' */
  by: string;
  created_at: number;
  moved_at: number;
}

/** GET /api/kanban: the board; a column's cards are in `cards` order. */
export interface Kanban {
  board: string;
  columns: string[];
  cards: KanbanCard[];
}

/** An item's tags, done and hidden marks (items.json). */
export interface ItemRecord {
  tags?: string[];
  done_at?: number | null;
  hidden_at?: number | null;
}

/** GET /api/fleet: everything the home page is drawn from, for one machine. */
export interface Fleet {
  version?: string;
  instance?: string;
  machine?: string;
  review_events?: boolean;
  snap?: {
    surfaces?: Surface[];
    iso?: string;
    /** the daemon's code stamp: what it runs vs what the folder holds */
    code?: { running?: string; tree?: string; since?: number; head?: string };
  };
  /** [link records, holders, pages by key] */
  graph?: [LinkRecord[], Record<string, string>, Record<string, PageInfo>];
  statuses?: Record<string, SessionStatus>;
  projs?: Record<string, Project>;
  doing?: Record<string, string>;
  spent?: Record<string, number>;
  returned?: Record<string, number>;
  week_usd?: number;
  histories?: Record<string, number>;
  tree?: Record<string, TreeNode>;
  running?: RunningCard[];
  slots?: number;
  pageless?: Pageless[];
  endings?: Record<string, Ending>;
  items?: Record<string, ItemRecord>;
  fleet_page_code?: { stale?: boolean; since?: number; head?: string };
  /** task id -> the cadre that owns the run (runnerlib/cadres.py; OTHER: none) */
  cadres?: Record<string, string>;
  /** task id -> the other cadres the run is shown in (a study session, in the cadre that asked); costs stay the owner's */
  cadres_also?: Record<string, string[]>;
  /** cadre id -> what its runs spent in the last 7 days */
  cadre_week_usd?: Record<string, number>;
}

/** One entry of a cadre's navigation: a header tab, a batch or a pinned page. */
export interface NavLink {
  id?: string;
  label: string;
  href: string;
}

/** GET /api/nav?cadre=<id>: what the shell draws for one cadre (runnerlib/cadres.py nav). */
export interface Nav {
  cadre: { id: string; name: string };
  /** the header tabs, in order; Settings is always one */
  screens: NavLink[];
  /** the side column: batches (none until the board has them) and pinned pages */
  batches: NavLink[];
  pinned: NavLink[];
  /** the rail: every cadre, then Other */
  cadres: { id: string; name: string }[];
  /** what its Settings tab shows: its own setup, not its work */
  settings: CadreSettings;
  /** the agents its Agents tab lists (the record's `agents`) */
  agents?: CadreAgent[];
}

/** One of a cadre's agents, as its record lists it. */
export interface CadreAgent {
  id: string;
  name: string;
  /** the skill it works with */
  skill: string;
  /** what it does, in a sentence */
  does: string;
}

/** A cadre's own setup, read from its project record (runnerlib/cadres.py settings). */
export interface CadreSettings {
  /** the project record it is ('' for Other, which has none) */
  project: string;
  /** folders whose runs it gets */
  folders: string[];
  /** projects grouped under it, whose runs it gets too */
  members: { id: string; name: string }[];
  /** the tabs its record asks for; empty means the default */
  nav: string[];
}

/** One of a cadre's records (runnerlib/records.py): an HTML page it keeps. */
export interface CadreRecord {
  id: string;
  cadre: string;
  type: string;
  name: string;
  path: string;
  bytes: number;
  sha256: string;
  note: string;
  by: string;
  created_at: number;
  /** opens it as a review page: /open?file=<path> */
  href: string;
}

/** GET /api/records?cadre=<id>: a cadre's records, newest first. */
export interface CadreRecords {
  records: CadreRecord[];
}

/** One event on the blackboard, the store agents write to each other (runnerlib/blackboard.py). */
export interface BlackboardEvent {
  seq: number;
  id: string;
  ts: number;
  namespace: string;
  topic: string;
  key: string;
  kind: string;
  provenance: Record<string, unknown>;
  payload: Record<string, unknown>;
  correlation_id: string | null;
  visible_after: number | null;
}

/** GET /api/blackboard?limit=<n>: the newest events, newest first. */
export interface Blackboard {
  events: BlackboardEvent[];
}

/** One machine the app can switch to: its name and origin ('' = where the app was loaded from). */
export interface Backend {
  name: string;
  url: string;
}

/** GET /api/backends: this machine first, then the configured others. */
export interface Backends {
  backends: Backend[];
}

/** GET /fs: directories on the server's machine completing what was typed. */
export interface Dirs {
  dirs: string[];
}

/** GET /api/newwork */
export interface NewWorkInfo {
  home: string;
  library: LibraryEntry[];
}

/** One installed skill, agent, workflow or flow the New work picker offers. */
export interface LibraryEntry {
  /** kind:name, what the form posts as `run` */
  v: string;
  /** how it is invoked */
  i: string;
  k: string;
  d: string;
}

/** One installed skill, workflow, agent or flow (library.scan), as /api/library lists it. */
export interface InstalledEntry {
  kind: string;
  name: string;
  invoke: string;
  scope: string;
  description: string;
  broken: boolean;
}

/** GET /api/library: everything a launch can pick, and the project folders scanned. */
export interface Library {
  entries: InstalledEntry[];
  scanned: string[];
}

/** One way of cutting spend (costs._bucket): by node, by project or by task. */
export interface CostBucket {
  key: string;
  usd: number;
  runs: number;
  unpriced?: number;
  /** by task only: the task's project */
  project?: string;
}

/** One finished turn as the runner logged it (history.jsonl). */
export interface TurnRecord {
  story?: string | null;
  stage?: string | null;
  model?: string | null;
  seconds?: number | null;
  ended?: number | null;
  ok?: boolean | null;
  cost_usd?: number | null;
}

/** GET /api/costs (and /costs.json): costs.summarize over every finished turn. */
export interface CostSummary {
  total_usd: number;
  priced: number;
  unpriced: number;
  last_24h_usd: number;
  last_7d_usd: number;
  by_node: CostBucket[];
  by_project: CostBucket[];
  by_task: CostBucket[];
  /** the newest turns, newest first */
  recent: TurnRecord[];
}

/** One row of the runs screen (recent.rows): a task's run, or one turn. */
export interface RunRow {
  task: string;
  project: string;
  node: string;
  ended: number;
  seconds: number;
  cost: number | null;
  ok: boolean;
  turns: number;
  /** the task's newest page, enough to open and manage it */
  page: { path?: string; key?: string; title?: string } | null;
  open: boolean;
}

/** GET /api/runs?view=&sort=&project=&node=&q=: one view of every run. */
export interface Runs {
  /** at most `limit` rows */
  rows: RunRow[];
  /** how many rows the view has */
  total: number;
  limit: number;
  /** every project and node a filter can pick */
  projects: string[];
  nodes: string[];
}

/** GET /api/tree: every session that launched or was launched, by task. */
export interface TreePayload {
  nodes: Record<string, TreeNode>;
}

/** A page of a project that has ended (statusd.closed_pages). */
export interface ClosedPage {
  key: string;
  title?: string | null;
  task?: string | null;
  opened?: number | null;
}

/** A project's context store: where it is, its brief, its decision files. */
export interface ProjectContext {
  path: string;
  /** the brief's first 4000 characters, "" when there is none */
  brief: string;
  /** decision file names, newest first */
  decisions: string[];
}

/** GET /api/project/<id>: everything the project page draws. */
export interface ProjectPayload {
  project: Project;
  /** the project and its members, by id: what its running section is drawn from */
  mine: Record<string, Project>;
  group: { id: string; name: string } | null;
  members: Project[];
  /** its open conversations, rounds folded (conversations.collapse) */
  rows: Surface[];
  statuses: Record<string, SessionStatus>;
  doing: Record<string, string>;
  spent: Record<string, number>;
  returned: Record<string, number>;
  tree: Record<string, TreeNode>;
  /** answer batches per page artifact */
  histories: Record<string, number>;
  closed: ClosedPage[];
  /** work launched here with no page yet (statusd.starting_tasks) */
  starting: Pageless[];
  /** where launched work runs, "" when nowhere */
  where: string;
  /** what a task launched here is told */
  prompt: string;
  context: ProjectContext | null;
  /** what the launcher's skill picker offers (unfiltered library.scan) */
  library: InstalledEntry[];
  fleet_page_code: { stale?: boolean; since?: number; head?: string };
}

/** Who answers a page's feedback (surface.ownership). */
export interface PageOwner {
  state: string;
  task?: string;
  kind?: string;
  why?: string;
  error?: string;
}

/** GET /api/view/<key>: what the frame around one surface shows besides the surface. */
export interface ViewInfo {
  key: string;
  /** the page server's path to frame: /session/<key> */
  session: string;
  /** the page's title as the fleet knows it, '' when it does not */
  title: string;
  /** the dialogue's task when it is one (the study box needs it), else null */
  task: string | null;
  /** the cadre the page belongs to, for the way up to its home; '' when unknown */
  cadre?: string;
  /** that cadre's name, the up link's label */
  cadre_name?: string;
}

/** GET /api/page/<key>: one conversation and the repairs that apply to it. */
export interface PagePayload {
  key: string;
  /** the conversation: its newest round, with the rest as `earlier` */
  row: Surface;
  /** every project a page can be moved to */
  projects: string[];
  /** conversations that can replace it, same project first */
  candidates: { key: string; title: string }[];
  owner: PageOwner | null;
}

/** One card as Learn's Cards tab shows it (statusd.deck_payload). */
export interface DeckCard {
  id: string;
  front: string;
  /** its topic */
  source: string;
  kind: string;
  anchor: string;
  scope: string;
  /** when it comes due, '' unless kept */
  due_at: string;
}

/** A topic of the deck: the cards kept on it and how many are due. */
export interface DeckTopic {
  source: string;
  cards: number;
  due: number;
}

/** A study session Learn took from the board (runnerlib/learn.py). */
export interface StudySession {
  session: string;
  material: string;
  open: boolean;
  ready: boolean;
  since: number;
  /** why it was asked for: decision, skill, course */
  purposes: string[];
  /** the cadres that asked */
  askers: string[];
  /** its page, through /open */
  page: string;
}

/** GET /api/deck: what Learn's Cards tab and home draw. */
export interface Deck {
  due: DeckCard[];
  review: DeckCard[];
  proposed: DeckCard[];
  discarded: number;
  topics: DeckTopic[];
  /** folders a study can run in */
  dirs: string[];
  sessions: StudySession[];
  notice: string;
}

/** One row of Cadre's notification center (runnerlib/notifications.py): a review page that moved. */
export interface Notification {
  key: string;
  type: string;
  /** needs you: "Your turn", "Run timed out", "Run interrupted", "Run failed", "Agent replied"; quiet: "Working on it" */
  label: string;
  /** needs the driver: the only rows that count and chime (runnerlib/notifications.py classify) */
  actionable: boolean;
  /** a run that failed (timed out, interrupted or failed): a warning icon and its own chime */
  problem: boolean;
  /** ISO time: when a turn came back, when work started ("Working on it"), or the reply's own time */
  at: string;
  title: string;
  /** the page server's address for it, `/session/<key>` (the fleet opens it in its frame) */
  url: string;
}

/** GET /api/notifications: review pages that moved, one row per page, newest first. */
export interface Notifications {
  notifications: Notification[];
  /** the server's time (ISO), the clock rows' `at` is on; absent from an older server */
  now?: string;
}
