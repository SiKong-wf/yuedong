<!--
  通用组件：用户头像（UserAvatar）。
  职责：有头像地址时显示图片，为空或图片加载失败时回退为昵称/用户名首字符，
  并根据名称稳定生成背景色，保证同一用户每次渲染颜色一致。
  被谁引用：MainLayout.vue 顶栏、Profile.vue 资料页、AdminUsers.vue 用户列表。
-->
<template>
  <el-avatar :size="size" :src="avatar || undefined" :style="{ background: color }" class="user-avatar">
    <span :style="textStyle">{{ initial }}</span>
  </el-avatar>
</template>

<script setup>
import { ElAvatar } from 'element-plus'
// 关键逻辑：首字符取名称第一个字符（大写），颜色由名称哈希到固定色板，
// el-avatar 在 src 为空或加载失败时会自动渲染默认插槽内容。
import { computed } from 'vue'

const props = defineProps({
  avatar: { type: String, default: '' },
  name: { type: String, default: '' },
  size: { type: Number, default: 36 }
})

// 回退显示的首字符：名称为空时用问号占位
const initial = computed(() => {
  const text = (props.name || '').trim()
  return text ? text.charAt(0).toUpperCase() : '?'
})

// 固定色板，按名称字符哈希取色，保证同名同色
const palette = ['#173c30', '#c6532f', '#526e5b', '#9a6a3b', '#3f6670', '#715846', '#64744b', '#a3473c']

const color = computed(() => {
  const text = props.name || ''
  let hash = 0
  for (let i = 0; i < text.length; i += 1) {
    hash = (hash * 31 + text.charCodeAt(i)) % 100000
  }
  return palette[hash % palette.length]
})

// 首字符字号随头像尺寸缩放
const textStyle = computed(() => ({ fontSize: `${Math.round(props.size * 0.42)}px` }))
</script>

<style scoped>
.user-avatar {
  color: #fff;
  font-weight: 700;
  flex-shrink: 0;
}
</style>
