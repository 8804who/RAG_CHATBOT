import path from 'node:path'

import dotenv from 'dotenv'

// import 순서와 무관하게 .env가 먼저 읽히도록 여기서 로드한다.
dotenv.config({ path: path.resolve(__dirname, '..', '.env'), quiet: true })

// 모든 E2E 환경 변수 기본값의 단일 출처. 끝의 슬래시는 제거한다.
const trim = (u: string): string => u.replace(/\/+$/, '')

export const BASE_URL = trim(process.env.E2E_BASE_URL ?? 'http://localhost:5173')
// API 직접 호출(fixtures, teardown) 대상. 기본은 SPA의 /api 프록시(vite, nginx).
export const API_URL = trim(process.env.E2E_API_URL ?? BASE_URL)
// 빈 문자열이면 mock 확인을 건너뛴다(mock이 호스트에 노출되지 않은 스택용).
export const MOCK_URL = trim(process.env.E2E_MOCK_URL ?? 'http://localhost:9100')
export const CI = Boolean(process.env.CI)
