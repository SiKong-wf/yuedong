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

    <div class="profile-layout">
      <aside class="profile-card">
        <span class="section-kicker">MEMBER PROFILE</span>
        <UserAvatar :avatar="auth.user?.avatar" :name="displayName" :size="112" />
        <h3>{{ displayName }}</h3>
        <p>@{{ auth.user?.username }}</p>
        <span class="profile-role">{{ auth.isAdmin ? '管理员' : '运动成员' }}</span>
        <el-upload accept="image/*" :show-file-list="false" :http-request="handleUpload">
          <el-button type="success" :loading="uploading">更换头像</el-button>
        </el-upload>
        <div class="hint">支持 jpg、png 等图片格式，上传后立即生效</div>
      </aside>

      <div class="profile-settings">
        <section class="page-card">
          <div class="page-section-head">
            <div>
              <span class="section-kicker">DISPLAY NAME</span>
              <h3>昵称</h3>
            </div>
            <span>展示在排行榜与个人动态中</span>
          </div>
          <el-form :model="nicknameForm" label-position="top" @submit.prevent>
            <el-form-item label="昵称">
              <el-input v-model="nicknameForm.nickname" maxlength="30" show-word-limit placeholder="请输入昵称" />
            </el-form-item>
            <el-button type="success" :loading="savingNickname" @click="saveNickname">保存昵称</el-button>
          </el-form>
        </section>

        <section class="page-card">
          <div class="page-section-head">
            <div>
              <span class="section-kicker">SECURITY</span>
              <h3>修改密码</h3>
            </div>
            <span>建议使用 6~30 位且不与其他平台重复</span>
          </div>
          <el-form :model="passwordForm" label-position="top" @submit.prevent>
            <el-form-item label="原密码">
              <el-input v-model="passwordForm.oldPassword" type="password" show-password placeholder="请输入原密码" />
            </el-form-item>
            <div class="password-grid">
              <el-form-item label="新密码">
                <el-input v-model="passwordForm.newPassword" type="password" show-password maxlength="30" placeholder="6~30 个字符" />
              </el-form-item>
              <el-form-item label="确认新密码">
                <el-input v-model="passwordForm.confirmPassword" type="password" show-password maxlength="30" placeholder="请再次输入新密码" />
              </el-form-item>
            </div>
            <el-button type="warning" :loading="savingPassword" @click="savePassword">修改密码</el-button>
          </el-form>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ElButton, ElForm, ElFormItem, ElInput, ElMessage, ElUpload } from 'element-plus'
// 资料页组件职责：上传头像、保存昵称、修改密码。
// 关键状态：uploading/savingNickname/savingPassword（各操作提交中）、
// nicknameForm（昵称表单）、passwordForm（密码表单）。
import { computed, reactive, ref } from 'vue'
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
.profile-layout {
  display: grid;
  grid-template-columns: minmax(280px, 0.72fr) minmax(0, 1.28fr);
  gap: 24px;
  align-items: start;
}
.profile-card {
  position: sticky;
  top: 112px;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 38px 28px 30px;
  overflow: hidden;
  background: var(--color-primary-deep);
  border-radius: var(--radius-lg);
  color: var(--color-on-dark);
  text-align: center;
}
.profile-card::after {
  content: "";
  position: absolute;
  right: -70px;
  bottom: -70px;
  width: 190px;
  height: 190px;
  border: 1px solid rgba(247, 244, 233, 0.08);
  border-radius: 50%;
  box-shadow: 0 0 0 28px rgba(247, 244, 233, 0.025), 0 0 0 56px rgba(247, 244, 233, 0.02);
  pointer-events: none;
}
.profile-card .section-kicker {
  margin-bottom: 28px;
  color: var(--color-accent);
}
.profile-card h3 {
  margin: 20px 0 4px;
  font-family: var(--font-serif);
  font-size: 28px;
  font-weight: 600;
  letter-spacing: -0.04em;
}
.profile-card p {
  margin: 0;
  color: var(--color-on-dark-muted);
  font-family: var(--font-display);
  font-size: 12px;
}
.profile-role {
  margin: 14px 0 26px;
  padding: 3px 10px;
  border: 1px solid rgba(247, 244, 233, 0.24);
  border-radius: 99px;
  color: var(--color-on-dark-muted);
  font-size: 10px;
}
.profile-card .el-button {
  position: relative;
  z-index: 1;
}
.hint {
  position: relative;
  z-index: 1;
  max-width: 270px;
  margin-top: 12px;
  color: var(--color-on-dark-muted);
  font-size: 11px;
  line-height: 1.7;
}
.profile-settings {
  display: grid;
  gap: 24px;
}
.password-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
@media (max-width: 900px) {
  .profile-layout {
    grid-template-columns: 1fr;
  }
  .profile-card {
    position: relative;
    top: 0;
  }
}
@media (max-width: 560px) {
  .password-grid {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
