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

    <div class="page-card">
      <el-table :data="products" empty-text="还没有商品">
        <el-table-column prop="name" label="商品" min-width="180" />
        <el-table-column prop="categoryName" label="分类" width="120" />
        <el-table-column label="价格" width="110">
          <template #default="{ row }">¥{{ yuan(row.price) }}</template>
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
        <el-table-column label="操作" width="160">
          <template #default="{ row }">
            <el-button text type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button text :type="row.status === 1 ? 'danger' : 'success'" @click="toggle(row)">
              {{ row.status === 1 ? '下架' : '上架' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <div style="display: flex; justify-content: flex-end; margin-top: 16px">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="page.total"
          @current-change="load"
        />
      </div>
    </div>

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
        <el-form-item label="副标题">
          <el-input v-model="form.subtitle" />
        </el-form-item>
        <el-form-item label="价格(元)">
          <el-input-number v-model="form.priceYuan" :min="0" :precision="2" style="width: 100%" />
        </el-form-item>
        <el-form-item label="库存">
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
// 商品管理组件职责：分页维护商城商品，支持新增/编辑与上下架。
// 关键状态：products（当前页商品）、categories（分类字典）、page（分页参数）、
// form（商品表单，价格以元录入、提交时换算为分；id 为空表示新增）、saving（提交中）。
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  changeProductStatus,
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
const form = reactive({
  id: null,
  categoryId: null,
  name: '',
  subtitle: '',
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
  form.subtitle = ''
  form.priceYuan = 0
  form.stock = 0
  form.coverUrl = ''
  form.detail = ''
  form.status = 1
}

// 打开新增弹窗
function openCreate() {
  reset()
  dialogVisible.value = true
}

// 打开编辑弹窗：把分价格换算为元填入表单，详情接口未返回故置空
function openEdit(row) {
  form.id = row.id
  form.categoryId = row.categoryId
  form.name = row.name
  form.subtitle = row.subtitle
  form.priceYuan = (row.price || 0) / 100
  form.stock = row.stock
  form.coverUrl = row.coverUrl
  form.detail = ''
  form.status = row.status
  dialogVisible.value = true
}

// 分页加载商品列表
async function load() {
  const data = await getAdminProducts({ pageNo: page.pageNo, pageSize: page.pageSize })
  products.value = data?.list || []
  page.total = data?.total || 0
}

// 保存：元转分后组请求体（封面色同时作为 images 首图），有 id 更新、无 id 新增
async function submit() {
  saving.value = true
  try {
    const payload = {
      categoryId: form.categoryId,
      name: form.name,
      subtitle: form.subtitle,
      price: Math.round(form.priceYuan * 100),
      stock: form.stock,
      coverUrl: form.coverUrl,
      images: form.coverUrl ? [form.coverUrl] : [],
      detail: form.detail,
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
