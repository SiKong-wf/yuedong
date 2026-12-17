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
