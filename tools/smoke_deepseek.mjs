import {join} from 'node:path'
import {pathToFileURL} from 'node:url'
import assert from 'node:assert/strict'
const {apply}=await import(pathToFileURL(join(process.argv[2],'deepseek.mjs')))
const listeners={}
apply({on:(event,cb)=>listeners[event]=cb})
async function ask(turn,text,id='one',source='user'){
 const messages=[{role:'user',source:{kind:source},content:[{type:'text',text}]}]
 const out=await listeners['agent/pre-step']({agent:{id},turn,messages},async()=>({kind:'enter',messages}))
 assert.equal(out.messages[0].content[0].text,text)
 if (out.messages[1])assert.equal(out.messages[1].source.kind,'drift-guard')
 return out.messages[1]?.content[0].text || ''
}
function end(turn,text,reason='completed'){
 const emit=(type,data)=>listeners['session/event']({id:'one'},{type,data:{turn,...data}})
 emit('assistant/message',{message:{content:[{type:'text',text}]}})
 emit('turn/end',{reason:{kind:reason}})
}
assert.equal(await ask(1,'DG 开启','one','drift-guard'),'')
assert.equal(await ask(1,'普通对话'),'')
assert.match(await ask(2,'DG 开启'),/已为本对话开启/)
end(2,'已开启')
assert.equal(await ask(3,'四小时要写项目'),'')
end(3,'花四小时改首页')
assert.equal(await ask(4,'另一个对话','two'),'')
assert.match(await ask(4,'那我们先改首页？'),/Drift-Guard L2/)
end(4,'未完成','cancelled')
assert.match(await ask(5,'DG 状态'),/完成 1/)
assert.match(await ask(6,'DG 复盘'),/已领取提醒 1 轮/)
assert.match(await ask(7,'DG 关闭'),/已关闭/)
assert.equal(await ask(8,'未开启'),'')
listeners.dispose()
