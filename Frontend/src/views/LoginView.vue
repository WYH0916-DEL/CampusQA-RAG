<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { ApiError } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { createUuid } from '@/utils/uuid'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const form = reactive({ username: '', password: '' })
const errors = reactive({ username: '', password: '' })
const submitError = ref('')
const submitting = ref(false)
const showPassword = ref(false)
const usernameInput = ref<HTMLInputElement | null>(null)
const passwordInput = ref<HTMLInputElement | null>(null)
const retrySeconds = ref(0)
let cooldownTimer: ReturnType<typeof setInterval> | undefined
let retryAttempt: { username: string; id: string } | undefined

const expiredNotice = computed(() => route.query.expired === '1')
const previewNote = computed(() => (auth.isPreview ? '已进入预览会话' : ''))

function consumeNext(): string | null {
  const raw = route.query.next
  const value = Array.isArray(raw) ? raw[0] : raw
  if (
    typeof value !== 'string' ||
    !value.startsWith('/') ||
    value.startsWith('//') ||
    value.includes('\\')
  )
    return null
  const target = router.resolve(value)
  if (!target.meta.requiresAuth || (target.meta.role === 'admin' && !auth.isAdmin)) return null
  return target.fullPath
}

function validate(): boolean {
  errors.username = form.username.trim() ? '' : '请输入账号'
  errors.password = form.password ? '' : '请输入密码'
  return !errors.username && !errors.password
}

async function submit(): Promise<void> {
  if (submitting.value || retrySeconds.value > 0) return
  submitError.value = ''
  if (!validate()) {
    await nextTick()
    const firstInvalid = errors.username ? usernameInput : passwordInput
    firstInvalid.value?.focus()
    return
  }
  const username = form.username.trim()
  const attemptId = retryAttempt?.username === username ? retryAttempt.id : createUuid()
  const expiredUserId = auth.expiredUserId
  retryAttempt = undefined
  submitting.value = true
  try {
    const account = await auth.login(username, form.password, attemptId)
    const next = expiredUserId && expiredUserId !== account.id ? null : consumeNext()
    await router.replace(next || auth.homePath)
  } catch (error) {
    form.password = ''
    if (error instanceof ApiError) {
      if (attemptId && (error.code === 'NETWORK_ERROR' || [502, 503, 504].includes(error.status))) {
        retryAttempt = { username, id: attemptId }
      }
      if (error.status === 429 && error.retryAfterSeconds) {
        const retryAt = Date.now() + error.retryAfterSeconds * 1000
        const updateCooldown = () => {
          retrySeconds.value = Math.max(0, Math.ceil((retryAt - Date.now()) / 1000))
          if (retrySeconds.value === 0) clearInterval(cooldownTimer)
        }
        updateCooldown()
        cooldownTimer = setInterval(updateCooldown, 1000)
      } else if (error.code === 'INVALID_CREDENTIALS') {
        submitError.value = '账号或密码有误，请重新输入。'
      } else {
        const suffix = error.requestId ? `（requestId: ${error.requestId}）` : ''
        submitError.value = `${error.message}${suffix}`
      }
    } else if (error instanceof Error) {
      submitError.value = error.message
    } else {
      submitError.value = '登录失败，请稍后重试。'
    }
    await nextTick()
    passwordInput.value?.focus()
  } finally {
    submitting.value = false
  }
}

onBeforeUnmount(() => clearInterval(cooldownTimer))

async function enterPreview(role: 'user' | 'admin'): Promise<void> {
  if (!auth.previewEnabled) return
  auth.enterPreview(role)
  await router.replace(role === 'admin' ? '/admin/docs' : '/chat')
}
</script>

