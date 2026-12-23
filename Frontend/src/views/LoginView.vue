<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { ApiError } from '@/api/http'
import { useAuthStore } from '@/stores/auth'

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
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || value.includes('\\')) return null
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
  const attemptId = retryAttempt?.username === username ? retryAttempt.id : globalThis.crypto?.randomUUID?.()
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
    <section class="login-story" aria-label="CampusQA 简介">
      <div class="story-top">
        <BrandMark inverted />
        <span class="story-badge">
          <span class="story-badge__dot" />
          校园智能咨询
        </span>
      </div>

      <div class="story-body">
        <span class="story-eyebrow">A quiet place for clear answers</span>
        <h1>让每一个校园问题，<br />都有据可依。</h1>
        <p class="story-lede">
          基于大语言模型与检索增强生成（RAG），把分散在制度文档里的答案，
          变成可以被追溯、被核验、被持续改进的咨询服务。
        </p>
        <div class="story-pillars">
          <div>
            <span class="pillar-no">01</span>
            <strong>有据回答</strong>
            <p>回答关联到具体文档、章节与页码。</p>
          </div>
          <div>
            <span class="pillar-no">02</span>
            <strong>边界清晰</strong>
            <p>证据不足时说明限制，不编造政策。</p>
          </div>
          <div>
            <span class="pillar-no">03</span>
            <strong>持续校准</strong>
            <p>审计、纠错与实验组成可度量的改进闭环。</p>
          </div>
        </div>
      </div>

      <div class="story-foot">
        <span class="story-rule" />
        <p>面向校园学习与生活场景 · 双端协同的知识服务</p>
      </div>
    </section>

    <main id="login-main" class="login-side" tabindex="-1">
      <div class="login-card">
        <div class="mobile-brand">
          <BrandMark />
        </div>
        <span class="eyebrow">Welcome back</span>
        <h2>登录咨询空间</h2>
        <p class="login-sub">使用项目发放的预置账号登录。</p>

        <div v-if="expiredNotice" class="notice notice--warn" role="status">
          <AppIcon name="clock" :size="17" />
          登录状态已失效，请重新登录。
        </div>
        <div v-if="retrySeconds" class="notice notice--warn" role="status">
          <AppIcon name="clock" :size="17" />
          <span>{{ retrySeconds }} 秒后可重试登录。</span>
        </div>
        <div v-else-if="submitError" class="notice notice--danger" role="alert">
          <AppIcon name="alert-circle" :size="17" />
          <span>{{ submitError }}</span>
        </div>

        <form class="login-form" novalidate @submit.prevent="submit">
          <label class="field" for="login-username">
            <span class="field-label">账号</span>
            <span class="login-input">
              <AppIcon name="user" :size="18" class="login-input__icon" />
              <input
                id="login-username"
                ref="usernameInput"
                v-model="form.username"
                class="input"
                :class="{ 'is-invalid': errors.username }"
                type="text"
                name="username"
                autocomplete="username"
                placeholder="请输入预置账号"
                :aria-invalid="Boolean(errors.username)"
                aria-describedby="login-username-error"
                @blur="errors.username = form.username.trim() ? '' : '请输入账号'"
              />
            </span>
            <span v-if="errors.username" id="login-username-error" class="field-error">{{ errors.username }}</span>
          </label>

          <label class="field" for="login-password">
            <span class="field-label">
              密码
              <span v-if="expiredNotice" class="field-optional">请重新输入</span>
            </span>
            <span class="login-input">
              <AppIcon name="lock" :size="18" class="login-input__icon" />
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
                <AppIcon :name="showPassword ? 'eye-off' : 'eye'" :size="18" />
              </button>
            </span>
            <span v-if="errors.password" id="login-password-error" class="field-error">{{ errors.password }}</span>
          </label>

          <button type="submit" class="btn btn-primary btn-lg login-submit" :disabled="submitting || retrySeconds > 0">
            <AppIcon v-if="submitting" name="refresh" :size="18" class="spin" />
            <AppIcon v-else name="arrow-right" :size="18" />
            {{ submitting ? '正在登录…' : '登录并进入' }}
          </button>
        </form>

        <p class="login-help">
          <AppIcon name="info" :size="15" />
          如需重置口令，请联系项目管理员。
        </p>

        <div v-if="auth.previewEnabled" class="preview-box">
          <div class="preview-box__head">
            <span class="chip chip--gold"><AppIcon name="flask" :size="13" /> 仅开发模式</span>
            <span class="mono">SCAFFOLD PREVIEW</span>
          </div>
          <p>预览模式使用带明确标识的示意数据，用于验收双端页面与交互；不调用后端，也不代表真实校园政策。</p>
          <div class="preview-actions">
            <button type="button" class="btn btn-soft" @click="enterPreview('user')">
              <AppIcon name="user" :size="17" />
              学生预览
            </button>
            <button type="button" class="btn btn-ghost" @click="enterPreview('admin')">
              <AppIcon name="shield" :size="17" />
              管理员预览
            </button>
          </div>
          <small v-if="previewNote">{{ previewNote }}</small>
        </div>
      </div>

      <p class="login-foot">CampusQA · 校园智能咨询系统 · 开发期基础框架</p>
    </main>
  </div>
