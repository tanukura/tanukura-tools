import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  Boxes,
  FileCode2,
  GitBranch,
  GitCompare,
  Play,
  Plus,
  RefreshCw,
  Settings,
  Trash2,
  Workflow,
  X,
} from 'lucide-react'

type TriageClass = 'UP_TO_DATE' | 'NO_OP' | 'NEW_FEATURE' | 'BREAKING' | 'ERROR'

interface StewardSettings {
  enabled: boolean
  check_interval_s: number
  auto_fetch: boolean
  publish_bento_events: boolean
  triage_base_url: string
  triage_model: string
  triage_api_key_env: string
  default_agent_cmd: string
  open_draft_pr: boolean
}

interface TrackedStream {
  id: string
  name: string
  upstream_url: string
  upstream_remote: string
  upstream_branch: string
  upstream_local_path: string
  wrapper_local_path: string
  manifest_rel_path: string
  sync_state_rel_path: string
  public_surface_globs: string[]
  test_cmd: string
  agent_cmd: string
  pinned_sha: string
  latest_upstream_sha: string
  commits_behind: number
  classification: TriageClass
  enabled: boolean
  last_checked_at: string
}

interface DriftReport {
  id: string
  stream_id: string
  stream_name: string
  base_sha: string
  head_sha: string
  commits_behind: number
  commit_subjects: string[]
  changed_files: string[]
  surface_hits: string[]
  filtered_diff: string
  classification: TriageClass
  triage_mode: string
  affected_surfaces: string[]
  summary: string
  implementation_prompt: string
  created_at: string
}

interface SyncRun {
  id: string
  stream_id: string
  stream_name: string
  from_sha: string
  to_sha: string
  classification: TriageClass
  branch_name: string
  worktree_path: string
  status: string
  tests_passed: boolean | null
  steps: string[]
  logs: string
  created_at: string
}

interface BentoPeer {
  manifest: {
    app_id: string
    name: string
    base_url: string
    version: string
    provides: string[]
  }
  online: boolean
}

interface Overview {
  settings: StewardSettings
  streams: TrackedStream[]
  recent_reports: DriftReport[]
  recent_syncs: SyncRun[]
  bento_peers: BentoPeer[]
  counts: Record<string, number>
}

type NavTab = 'overview' | 'streams' | 'drift' | 'sync'

const EMPTY_STREAM: TrackedStream = {
  id: '',
  name: '',
  upstream_url: '',
  upstream_remote: 'origin',
  upstream_branch: 'main',
  upstream_local_path: '',
  wrapper_local_path: '',
  manifest_rel_path: 'WRAPPER_MANIFEST.md',
  sync_state_rel_path: '.upstream-sync.json',
  public_surface_globs: ['src/api/**', 'src/cli/**', 'schemas/**', '*.d.ts', 'pyproject.toml'],
  test_cmd: '',
  agent_cmd: '',
  pinned_sha: '',
  latest_upstream_sha: '',
  commits_behind: 0,
  classification: 'UP_TO_DATE',
  enabled: true,
  last_checked_at: '',
}

function classPill(cls: TriageClass) {
  const map: Record<TriageClass, string> = {
    UP_TO_DATE: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    NO_OP: 'bg-zinc-800 text-zinc-300 border-zinc-700',
    NEW_FEATURE: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
    BREAKING: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
    ERROR: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  }
  return (
    <span className={`inline-flex items-center px-2 py-0.5 text-xs font-mono font-medium rounded-full border ${map[cls]}`}>
      {cls}
    </span>
  )
}

