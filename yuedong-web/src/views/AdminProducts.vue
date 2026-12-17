<!--
  页面：商品管理（AdminProducts）。
  路由：/admin/products（需要登录且角色为管理员，见 router.js）。
  依赖接口：getAdminProducts（商品分页）、getProductCategories（分类）、
  saveProduct（新增）、updateProduct（更新）、changeProductStatus（上下架）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">商品管理</h2>
        <div style="color: #64748b">管理运动商城商品和库存</div>
      </div>
      <el-button type="success" @click="openCreate">新增商品</el-button>
    </div>

    <div class="admin-kpi-grid">
      <article class="admin-kpi is-dark">
        <span class="admin-kpi-label">全部商品</span>
        <strong class="admin-kpi-value">{{ page.total }}<small>件</small></strong>
        <span class="admin-kpi-note">商城商品总量</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页上架</span>
        <strong class="admin-kpi-value">{{ productStats.listed }}<small>件</small></strong>
        <span class="admin-kpi-note">用户端可以购买</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页库存</span>
        <strong class="admin-kpi-value">{{ productStats.stock }}<small>件</small></strong>
        <span class="admin-kpi-note">当前分页库存合计</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页已售</span>
        <strong class="admin-kpi-value">{{ productStats.sold }}<small>件</small></strong>
        <span class="admin-kpi-note">当前分页销量合计</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">PRODUCT CATALOG</span>
          <h3>商品列表</h3>
        </div>
        <span>共 {{ page.total }} 件</span>
      </div>
      <el-table :data="products" empty-text="还没有商品">
        <el-table-column label="商品" min-width="280">
          <template #default="{ row }">
            <div class="admin-product">
              <el-image v-if="row.coverUrl" :src="row.coverUrl" fit="cover" class="admin-product-thumb">
                <template #error><span>装备</span></template>
              </el-image>
              <span v-else class="admin-product-thumb">装备</span>
              <div>
                <strong>{{ row.name }}</strong>
                <small>ID {{ row.id }}</small>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="categoryName" label="分类" width="120" />
        <el-table-column label="价格" width="120">
          <template #default="{ row }"><span class="money">¥{{ yuan(row.price) }}</span></template>
        </el-table-column>
        <el-table-column prop="stock" label="库存" width="90" />
        <el-table-column prop="sold" label="已售" width="90" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'info'" size="small">
              {{ row.status === 1 ? '上架' : '下架' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="270" fixed="right">
          <template #default="{ row }">
            <div class="action-group">
              <el-button text type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button text type="warning" @click="openAdjustStock(row)">调库存</el-button>
              <el-button text :type="row.status === 1 ? 'danger' : 'success'" @click="toggle(row)">
                {{ row.status === 1 ? '下架' : '上架' }}
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div class="table-pagination">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="page.total"
          @current-change="load"
        />
      </div>
    </section>

    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑商品' : '新增商品'" width="560px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="分类">
          <el-select v-model="form.categoryId" style="width: 100%">
            <el-option v-for="c in categories" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="商品名称">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="价格(元)">
          <el-input-number v-model="form.priceYuan" :min="0" :precision="2" style="width: 100%" />
        </el-form-item>
        <el-form-item v-if="!form.id" label="初始库存">
          <el-input-number v-model="form.stock" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="封面 URL">
          <el-input v-model="form.coverUrl" />
        </el-form-item>
        <el-form-item label="详情">
          <el-input v-model="form.detail" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="状态">
          <el-switch v-model="form.status" :active-value="1" :inactive-value="0" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="success" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import {
  ElButton, ElDialog, ElForm, ElFormItem, ElImage, ElInput,
  ElInputNumber, ElMessage, ElMessageBox, ElOption, ElPagination, ElSelect,
  ElSwitch, ElTable, ElTableColumn, ElTag
} from 'element-plus'
// 商品管理组件职责：分页维护商城商品，支持新增/编辑与上下架。
// 关键状态：products（当前页商品）、categories（分类字典）、page（分页参数）、
// form（商品表单，价格以元录入、提交时换算为分；id 为空表示新增）、saving（提交中）。
import { computed, onMounted, reactive, ref } from 'vue'
import {
  adjustProductStock,
  changeProductStatus,
  getAdminProduct,
  getAdminProducts,
  getProductCategories,
  saveProduct,
  updateProduct
} from '../api'

const products = ref([])
const categories = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })
const productStats = computed(() => ({
  listed: products.value.filter((product) => product.status === 1).length,
  stock: products.value.reduce((sum, product) => sum + (product.stock || 0), 0),
  sold: products.value.reduce((sum, product) => sum + (product.sold || 0), 0)
}))
const form = reactive({
  id: null,
  categoryId: null,
  name: '',
  priceYuan: 0,
  stock: 0,
  coverUrl: '',
  detail: '',
  status: 1
})