<template>
  <div class="login-page">
    <a class="login-skip" href="#login-main">跳到登录表单</a>

    <header class="login-nav">
      <BrandMark />
    </header>

    <main id="login-main" class="login-shell" tabindex="-1">
      <section class="login-intro" aria-label="CampusQA 简介">
        <h1>校园里的事，<br />一起查个明白<span>。</span></h1>
        <p class="login-lede">从选课到毕业，随时提问，也可以顺着引用读原文。</p>
        <img class="campus-scene" src="@/assets/campus.webp" alt="" width="1500" height="680" />
      </section>

      <section class="login-card" aria-label="登录">
        <div class="login-card__head">
          <h2>欢迎回来</h2>
          <p>用分配给你的账号登录 CampusQA。</p>
        </div>

        <div v-if="expiredNotice" class="notice notice--warn" role="status">
          <AppIcon name="clock" :size="16" />
          登录状态已失效，请重新登录。
        </div>
        <div v-if="retrySeconds" class="notice notice--warn" role="status">
          <AppIcon name="clock" :size="16" />
          <span>{{ retrySeconds }} 秒后可重试登录。</span>
        </div>
        <div v-else-if="submitError" class="notice notice--danger" role="alert">
          <AppIcon name="alert-circle" :size="16" />
          <span>{{ submitError }}</span>
        </div>

        <form class="login-form" novalidate @submit.prevent="submit">
          <label class="field" for="login-username">
            <span class="field-label">账号</span>
            <span class="login-input">
              <AppIcon name="user" :size="17" class="login-input__icon" />
              <input
                id="login-username"
                ref="usernameInput"
                v-model="form.username"
                class="input"
                :class="{ 'is-invalid': errors.username }"
                type="text"
                name="username"
                autocomplete="username"
                placeholder="请输入账号"
                :aria-invalid="Boolean(errors.username)"
                aria-describedby="login-username-error"
                @blur="errors.username = form.username.trim() ? '' : '请输入账号'"
              />
            </span>
            <span v-if="errors.username" id="login-username-error" class="field-error">{{
              errors.username
            }}</span>
          </label>

          <label class="field" for="login-password">
            <span class="field-label">
              密码
              <span v-if="expiredNotice" class="field-optional">请重新输入</span>
            </span>
            <span class="login-input">
              <AppIcon name="lock" :size="17" class="login-input__icon" />
              <input
                id="login-password"
                ref="passwordInput"
                v-model="form.password"
                class="input"
                :class="{ 'is-invalid': errors.password }"
                :type="showPassword ? 'text' : 'password'"
                name="password"
                autocomplete="current-password"
                placeholder="请输入密码"
                :aria-invalid="Boolean(errors.password)"
                aria-describedby="login-password-error"
                @blur="errors.password = form.password ? '' : '请输入密码'"
              />
              <button
                type="button"
                class="password-toggle"
                :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                :aria-pressed="showPassword"
                @click="showPassword = !showPassword"
              >
                <AppIcon :name="showPassword ? 'eye-off' : 'eye'" :size="17" />
              </button>
            </span>
            <span v-if="errors.password" id="login-password-error" class="field-error">{{
              errors.password
            }}</span>
          </label>

          <button
            type="submit"
            class="btn btn-primary login-submit"
            :disabled="submitting || retrySeconds > 0"
          >
            <AppIcon v-if="submitting" name="refresh" :size="16" class="spin" />
            {{ submitting ? '正在登录…' : '登录' }}
            <AppIcon v-if="!submitting" name="arrow-right" :size="16" />
          </button>
        </form>

        <p class="login-help">
          <AppIcon name="info" :size="14" /> 忘记密码？请联系管理员重置。
        </p>

        <details v-if="auth.previewEnabled" class="preview-drawer">
          <summary>
            <span><AppIcon name="flask" :size="14" /> 开发预览入口</span>
            <AppIcon name="chevron-down" :size="14" class="preview-drawer__chevron" />
          </summary>
          <div class="preview-drawer__body">
            <p>使用示意数据验收双端界面，不调用后端，也不代表真实校园政策。</p>
            <div class="preview-actions">
              <button type="button" class="btn btn-soft btn-sm" @click="enterPreview('user')">
                学生预览
              </button>
              <button type="button" class="btn btn-ghost btn-sm" @click="enterPreview('admin')">
                管理员预览
              </button>
            </div>
            <small v-if="previewNote">{{ previewNote }}</small>
          </div>
        </details>
      </section>
    </main>

    <footer class="login-foot">CampusQA · 校园智能咨询</footer>
  </div>
</template>

<style scoped>
.login-page {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  padding: 0 clamp(1.25rem, 4vw, 3.5rem);
  background: linear-gradient(115deg, #edf3ff, #f9fbff 65%, #fff9ef);
}

.login-skip {
  position: fixed;
  z-index: 10;
  top: 1rem;
  left: 1rem;
  padding: 0.55rem 0.85rem;
  border-radius: 8px;
  color: #fff;
  background: var(--forest);
  transform: translateY(-200%);
}

.login-skip:focus {
  transform: none;
}

.login-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  max-width: 1120px;
  margin: 0 auto;
  padding: 1.35rem 0;
}

.login-shell {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(22rem, 25rem);
  gap: clamp(2.5rem, 7vw, 6rem);
  align-items: center;
  width: 100%;
  max-width: 1060px;
  margin: auto;
  padding: 1.5rem 0 2.5rem;
}

.login-intro {
  min-width: 0;
}