</template>

<style scoped>
.login-page {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(0, 0.92fr);
  min-height: 100vh;
}

.login-skip {
  position: fixed;
  z-index: 10;
  inset: 1rem auto auto 1rem;
  padding: 0.65rem 1rem;
  transform: translateY(-200%);
  color: #162920;
  background: #fff;
}

.login-skip:focus {
  transform: none;
}

.login-story {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  min-height: 100vh;
  padding: clamp(1.6rem, 4vw, 3.2rem);
  overflow: hidden;
  color: #e7efe8;
  background:
    radial-gradient(circle at 88% 8%, rgb(224 188 124 / 21%), transparent 25rem),
    radial-gradient(circle at 12% 92%, rgb(78 134 109 / 26%), transparent 28rem),
    linear-gradient(152deg, #174c3d 0%, #103c30 48%, #0b2d25 100%);
}

.login-story::before {
  position: absolute;
  top: 15%;
  right: -12%;
  width: 38rem;
  height: 38rem;
  border: 1px solid rgb(229 201 149 / 14%);
  border-radius: 50%;
  box-shadow:
    0 0 0 46px rgb(229 201 149 / 4%),
    0 0 0 92px rgb(229 201 149 / 3%);
  content: '';
  pointer-events: none;
}

.login-story::after {
  position: absolute;
  inset: 0;
  background:
    repeating-linear-gradient(135deg, transparent 0 34px, rgb(255 253 248 / 2.5%) 34px 35px);
  content: '';
  pointer-events: none;
}

.login-story > * {
  position: relative;
  z-index: 1;
}

.story-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
}

.story-badge {
  display: inline-flex;
  align-items: center;
  gap: 0.42rem;
  padding: 0.28rem 0.65rem;
  border: 1px solid rgb(226 197 142 / 33%);
  border-radius: 999px;
  color: #ead8b8;
  font-size: 0.7rem;
  font-weight: 600;
}

.story-badge__dot {
  width: 0.36rem;
  height: 0.36rem;
  border-radius: 50%;
  background: #e6c489;
}

.story-body {
  max-width: 38rem;
  padding: clamp(2rem, 7vh, 5rem) 0;
  animation: rise-in 0.6s ease both;
}

