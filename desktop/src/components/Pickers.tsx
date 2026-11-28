// Composer pickers: the plus menu (attach, folder, Skills, MCP servers, report), the engine,
// permission (PockPock Agent, which also sets what OpenClaw may do in its steps) and model menus. Each opens above its button with a title
// and one line per option; arrow keys move, Escape closes and returns focus (ui.tsx Popover).
import { useEffect, useState, type ReactNode } from 'react'
import { Bot, ChevronDown, Cloud, Download, Flag, Folder, Image as ImageIcon, LoaderCircle, Paperclip, Plug, Plus, Puzzle, Shield, Sparkles } from 'lucide-react'
import type { Status } from '../lib/status'
import { ENGINE_LABEL } from '../lib/types'
import type { AgentPermission, Engine, Settings } from '../lib/types'
import { AGENT_PERMISSION } from '../lib/permissions'
import { AUTO_PLANNER, ONE_MODEL, plannerSetting } from '../lib/planning'
import { MenuItem, Popover } from './ui'

/** The optional uncensored model (electron/model-pull.cjs): a community Qwen 3.5 9B with its refusals removed. Chosen as
 * the step model, it does PockPock Agent's steps, OpenClaw's included. */
export const UNCENSORED_MODEL = 'huihui_ai/qwen3.5-abliterated:9b'

export type Menu = 'attach' | 'engine' | 'permission' | 'model' | null

function Toggle({ menu, id, label, className = 'pill', children, onToggle, disabled }: { menu: Menu; id: Exclude<Menu, null>; label: string; className?: string; children: ReactNode; onToggle: (id: Menu) => void; disabled?: boolean }) {
  return (
    <button type="button" className={className} aria-haspopup="menu" aria-expanded={menu === id} data-popover-toggle={menu === id ? 'open' : undefined} aria-label={label} disabled={disabled} onClick={() => onToggle(menu === id ? null : id)}>
      {children}
    </button>
  )
}

export function PlusMenu({ menu, onToggle, busy, counts, workspace, onAttach, onImage, onChooseFolder, onOpenPage }: {
  menu: Menu
  onToggle: (id: Menu) => void
  busy: boolean
  counts?: { skills?: number; mcp?: number }
  workspace?: string
  onAttach: () => void
  onImage: () => void
  onChooseFolder: () => void
  onOpenPage: (page: 'skills' | 'mcp' | 'maintenance') => void
}) {
  const close = (then: () => void) => () => { onToggle(null); then() }
  return (
    <div className="anchor">
      <Toggle menu={menu} id="attach" label="Attach and navigate" className="icon-button" onToggle={onToggle} disabled={busy}>
        {busy ? <LoaderCircle size={15} className="spin" /> : <Plus size={16} />}
      </Toggle>
      <Popover open={menu === 'attach'} onClose={() => onToggle(null)} label="Attach and navigate">
        <div className="popover__label">Attach</div>
        <MenuItem icon={<Paperclip size={14} />} title="Attach a file" detail="Text, PDF, Office files and spreadsheets" onSelect={close(onAttach)} />
        <MenuItem icon={<ImageIcon size={14} />} title="Add an image" detail="PNG and JPG; Chat and PockPock Agent" onSelect={close(onImage)} />
        <MenuItem icon={<Folder size={14} />} title={workspace ? 'Change folder' : 'Choose a folder'} detail="Let the agent work in it" onSelect={close(onChooseFolder)} />
        <div className="popover__label">Go to</div>
        <MenuItem icon={<Puzzle size={14} />} title="Skills" detail={counts?.skills !== undefined ? `${counts.skills} available` : 'Add or switch skills'} onSelect={close(() => onOpenPage('skills'))} />
        <MenuItem icon={<Plug size={14} />} title="MCP servers" detail={counts?.mcp !== undefined ? `${counts.mcp} connected` : 'Connect tool servers'} onSelect={close(() => onOpenPage('mcp'))} />
        <MenuItem icon={<Flag size={14} />} title="Report a problem" detail="Opens Maintenance" onSelect={close(() => onOpenPage('maintenance'))} />
      </Popover>
    </div>
  )
}