// 金额格式化：分转元
function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

// 重置表单为新增默认值，分类优先取字典第一项
function reset() {
  form.id = null
  form.categoryId = categories.value[0]?.id || null
  form.name = ''
  form.priceYuan = 0
  form.stock = 0
  form.coverUrl = ''
  form.detail = ''
  form.status = 1
}

// 打开新增弹窗
function openCreate() {
  editVersion++
  reset()
  dialogVisible.value = true
}

// 后台详情也支持已下架商品。未改动的详情不参与更新。
let editVersion = 0
async function openEdit(item) {
  const version = ++editVersion
  const row = await getAdminProduct(item.id)
  if (version !== editVersion) return
  form.id = row.id
  form.categoryId = row.categoryId
  form.name = row.name
  form.priceYuan = (row.price || 0) / 100
  form.stock = row.stock
  form.coverUrl = row.coverUrl
  form.detail = row.detail ?? ''
  form.originalDetail = form.detail
  form.status = row.status
  dialogVisible.value = true
}

// 分页加载商品列表
async function load() {
  const data = await getAdminProducts({ pageNo: page.pageNo, pageSize: page.pageSize })
  products.value = data?.list || []
  page.total = data?.total || 0
}

// 保存：元转分后组请求体，有 id 更新、无 id 新增
async function submit() {
  saving.value = true
  try {
    const payload = {
      categoryId: form.categoryId,
      name: form.name,
      price: Math.round(form.priceYuan * 100),
      stock: form.stock,
      coverUrl: form.coverUrl,
      detail: form.id && form.detail === form.originalDetail ? undefined : form.detail,
      status: form.status
    }
    if (form.id) {
      await updateProduct(form.id, payload)
    } else {
      await saveProduct(payload)
    }
    ElMessage.success('保存成功')
    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

// 按增量调整库存（正数补货、负数扣减），避免全量覆盖实时库存
async function openAdjustStock(row) {
  try {
    const { value } = await ElMessageBox.prompt(
      `当前库存：${row.stock}。请输入增减数量（正数补货，负数扣减，例如 10 或 -5）`,
      `调整库存 - ${row.name}`,
      {
        confirmButtonText: '确定',
        cancelButtonText: '取消',
        inputPattern: /^-?[1-9]\d*$/,
        inputErrorMessage: '请输入非 0 整数'
      }
    )
    await adjustProductStock(row.id, Number(value))
    ElMessage.success('库存已调整')
    await load()
  } catch {
    // 用户取消输入时忽略
  }
}

// 切换上下架：把当前状态取反（1 上架 <-> 0 下架）后提交，再刷新列表
async function toggle(row) {
  await changeProductStatus(row.id, row.status === 1 ? 0 : 1)
  ElMessage.success('状态已更新')
  await load()
}

onMounted(async () => {
  categories.value = await getProductCategories()
  await load()
})
</script>

<style scoped>
.admin-product {
  display: flex;
  align-items: center;
  gap: 12px;
}
.admin-product-thumb {
  display: grid;
  place-items: center;
  width: 52px;
  height: 52px;
  flex: none;
  overflow: hidden;
  background: var(--color-primary-soft);
  border-radius: var(--radius-sm);
  color: var(--color-primary);
  font-size: 10px;
}
.admin-product strong,
.admin-product small {
  display: block;
}
.admin-product strong {
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 14px;
  font-weight: 600;
}
.admin-product small {
  margin-top: 3px;
  color: var(--color-muted);
  font-family: var(--font-display);
  font-size: 10px;
}
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
</style>