.story-eyebrow {
  display: block;
  margin-bottom: 1rem;
  color: #dabd88;
  font-family: var(--font-mono);
  font-size: 0.7rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.story-body h1 {
  color: #fffaf0;
  font-size: clamp(2.1rem, 4.5vw, 4.2rem);
  font-weight: 600;
  letter-spacing: -0.035em;
  line-height: 1.25;
}

.story-lede {
  max-width: 31rem;
  margin-top: 1.4rem;
  color: #c6d7cb;
  font-size: clamp(0.88rem, 1.25vw, 1rem);
  line-height: 1.85;
}

.story-pillars {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 1.2rem;
  max-width: 36rem;
  margin-top: clamp(2rem, 6vh, 3.5rem);
  padding-top: 1.35rem;
  border-top: 1px solid rgb(225 201 157 / 21%);
}

.pillar-no {
  display: block;
  margin-bottom: 0.42rem;
  color: #dbbf8b;
  font-family: var(--font-mono);
  font-size: 0.68rem;
  letter-spacing: 0.08em;
}

.story-pillars strong {
  display: block;
  color: #f5f1e5;
  font-family: var(--font-display);
  font-size: 0.95rem;
}

.story-pillars p {
  margin-top: 0.28rem;
  color: #a6beb0;
  font-size: 0.75rem;
  line-height: 1.65;
}

.story-foot {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  color: #91ac9d;
  font-size: 0.72rem;
}

.story-rule {
  display: inline-block;
  width: 1.8rem;
  height: 1px;
  background: #c6a56a;
}

.login-side {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: clamp(1.4rem, 4vw, 3rem);
}

.login-card {
  width: min(100%, 28rem);
  animation: rise-in 0.5s 0.08s ease both;
}

.mobile-brand {
  display: none;
  margin-bottom: 2rem;
}

.login-card h2 {
  font-size: clamp(1.7rem, 3vw, 2.1rem);
}

.login-sub {
  max-width: 24rem;
  margin-top: 0.6rem;
  color: var(--ink-soft);
  font-size: 0.86rem;
  line-height: 1.75;
}

.notice {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  margin-top: 1.15rem;
  padding: 0.7rem 0.8rem;
  border: 1px solid transparent;
  border-radius: 10px;
  font-size: 0.8rem;
  line-height: 1.55;
}

.notice :deep(svg) {
  flex: none;
  margin-top: 0.07rem;
}

.notice--danger {
  color: #8e3d2c;
  background: var(--danger-soft);
  border-color: #ebc4b9;
}

.notice--warn {
  color: var(--warn);
  background: var(--warn-soft);
  border-color: #e8d6b0;
}

.login-form {
  display: grid;
  gap: 1rem;
  margin-top: 1.45rem;
}

.login-input {
  position: relative;
  display: block;
}

.login-input__icon {
  position: absolute;
  top: 50%;
  left: 0.8rem;
  z-index: 1;
  color: var(--muted);
  transform: translateY(-50%);
  pointer-events: none;
}

.login-input .input {
  min-height: 3rem;
  padding-left: 2.55rem;
  padding-right: 2.75rem;
  border-radius: 12px;
  background: rgb(255 253 248 / 74%);
}

.login-input .input.is-invalid {
  border-color: #c86e58;
}

.password-toggle {
  position: absolute;
  top: 50%;
  right: 0.35rem;
  display: grid;
  place-items: center;
  width: 2.2rem;
  height: 2.2rem;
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
  font-size: 0.7rem;
  font-weight: 500;
}

.login-submit {
  margin-top: 0.25rem;
  border-radius: 12px;
}

.login-help {
  display: flex;
  align-items: flex-start;
  gap: 0.4rem;
  margin-top: 1rem;
  color: var(--muted);
  font-size: 0.75rem;
  line-height: 1.6;
}

.login-help :deep(svg) {
  flex: none;
  margin-top: 0.1rem;
}

.preview-box {
  margin-top: 1.4rem;
  padding: 0.95rem;
  border: 1px solid #decca9;
  border-radius: 14px;
  background:
    linear-gradient(145deg, rgb(246 235 213 / 80%), rgb(255 253 248 / 85%)),
    var(--surface);
}

.preview-box__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  color: var(--muted);
  font-size: 0.65rem;
}

.preview-box > p {
  margin-top: 0.55rem;
  color: var(--ink-soft);
  font-size: 0.78rem;
  line-height: 1.65;
}

.preview-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.55rem;
  margin-top: 0.75rem;
}

.preview-actions .btn {
  flex: 1;
  min-width: 8.6rem;
  min-height: 2.35rem;
}

.preview-box > small {
  display: block;
  margin-top: 0.45rem;
  color: var(--muted);
  font-size: 0.7rem;
}

.login-foot {
  margin-top: 2.2rem;
  color: #9a9b8e;
  font-size: 0.7rem;
  letter-spacing: 0.02em;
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
  .login-page {
    grid-template-columns: 1fr;
  }

  .login-story {
    display: none;
  }

  .mobile-brand {
    display: block;
  }

  .login-side {
    min-height: 100vh;
  }
}
</style>
