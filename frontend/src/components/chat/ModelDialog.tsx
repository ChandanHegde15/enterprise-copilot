import { CheckCircle2, Cloud, Copy, Cpu, Eye, EyeOff, KeyRound, Quote, ShieldCheck, TriangleAlert, XCircle } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import type { Workspace } from '../../api/client'
import { listModels, warmUpOllama } from '../../lib/browserModel'
import { endpointFor } from '../../lib/askWithBrowserModel'
import { cn } from '../../lib/cn'
import {
  CLOUD_PROVIDERS,
  getModelSettings,
  modelSummary,
  providerById,
  saveModelSettings,
  useModelSettings,
  type ModelKind,
  type ModelSettings,
} from '../../lib/modelSettings'
import { Badge, Button, Dialog, Field } from '../ui'

type Check = { state: 'idle' } | { state: 'checking' } | { state: 'ok'; models: string[] } | { state: 'error'; message: string }

function Option({
  value,
  current,
  onSelect,
  icon,
  title,
  children,
  disabled = false,
}: {
  value: ModelKind
  current: ModelKind
  onSelect: (kind: ModelKind) => void
  icon: ReactNode
  title: string
  children: ReactNode
  disabled?: boolean
}) {
  const selected = value === current
  return (
    <label
      className={cn(
        'flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors',
        selected ? 'border-accent-500 bg-accent-50 ring-1 ring-accent-500' : 'border-slate-200 hover:bg-slate-50',
        disabled && 'cursor-not-allowed opacity-60 hover:bg-transparent',
      )}
    >
      <input
        type="radio"
        name="answer-model"
        value={value}
        checked={selected}
        disabled={disabled}
        onChange={() => onSelect(value)}
        className="mt-1 accent-accent-600"
      />
      <span className="mt-0.5 text-slate-500" aria-hidden>
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-slate-900">{title}</span>
        <span className="mt-0.5 block text-xs leading-relaxed text-slate-600">{children}</span>
      </span>
    </label>
  )
}

function CheckResult({ check, model }: { check: Check; model: string }) {
  if (check.state === 'ok') {
    const known = check.models.length === 0 || check.models.includes(model)
    return (
      <p role="status" className={cn('flex items-start gap-1.5 text-xs', known ? 'text-emerald-700' : 'text-amber-800')}>
        {known ? <CheckCircle2 className="mt-px size-3.5 shrink-0" /> : <TriangleAlert className="mt-px size-3.5 shrink-0" />}
        {known
          ? 'Connected. This browser can reach the model.'
          : `Connected, but "${model}" is not in its list (${check.models.slice(0, 5).join(', ') || 'none'}).`}
      </p>
    )
  }
  if (check.state === 'error') {
    return (
      <p role="alert" className="flex items-start gap-1.5 text-xs text-red-700">
        <XCircle className="mt-px size-3.5 shrink-0" />
        {check.message}
      </p>
    )
  }
  return null
}

function CopyLine({ text }: { text: string }) {
  return (
    <span className="mt-1 flex items-center gap-1 rounded bg-slate-100 py-1 pr-1 pl-2 font-mono text-[11px] text-slate-800">
      <span className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap">{text}</span>
      <button
        type="button"
        className="rounded p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-800"
        aria-label="Copy command"
        onClick={() => {
          void navigator.clipboard?.writeText(text).then(() => toast.success('Copied'))
        }}
      >
        <Copy className="size-3" />
      </button>
    </span>
  )
}

function LocalSetup({ draft, update }: { draft: ModelSettings; update: (patch: Partial<ModelSettings>) => void }) {
  const origin = typeof window === 'undefined' ? '' : window.location.origin
  const isLocalSite = /^https?:\/\/(127\.0\.0\.1|localhost)(:|$)/.test(origin)
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Server address" value={draft.localUrl} onChange={(e) => update({ localUrl: e.target.value })} placeholder="http://127.0.0.1:11434" spellCheck={false} />
        <Field label="Model" value={draft.localModel} onChange={(e) => update({ localModel: e.target.value })} placeholder="qwen3:4b" spellCheck={false} />
      </div>
      <details className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700" open={!isLocalSite}>
        <summary className="cursor-pointer font-medium text-slate-800">How to set up a local model (Ollama, free)</summary>
        <ol className="mt-2 list-decimal space-y-2 pl-4 leading-relaxed">
          <li>
            Install Ollama from <a className="text-accent-700 underline" href="https://ollama.com/download" target="_blank" rel="noreferrer">ollama.com/download</a>, then download a model:
            <CopyLine text={`ollama pull ${draft.localModel || 'qwen3:4b'}`} />
          </li>
          {!isLocalSite && (
            <li>
              Allow this site to call it (Ollama only accepts pages on your own computer by default). Quit Ollama, then start it with:
              <CopyLine text={`OLLAMA_ORIGINS=${origin} OLLAMA_KEEP_ALIVE=1h ollama serve`} />
              <span className="mt-1 block text-slate-500">
                Windows (PowerShell): <code>$env:OLLAMA_ORIGINS="{origin}"; $env:OLLAMA_KEEP_ALIVE="1h"; ollama serve</code>
              </span>
            </li>
          )}
          <li>Click “Test connection”. If the browser asks to allow access to devices on your network, allow it.</li>
        </ol>
      </details>
    </div>
  )
}