export function PermissionPicker({ menu, onToggle, engine, settings, patchSettings }: { menu: Menu; onToggle: (id: Menu) => void; engine: Engine; settings: Settings; patchSettings: (change: Partial<Settings>) => void }) {
  if (engine !== 'agent') return null
  const agentPermission = settings.agentPermission ?? 'auto-review'
  const risky = agentPermission === 'full-access'
  const title = AGENT_PERMISSION[agentPermission].title
  const folderName = settings.workspace?.split(/[\\/]/).filter(Boolean).at(-1)
  const choose = (change: Partial<Settings>) => { patchSettings(change); onToggle(null) }
  return (
    <div className="anchor">
      <Toggle menu={menu} id="permission" label={`Permission: ${title}`} className={`pill${risky ? ' pill--danger' : ''}`} onToggle={onToggle}>
        <Shield size={13} /> {title} <ChevronDown size={12} aria-hidden="true" />
      </Toggle>
      <Popover open={menu === 'permission'} onClose={() => onToggle(null)} className="popover--wide" label={`Permission for ${ENGINE_LABEL[engine]}`}>
        <div className="popover__label">Permission · {ENGINE_LABEL[engine]}</div>
        {(Object.keys(AGENT_PERMISSION) as AgentPermission[]).map((key) => (
          <MenuItem key={key} icon={<Shield size={14} />} title={AGENT_PERMISSION[key].title} badge={key === 'full-access' ? 'Use with care' : undefined} detail={AGENT_PERMISSION[key].detail} danger={key === 'full-access'} selected={agentPermission === key} onSelect={() => choose({ agentPermission: key })} />
        ))}
        <div className="popover__label">Task folder</div>
        <MenuItem icon={<Folder size={14} />} title={settings.workspace ? `Work in ${folderName}` : 'Work in the open folder'} detail={settings.workspace ? 'The agent reads and edits files here, and OpenClaw runs its commands here.' : 'Open a folder first.'} disabled={!settings.workspace}
          selected={Boolean(settings.workspace && settings.useWorkspaceForAgent !== false)} onSelect={() => choose({ useWorkspaceForAgent: true })} />
        <MenuItem icon={<Folder size={14} />} title="Use a new temporary folder" detail="Each task gets an empty folder." selected={!settings.workspace || settings.useWorkspaceForAgent === false} onSelect={() => choose({ useWorkspaceForAgent: false })} />
      </Popover>
    </div>
  )
}

