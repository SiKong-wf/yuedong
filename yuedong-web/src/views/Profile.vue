<!--
  页面：个人资料（Profile）。
  路由：/profile（需要登录，见 router.js）。
  依赖接口：uploadAvatar（上传头像）、updateMyProfile（修改昵称）、changePassword（修改密码）；
  成功后统一调用 auth.refreshMe() 同步顶栏与本地缓存。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">个人资料</h2>
        <div style="color: #64748b">维护头像、昵称与登录密码</div>
      </div>
    </div>

    <div class="profile-grid">
      <div class="page-card">
        <h3 class="card-title">头像</h3>
        <div class="avatar-row">
          <UserAvatar :avatar="auth.user?.avatar" :name="displayName" :size="96" />
          <div>
            <el-upload accept="image/*" :show-file-list="false" :http-request="handleUpload">
              <el-button type="success" :loading="uploading">上传头像</el-button>
            </el-upload>
            <div class="hint">支持 jpg、png 等图片格式，上传后立即生效</div>
          </div>
        </div>
      </div>

      <div class="page-card">
        <h3 class="card-title">昵称</h3>
        <el-form :model="nicknameForm" label-position="top" @submit.prevent>
          <el-form-item label="昵称">
            <el-input v-model="nicknameForm.nickname" maxlength="30" show-word-limit placeholder="请输入昵称" />
          </el-form-item>
          <el-button type="success" :loading="savingNickname" @click="saveNickname">保存昵称</el-button>
        </el-form>
      </div>

      <div class="page-card">
        <h3 class="card-title">修改密码</h3>
        <el-form :model="passwordForm" label-position="top" @submit.prevent>
          <el-form-item label="原密码">
            <el-input v-model="passwordForm.oldPassword" type="password" show-password placeholder="请输入原密码" />
          </el-form-item>
          <el-form-item label="新密码">
            <el-input v-model="passwordForm.newPassword" type="password" show-password maxlength="30" placeholder="6~30 个字符" />
          </el-form-item>
          <el-form-item label="确认新密码">
            <el-input v-model="passwordForm.confirmPassword" type="password" show-password maxlength="30" placeholder="请再次输入新密码" />
          </el-form-item>
          <el-button type="warning" :loading="savingPassword" @click="savePassword">修改密码</el-button>
        </el-form>
      </div>
    </div>
  </div>
</template>

<script setup>
// 资料页组件职责：上传头像、保存昵称、修改密码。
// 关键状态：uploading/savingNickname/savingPassword（各操作提交中）、
// nicknameForm（昵称表单）、passwordForm（密码表单）。
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { changePassword, updateMyProfile, uploadAvatar } from '../api'
import { useAuthStore } from '../store'
import UserAvatar from '../components/UserAvatar.vue'

const auth = useAuthStore()
const uploading = ref(false)
const savingNickname = ref(false)
const savingPassword = ref(false)

const displayName = computed(() => auth.user?.nickname || auth.user?.username || '')
const nicknameForm = reactive({ nickname: auth.user?.nickname || '' })
const passwordForm = reactive({ oldPassword: '', newPassword: '', confirmPassword: '' })

// 上传头像：拿到原始文件后走统一上传接口，成功后刷新当前用户信息
async function handleUpload(options) {
  uploading.value = true
  try {
    await uploadAvatar(options.file)
    await auth.refreshMe()
    nicknameForm.nickname = auth.user?.nickname || ''
    ElMessage.success('头像已更新')
  } finally {
    uploading.value = false
  }
}

// 保存昵称：成功后刷新用户信息，顶栏昵称同步更新
async function saveNickname() {
  const nickname = nicknameForm.nickname.trim()
  if (!nickname) {
    ElMessage.warning('请输入昵称')
    return
  }
  savingNickname.value = true
  try {
    await updateMyProfile({ nickname })
    await auth.refreshMe()
    ElMessage.success('昵称已更新')
  } finally {
    savingNickname.value = false
  }
}

// 修改密码：校验原密码、新密码长度与两次输入一致性，成功后清空表单
async function savePassword() {
  if (!passwordForm.oldPassword) {
    ElMessage.warning('请输入原密码')
    return
  }
  if (!passwordForm.newPassword || passwordForm.newPassword.length < 6 || passwordForm.newPassword.length > 30) {
    ElMessage.warning('新密码长度需在 6~30 之间')
    return
  }
  if (passwordForm.newPassword !== passwordForm.confirmPassword) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }
  savingPassword.value = true
  try {
    await changePassword({ oldPassword: passwordForm.oldPassword, newPassword: passwordForm.newPassword })
    ElMessage.success('密码修改成功')
    passwordForm.oldPassword = ''
    passwordForm.newPassword = ''
    passwordForm.confirmPassword = ''
  } finally {
    savingPassword.value = false
  }
}
</script>

<style scoped>
.profile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 18px;
}

.card-title {
  margin: 0 0 16px;
}

.avatar-row {
  display: flex;
  align-items: center;
  gap: 18px;
}

.hint {
  margin-top: 8px;
  color: #94a3b8;
  font-size: 12px;
}
</style>