export default function App() {
  const [tab, setTab] = useState<NavTab>('overview')
  const [overview, setOverview] = useState<Overview | null>(null)
  const [editing, setEditing] = useState<TrackedStream | null>(null)
  const [initialJson, setInitialJson] = useState('')
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [draftSettings, setDraftSettings] = useState<StewardSettings | null>(null)
  const [initialSettingsJson, setInitialSettingsJson] = useState('')
  const [confirmSettingsDiscard, setConfirmSettingsDiscard] = useState(false)
  const [busyId, setBusyId] = useState('')
  const [toast, setToast] = useState('')

  const flash = (msg: string) => {
    setToast(msg)
    setTimeout(() => setToast(''), 4000)
  }

  const refresh = useCallback(async () => {
    const res = await fetch('/api/overview')
    if (res.ok) setOverview(await res.json())
  }, [])

  useEffect(() => {
    refresh()
    const id = setInterval(refresh, 5000)
    return () => clearInterval(id)
  }, [refresh])

  const openModal = (s: TrackedStream) => {
    const copy = { ...s, public_surface_globs: [...s.public_surface_globs] }
    setEditing(copy)
    setInitialJson(JSON.stringify(copy))
    setConfirmDiscard(false)
  }

  const requestClose = () => {
    if (editing && JSON.stringify(editing) !== initialJson) {
      setConfirmDiscard(true)
    } else {
      setEditing(null)
    }
  }

  const saveModal = async () => {
    if (!editing) return
    const slug =
      editing.id.trim() ||
      `stream_${editing.name
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '_')
        .replace(/^_|_$/g, '')}_${Date.now().toString(36)}`
    await fetch('/api/streams', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...editing, id: slug }),
    })
    setEditing(null)
    setConfirmDiscard(false)
    await refresh()
  }

  const openSettings = () => {
    if (!overview) return
    const copy = { ...overview.settings }
    setDraftSettings(copy)
    setInitialSettingsJson(JSON.stringify(copy))
    setConfirmSettingsDiscard(false)
    setSettingsOpen(true)
  }

  const closeSettings = () => {
    if (draftSettings && JSON.stringify(draftSettings) !== initialSettingsJson) {
      setConfirmSettingsDiscard(true)
    } else {
      setSettingsOpen(false)
    }
  }

  const saveSettings = async () => {
    if (!draftSettings) return
    await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(draftSettings),
    })
    setSettingsOpen(false)
    setConfirmSettingsDiscard(false)
    await refresh()
    flash('Saved Stream Steward settings.')
  }

  const analyze = async (id: string) => {
    setBusyId(id)
    try {
      const r = await fetch(`/api/streams/${encodeURIComponent(id)}/analyze`, { method: 'POST' })
      const data = await r.json()
      await refresh()
      flash(`Stage 1+2 complete -> ${data.report?.classification} (${data.report?.triage_mode})`)
    } finally {
      setBusyId('')
    }
  }

  const scaffold = async (id: string) => {
    setBusyId(id)
    try {
      const r = await fetch(`/api/streams/${encodeURIComponent(id)}/scaffold-contract`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: false }),
      })
      const data = await r.json()
      await refresh()
      flash(
        data.created?.length
          ? `Scaffolded ${data.created.length} contract file(s) in wrapper repo.`
          : 'Contract files already exist in wrapper repo.',
      )
    } finally {
      setBusyId('')
    }
  }

  const runSync = async (id: string, dryRun: boolean) => {
    setBusyId(id)
    try {
      const r = await fetch(`/api/streams/${encodeURIComponent(id)}/plan-sync`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dry_run: dryRun }),
      })
      const data = await r.json()
      setTab('sync')
      await refresh()
      flash(`${dryRun ? 'Dry-run plan' : 'Isolated worktree sync'} -> ${data.status} (${data.branch_name})`)
    } finally {
      setBusyId('')
    }
  }

  const nav: { id: NavTab; label: string; icon: typeof Activity }[] = [
    { id: 'overview', label: 'Overview', icon: Activity },
    { id: 'streams', label: 'Tracked Streams', icon: GitBranch },
    { id: 'drift', label: 'Drift & Triage', icon: GitCompare },
    { id: 'sync', label: 'Worktree Sync', icon: Workflow },
  ]

  return (
    <div className="min-h-screen flex flex-col bg-zinc-950 text-zinc-100">
      <header className="sticky top-0 z-30 border-b border-zinc-800 bg-zinc-950/95 backdrop-blur-md">
        <div className="px-4 py-2.5 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <img src="/favicon.svg" alt="Tanukura hanko seal" className="w-8 h-8 shrink-0 drop-shadow-md" />
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-bold tracking-tight text-zinc-100">Stream Steward</h1>
                <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded bg-zinc-800 text-cyan-300">
                  Bento v0.0.1
                </span>
              </div>
              <div className="text-[11px] text-zinc-500">
                Agnostic 3-Stage Upstream Drift Analyzer &amp; Worktree Sync Pipeliner
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => openModal(EMPTY_STREAM)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-cyan-500 text-zinc-950 hover:bg-cyan-400 cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" /> Track Upstream
            </button>
            <button
              type="button"
              onClick={openSettings}
              className="p-1.5 rounded-lg border border-zinc-800 bg-zinc-900 text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800 cursor-pointer"
              title="Triage LLM & Agent CLI Settings"
            >
              <Settings className="w-4 h-4" />
            </button>
          </div>
        </div>

        <nav className="px-4 flex items-center gap-1 border-t border-zinc-900">
          {nav.map((item) => {
            const Icon = item.icon
            const active = tab === item.id
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`inline-flex items-center gap-2 px-3 py-2.5 text-xs font-medium border-b-2 transition-colors cursor-pointer ${
                  active ? 'border-cyan-400 text-cyan-200' : 'border-transparent text-zinc-400 hover:text-zinc-200'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {item.label}
              </button>
            )
          })}
        </nav>
      </header>

      <main className="flex-1 p-5 max-w-[1500px] w-full mx-auto space-y-5">
        {toast && (
          <div className="rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3 py-2 text-xs text-cyan-200">
            {toast}
          </div>
        )}

        {!overview ? (
          <div className="py-20 text-center text-sm text-zinc-500">Connecting to Stream Steward...</div>
        ) : (
          <>
            {tab === 'overview' && (
              <div className="space-y-5">
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4">
                    <div className="text-[11px] uppercase text-zinc-500">Tracked Streams</div>
                    <div className="text-2xl font-bold mt-1">{overview.counts.total ?? 0}</div>
                  </div>
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4">
                    <div className="text-[11px] uppercase text-zinc-500">Actionable Drift</div>
                    <div className="text-2xl font-bold text-amber-300 mt-1">{overview.counts.drifted ?? 0}</div>
                    <div className="text-[11px] text-zinc-500 mt-1">
                      {overview.counts.breaking ?? 0} breaking · {overview.counts.new_feature ?? 0} new feature
                    </div>
                  </div>
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4">
                    <div className="text-[11px] uppercase text-zinc-500">Up-to-Date / No-Op</div>
                    <div className="text-2xl font-bold text-emerald-300 mt-1">{overview.counts.clean ?? 0}</div>
                  </div>
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4">
                    <div className="text-[11px] uppercase text-zinc-500">Tanukura Bento Peers</div>
                    <div className="text-2xl font-bold text-cyan-300 mt-1">{overview.counts.peers ?? 0}</div>
                  </div>
                </div>

                {/* 3-Stage Pipeline Strip */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
                    <div className="font-mono text-[10px] text-emerald-400 uppercase">Stage 1 · Zero-Token</div>
                    <div className="font-semibold text-zinc-100 mt-1">Deterministic Fetch &amp; Surface Filter</div>
                    <p className="text-zinc-400 mt-1">
                      Compares against <code>.upstream-sync.json</code> and filters diffs strictly to{' '}
                      <code>public_surface_globs</code>. Exits with 0 tokens if only internal files changed.
                    </p>
                  </div>
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
                    <div className="font-mono text-[10px] text-cyan-400 uppercase">Stage 2 · Low-Token</div>
                    <div className="font-semibold text-zinc-100 mt-1">Semantic Triage vs WRAPPER_MANIFEST.md</div>
                    <p className="text-zinc-400 mt-1">
                      Classifies surface diffs into <code>NO_OP</code>, <code>NEW_FEATURE</code>, or{' '}
                      <code>BREAKING</code> using any OpenAI-compatible model (or deterministic fallback).
                    </p>
                  </div>
                  <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
                    <div className="font-mono text-[10px] text-violet-400 uppercase">Stage 3 · Isolated Worktree</div>
                    <div className="font-semibold text-zinc-100 mt-1">Agent Execution &amp; Parity Verification</div>
                    <p className="text-zinc-400 mt-1">
                      Creates a temporary <code>git worktree</code> on <code>sync/upstream-&lt;sha&gt;</code>, runs your
                      configured agent CLI + test command, updates state, and removes the worktree cleanly.
                    </p>
                  </div>
                </div>

                {/* Connected Tanukura Bento Suite Peers */}
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4 space-y-3">
                  <h2 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
                    <Boxes className="w-4 h-4 text-cyan-400" />
                    Connected Tanukura Bento Suite Peers
                  </h2>
                  {overview.bento_peers.length === 0 ? (
                    <p className="text-xs text-zinc-500">
                      No sibling Bento boxes registered yet. Start <code>model-mapper</code> or <code>pr-proctor</code>{' '}
                      with the Bento SDK to discover them automatically on localhost.
                    </p>
                  ) : (
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                      {overview.bento_peers.map((p) => (
                        <div
                          key={p.manifest.app_id}
                          className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-3 flex items-center justify-between"
                        >
                          <div>
                            <div className="text-xs font-semibold text-zinc-100">{p.manifest.name}</div>
                            <div className="text-[11px] font-mono text-zinc-500">{p.manifest.base_url}</div>
                          </div>
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                            {p.online ? 'online' : 'registered'}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {tab === 'streams' && (
              <div className="space-y-3">
                {overview.streams.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-zinc-800 bg-zinc-900/40 p-10 text-center text-sm text-zinc-500">
                    No upstreams tracked yet. Click <strong>Track Upstream</strong> to link any upstream repo to a
                    wrapper repository.
                  </div>
                ) : (
                  overview.streams.map((s) => (
                    <div
                      key={s.id}
                      className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4 flex flex-wrap items-center justify-between gap-4"
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-sm text-zinc-100">{s.name}</span>
                          {classPill(s.classification)}
                          <span className="text-xs font-mono text-zinc-400">
                            {s.commits_behind} commit{s.commits_behind === 1 ? '' : 's'} behind
                          </span>
                        </div>
                        <div className="text-[11px] font-mono text-zinc-400 truncate">
                          Upstream: {s.upstream_local_path} ({s.upstream_remote}/{s.upstream_branch})
                        </div>
                        {s.wrapper_local_path && (
                          <div className="text-[11px] font-mono text-zinc-500 truncate">
                            Wrapper: {s.wrapper_local_path}
                          </div>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {s.wrapper_local_path && (
                          <button
                            type="button"
                            disabled={busyId === s.id}
                            onClick={() => scaffold(s.id)}
                            title="Create starter .upstream-sync.json & WRAPPER_MANIFEST.md"
                            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs border border-zinc-700 bg-zinc-800 hover:bg-zinc-700 text-zinc-200 cursor-pointer"
                          >
                            <FileCode2 className="w-3.5 h-3.5" /> Init Contract
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={busyId === s.id}
                          onClick={() => analyze(s.id)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-cyan-500/20 text-cyan-200 border border-cyan-500/40 hover:bg-cyan-500/30 cursor-pointer"
                        >
                          <RefreshCw className={`w-3.5 h-3.5 ${busyId === s.id ? 'animate-spin' : ''}`} /> Triage Drift
                        </button>
                        <button
                          type="button"
                          disabled={busyId === s.id}
                          onClick={() => runSync(s.id, true)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs bg-zinc-800 text-zinc-200 border border-zinc-700 hover:bg-zinc-700 cursor-pointer"
                        >
                          Dry-Run Plan
                        </button>
                        <button
                          type="button"
                          disabled={busyId === s.id || !s.wrapper_local_path}
                          onClick={() => runSync(s.id, false)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs bg-violet-500/20 text-violet-200 border border-violet-500/40 hover:bg-violet-500/30 disabled:opacity-40 cursor-pointer"
                        >
                          <Play className="w-3.5 h-3.5" /> Run Worktree Sync
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await fetch(`/api/streams/${encodeURIComponent(s.id)}`, { method: 'DELETE' })
                            await refresh()
                          }}
                          className="p-1.5 rounded-lg text-zinc-400 hover:text-rose-400 hover:bg-zinc-800 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}

            {tab === 'drift' && (
              <div className="space-y-3">
                {overview.recent_reports.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-zinc-800 p-10 text-center text-sm text-zinc-500">
                    No triage reports yet. Run <strong>Triage Drift</strong> on any tracked stream.
                  </div>
                ) : (
                  overview.recent_reports.map((r) => (
                    <div key={r.id} className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4 space-y-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-zinc-100">{r.stream_name}</span>
                          {classPill(r.classification)}
                          <span className="text-[10px] font-mono text-zinc-500">via {r.triage_mode}</span>
                        </div>
                        <span className="font-mono text-zinc-500">
                          {r.base_sha.slice(0, 7)} → {r.head_sha.slice(0, 7)} ({r.commits_behind} commits)
                        </span>
                      </div>
                      <div className="text-zinc-200">{r.summary}</div>
                      {r.surface_hits.length > 0 && (
                        <div className="font-mono text-[11px] text-amber-300">
                          Public surfaces touched: {r.surface_hits.join(', ')}
                        </div>
                      )}
                      {r.filtered_diff && (
                        <pre className="rounded-lg bg-black/70 border border-zinc-800 p-3 font-mono text-[10px] text-zinc-300 max-h-56 overflow-y-auto whitespace-pre-wrap">
                          {r.filtered_diff}
                        </pre>
                      )}
                    </div>
                  ))
                )}
              </div>
            )}

            {tab === 'sync' && (
              <div className="space-y-3">
                {overview.recent_syncs.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-zinc-800 p-10 text-center text-sm text-zinc-500">
                    No sync pipeline runs yet. Click <strong>Dry-Run Plan</strong> or{' '}
                    <strong>Run Worktree Sync</strong> on a tracked stream.
                  </div>
                ) : (
                  overview.recent_syncs.map((run) => (
                    <div key={run.id} className="rounded-xl border border-zinc-800 bg-zinc-900/70 p-4 space-y-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-zinc-100">{run.stream_name}</span>
                          {classPill(run.classification)}
                          {run.branch_name && (
                            <span className="font-mono text-[11px] text-cyan-300">{run.branch_name}</span>
                          )}
                        </div>
                        <span className="font-mono text-zinc-300 uppercase">
                          {run.status}
                          {run.tests_passed !== null && (run.tests_passed ? ' · tests PASS' : ' · tests FAIL')}
                        </span>
                      </div>
                      <pre className="rounded-lg bg-black/70 border border-zinc-800 p-3 font-mono text-[11px] text-zinc-300 whitespace-pre-wrap max-h-64 overflow-y-auto">
                        {run.logs}
                      </pre>
                    </div>
                  ))
                )}
              </div>
            )}
          </>
        )}
      </main>

      {/* Track Stream Modal (Click-Outside + Unsaved-Changes Guard) */}
      {editing && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) requestClose()
          }}
        >
          <div
            className="relative w-full max-w-lg rounded-xl border border-zinc-800 bg-zinc-900 shadow-2xl overflow-hidden"
            onMouseDown={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-5 py-4 border-b border-zinc-800">
              <h3 className="text-sm font-semibold text-zinc-100">Track Upstream &amp; Wrapper Pair</h3>
              <button
                type="button"
                onClick={requestClose}
                className="p-1 rounded-lg text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs max-h-[80vh] overflow-y-auto">
              <div>
                <label className="block text-zinc-400 mb-1">Stream Name</label>
                <input
                  value={editing.name}
                  onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                  placeholder="e.g. Upstream Engine -> My Wrapper"
                  className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100"
                />
              </div>
              <div>
                <label className="block text-zinc-400 mb-1">Upstream Local Git Path</label>
                <input
                  value={editing.upstream_local_path}
                  onChange={(e) => setEditing({ ...editing, upstream_local_path: e.target.value })}
                  placeholder="Path to local untouched upstream git repo"
                  className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                />
              </div>
              <div>
                <label className="block text-zinc-400 mb-1">Wrapper Local Git Path</label>
                <input
                  value={editing.wrapper_local_path}
                  onChange={(e) => setEditing({ ...editing, wrapper_local_path: e.target.value })}
                  placeholder="Path to your wrapper git repo (for worktrees & WRAPPER_MANIFEST.md)"
                  className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                />
              </div>
              <div>
                <label className="block text-zinc-400 mb-1">Public Surface Globs (comma-separated)</label>
                <input
                  value={editing.public_surface_globs.join(', ')}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      public_surface_globs: e.target.value
                        .split(',')
                        .map((s) => s.trim())
                        .filter(Boolean),
                    })
                  }
                  className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-zinc-400 mb-1">Test Command (any stack)</label>
                  <input
                    value={editing.test_cmd}
                    onChange={(e) => setEditing({ ...editing, test_cmd: e.target.value })}
                    placeholder="uv run pytest / bun test / cargo test"
                    className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                  />
                </div>
                <div>
                  <label className="block text-zinc-400 mb-1">Agent CLI Override (optional)</label>
                  <input
                    value={editing.agent_cmd}
                    onChange={(e) => setEditing({ ...editing, agent_cmd: e.target.value })}
                    placeholder="my-agent --prompt {prompt_file}"
                    className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-3 border-t border-zinc-800">
                <button
                  type="button"
                  onClick={requestClose}
                  className="px-3 py-1.5 rounded-lg text-zinc-400 hover:bg-zinc-800 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={saveModal}
                  className="px-4 py-1.5 rounded-lg font-medium bg-cyan-500 text-zinc-950 hover:bg-cyan-400 cursor-pointer"
                >
                  Save Stream
                </button>
              </div>
            </div>

            {confirmDiscard && (
              <div className="absolute inset-0 flex items-center justify-center bg-black/75 p-4">
                <div className="w-full max-w-sm rounded-xl border border-amber-500/40 bg-zinc-900 p-4 space-y-3">
                  <div className="flex items-center gap-2 text-amber-300 font-semibold text-sm">
                    <AlertTriangle className="w-4 h-4" /> Unsaved changes
                  </div>
                  <p className="text-xs text-zinc-300">Save your changes before closing?</p>
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setConfirmDiscard(false)}
                      className="px-3 py-1.5 rounded text-xs text-zinc-300 hover:bg-zinc-800 cursor-pointer"
                    >
                      Keep editing
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setEditing(null)
                        setConfirmDiscard(false)
                      }}
                      className="px-3 py-1.5 rounded text-xs bg-rose-500/20 text-rose-300 cursor-pointer"
                    >
                      Discard
                    </button>
                    <button
                      type="button"
                      onClick={saveModal}
                      className="px-3 py-1.5 rounded text-xs font-medium bg-cyan-400 text-zinc-950 cursor-pointer"
                    >
                      Save &amp; Close
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Global Settings Modal (Model-Agnostic Triage & Agent CLI) */}
      {settingsOpen && draftSettings && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) closeSettings()
          }}
        >
          <div
            className="relative w-full max-w-lg rounded-xl border border-zinc-800 bg-zinc-900 shadow-2xl overflow-hidden"
            onMouseDown={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-5 py-4 border-b border-zinc-800">
              <h3 className="text-sm font-semibold text-zinc-100">Stream Steward Settings (Agnostic Pipeline)</h3>
              <button
                type="button"
                onClick={closeSettings}
                className="p-1 rounded-lg text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs">
              <div>
                <label className="block text-zinc-400 mb-1">Stage 2 OpenAI-Compatible Base URL (optional)</label>
                <input
                  value={draftSettings.triage_base_url}
                  onChange={(e) => setDraftSettings({ ...draftSettings, triage_base_url: e.target.value })}
                  placeholder="http://127.0.0.1:8888/v1 (blank = deterministic zero-token triage)"
                  className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-zinc-400 mb-1">Triage Model ID</label>
                  <input
                    value={draftSettings.triage_model}
                    onChange={(e) => setDraftSettings({ ...draftSettings, triage_model: e.target.value })}
                    placeholder="e.g. DeepSeek-V4.1-Flash"
                    className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                  />
                </div>
                <div>
                  <label className="block text-zinc-400 mb-1">API Key Env Var Name</label>
                  <input
                    value={draftSettings.triage_api_key_env}
                    onChange={(e) => setDraftSettings({ ...draftSettings, triage_api_key_env: e.target.value })}
                    placeholder="Optional (never raw key)"
                    className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                  />
                </div>
              </div>
              <div>
                <label className="block text-zinc-400 mb-1">
                  Stage 3 Default Agent CLI Command (<code>{'{prompt_file}'}</code>, <code>{'{worktree}'}</code>)
                </label>
                <input
                  value={draftSettings.default_agent_cmd}
                  onChange={(e) => setDraftSettings({ ...draftSettings, default_agent_cmd: e.target.value })}
                  placeholder="e.g. my-coding-agent --file {prompt_file}"
                  className="w-full rounded-lg bg-zinc-950 border border-zinc-800 px-3 py-1.5 text-zinc-100 font-mono"
                />
              </div>
              <div className="flex justify-end gap-2 pt-3 border-t border-zinc-800">
                <button
                  type="button"
                  onClick={closeSettings}
                  className="px-3 py-1.5 rounded-lg text-zinc-400 hover:bg-zinc-800 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={saveSettings}
                  className="px-4 py-1.5 rounded-lg font-medium bg-cyan-500 text-zinc-950 hover:bg-cyan-400 cursor-pointer"
                >
                  Save Settings
                </button>
              </div>
            </div>

            {confirmSettingsDiscard && (
              <div className="absolute inset-0 flex items-center justify-center bg-black/75 p-4">
                <div className="w-full max-w-sm rounded-xl border border-amber-500/40 bg-zinc-900 p-4 space-y-3">
                  <div className="flex items-center gap-2 text-amber-300 font-semibold text-sm">
                    <AlertTriangle className="w-4 h-4" /> Unsaved changes
                  </div>
                  <p className="text-xs text-zinc-300">Save your settings before closing?</p>
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setConfirmSettingsDiscard(false)}
                      className="px-3 py-1.5 rounded text-xs text-zinc-300 hover:bg-zinc-800 cursor-pointer"
                    >
                      Keep editing
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setSettingsOpen(false)
                        setConfirmSettingsDiscard(false)
                      }}
                      className="px-3 py-1.5 rounded text-xs bg-rose-500/20 text-rose-300 cursor-pointer"
                    >
                      Discard
                    </button>
                    <button
                      type="button"
                      onClick={saveSettings}
                      className="px-3 py-1.5 rounded text-xs font-medium bg-cyan-400 text-zinc-950 cursor-pointer"
                    >
                      Save &amp; Close
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
