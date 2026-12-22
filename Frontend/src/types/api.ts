export type UserRole = 'user' | 'admin'

export interface AuthUser {
  id: string
  username: string
  nickname: string
  role: UserRole
}

export interface LoginResponse {
  accessToken: string
  expiresIn: number
  tokenType: 'Bearer' | string
  user: AuthUser
}

export interface ApiErrorPayload {
  code?: unknown
  message?: unknown
  requestId?: unknown
  details?: unknown
}

export interface LivenessResponse {
  status: string
  service: string
}