function CloudSetup({ draft, update }: { draft: ModelSettings; update: (patch: Partial<ModelSettings>) => void }) {
  const [showKey, setShowKey] = useState(false)
  const providerId = useId()
  const provider = providerById(draft.provider)
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label htmlFor={providerId} className="block text-sm font-medium text-slate-800">
            Provider
          </label>
          <select
            id={providerId}
            value={draft.provider}
            onChange={(e) => update({ provider: e.target.value, cloudModel: providerById(e.target.value).defaultModel })}
            className="h-9 w-full rounded-md border border-slate-300 bg-white px-2.5 text-sm text-slate-900 shadow-sm"
          >
            {CLOUD_PROVIDERS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </div>
        <Field label="Model" value={draft.cloudModel} onChange={(e) => update({ cloudModel: e.target.value })} spellCheck={false} />
      </div>
      <div className="relative">
        <Field
          label="API key"
          type={showKey ? 'text' : 'password'}
          value={draft.apiKey}
          onChange={(e) => update({ apiKey: e.target.value })}
          autoComplete="off"
          spellCheck={false}
          placeholder="Paste your key"
          hint={
            <>
              Get one at{' '}
              <a className="text-accent-700 underline" href={provider.keyUrl} target="_blank" rel="noreferrer">
                {new URL(provider.keyUrl).host}
              </a>
              .
            </>
          }
        />
        <button
          type="button"
          onClick={() => setShowKey((v) => !v)}
          className="absolute top-7 right-1.5 rounded p-1 text-slate-500 hover:bg-slate-100"
          aria-label={showKey ? 'Hide key' : 'Show key'}
        >
          {showKey ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
        </button>
      </div>
      <label className="flex items-center gap-2 text-sm text-slate-700">
        <input type="checkbox" checked={draft.rememberKey} onChange={(e) => update({ rememberKey: e.target.checked })} className="accent-accent-600" />
        Remember the key on this device
      </label>
      <p className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900">
        <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
        <span>
          For each question, the passages found in this workspace are sent from your browser to {provider.label}, under that provider's terms. Your key stays in this browser
          {draft.rememberKey ? ' (saved on this device until you forget it)' : ' (forgotten when you close the tab or sign out)'} and is never sent to the Enterprise Copilot server.
        </span>
      </p>
    </div>
  )
}

/** "Answer model": no model, the visitor's local model, or their own API key. */
export function ModelDialog({
  open,
  onOpenChange,
  workspace,
  isOwner,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspace: Workspace
  isOwner: boolean
}) {
  const [draft, setDraft] = useState<ModelSettings>(getModelSettings)
  const [check, setCheck] = useState<Check>({ state: 'idle' })
  const [openedFor, setOpenedFor] = useState(false)
  // Start from the saved settings each time the dialog opens.
  if (open !== openedFor) {
    setOpenedFor(open)
    if (open) {
      setDraft(getModelSettings())
      setCheck({ state: 'idle' })
    }
  }
  const update = (patch: Partial<ModelSettings>) => {
    setDraft((d) => ({ ...d, ...patch }))
    setCheck({ state: 'idle' })
  }
  const cloudAllowed = workspace.allow_cloud_models ?? false

  const test = async () => {
    setCheck({ state: 'checking' })
    try {
      const endpoint = endpointFor(draft)
      const models = await listModels(endpoint)
      setCheck({ state: 'ok', models })
    } catch (error) {
      const message = error instanceof Error ? error.message : 'The model server could not be reached.'
      setCheck({
        state: 'error',
        message:
          draft.kind === 'local'
            ? `${message} Is Ollama running, and started with OLLAMA_ORIGINS for this site?`
            : message,
      })
    }
  }

  const incomplete =
    (draft.kind === 'local' && (!draft.localUrl.trim() || !draft.localModel.trim())) ||
    (draft.kind === 'cloud' && (!draft.apiKey.trim() || !draft.cloudModel.trim() || !cloudAllowed))

  const save = () => {
    saveModelSettings(draft)
    // Load the local model now, so the first question does not wait for it.
    if (draft.kind === 'local') warmUpOllama(draft.localUrl, draft.localModel)
    toast.success(`Answers: ${modelSummary(draft)}`)
    onOpenChange(false)
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      wide
      title="Answer model"
      description="The server always searches your documents and checks every citation. Choose what writes the answer."
    >
      <div className="space-y-3" role="radiogroup" aria-label="Answer model">
        <Option value="none" current={draft.kind} onSelect={(kind) => update({ kind })} icon={<Quote className="size-4" />} title="No model (quoted passages)">
          The best matching sentences are quoted from your documents. Nothing leaves the server. Works everywhere.
        </Option>
        <Option value="local" current={draft.kind} onSelect={(kind) => update({ kind })} icon={<Cpu className="size-4" />} title="My local model">
          A model running on this computer (Ollama), called by this browser. Passages stay on your machine. Free.
        </Option>
        <Option
          value="cloud"
          current={draft.kind}
          onSelect={(kind) => update({ kind })}
          icon={<Cloud className="size-4" />}
          title="My API key"
          disabled={!cloudAllowed && draft.kind !== 'cloud'}
        >
          {cloudAllowed ? (
            'A cloud model with your own key (OpenAI, Groq, Gemini, Mistral…), called by this browser.'
          ) : isOwner ? (
            <>
              Off for this workspace. You can allow it on the{' '}
              <Link to={`/w/${workspace.id}/members`} className="text-accent-700 underline" onClick={() => onOpenChange(false)}>
                Members page
              </Link>
              .
            </>
          ) : (
            'The workspace owner has not allowed cloud models here, because passages would leave for the provider.'
          )}
        </Option>
      </div>

      {draft.kind === 'local' && (
        <section className="mt-4">
          <LocalSetup draft={draft} update={update} />
        </section>
      )}
      {draft.kind === 'cloud' && cloudAllowed && (
        <section className="mt-4">
          <CloudSetup draft={draft} update={update} />
        </section>
      )}

      <p className="mt-4 flex items-start gap-2 text-xs leading-relaxed text-slate-500">
        <ShieldCheck className="mt-px size-3.5 shrink-0 text-emerald-700" aria-hidden />
        Whatever the model writes, only claims whose quotes are found in your passages are kept. If the model fails, you get quoted passages instead.
      </p>

      <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
        {draft.kind !== 'none' && (
          <div className="mr-auto flex items-center gap-2">
            <Button size="sm" onClick={() => void test()} loading={check.state === 'checking'} disabled={incomplete}>
              Test connection
            </Button>
            {draft.kind === 'cloud' && draft.apiKey && (
              <Button size="sm" variant="ghost" icon={<KeyRound className="size-3.5" />} onClick={() => update({ apiKey: '', rememberKey: false })}>
                Forget key
              </Button>
            )}
          </div>
        )}
        <Button onClick={() => onOpenChange(false)}>Cancel</Button>
        <Button variant="primary" onClick={save} disabled={incomplete}>
          Save
        </Button>
      </div>
      <div className="mt-2">
        <CheckResult check={check} model={draft.kind === 'local' ? draft.localModel : draft.cloudModel} />
      </div>
    </Dialog>
  )
}

/** The chat header button: the current choice, opening the dialog. */
export function ModelBadge({ workspace, isOwner }: { workspace: Workspace; isOwner: boolean }) {
  const settings = useModelSettings()
  const [open, setOpen] = useState(false)
  const blocked = settings.kind === 'cloud' && !workspace.allow_cloud_models
  const Icon = settings.kind === 'local' ? Cpu : settings.kind === 'cloud' ? Cloud : Quote
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex max-w-[16rem] items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 shadow-sm hover:bg-slate-50"
        aria-label={`Answer model: ${modelSummary(settings)}. Change`}
        data-testid="model-badge"
      >
        <Icon className="size-3.5 shrink-0 text-slate-500" aria-hidden />
        <span className="truncate">{modelSummary(settings)}</span>
        {blocked && (
          <Badge tone="warning">
            not allowed here
          </Badge>
        )}
      </button>
      <ModelDialog open={open} onOpenChange={setOpen} workspace={workspace} isOwner={isOwner} />
    </>
  )
}
