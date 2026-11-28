import { useEffect, useState } from "react";
import { changePassword, getSummary, login, sendTestMail } from "../api.js";
import { mailResult, testMailChoices } from "../summary.js";
import { SelectField } from "./Dropdown.jsx";
import logo from "../assets/seoulmetro.svg";

// 아이디 저장(실증, 종로): 고른 사람만, 이 브라우저에 이메일만 둔다. 비밀번호는 저장하지 않는다.
// 저장소를 못 쓰는 브라우저(사생활 보호 모드 등)에서는 조용히 넘어간다.
const ID_KEY = "water_login_id";
const savedId = () => { try { return window.localStorage.getItem(ID_KEY) || ""; } catch { return ""; } };
const storeId = (value) => { try { value ? window.localStorage.setItem(ID_KEY, value) : window.localStorage.removeItem(ID_KEY); } catch { /* 저장하지 못해도 로그인은 된다 */ } };

export function LoginPage({ setupRequired, onLogin, error: connectionError, onRetry }) {
  const [email, setEmail] = useState(savedId);
  const [remember, setRemember] = useState(() => Boolean(savedId()));
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const result = await login(email.trim(), password);
      storeId(remember ? email.trim() : "");
      await onLogin(result);
    }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <main className="auth-page">
    <section className="auth-card">
      <img src={logo} className="auth-logo" alt="서울교통공사" />
      <h1>상수도 이상징후 관제</h1>
      {setupRequired ? <>
        <p>관리자 계정이 아직 준비되지 않았습니다. 서비스 운영 담당자에게 계정 준비를 요청하세요.</p>
        <button type="button" className="primary-button" onClick={onRetry}>다시 확인</button>
      </> : <form onSubmit={submit}>
        <label className="form-field">이메일<input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label className="form-field">비밀번호<input type="password" maxLength={128} autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <label className="check-field"><input type="checkbox" checked={remember} onChange={(e) => { setRemember(e.target.checked); if (!e.target.checked) storeId(""); }} />아이디 저장</label>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="primary-button" disabled={busy}>{busy ? "로그인 중…" : "로그인"}</button>
        <p className="auth-note">계정이 없거나 비밀번호를 잊었다면 총괄 관리자에게 문의하세요.</p>
      </form>}
      {connectionError && <div className="form-error" role="alert">{connectionError} <button className="text-button" onClick={onRetry}>다시 연결</button></div>}
    </section>
  </main>;
}

export function PasswordPage({ user, onChanged }) {
  const [current, setCurrent] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault();
    setMessage(""); setError("");
    if (!current) { setError("현재 비밀번호를 입력하세요."); return; }
    if (password.length < 12 || password.length > 128) { setError("비밀번호는 12~128자로 입력하세요."); return; }
    if (password !== confirm) { setError("새 비밀번호 두 칸이 서로 다릅니다."); return; }
    setBusy(true);
    try {
      await changePassword({ current_password: current, new_password: password });
      setCurrent(""); setPassword(""); setConfirm("");
      await onChanged();
      setMessage("비밀번호를 변경했습니다.");
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <main className="management-page"><section className="management-card account-card">
    <h1>내 계정</h1><p>{user.name} ({user.email})</p>
    {user.must_change_password && <p className="data-notice">비밀번호를 새로 정해야 다른 화면을 쓸 수 있습니다.</p>}
    <form onSubmit={submit} noValidate>
      <label className="form-field">현재 비밀번호<input type="password" maxLength={128} autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} /></label>
      <label className="form-field">새 비밀번호<input type="password" minLength={12} autoComplete="new-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      <label className="form-field">새 비밀번호 확인<input type="password" minLength={12} autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} /></label>
      <p className="form-hint">비밀번호는 12~128자로 입력하세요.</p>
      {error && <p role="alert" className="form-error">{error}</p>}
      {message && <p role="status" className="form-message">{message}</p>}
      <button className="primary-button" disabled={busy}>{busy ? "변경 중…" : "비밀번호 변경"}</button>
    </form>
  </section>
    {user.server_admin && !user.must_change_password && <MailTest email={user.email} />}
  </main>;
}

// 서버 관리자가 본인 주소로 보내는 시험 메일. 알림 메일과 같은 경로로 보내 실제로 도착하는지 실험한다.
// 오늘(최신 분석일)의 주의·경고 가운데 하나를 고르면 그 알림과 같은 내용을 보내고, 없으면 기본 시험 문구를 보낸다.
// 총괄·사업소 관리자에게는 보이지 않고, 서버도 서버 관리자가 아니면 거절한다. 담당자에게는 가지 않는다.
function MailTest({ email }) {
  const [state, setState] = useState(null);
  const [summary, setSummary] = useState(null);
  const [choice, setChoice] = useState("");
  useEffect(() => {
    let alive = true;
    getSummary().then((data) => { if (alive) { setSummary(data); setChoice(testMailChoices(data)[0].value); } }).catch(() => {});
    return () => { alive = false; };
  }, []);
  const choices = testMailChoices(summary);
  const anomalies = choices.length - 1;
  async function send() {
    setState({ loading: true });
    try {
      setState(mailResult(await sendTestMail(choice, summary?.기준일), '받은편지함과 스팸함에서 제목이 "[시험]"으로 시작하는 메일을 찾아보세요. 몇 분이 지나도 없으면 받는 쪽 메일 서버가 걸러 낸 것입니다.'));
    } catch (e) { setState({ ok: false, message: e.message }); }
  }
  return <section className="management-card account-card" aria-labelledby="mail-test-title">
    <h2 id="mail-test-title">메일 발송 시험</h2>
    <p>이상징후 알림과 같은 방법으로 내 주소({email})에만 시험 메일을 보냅니다. 담당자에게는 가지 않습니다. 서버 관리자에게만 보이는 기능입니다.</p>
    <SelectField label="보낼 내용" value={choice} options={choices} onChange={setChoice} />
    {summary && <p className="form-hint">{anomalies ? `${summary.기준일} 기준 주의·경고 ${anomalies}건 가운데 하나를 고르면 그 알림 메일과 같은 내용을 보냅니다.` : `${summary.기준일}에는 주의·경고가 없어 기본 시험 문구만 보낼 수 있습니다.`}</p>}
    <button type="button" className="secondary-button" disabled={state?.loading} onClick={send}>{state?.loading ? "보내는 중…" : "시험 메일 보내기"}</button>
    {state?.message && <div className={state.ok ? "form-message" : "form-error"} role="status">{state.message}</div>}
  </section>;
}
