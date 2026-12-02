import { useState, type FormEvent, type ReactNode } from 'react'
import { FlaskConical, LogIn } from 'lucide-react'
import { api, errorText, type SessionUser } from './api'
import { Notice } from './Content'

export function LoginCard({ children }: { children: ReactNode }) {
  return <main className="sign-in">
    <section className="sign-in-card" aria-labelledby="sign-in-heading">
      <div className="sign-in-brand">
        <div className="brand-mark"><FlaskConical size={22} /></div>
        <h1 id="sign-in-heading">Research Lab</h1>
      </div>
      {children}
    </section>
  </main>
}

export function LoginScreen({ onLogin }: { onLogin: (user: SessionUser) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (pending || !username.trim() || !password) return
    setPending(true)
    setError('')
    try {
      await api.login(username.trim(), password)
      const { user } = await api.session()
      if (!user) throw new Error('브라우저에 로그인 쿠키가 저장되지 않았습니다. 웹 주소와 쿠키 설정을 확인해 주세요.')
      onLogin(user)
    } catch (reason) {
      setError(errorText(reason))
    } finally {
      setPending(false)
    }
  }

  return <LoginCard>
    <p className="sign-in-description">등록된 계정으로 리서치 워크스페이스에 로그인하세요.</p>
    <form onSubmit={submit} className="sign-in-form">
      <label>아이디
        <input autoComplete="username" autoCapitalize="none" spellCheck={false} value={username}
          onChange={event => setUsername(event.target.value)} maxLength={64} disabled={pending} required />
      </label>
      <label>비밀번호
        <input type="password" autoComplete="current-password" value={password}
          onChange={event => setPassword(event.target.value)} maxLength={256} disabled={pending} required />
      </label>
      {error && <Notice>{error}</Notice>}
      <button type="submit" className="primary" disabled={pending || !username.trim() || !password}>
        <LogIn size={17} />{pending ? '로그인 중…' : '로그인'}
      </button>
    </form>
  </LoginCard>
}
