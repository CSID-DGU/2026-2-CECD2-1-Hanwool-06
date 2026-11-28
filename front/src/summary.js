import { arisuNow, signedPct } from "./pages/Detail/data.js";

// 양평역5 → 양평역 5호선 (서버의 catalog.with_line과 같은 표기)
export const withLine = (name = "") => name.replace(/^(.+역)(\d+)$/, "$1 $2호선");

// 메일 발송 결과를 화면 문구로 바꾼다. 서버가 아는 것은 메일 서버가 받아 줬다는 것까지라 받았다는 뜻으로 읽히는 말은 쓰지 않는다.
// sent: 한 사람에게라도 전달했는지(다음 발송 때 다시 물을지), ok: 모두에게 전달했는지. advice: 전달한 뒤 받는 사람이 할 일.
export function mailResult(result = {}, advice = "몇 분 안에 오지 않으면 스팸함을 확인하고, 그래도 없으면 오류 보고로 알려 주세요.") {
  const to = Array.isArray(result.to) ? result.to : [];
  if (result.sent) {
    return { ok: true, sent: true, message: `메일 서버에 전달했습니다${to.length ? ` (받는 주소: ${to.join(", ")})` : ""}. ${advice}` };
  }
  const reason = result.reason || "메일을 보내지 못했습니다.";
  return { ok: false, sent: to.length > 0, message: to.length ? `${reason} 전달한 주소: ${to.join(", ")}` : reason };
}

// 서버 관리자의 시험 메일에서 고를 수 있는 것: 업무 요약(summary)의 주의·경고 하나, 또는 이상징후 내용이 없는 기본 시험 문구.
// 자료 확인 항목은 알림을 보낼 수 없어 뺀다. value는 계량기 ID이고 기본 문구는 빈 값이다.
export function testMailChoices(summary) {
  const items = (summary?.items || []).filter((item) => !item.likely_data_error && (item.심각도 === "주의" || item.심각도 === "경고"));
  return [...items.map((item) => ({ value: String(item.meter_id),
    label: `${item.심각도} · ${withLine(item.역명)} (${summary.기준일}${item.pct == null ? "" : `, 예측 대비 ${signedPct(item.pct)}`})` })),
  { value: "", label: "기본 시험 문구 (이상징후 내용 없이)" }];
}

// 원인 분석 버튼의 글자와, 누르면 저장된 분석을 두고 새로 분석할지(refresh).
// cause: 이 항목의 분석 상태({ loading } | { data } | { error }). 저장된 분석이 있으면 창을 열 때부터 data로 들어와 있다(savedCause).
// 결과가 보이는 동안 누르는 "다시 분석"만 새로 분석한다. 실패한 뒤에 누르는 것은 재시도라 저장된 분석을 덮어쓰지 않는다.
export function causeAction(cause) {
  if (cause?.loading) return { label: "분석 중…", refresh: false };
  return { label: cause ? "다시 분석" : "원인 분석", refresh: Boolean(cause?.data && !cause.data.error) };
}

// 업무 요약이 함께 준 저장된 분석(매일 08:30의 자동 분석이나 누가 눌러 한 분석)을 화면의 분석 상태로 바꾼다. 없으면 undefined.
// compact: 누르지 않아도 보이는 것이라 원인 한 줄만 펼치고 근거와 확인할 것은 접어 둔다.
export function savedCause(item) {
  const saved = item?.saved_analysis;
  return saved?.analysis ? { data: saved.analysis, saved: saved.saved, compact: true } : undefined;
}

// 아리수 카드가 누수위험 주의·경고이거나 계량기 장애인 계량기(경고, 주의, 장애 순). 일일 위험도와 다른 지표라 업무 요약에서 따로 보인다.
// arisu: /api/data의 계량기별 아리수 카드, stations: 같은 응답의 계량기별 이름.
export function arisuAlerts(arisu, stations = {}) {
  const rank = { alert: 0, warn: 1 };
  return Object.entries(arisu || {}).map(([meterId, card]) => {
    const now = arisuNow(card);
    const basis = now.progressDay ? `${now.progressDay} 진행 중` : now.cardAt && `${now.cardAt} 기준`;
    return { meterId, name: withLine(stations[meterId]?.역명 || meterId), leak: now.leak, meter: now.meter,
      time: [basis, now.checkedAt && `${now.checkedAt} 확인`].filter(Boolean).join(", ") };
  }).filter((item) => item.leak.tone === "warn" || item.leak.tone === "alert" || item.meter.tone === "alert")
    .sort((a, b) => (rank[a.leak.tone] ?? 2) - (rank[b.leak.tone] ?? 2) || a.name.localeCompare(b.name, "ko"));
}