.login-intro h1 {
  font: 700 clamp(2.5rem, 4vw, 3.75rem) / 1.25 var(--font-editorial);
  color: var(--ink);
}

.login-intro h1 span {
  color: var(--accent);
}

.login-lede {
  margin: 1.25rem 0 0;
  color: var(--ink-soft);
  line-height: 1.8;
}

.campus-scene {
  width: 116%;
  height: auto;
  margin: 1rem 0 0 -8%;
}

.login-card {
  width: 100%;
  padding: clamp(1.4rem, 3vw, 2rem);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: 0 24px 64px rgb(27 66 161 / 9%);
}

.login-card__head h2 {
  font-size: 1.45rem;
}

.login-card__head p {
  margin-top: 0.35rem;
  color: var(--muted);
  font-size: 0.82rem;
}

.notice {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  margin-top: 1rem;
  padding: 0.6rem 0.7rem;
  border: 1px solid transparent;
  border-radius: 9px;
  font-size: 0.78rem;
  line-height: 1.55;
}

.notice :deep(svg) {
  flex: none;
  margin-top: 0.1rem;
}

.notice--danger {
  color: #b91c1c;
  background: var(--danger-soft);
  border-color: #fecaca;
}

.notice--warn {
  color: #92400e;
  background: var(--warn-soft);
  border-color: #fde68a;
}

.login-form {
  display: grid;
  gap: 0.95rem;
  margin-top: 1.25rem;
}

.login-form .field-label {
  font-size: 0.78rem;
}

.login-input {
  position: relative;
  display: block;
}

.login-input__icon {
  position: absolute;
  z-index: 1;
  top: 50%;
  left: 0.78rem;
  color: var(--muted);
  transform: translateY(-50%);
  pointer-events: none;
}

.login-input .input {
  min-height: 2.85rem;
  padding-left: 2.4rem;
  padding-right: 2.65rem;
  border-radius: 10px;
  background: var(--surface-soft);
}

.login-input .input:focus {
  background: var(--surface);
}

.login-input .input.is-invalid {
  border-color: #f87171;
}

.password-toggle {
  position: absolute;
  top: 50%;
  right: 0.3rem;
  display: grid;
  place-items: center;
  width: 2.1rem;
  height: 2.1rem;
  border-radius: 8px;
  color: var(--muted);
  transform: translateY(-50%);
}

.password-toggle:hover {
  color: var(--forest);
  background: var(--forest-soft);
}

.field-optional {
  color: var(--muted);
  font-size: 0.68rem;
  font-weight: 400;
}

.login-submit {
  width: 100%;
  min-height: 2.8rem;
  margin-top: 0.2rem;
  border-radius: 10px;
}

.login-help {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  margin-top: 0.95rem;
  color: var(--muted);
  font-size: 0.73rem;
}

.login-help :deep(svg) {
  flex: none;
}

.preview-drawer {
  margin-top: 1.1rem;
  padding-top: 0.9rem;
  border-top: 1px solid var(--line);
}

.preview-drawer summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--muted);
  font-size: 0.74rem;
  font-weight: 600;
  list-style: none;
  cursor: pointer;
}

.preview-drawer summary::-webkit-details-marker {
  display: none;
}

.preview-drawer summary > span {
  display: inline-flex;
  align-items: center;
  gap: 0.38rem;
}

.preview-drawer[open] .preview-drawer__chevron {
  transform: rotate(180deg);
}

.preview-drawer__chevron {
  transition: transform 0.15s ease;
}

.preview-drawer__body {
  padding-top: 0.7rem;
}

.preview-drawer__body p {
  color: var(--muted);
  font-size: 0.73rem;
  line-height: 1.6;
}

.preview-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.5rem;
  margin-top: 0.65rem;
}

.preview-drawer__body small {
  display: block;
  margin-top: 0.4rem;
  color: var(--muted);
  font-size: 0.68rem;
}

.login-foot {
  padding: 0.7rem 0 1.2rem;
  color: var(--muted);
  font-size: 0.68rem;
  text-align: center;
}

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 900px) {
  .login-shell {
    grid-template-columns: minmax(0, 25rem);
    justify-content: center;
    gap: 0;
    padding-top: 0;
  }

  .login-intro h1,
  .login-lede {
    display: none;
  }

  .campus-scene {
    width: 100%;
    max-height: 18svh;
    object-fit: contain;
    margin: 0 auto -0.4rem;
  }
}

@media (max-width: 480px) {
  .login-page {
    padding: 0 1rem;
  }

  .login-card {
    padding: 1.25rem;
    box-shadow: none;
  }


}
</style>
