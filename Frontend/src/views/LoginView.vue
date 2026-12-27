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
      <span class="login-nav__hint"><span class="login-nav__dot" /> 校园知识服务</span>
    </header>

    <main id="login-main" class="login-shell" tabindex="-1">
      <section class="login-intro" aria-label="CampusQA 简介">
        <span class="login-pill">校园政策 · 有据可查</span>
        <h1>校园问题，<br />一次问清楚。</h1>
        <p class="login-lede">
          从已发布的制度文档中检索、核对并组织回答，每一条结论都能回到原文与页码。
        </p>

        <div class="product-preview" aria-hidden="true">
          <div class="preview-question">国家励志奖学金的申请时间是什么时候？</div>
          <div class="preview-answer">
            <div class="preview-answer__head">
              <BrandMark compact />
              <span>CampusQA</span>
              <em>已核对引用</em>
            </div>
            <p>一般在新学年开学后两周内启动申请，具体截止日期以当年学院通知为准。</p>
            <div class="preview-cite">
              <span>1</span>
              <div><strong>国家励志奖学金评审办法</strong><small>第二章 · 第 2 页</small></div>
            </div>
          </div>
        </div>

        <ul class="login-points">
          <li><AppIcon name="shield" :size="15" /> 只基于有效文档作答，证据不足会明确说明</li>
          <li><AppIcon name="link" :size="15" /> 回答附原文、章节与页码，可随时回查</li>
        </ul>
      </section>

      <section class="login-card" aria-label="登录">
        <div class="login-card__head">
          <h2>登录咨询空间</h2>
          <p>使用项目发放的预置账号进入。</p>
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
          <AppIcon name="info" :size="14" /> 如需重置口令，请联系项目管理员。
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
  background:
    radial-gradient(circle at 12% 18%, rgb(15 118 110 / 7%), transparent 30rem), var(--paper);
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

.login-nav__hint {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  color: var(--muted);
  font-size: 0.76rem;
}

.login-nav__dot {
  width: 0.42rem;
  height: 0.42rem;
  border-radius: 50%;
  background: #10b981;
  box-shadow: 0 0 0 3px rgb(16 185 129 / 14%);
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

.login-pill {
  display: inline-flex;
  padding: 0.28rem 0.68rem;
  border: 1px solid #cde9e4;
  border-radius: 999px;
  color: var(--forest-deep);
  background: var(--surface);
  font-size: 0.72rem;
  font-weight: 600;
}

.login-intro h1 {
  margin-top: 1rem;
  font-size: clamp(2.25rem, 4.4vw, 3.6rem);
  font-weight: 700;
  letter-spacing: -0.045em;
  line-height: 1.14;
}

.login-lede {
  max-width: 30rem;
  margin-top: 1rem;
  color: var(--ink-soft);
  font-size: 0.94rem;
  line-height: 1.75;
}

.product-preview {
  max-width: 29rem;
  margin-top: 1.8rem;
  padding: 0.8rem;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: rgb(255 255 255 / 72%);
  box-shadow: 0 14px 40px rgb(15 23 42 / 5%);
}

.preview-question {
  width: fit-content;
  max-width: 88%;
  margin-left: auto;
  padding: 0.55rem 0.8rem;
  border-radius: 12px 12px 4px 12px;
  color: #fff;
  background: var(--forest);
  font-size: 0.8rem;
  line-height: 1.55;
}

.preview-answer {
  margin-top: 0.65rem;
  padding: 0.8rem 0.85rem;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.preview-answer__head {
  display: flex;
  align-items: center;
  gap: 0.42rem;
  color: var(--ink);
  font-size: 0.77rem;
  font-weight: 650;
}

.preview-answer__head :deep(.brand__mark) {
  width: 1.45rem;
  height: 1.45rem;
}

.preview-answer__head em {
  margin-left: auto;
  color: var(--ok);
  font-size: 0.66rem;
  font-style: normal;
  font-weight: 500;
}

.preview-answer > p {
  margin-top: 0.5rem;
  color: var(--ink-soft);
  font-size: 0.78rem;
  line-height: 1.7;
}

.preview-cite {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  margin-top: 0.65rem;
  padding: 0.5rem 0.55rem;
  border-radius: 9px;
  background: var(--surface-soft);
}

.preview-cite > span {
  display: grid;
  place-items: center;
  width: 1.35rem;
  height: 1.35rem;
  border-radius: 6px;
  color: var(--forest);
  background: var(--forest-soft);
  font-size: 0.68rem;
  font-weight: 700;
}

.preview-cite strong,
.preview-cite small {
  display: block;
}

.preview-cite strong {
  color: var(--ink);
  font-size: 0.72rem;
  font-weight: 600;
}

.preview-cite small {
  margin-top: 0.08rem;
  color: var(--muted);
  font-size: 0.64rem;
}

.login-points {
  display: grid;
  gap: 0.45rem;
  margin-top: 1.25rem;
  color: var(--muted);
  font-size: 0.78rem;
}

.login-points li {
  display: flex;
  align-items: center;
  gap: 0.45rem;
}

.login-points :deep(svg) {
  flex: none;
  color: var(--forest);
}

.login-card {
  width: 100%;
  padding: clamp(1.4rem, 3vw, 2rem);
  border: 1px solid var(--line);
  border-radius: 18px;
  background: var(--surface);
  box-shadow: 0 18px 50px rgb(15 23 42 / 7%);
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
  color: #94a3b8;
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
    padding-top: 1rem;
  }

  .login-intro {
    display: none;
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

  .login-nav__hint {
    display: none;
  }
}
</style>
