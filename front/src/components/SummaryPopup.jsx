import { useEffect, useRef, useState } from "react";
import { analyzeCause, getSummary, sendAlert } from "../api.js";
import { detailHref, ton, signedPct, SEVERITY_TONE } from "../pages/Detail/data.js";
import { arisuAlerts, causeAction, mailResult, savedCause, withLine } from "../summary.js";
import { collectionTime } from "../collection.js";
import RiskBadge from "../pages/Dashboard/components/RiskBadge.jsx";
import "./agent.css";

function extractUrl(text) {
  const match = /https?:\/\/[^\s<>]+/.exec(text || "");
  return match ? match[0] : null;
}

const taskKey = (meterId, day) => `${meterId}|${day}`;

// 창을 닫아도 원인 분석과 메일 발송이 이어지도록 상태는 창 밖에 둔다. 로그아웃하면 AgentChat처럼 함께 사라진다.
// date: 최신 분석일(처음 보이는 기준일). arisu·stations: 화면 자료의 계량기별 아리수 카드와 이름(실시간 묶음에 쓴다).
export default function SummaryPopup({ open, date, arisu, stations, onClose }) {
  const [causes, setCauses] = useState({});
  const [mails, setMails] = useState({});
  // refresh: 저장된 분석을 두고 새로 분석한다(결과를 본 뒤 누른 "다시 분석"). saved: 서버에 저장된 시각과 분석한 사람.
  async function analyze(meterId, day, refresh = false) {
    const key = taskKey(meterId, day);
    const save = (cause) => setCauses((current) => ({ ...current, [key]: cause }));
    save({ loading: true });
    try { const result = await analyzeCause(meterId, day, refresh); save({ data: result.analysis || result, saved: result.saved }); }
    catch (e) { save({ error: e.message }); }
  }
  async function sendMail(meterId, day) {
    const key = taskKey(meterId, day);
    const sent = Boolean(mails[key]?.sent);   // 한 번이라도 보냈으면 다음 발송 때 다시 묻는다.
    const save = (next) => setMails((current) => ({ ...current, [key]: next }));
    save({ loading: true, sent });
    try {
      const result = mailResult(await sendAlert(meterId, day));
      save({ sent: sent || result.sent, ok: result.ok, message: result.message });
    } catch (e) { save({ sent, ok: false, message: e.message }); }
  }
  return open ? <SummaryDialog date={date} arisu={arisu && Object.keys(arisu).length ? arisuAlerts(arisu, stations) : null} tasks={{ causes, mails, analyze, sendMail }} onClose={onClose} /> : null;
}

function SummaryDialog({ date, arisu, tasks, onClose }) {
  const dialog = useRef(null);
  const pressedOutside = useRef(false);
  const [state, setState] = useState({ loading: true });
  const [revision, setRevision] = useState(0);
  // 고른 기준일. 비어 있으면 최신 분석일이다. 지난 날짜를 고르면 그날의 주의·경고를 보고 원인 분석·메일을 다시 쓸 수 있다.
  const [picked, setPicked] = useState("");
  const day = picked || date;
  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => {
    let alive = true;
    setState({ loading: true });
    getSummary(day).then((data) => { if (alive) setState({ data }); })
      .catch((error) => { if (alive) setState({ error: error.message }); });
    return () => { alive = false; };
  }, [day, revision]);
  const { loading, data, error } = state;
  // 창 바깥(배경)을 누르면 닫는다. 창 안에서 글자를 끌어 선택하다 바깥에서 놓은 경우는 닫지 않는다.
  return <dialog ref={dialog} className="ag-dialog" onCancel={onClose} aria-labelledby="summary-title"
    onMouseDown={(event) => { pressedOutside.current = event.target === event.currentTarget; }}
    onClick={(event) => { if (pressedOutside.current && event.target === event.currentTarget) onClose(); }}>
    <header className="dialog-head">
      <h2 id="summary-title">업무 요약</h2>
      <button type="button" className="dialog-close" onClick={onClose} aria-label="닫기">×</button>
    </header>
    <div className="ag-date">
      <label className="dt-date">기준일<input type="date" value={day || ""} max={date || undefined} onChange={(event) => setPicked(event.target.value)} /></label>
      {picked && picked !== date && <button type="button" className="text-button" onClick={() => setPicked("")}>최신 날짜로</button>}
      <span className="form-hint">날짜를 바꾸면 지난 날의 주의·경고를 볼 수 있습니다.</span>
    </div>
    {loading ? <div className="ag-body" role="status">불러오는 중…</div>
      : error ? <div className="ag-body"><p className="form-error" role="alert">{error}</p><button type="button" className="secondary-button" onClick={() => setRevision((n) => n + 1)}>다시 시도</button></div>
      : <SummaryBody data={data} arisu={arisu} tasks={tasks} onClose={onClose} />}
    <footer className="dialog-actions"><button type="button" className="secondary-button" onClick={onClose}>닫기</button></footer>
  </dialog>;
}

