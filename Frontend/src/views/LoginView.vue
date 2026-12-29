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
      <img class="letter" src="@/assets/plane.webp" alt="" width="900" height="600" />
      <section class="login-card" aria-label="登录">
        <div class="login-card__head">
          <h1>欢迎回来</h1>
          <p>输入学校分配给你的账号和密码。</p>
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

        <p class="login-help"><AppIcon name="info" :size="14" /> 忘记密码？请联系管理员重置。</p>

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
  </div>
</template>

<style scoped>
.login-page {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  padding: 0 clamp(1.25rem, 4vw, 3.5rem);
  background: #dbeeff url('@/assets/skyline.webp') center / 100% 100% no-repeat;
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
  justify-items: center;
  width: min(100%, 25rem);
  margin: auto;
  padding-bottom: clamp(2rem, 12vh, 10rem);
}
.letter {
  width: min(12rem, 24vh);
  height: auto;
  margin-bottom: -1.5rem;
  z-index: 1;
  pointer-events: none;
}
.login-card {
  width: 100%;
  padding: clamp(1.3rem, 3vw, 2.2rem);
  background: rgb(255 255 255 / 95%);
  border-radius: 2rem;
  box-shadow: 0 2rem 5rem -1rem #1b52aa35;
}
.login-card__head {
  text-align: center;
}
.login-card__head h1 {
  font-size: 1.8rem;
}
@media (prefers-reduced-motion: no-preference) {
  .letter {
    animation: fold-in 850ms var(--ease-out);
    transition: transform 0.42s var(--ease-out);
  }
  .login-shell:focus-within .letter {
    transform: translate(12px, -5px) rotate(-7deg);
  }
  @keyframes fold-in {
    from {
      transform: translate(-120px, 30px) rotate(15deg);
      opacity: 0;
    }
  }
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

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .login-page {
    padding-inline: 1rem;
    background-image: url('@/assets/quad.webp');
    background-size: 100% 100%;
  }
  .login-card {
    padding: 1.4rem;
  }
}
</style>
