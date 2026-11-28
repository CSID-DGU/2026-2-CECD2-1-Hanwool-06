import { chartRange, won, pct1 } from "./Detail/data.js";
import { exportRange } from "../exportNames.js";
import { compareText } from "../sorting.js";

// 기본 조회 기간: 그해 1월 1일부터 오늘(한국 시각)까지. lastCollected(마지막 수집일)가 오늘보다 앞이면 그날까지,
// firstCollected(첫 자료일)가 그해 1월 1일보다 뒤면 그날부터.
export function statisticsPeriod(now = new Date(), lastCollected = null, firstCollected = null) {
  const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
  const end = lastCollected && lastCollected < today ? lastCollected : today;
  const yearStart = `${end.slice(0, 4)}-01-01`;
  return { start: firstCollected && firstCollected > yearStart && firstCollected <= end ? firstCollected : yearStart, end };
}

// 자료가 있는 첫날·마지막 날. 일 사용량 날짜와 청구월 1일 중 가장 이른·늦은 날이다(대시보드 기간과 같은 기준).
// 청구서는 화면용 스냅샷이 아니라 DB에서 오고 달 단위로 조회되므로, 스냅샷이 밀린 날에도 그달 청구서를 고를 수 있다.
// 첫날은 실제 자료(일 사용량·청구서)로만 정하고, 모르면 null이다.
export function collectedRange(data) {
  const usage = exportRange(data, "usage"), bills = exportRange(data, "bills");
  const firsts = [usage?.first, bills && `${bills.first}-01`].filter(Boolean).sort();
  const lasts = [usage?.last, data?.status?.latest_usage, bills && `${bills.last}-01`].filter(Boolean).sort();
  return lasts.length ? { first: firsts[0] || null, last: lasts.at(-1) } : null;
}

// 고른 사업소의 계량기에 실제로 있는 호선(사업소를 고르지 않으면 전체). 삭제된 계량기와 호선이 없는 계량기는 뺀다.
// 실증(종로): 사업소를 골라도 호선 선택지가 1~8호선 전부였다.
export function officeLines(meters = [], officeId = "") {
  return [...new Set(meters.filter((m) => !m.deleted_at && m.line && (!officeId || String(m.office_id) === String(officeId))).map((m) => String(m.line)))]
    .sort((a, b) => Number(a) - Number(b));
}

// 고른 사업소·호선 안의 역(이름순). 환승역처럼 호선이 여럿이면 함께 적는다. 삭제된 계량기는 뺀다.
// 실증(화곡): 역별 월 총사용량을 찾고 싶다.
export function stationOptions(meters = [], officeId = "", line = "") {
  const stations = new Map();
  for (const m of meters) {
    if (m.deleted_at || (officeId && String(m.office_id) !== String(officeId)) || (line && String(m.line) !== String(line))) continue;
    if (!stations.has(m.station_id)) stations.set(m.station_id, { name: m.station_name, lines: new Set() });
    if (m.line) stations.get(m.station_id).lines.add(String(m.line));
  }
  return [...stations].map(([value, { name, lines }]) => ({ value: String(value), keywords: name,
    label: `${name}${lines.size ? ` ${[...lines].sort((a, b) => Number(a) - Number(b)).join("·")}호선` : ""}` }))
    .sort((a, b) => compareText(a.label, b.label));
}
// 월별 내역을 묶는 단위(서버 /api/stats의 group)와 화면 이름.
export const STAT_GROUPS = [["line", "사업소·호선"], ["station", "역"], ["meter", "계량기"]];
// 월별 내역 한 행의 열쇠. 묶는 단위에 따라 역·계량기까지 가른다.
export const statRowKey = (r) => [r.month, r.office_id, r.line, r.station_id, r.meter_id].map((part) => part ?? "").join("|");

// 기간 바로가기: 끝날이 든 달을 포함한 최근 N개월의 1일부터 끝날까지. "all"은 자료가 있는 첫날(first)부터이고, 첫날을 모르면 아주 이른 날부터다.
// 실증(화곡): 조회기간을 가장 오래된 날이 아니라 최근 달부터 고르고 싶다.
export function periodPreset(months, end, first = null) {
  if (months === "all") return { start: first || "2000-01-01", end };
  const [year, month] = end.split("-").map(Number);
  return { start: new Date(Date.UTC(year, month - months, 1)).toISOString().slice(0, 10), end };
}
export const PERIOD_PRESETS = [[3, "3개월"], [6, "6개월"], [12, "12개월"], ["all", "전체 기간"]];
// 지금 기간(start~end)과 같은 바로가기의 값. 없으면(직접 고친 기간) null. limit: 고를 수 있는 마지막 날, first: 자료가 있는 첫날.
// 자료가 짧아 여러 바로가기가 같은 기간이 되면 가장 넓은 것(전체 기간)으로 본다.
export function matchingPreset(start, end, limit, first = null) {
  const same = ([months]) => {
    const preset = periodPreset(months, limit, first);
    return (first && preset.start < first ? first : preset.start) === start && preset.end === end;
  };
  return [...PERIOD_PRESETS].reverse().find(same)?.[0] ?? null;
}