export function ModelPicker({ menu, onToggle, engine, settings, status, patchSettings, label }: {
  menu: Menu
  onToggle: (id: Menu) => void
  engine: Engine
  settings: Settings
  status: Status
  patchSettings: (change: Partial<Settings>) => void
  label: string
}) {
  // Embedding models (nomic-embed-text, used for tool retrieval) cannot chat, so they are not offered.
  const local = (status.state?.models ?? []).filter((model) => model.enabled && !model.embedding)
  const cloudModels = status.state?.cloud_models ?? []
  const cloudNames = new Set(cloudModels.map((model) => model.name))
  const cloudTitle = (name: string) => name.slice(name.indexOf('/') + 1)
  const chatModelKnown = settings.chatModel && settings.chatModel !== 'auto' && (local.some((model) => model.name === settings.chatModel) || cloudNames.has(settings.chatModel))
  const size = (bytes: number) => (bytes ? `${(bytes / 1e9).toFixed(1)} GB` : '')
  const pick = (change: Partial<Settings>) => { patchSettings(change); onToggle(null) }
  // Downloading the uncensored model: progress text while it runs, or the error.
  const [pull, setPull] = useState<{ busy: boolean; detail: string; error: string }>({ busy: false, detail: '', error: '' })
  useEffect(() => window.pockpock?.models.onPullProgress((progress) => {
    setPull((current) => ({ ...current, detail: progress.fraction !== undefined ? `${Math.round(progress.fraction * 100)}% · ${progress.detail}` : progress.detail }))
  }), [])
  const pullUncensored = async () => {
    const desktop = window.pockpock
    if (!desktop || pull.busy) return
    setPull({ busy: true, detail: 'Starting the download…', error: '' })
    try {
      const name = await desktop.models.pullUncensored()
      await status.refreshState()
      setPull({ busy: false, detail: '', error: '' })
      pick({ chatModel: name })
    } catch (error) {
      setPull({ busy: false, detail: '', error: (error instanceof Error ? error.message : String(error)).replace(/^Error invoking remote method '[^']+': (Error: )?/, '') })
    }
  }
  const uncensoredReady = local.some((model) => model.name === UNCENSORED_MODEL)
  const planner = plannerSetting(settings)
  return (
    <div className="anchor">
      <Toggle menu={menu} id="model" label={`Model: ${label}`} className="pill pill--quiet" onToggle={onToggle}>
        <Sparkles size={13} /> <span className="pill__text">{label}</span> <ChevronDown size={12} aria-hidden="true" />
      </Toggle>
      <Popover open={menu === 'model'} onClose={() => onToggle(null)} align="right" className="popover--wide popover--scroll" label="Model">
        <>
          <div className="popover__label">Automatic</div>
          <MenuItem icon={<Sparkles size={14} />} title="Smart route" detail="Picks a local model for each request" selected={!chatModelKnown} onSelect={() => pick({ chatModel: 'auto' })} />
          {local.length > 0 && <div className="popover__label">Local · loads when used</div>}
          {local.map((model) => (
            <MenuItem key={model.name} icon={<Bot size={14} />} title={model.name} detail={[model.running ? 'Loaded' : 'Not loaded', size(model.size)].filter(Boolean).join(' · ')} selected={settings.chatModel === model.name} onSelect={() => pick({ chatModel: model.name })} />
          ))}
          {!local.length && <div className="popover__note">No local model is switched on. Switch one on in Workshop → Local models.</div>}
          {cloudModels.length > 0 && <div className="popover__label">Cloud · sends data to the provider</div>}
          {cloudModels.map((model) => (
            <MenuItem key={model.name} icon={<Cloud size={14} />} title={cloudTitle(model.name)} detail={model.provider_label} selected={settings.chatModel === model.name} onSelect={() => pick({ chatModel: model.name })} />
          ))}
          {engine === 'agent' && !uncensoredReady && <>
            <div className="popover__label">Uncensored · refusals removed</div>
            <MenuItem icon={pull.busy ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />} title={pull.busy ? 'Downloading Qwen 3.5 9B uncensored…' : 'Download Qwen 3.5 9B uncensored (6.6 GB)'}
              detail={pull.busy ? pull.detail : `A community build (${UNCENSORED_MODEL}) with its refusals removed: it does what you ask, including what the normal model declines. You are responsible for how you use it.`}
              disabled={pull.busy} onSelect={() => void pullUncensored()} />
            {pull.error && <div className="popover__note" role="alert">{pull.error}</div>}
          </>}
          {engine === 'agent' && <>
            <div className="popover__label">Planning · the model above does the steps</div>
            <MenuItem icon={<Sparkles size={14} />} title="Automatic" badge="Recommended" detail="The strongest model on this PC plans in checked steps; OpenClaw does the steps that need commands, the browser or apps" selected={planner === AUTO_PLANNER} onSelect={() => pick({ agentPlanner: AUTO_PLANNER })} />
            {cloudModels.map((model) => (
              <MenuItem key={`plan:${model.name}`} icon={<Cloud size={14} />} title={`Plan in steps with ${cloudTitle(model.name)}`} detail={`${model.provider_label} writes the plan; sends your request to it`} selected={planner === model.name} onSelect={() => pick({ agentPlanner: model.name })} />
            ))}
            {local.filter((model) => !/embed/i.test(model.name)).map((model) => (
              <MenuItem key={`plan:${model.name}`} icon={<Bot size={14} />} title={`Plan in steps with ${model.name}`} detail="Writes a checked step plan on this PC" selected={planner === model.name} onSelect={() => pick({ agentPlanner: model.name })} />
            ))}
            <MenuItem icon={<Sparkles size={14} />} title="One model plans and works" detail="The plan you can edit, then the model above does the whole task" selected={planner === ONE_MODEL} onSelect={() => pick({ agentPlanner: ONE_MODEL })} />
          </>}
        </>
      </Popover>
    </div>
  )
}