function SummaryBody({ data, arisu, tasks, onClose }) {
  const cal = data.calendar || {};
  const counts = data.counts || {};
  const day = `${data.기준일}${cal.요일 ? `(${cal.요일})` : ""}${cal.holiday ? `, ${cal.holiday_name || "공휴일"}` : ""}`;
  const alerts = (counts.경고 ?? 0) + (counts.주의 ?? 0);
  return <div className="ag-body">
    <p className="ag-lead">일일 위험도는 {day} 기준으로 경고 {counts.경고 ?? 0}건, 주의 {counts.주의 ?? 0}건{counts["자료 확인"] ? `, 자료 확인 ${counts["자료 확인"]}건` : ""}입니다.</p>
    {data.items?.length ? <ul className="ag-list">{data.items.map((item) => <AnomalyItem key={item.meter_id} item={item} date={data.기준일} tasks={tasks} onClose={onClose} />)}</ul>
      : <p className="empty-state">{counts.분석 ? "이상징후가 없습니다." : "이 날짜에는 분석 자료가 없습니다."}</p>}
    {/* 실증: 주의·경고가 없는 날 메일 버튼을 찾지 못했다. 버튼이 어디에 나오는지와 지난 날짜로 가는 길을 알린다. */}
    {!alerts && <p className="form-hint">원인 분석과 담당자에게 메일 버튼은 주의·경고 항목 옆에 나옵니다. 이 날짜에는 주의·경고가 없어 보낼 대상이 없습니다. 지난 주의·경고는 위에서 기준일을 바꿔 찾을 수 있습니다.</p>}
    {arisu && <ArisuNow items={arisu} onClose={onClose} />}
  </div>;
}

// 아리수 원격검침의 지금 상태. 일일 위험도(위 목록)와 다른 지표이고 기준 시각도 달라 따로 묶는다.
// 실증(태릉): 17일 12시의 아리수 누수위험 주의가 16일 기준 요약에 없어 이상징후가 없다고 읽혔다.
function ArisuNow({ items, onClose }) {
  return <section className="ag-arisu" aria-labelledby="summary-arisu-title">
    <h3 id="summary-arisu-title">아리수 원격검침(실시간)</h3>
    <p className="form-hint">아리수가 직접 표시하는 지금 상태입니다. 위의 일일 위험도와는 다른 지표이고, 고른 기준일과 상관없이 아래 시각이 기준입니다.</p>
    {items.length ? <ul className="ag-list">{items.map((item) => <li key={item.meterId} className="ag-item"><div className="ag-item-main">
      <a className="station-link" href={detailHref(item.meterId)} onClick={onClose}>{item.name}</a>
      <span>누수위험 <span className={`dt-arisu-value is-${item.leak.tone}`}>{item.leak.text}</span></span>
      <span>계량기 상태 <span className={`dt-arisu-value is-${item.meter.tone}`}>{item.meter.text}</span></span>
      {item.time && <small>{item.time}</small>}
    </div></li>)}</ul>
      : <p className="form-hint">누수위험 주의·경고나 계량기 장애가 표시된 계량기가 없습니다.</p>}
  </section>;
}

// 자료 확인인 까닭(조사까지). 원격검침 값이 그대로인 날과 다시 움직인 첫날은 그렇게 적는다.
const dataReason = (item) => item.reason === "값 그대로" ? `원격검침 값이 ${item.days}일째 그대로라`
  : item.reason === "다시 움직인 첫날" ? "원격검침 값이 다시 움직인 첫날이라" : "관측값에 오류가 있어";