// 달별 합계의 전월·전년 같은 달 대비 증감률(%, 소수 첫째 자리)과 전년 같은 달의 값(yoyBase). 비교할 달의 값이 없거나 0이면 null.
// months: "YYYY-MM" 목록, values: 같은 순서의 합계, partial: 조회 기간이 달 중간에서 끊겨 일부만 더한 달(비교하지도, 기준으로 쓰지도 않는다).
// earlier: 조회 기간보다 앞선 달의 합계(Map). 12개월만 조회해도 전년 같은 달과 비교할 수 있게 기준 값을 따로 받는다.
// 실증(광화문): 월별 사용량·요금의 증감률을 보고 싶다.
export function monthlyChanges(months, values, partial = new Set(), earlier = new Map()) {
  const byMonth = new Map(months.map((month, i) => [month, values[i]]));
  const shift = (ym, delta) => {
    const [year, month] = ym.split("-").map(Number);
    return new Date(Date.UTC(year, month - 1 + delta, 1)).toISOString().slice(0, 7);
  };
  // 비교의 기준이 되는 달의 값. 일부만 더한 달은 기준으로 쓰지 않는다.
  const baseValue = (month) => {
    const value = byMonth.has(month) ? byMonth.get(month) : earlier.get(month);
    return partial.has(month) || !Number.isFinite(value) ? null : value;
  };
  const rate = (month, delta) => {
    const now = byMonth.get(month), before = baseValue(shift(month, delta));
    if (partial.has(month) || !Number.isFinite(now) || !before) return null;
    return pct1(now - before, before);
  };
  return months.map((month, i) => ({ month, value: values[i], mom: rate(month, -1), yoy: rate(month, -12), yoyBase: baseValue(shift(month, -12)), partial: partial.has(month) }));
}

// 증감률의 기준(전월, 전년 같은 달)을 조회 기간 밖에서 가져올 때의 기간: 조회 시작 달의 1년 전 1일부터 조회 시작 전날까지.
export function comparisonPeriod(start) {
  const [year, month, day] = start.split("-").map(Number);
  const iso = (date) => date.toISOString().slice(0, 10);
  return { start: iso(new Date(Date.UTC(year - 1, month - 1, 1))), end: iso(new Date(Date.UTC(year, month - 1, day - 1))) };
}

// 조회 기간이 달 중간에서 시작하거나 끝나 일부만 들어간 달. 일 단위로 더하는 값(일일 사용량)의 증감률에서 뺀다.
export function partialMonths(start, end) {
  const [year, month] = end.split("-").map(Number);
  const lastDay = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
  return new Set([start.slice(8) !== "01" && start.slice(0, 7), end !== lastDay && end.slice(0, 7)].filter(Boolean));
}

// 고른 행의 항목별 합계. 값이 없는 칸은 빼고, 모두 없으면 null. 실증(성산): 외부망에서는 Excel 없이 화면에서 합계를 봐야 한다.
export function sumFields(rows, fields) {
  return Object.fromEntries(fields.map((field) => {
    const values = rows.map((row) => row[field]).filter(Number.isFinite);
    return [field, values.length ? values.reduce((a, b) => a + b, 0) : null];
  }));
}

// 표에서 고른 행(chosen)과 그 합계. 고른 행만 더한다(고르지 않으면 합계가 없다). 표 아래에 "선택한 N개 합계"로 보인다.
// rows: 지금 보이는 행, picked: 고른 행의 열쇠(Set), key: 행 → 열쇠. 통계의 월별 내역과 전체 현황의 계량기 목록이 함께 쓴다.
export function pickedSum(rows, picked, key, fields) {
  const chosen = rows.filter((row) => picked.has(key(row)));
  return { chosen, totals: sumFields(chosen, fields) };
}

// 요금 합계에 들어간 청구월의 범위(청구서가 있는 첫 달과 마지막 달). 청구서가 없으면 null.
export function billedMonthRange(rows = []) {
  const months = rows.filter((r) => r.bill_count > 0).map((r) => r.month).sort();
  return months.length ? { first: months[0], last: months.at(-1) } : null;
}

// 요금 그래프의 y축 숫자를 억·만 단위로 짧게 쓴다. 긴 금액 때문에 숫자 칸이 넓어져 x축이 짧아지지 않게 한다.
// 눈금마다 알맞은 단위를 쓴다: 1억 이상은 소수 한 자리(14.9억), 1만 이상은 정수(8,000만), 그 아래는 원 그대로.
// LineChart와 같은 눈금(위·가운데·아래, 반올림한 값)이 서로 다른 글자가 될 때까지만 소수점을 늘린다.
export function compactWonFormatter(values) {
  const range = chartRange(values);
  if (!range) return won;
  const ticks = [range.hi, (range.lo + range.hi) / 2, range.lo].map((t) => Math.round(t));
  const digits = (n) => ({ minimumFractionDigits: n, maximumFractionDigits: n });
  for (let extra = 0; extra <= 3; extra++) {
    const format = (v) => {
      if (!Number.isFinite(v)) return "—";
      if (Math.abs(v) >= 1e8) return `${(v / 1e8).toLocaleString("ko-KR", digits(1 + extra))}억`;
      if (Math.abs(v) >= 1e4) return `${(v / 1e4).toLocaleString("ko-KR", digits(extra))}만`;
      return won(v);
    };
    if (new Set(ticks.map(format)).size === ticks.length) return format;
  }
  return won;
}
