<!--
  页面：用户管理（AdminUsers）。
  路由：/admin/users（需要登录且角色为管理员，见 router.js）。
  依赖接口：getAdminUsers（用户分页）、updateUserStatus（启用/禁用）、updateUserRole（切换角色）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">用户管理</h2>
        <div style="color: #64748b">查询用户并管理账号状态与角色</div>
      </div>
    </div>

    <div class="admin-kpi-grid">
      <article class="admin-kpi is-dark">
        <span class="admin-kpi-label">全部用户</span>
        <strong class="admin-kpi-value">{{ page.total }}<small>人</small></strong>
        <span class="admin-kpi-note">当前筛选条件下的总量</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页启用</span>
        <strong class="admin-kpi-value">{{ userStats.enabled }}<small>人</small></strong>
        <span class="admin-kpi-note">账号可正常登录</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页管理员</span>
        <strong class="admin-kpi-value">{{ userStats.admins }}<small>人</small></strong>
        <span class="admin-kpi-note">拥有管理端权限</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页禁用</span>
        <strong class="admin-kpi-value">{{ userStats.disabled }}<small>人</small></strong>
        <span class="admin-kpi-note">账号当前不可用</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">MEMBER DIRECTORY</span>
          <h3>用户列表</h3>
        </div>
        <span>共 {{ page.total }} 人</span>
      </div>
      <div class="filter-panel">
        <el-input
          v-model="filters.keyword"
          clearable
          placeholder="搜索用户名/昵称"
          style="width: 240px"
          @keyup.enter="search"
        />
        <el-select v-model="filters.role" clearable placeholder="全部角色" style="width: 150px" @change="search">
          <el-option label="普通用户" value="USER" />
          <el-option label="管理员" value="ADMIN" />
        </el-select>
        <el-select v-model="filters.status" clearable placeholder="全部状态" style="width: 150px" @change="search">
          <el-option label="启用" :value="1" />
          <el-option label="禁用" :value="0" />
        </el-select>
        <el-button type="success" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>

      <el-table :data="users" empty-text="没有符合条件的用户">
        <el-table-column label="头像" width="80">
          <template #default="{ row }">
            <UserAvatar :avatar="row.avatar" :name="row.nickname || row.username" :size="36" />
          </template>
        </el-table-column>
        <el-table-column prop="username" label="用户名" min-width="120" />
        <el-table-column prop="nickname" label="昵称" min-width="120" />
        <el-table-column label="角色" width="110">
          <template #default="{ row }">
            <el-tag :type="row.role === 'ADMIN' ? 'warning' : 'info'" size="small">
              {{ row.role === 'ADMIN' ? '管理员' : '普通用户' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'danger'" size="small">
              {{ row.status === 1 ? '启用' : '禁用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="注册时间" min-width="170" />
        <el-table-column label="操作" width="250" fixed="right">
          <template #default="{ row }">
            <div class="action-group">
              <el-button text :type="row.status === 1 ? 'danger' : 'success'" :disabled="isSelf(row)" @click="toggleStatus(row)">
                {{ row.status === 1 ? '禁用' : '启用' }}
              </el-button>
              <el-button text type="primary" :disabled="isSelf(row)" @click="toggleRole(row)">
                {{ row.role === 'ADMIN' ? '设为普通用户' : '设为管理员' }}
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
  </div>
</template>

<script setup>
import {
  ElButton, ElInput, ElMessage, ElOption, ElPagination, ElSelect,
  ElTable, ElTableColumn, ElTag
} from 'element-plus'
// 用户管理组件职责：按关键字、角色、状态分页查询用户，并支持启用/禁用与角色切换。
// 关键状态：users（当前页用户）、filters（关键字/角色/状态）、page（分页参数）。
import { computed, onMounted, reactive, ref } from 'vue'
import { getAdminUsers, updateUserRole, updateUserStatus } from '../api'
import { useAuthStore } from '../store'
import UserAvatar from '../components/UserAvatar.vue'

const auth = useAuthStore()
const users = ref([])
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })
const filters = reactive({ keyword: '', role: null, status: null })
const userStats = computed(() => ({
  enabled: users.value.filter((user) => user.status === 1).length,
  disabled: users.value.filter((user) => user.status !== 1).length,
  admins: users.value.filter((user) => user.role === 'ADMIN').length
}))

// 判断目标行是否为当前登录用户：id 转字符串比较，避免大整数与类型差异
function isSelf(row) {
  return auth.user?.id != null && String(row.id) === String(auth.user.id)
}

// 分页加载用户；空关键字/角色/状态不传，由后端返回全部
async function load() {
  const data = await getAdminUsers({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    keyword: filters.keyword.trim() || undefined,
    role: filters.role || undefined,
    // 下拉清空后值可能为 ''，且 0（禁用）是有效值，需显式判断
    status: filters.status === 0 || filters.status === 1 ? filters.status : undefined
  })
  users.value = data?.list || []
  page.total = data?.total || 0
}

// 查询：回到第 1 页重新加载
function search() {
  page.pageNo = 1
  load()
}

// 重置筛选条件并重新加载
function reset() {
  filters.keyword = ''
  filters.role = null
  filters.status = null
  search()
}

// 启用/禁用：禁止操作自己
async function toggleStatus(row) {
  if (isSelf(row)) {
    ElMessage.warning('不能修改自己的账号状态')
    return
  }
  await updateUserStatus(row.id, row.status === 1 ? 0 : 1)
  ElMessage.success('状态已更新')
  await load()
}

// 切换角色：禁止操作自己，避免把当前管理员降级后失去管理权限
async function toggleRole(row) {
  if (isSelf(row)) {
    ElMessage.warning('不能修改自己的角色')
    return
  }
  await updateUserRole(row.id, row.role === 'ADMIN' ? 'USER' : 'ADMIN')
  ElMessage.success('角色已更新')
  await load()
}

onMounted(load)
</script>

<style scoped>
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
</style>
