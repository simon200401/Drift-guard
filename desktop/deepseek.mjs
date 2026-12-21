// DeepSeek Harness desktop profile entry. No network; disabled chats stay in-process.
import { createHash, randomUUID } from 'node:crypto'
import { execFile } from 'node:child_process'
import { existsSync, writeFileSync, unlinkSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

export const name = 'drift-guard-personal'
const home = fileURLToPath(new URL('.', import.meta.url))
const marker = join(home, 'installed')
const commands = new Set(['DG 开启', 'DG 关闭', 'DG 状态', 'DG 复盘'])
const hash = text => createHash('sha256').update(text).digest('hex')
const enabled = sid => existsSync(join(home, 'enabled', hash(sid)))
const plain = msg => (msg?.content ?? []).filter(p => p.type === 'text').map(p => p.text).join('').trim()

function call(packet) {
  return new Promise(resolve => {
    const child = execFile(join(home,'runtime','DG-Desktop'), ['event','deepseek'], {
      cwd: home, timeout: 15000, maxBuffer: 256 * 1024,
    }, (error, stdout) => {
      if (error) return resolve(null)
      try { resolve(JSON.parse(stdout)) } catch { resolve(null) }
    })
    child.stdin.on('error', () => {})
    child.stdin.end(JSON.stringify(packet))
  })
}

export function apply(ctx) {
  const turns = new Map()
  const pending = new Map()
  let disposed = false
  const active = () => !disposed && existsSync(marker)
  if (!active()) return
  const flag = join(home, 'mounted-' + process.pid)
  try { writeFileSync(flag, '', {mode: 0o600}) } catch {}
  ctx.on('dispose', () => {
    disposed = true
    turns.clear()
    try { unlinkSync(flag) } catch {}
  })
  ctx.on('agent/pre-step', async ({agent,turn,messages,signal}, next) => {
    const result = await next()
    if (!active() || result.kind !== 'enter' || signal?.aborted) return result
    try {
      const sid = agent.id
      const users = messages.filter(m => m.source?.kind === 'user')
      if (!users.length) return result // tool step or system wake
      if (users.length !== 1 || turns.has(sid)) {
        // Multiple user prompts in one host turn cannot be safely paired.
        turns.delete(sid)
        return result
      }
      const prompt = plain(users[0])
      const control = commands.has(prompt) && users[0].content.every(p=>p.type==='text')
      if (!prompt || (!control && !enabled(sid))) return result
      if (!control && commands.has(prompt)) return result
      await pending.get(sid)
      if (!active() || signal?.aborted) return result
      const packet = {session_id:sid,turn_id:String(turn),hook_event_name:'UserPromptSubmit',prompt}
      const reply = await call(packet)
      if (!active() || signal?.aborted) return result
      if (!control && reply && enabled(sid)) turns.set(sid, {turn})
      const context = reply?.hookSpecificOutput?.additionalContext ||
        (control ? '未能确认本机守护状态。请在 Drift-Guard 启动器检查安装，不要猜测已开启。' : '')
      if (!context || (!control && !enabled(sid))) return result
      // A distinct source is required: never let this become user evidence.
      const extra = {id:randomUUID(),role:'user',source:{kind:'drift-guard'},
        content:[{type:'text',text:context}]}
      return {...result,messages:[...result.messages,extra]}
    } catch { return result }
  })
  ctx.on('session/event', (session,e) => {
    const sid = session.id
    const record = turns.get(sid)
    if (!record) return
    if (!active() || !enabled(sid) || e.type === 'turn/start') {
      turns.delete(sid)
      return
    }
    if (e.data?.turn !== record.turn) return
    if (e.type === 'assistant/message') {
      record.answer = e.data.interrupted ? '' : plain(e.data.message)
    }
    if (e.type !== 'turn/end') return
    turns.delete(sid)
    const done = e.data.reason?.kind === 'completed' && !!record.answer
    const job = call({session_id:sid,turn_id:String(record.turn),
      hook_event_name:done?'Stop':'Interrupt',stop_hook_active:false,
      last_assistant_message:done ? record.answer : ''}).catch(()=>null)
    pending.set(sid, job)
    job.finally(()=>{ if (pending.get(sid) === job) pending.delete(sid) })
  })
}
