// Run with npm test from yuedong-web.
const fs = require('node:fs')
const assert = require('node:assert/strict')
const test = require('node:test')
const vm = require('node:vm')

// Load only the page's script setup after imports. Stub lifecycle and I/O.
function page(name, firstDeclaration, mocks) {
  const file = fs.readFileSync(require('node:path').join(__dirname, '../src/views/', name + '.vue'),'utf8')
  const setup = file.split('<script setup>')[1].split('</script>')[0]
  const index = setup.indexOf(firstDeclaration)
  assert.ok(index >= 0)
  const context = vm.createContext({
    ref: value => ({value}), computed: getter => ({get value(){return getter()}}),
    reactive: value => value, onMounted: () => {}, onUnmounted:()=>{}, ElMessage: {success: () => {}}, ...mocks
  })
  vm.runInContext(setup.slice(index), context)
  return s => vm.runInContext(s, context)
}

test('changing price keeps existing description or omits the field', async () => {
  let body
  const run = page('AdminProducts','const products =', {
    updateProduct: async (_, payload) => { body=payload }, getAdminProducts: async () => ({list:[]}),
    getAdminProduct: async id => ({id,categoryId:1,price:500,status:1,name:'x',stock:3,detail:'kept'})
  })
  await run('openEdit({id:"10",categoryId:1,price:500,status:1,name:"x",stock:3})')
  await run('form.priceYuan=6; submit()')
  assert.equal(body.price,600)
  assert.ok(!Object.hasOwn(body,'detail') || body.detail==='kept' || body.detail==null)
})

test('record filter retains exact user ID', async () => {
  let query
  const run = page('AdminRecords','const records =', { getAdminRecords: async p=>{query=p;return {list:[]}} })
  await run('query.userId="1890123456789012345"; load()')
  assert.equal(String(query.userId),'1890123456789012345')
})

test('switching from A to B discards the older history response', async () => {
  const pending = {}
  const run = page('Assistant','const auth =', {
    useAuthStore: () => ({}), useRouter: () => ({}), nextTick: async()=>{},
    fetch: path => new Promise(resolve => { pending[path.split('/')[3]] = resolve }),
    ElMessage: {error: message=>{throw Error(message)}}
  })
  const reply = id=>({ok:true, json:async()=>({conversation:{id},messages:[{role:'user',content:id}]})})
  const a = run('openConversation("A")')
  const b = run('openConversation("B")')
  pending.B(reply('B')); await b
  pending.A(reply('A')); await a
  assert.equal(run('activeId.value'), 'B')
  assert.equal(run('messages.value[0].content'), 'B')
})

test('closing the old seckill dialog invalidates its in-flight poll', async () => {
  let finish
  const run = page('Mall','const router =', {
    useRouter: () => ({}), onUnmounted:()=>{}, getSeckillList:async()=>[],
    getSeckillOrderResult: () => new Promise(resolve=>{finish=resolve})
  })
  const first = run('seckillDialog.orderId="A"; seckillDialog.visible=true; pollResult("A",0)')
  run('closeSeckillDialog(); seckillDialog.orderId="B"; seckillDialog.visible=true; seckillDialog.state="QUEUING"')
  finish({status:"CREATED",order:{id:"A"}})
  await first
  assert.equal(run('seckillDialog.orderId'),'B')
  assert.equal(run('seckillDialog.order?.id'),undefined)
})

test('seckill reuses server-signed token on timeout retry and clears it after biz rejection', async () => {
  let tokenCalls = 0
  const submitted = []
  let failMode = 'timeout'
  const run = page('Mall', 'const router =', {
    useRouter: () => ({}), onUnmounted: () => {}, getSeckillList: async () => [],
    getSeckillOrderResult: async () => ({ status: 'CREATED', order: { id: '9001' } }),
    issueSeckillToken: async () => ({ requestId: `pt1.ts.nonce${++tokenCalls}.sig` }),
    submitSeckillOrder: async (_, payload) => {
      submitted.push(payload.requestId)
      if (failMode === 'timeout') throw new Error('network timeout')
      if (failMode === 'biz') {
        const err = new Error('商品已抢光')
        err.bizCode = 409
        throw err
      }
      return { orderId: '9001', status: 'QUEUING' }
    }
  })

  // 首次抢购网络超时：保留服务端令牌
  await assert.rejects(run('grabSeckill({id:"11", perUserLimit:1})'), /network timeout/)
  assert.equal(tokenCalls, 1)

  // 超时重试：复用同一枚服务端令牌，不再申请新令牌；收到明确 409 拒单后清理缓存令牌
  failMode = 'biz'
  await assert.rejects(run('grabSeckill({id:"11", perUserLimit:1})'), /商品已抢光/)
  assert.equal(tokenCalls, 1)
  assert.equal(submitted[0], submitted[1])

  // 再次发起新抢购：重新向服务端申请新令牌并成功提交
  failMode = 'ok'
  await run('grabSeckill({id:"11", perUserLimit:1})')
  assert.equal(tokenCalls, 2)
  assert.notEqual(submitted[1], submitted[2])
})