function AnomalyItem({ item, date, tasks, onClose }) {
  // 이 창에서 받은 분석이 없으면 서버에 저장된 분석(08:30 자동 분석 포함)을 바로 보인다.
  const cause = tasks.causes[taskKey(item.meter_id, date)] ?? savedCause(item);
  const mail = tasks.mails[taskKey(item.meter_id, date)];
  const action = causeAction(cause);
  const dataError = item.likely_data_error || item.심각도 === "자료 확인";
  const tone = dataError ? "unknown" : SEVERITY_TONE[item.심각도] || "unknown";
  function alert() {
    const target = `${withLine(item.역명)}의 ${date} 이상징후`;
    if (window.confirm(mail?.sent ? `${target} 메일을 이미 보냈습니다. 또 보내시겠습니까?` : `${target}를 담당자에게 메일로 알릴까요?`)) tasks.sendMail(item.meter_id, date);
  }
  return <li className="ag-item">
    <div className="ag-item-main">
      <RiskBadge risk={tone} />
      <a className="station-link" href={detailHref(item.meter_id)} onClick={onClose}>{withLine(item.역명)}</a>
      <span>{dataError ? `${dataReason(item)} 위험도를 계산하지 않았습니다.` : <>예측 대비 <strong>{signedPct(item.pct, "비율 없음")}</strong> ({ton(item.error_ton)}톤)</>}</span>
    </div>
    {!dataError && <div className="ag-item-btns">
      <button type="button" className="secondary-button" disabled={cause?.loading || !item.meter_id} onClick={() => tasks.analyze(item.meter_id, date, action.refresh)}>{action.label}</button>
      <button type="button" className="secondary-button" disabled={mail?.loading || !item.meter_id} onClick={alert}>{mail?.loading ? "보내는 중…" : "담당자에게 메일"}</button>
    </div>}
    {mail?.loading && <Working text="메일을 보내고 있습니다. 이 창을 닫아도 계속됩니다." />}
    {mail?.message && <p className={mail.ok ? "form-message" : "form-error"} role="status">{mail.message}</p>}
    {cause?.loading && <Working text="원인을 분석하고 있습니다. 이 창을 닫아도 계속됩니다." />}
    {cause && !cause.loading && <CauseResult cause={cause} />}
  </li>;
}

function Working({ text }) {
  return <p className="ag-loading" role="status"><span className="spinner" aria-hidden="true" />{text}</p>;
}

function CauseResult({ cause }) {
  if (cause.error) return <p className="form-error">분석하지 못했습니다. {cause.error}</p>;
  const a = cause.data || {};
  if (a.error) return <p className="form-error">{a.error}</p>;
  const steps = Array.isArray(a.recommendation) ? a.recommendation : a.recommendation ? [a.recommendation] : [];
  const detail = <>
    {a.reasons?.length ? <><p className="ag-cause-label">근거</p><ul>{a.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></> : null}
    {a.events?.length ? <><p className="ag-cause-label">관련 정보</p><ul>{a.events.map((e, i) => {
      const url = extractUrl(e.source);
      return <li key={i}>{url ? <a href={url} target="_blank" rel="noreferrer">{e.title || url}</a> : e.title || e.source}{e.date ? ` (${e.date})` : ""}</li>;
    })}</ul></> : null}
    {steps.length ? <><p className="ag-cause-label">현장에서 먼저 확인할 것</p><ol>{steps.map((s, i) => <li key={i}>{s}</li>)}</ol></> : null}
  </>;
  const hasDetail = Boolean(a.reasons?.length || a.events?.length || steps.length);
  // 분석은 저장돼, 같은 권한의 담당자가 다시 열어도 같은 내용을 본다(실증: 열 때마다 답이 달랐다). 매일 08:30에는 자동으로 분석해 둔다.
  const who = cause.saved && `${collectionTime(cause.saved.at)}${cause.saved.auto ? "에 자동으로" : cause.saved.by ? ` ${cause.saved.by} 님이` : "에"}`;
  return (
    <div className="ag-cause">
      <p><strong>{a.primary_cause}</strong>{a.confidence ? ` (확신도 ${a.confidence})` : ""}</p>
      {/* 창을 열 때부터 보이는 저장된 분석은 원인 한 줄만 펼치고, 눌러서 받은 결과는 모두 펼친다 */}
      {cause.compact ? hasDetail && <details><summary>근거와 현장에서 확인할 것</summary>{detail}</details> : detail}
      {cause.compact ? <p className="form-hint">{who} 분석한 AI 추정입니다. 실제 원인은 현장에서 확인하세요.</p> : <>
        <p className="form-hint">AI가 추정한 내용입니다. 실제 원인은 현장에서 확인하세요.</p>
        {cause.saved && <p className="form-hint">{who} 분석해 저장한 결과입니다. 다시 분석을 누르면 새 결과로 바뀝니다.</p>}
      </>}
    </div>
  );
}
