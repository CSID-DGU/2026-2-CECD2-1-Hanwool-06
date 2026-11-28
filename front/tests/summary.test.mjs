import test from "node:test";
import assert from "node:assert/strict";
import { arisuAlerts, mailResult, testMailChoices } from "../src/summary.js";

// 실증: '발송 완료'로 뜨는데 메일을 받지 못했다는 보고. 화면이 아는 것은 메일 서버가 받아 줬다는 것까지다.
test("a mail the server accepted is reported as handed over, with who it went to and what to do if it does not arrive", () => {
  const sent = mailResult({ sent: true, to: ["a@example.com", "b@example.com"] });
  assert.equal(sent.ok, true);
  assert.match(sent.message, /메일 서버에 전달했습니다/);
  assert.match(sent.message, /a@example\.com, b@example\.com/);
  assert.match(sent.message, /스팸함/);
  assert.doesNotMatch(sent.message, /보냈습니다/);   // 받았다는 뜻으로 읽히는 말은 쓰지 않는다
});

test("a failed or partly refused mail shows the server's reason", () => {
  assert.deepEqual(mailResult({ sent: false, reason: "메일 서버 로그인에 실패해 보내지 못했습니다." }),
    { ok: false, sent: false, message: "메일 서버 로그인에 실패해 보내지 못했습니다." });
  const partial = mailResult({ sent: false, to: ["a@example.com"], reason: "일부 담당자에게는 보내지 못했습니다." });
  assert.equal(partial.sent, true);   // 한 사람에게라도 갔으면 다음 발송 때 다시 묻는다
  assert.match(partial.message, /일부 담당자에게는 보내지 못했습니다\. 전달한 주소: a@example\.com/);
  assert.equal(mailResult({}).message, "메일을 보내지 못했습니다.");
});

// 실증(태릉): 17일 12시 아리수 누수위험 '주의'가 16일 기준 업무 요약에는 없었다.
test("the summary lists meters whose Arisu card shows a leak warning or a meter fault, with the card's own time", () => {
  const card = (changes) => ({ leak_status: "안전", meter_status: null, realtime_usage: 3, updated_at: "2026-11-17 00:00",
    collected_at: "2026-11-17T12:00:05+09:00", readings: [{ date: "2026-11-16", measured_at: "2026-11-17 00:00", status: "정상" }], ...changes });
  const arisu = { a: card({ leak_status: "주의" }), b: card({}), c: card({ leak_status: "경고" }),
    d: card({ leak_status: null, meter_status: "계량기 장애로 인해 원격검침 정보를 제공할 수 없습니다." }) };
  const stations = { a: { 역명: "사가정역7" }, b: { 역명: "면목역7" }, c: { 역명: "태릉입구역6" }, d: { 역명: "먹골역7" } };
  const items = arisuAlerts(arisu, stations);
  assert.deepEqual(items.map((item) => [item.meterId, item.name, item.leak.text, item.leak.tone]),
    [["c", "태릉입구역 6호선", "경고", "alert"], ["a", "사가정역 7호선", "주의", "warn"], ["d", "먹골역 7호선", "—", "unknown"]]);
  assert.equal(items[0].time, "11/17 00:00 기준, 11/17 12:00 확인");
  assert.equal(items[2].meter.tone, "alert");
  assert.deepEqual(arisuAlerts(undefined, stations), []);
  // 그날 사용분이 진행 중인 카드는 기준 시각 대신 진행 중인 날을 적는다
  const inProgress = arisuAlerts({ a: card({ leak_status: "주의", updated_at: "2026-11-18 00:00" }) }, stations);
  assert.equal(inProgress[0].time, "11/17 진행 중, 11/17 12:00 확인");
});

// ---- 실증에서 나온 작은 화면 보완 ----
import { noVerdictText } from "../src/pages/Detail/data.js";
import { billedMonthRange, matchingPreset, officeLines, PERIOD_PRESETS, periodPreset } from "../src/pages/statisticsData.js";

// 광화문: 자료 없는 날짜를 누를 수 없어 자료 없음·분석 대기 안내를 볼 수 없었다. 세 상태를 문구로 가른다.
test("a day without a verdict says whether usage is missing, collected but unjudged, or not judged yet", () => {
  const usage = [{ date: "2026-11-10", value: 0 }, { date: "2026-11-17", value: 12.5 }];
  assert.match(noVerdictText("2026-11-09", usage, "2026-11-16"), /수집된 사용량이 없어.*자료 없음/);
  assert.match(noVerdictText("2026-11-10", usage, "2026-11-16"), /사용량 0톤은 수집됐지만/);   // 0톤도 수집된 값이다
  assert.match(noVerdictText("2026-11-17", usage, "2026-11-16"), /사용량 12\.5톤.*분석 대기/);
  assert.match(noVerdictText("2026-11-18", usage, "2026-11-16"), /아직 수집·판정 전.*분석 대기/);
});

// 종로: 사업소를 골라도 호선이 1~8 전부 나왔다.
test("line choices follow the meters of the chosen office", () => {
  const meters = [{ office_id: "종로", line: "1" }, { office_id: "종로", line: "3" }, { office_id: "종로", line: "1" },
    { office_id: "태릉", line: "7" }, { office_id: "태릉", line: "6", deleted_at: "2026-01-01" }, { office_id: "태릉", line: "" }];
  assert.deepEqual(officeLines(meters, "종로"), ["1", "3"]);
  assert.deepEqual(officeLines(meters, "태릉"), ["7"]);
  assert.deepEqual(officeLines(meters, ""), ["1", "3", "7"]);
});

// 화곡: 조회기간을 최근 달부터 고르고 싶다. 바로가기는 3·6·12개월과 전체 기간 네 가지다.
test("period shortcuts cover the last 3, 6 or 12 months from the first day of a month, or the whole period", () => {
  assert.deepEqual(PERIOD_PRESETS.map(([, label]) => label), ["3개월", "6개월", "12개월", "전체 기간"]);
  assert.deepEqual(periodPreset(3, "2026-01-15"), { start: "2025-11-01", end: "2026-01-15" });
  assert.deepEqual(periodPreset(6, "2026-11-28"), { start: "2026-06-01", end: "2026-11-28" });
  assert.deepEqual(periodPreset(12, "2026-11-28"), { start: "2025-12-01", end: "2026-11-28" });
  // 전체 기간은 자료가 있는 첫날부터. 첫날을 모르면 아주 이른 날부터 조회한다.
  assert.deepEqual(periodPreset("all", "2026-11-28", "2024-03-05"), { start: "2024-03-05", end: "2026-11-28" });
  assert.deepEqual(periodPreset("all", "2026-11-28"), { start: "2000-01-01", end: "2026-11-28" });
});

// 바로가기는 날짜 칸 옆의 한 덩어리 버튼이고, 지금 기간과 같은 것이 눌린 모양으로 보인다(전에는 날짜 칸 위에 글자 링크로 떠 있었다).
test("the shortcut that equals the chosen period is shown as pressed", async () => {
  assert.equal(matchingPreset("2026-09-01", "2026-11-28", "2026-11-28", "2024-03-05"), 3);
  assert.equal(matchingPreset("2025-12-01", "2026-11-28", "2026-11-28", "2024-03-05"), 12);
  assert.equal(matchingPreset("2024-03-05", "2026-11-28", "2026-11-28", "2024-03-05"), "all");
  assert.equal(matchingPreset("2026-09-02", "2026-11-28", "2026-11-28", "2024-03-05"), null);   // 직접 고친 기간
  // 자료가 석 달도 안 되면 모든 바로가기가 같은 기간이 된다. 그때는 전체 기간으로 본다.
  assert.equal(matchingPreset("2026-10-10", "2026-11-28", "2026-11-28", "2026-10-10"), "all");
  await rendering(async (render) => {
    const html = await render("/src/components/PeriodShortcuts.jsx", { active: 6, onPick() {} });
    assert.match(html, /role="group" aria-label="기간 바로가기"/);
    assert.deepEqual([...html.matchAll(/aria-pressed="(true|false)">([^<]+)</g)].map((m) => [m[2], m[1]]),
      [["3개월", "false"], ["6개월", "true"], ["12개월", "false"], ["전체 기간", "false"]]);
  });
});

// 태릉: 통계의 요금 합계가 어느 청구월의 것인지 화면에 없다.
test("the billed-month range names the first and last months that have a bill", () => {
  const rows = [{ month: "2026-08", bill_count: 0 }, { month: "2026-09", bill_count: 2 }, { month: "2026-11", bill_count: 1 }, { month: "2026-12", bill_count: 0 }];
  assert.deepEqual(billedMonthRange(rows), { first: "2026-09", last: "2026-11" });
  assert.equal(billedMonthRange([{ month: "2026-08", bill_count: 0 }]), null);
});

// 화곡: 역별 월 총사용량을 찾고 싶다. 통계는 사업소·호선 단위로만 묶였다.
import { stationOptions, statRowKey } from "../src/pages/statisticsData.js";
import { exportMeters } from "../src/exportNames.js";
test("statistics offer the stations of the chosen office and line, and a chosen station narrows what is exported", () => {
  const meters = [
    { id: "a", station_id: "s1", station_name: "종로3가역", office_id: "종로", line: "1" },
    { id: "b", station_id: "s1", station_name: "종로3가역", office_id: "종로", line: "3" },
    { id: "c", station_id: "s2", station_name: "면목역", office_id: "태릉", line: "7" },
    { id: "d", station_id: "s3", station_name: "폐지역", office_id: "태릉", line: "7", deleted_at: "2026-01-01" },
  ];
  assert.deepEqual(stationOptions(meters), [{ value: "s2", label: "면목역 7호선", keywords: "면목역" }, { value: "s1", label: "종로3가역 1·3호선", keywords: "종로3가역" }]);
  assert.deepEqual(stationOptions(meters, "종로", "3").map((option) => option.label), ["종로3가역 3호선"]);
  assert.deepEqual(stationOptions(meters, "태릉").map((option) => option.value), ["s2"]);
  assert.deepEqual(exportMeters(meters, { station_id: "s1" }).map((m) => m.id), ["a", "b"]);
  assert.deepEqual(exportMeters(meters, { station_id: "s1", line: "3" }).map((m) => m.id), ["b"]);
  // 같은 달·사업소·호선이라도 역이나 계량기가 다르면 다른 행이다
  const base = { month: "2026-08", office_id: "o", line: "1" };
  assert.equal(new Set([base, { ...base, station_id: "s1" }, { ...base, station_id: "s1", meter_id: "a" }, { ...base, station_id: "s1", meter_id: "b" }].map(statRowKey)).size, 4);
});

// 성산: 외부망에서는 Excel 없이 화면에서 고른 값의 합계를 봐야 한다(통계의 월별 내역, 전체 현황의 계량기 목록).
import { pickedSum } from "../src/pages/statisticsData.js";
test("a table sums only the picked rows", () => {
  const rows = [{ id: "a", usage: 3 }, { id: "b", usage: 4.5 }, { id: "c", usage: null }];
  const key = (row) => row.id;
  // 고르지 않으면 더할 것이 없다. 합계 줄은 "선택한 0개 합계"로 시작해 고르는 대로 바뀐다.
  assert.deepEqual(pickedSum(rows, new Set(), key, ["usage"]), { chosen: [], totals: { usage: null } });
  assert.deepEqual(pickedSum(rows, new Set(["a", "b", "c"]), key, ["usage"]).totals, { usage: 7.5 });
  // 지금 보이지 않는 행(다른 조건에서 고른 것)은 더하지 않는다
  assert.deepEqual(pickedSum(rows, new Set(["b", "zzz"]), key, ["usage"]), { chosen: [rows[1]], totals: { usage: 4.5 } });
  assert.deepEqual(pickedSum(rows, new Set(["c"]), key, ["usage"]).totals, { usage: null });
});

// 원인 분석은 저장된다. 저장된 것(매일 08:30의 자동 분석 포함)은 업무 요약을 열자마자 보이고, 결과가 보이는 동안 누르면 새로 분석한다.
import { causeAction, savedCause } from "../src/summary.js";
test("a saved analysis is shown at once, and the cause button re-runs only when a result is on screen", () => {
  assert.deepEqual(causeAction(undefined), { label: "원인 분석", refresh: false });
  assert.deepEqual(causeAction({ loading: true }), { label: "분석 중…", refresh: false });
  assert.deepEqual(causeAction({ data: { primary_cause: "누수" } }), { label: "다시 분석", refresh: true });
  // 실패한 뒤 다시 누르는 것은 재시도다. 저장된 분석을 덮어쓰지 않는다.
  assert.deepEqual(causeAction({ error: "연결 실패" }), { label: "다시 분석", refresh: false });
  assert.deepEqual(causeAction({ data: { error: "서비스 준비 중" } }), { label: "다시 분석", refresh: false });
  // 업무 요약이 함께 준 저장된 분석: 원인 한 줄만 펼쳐 보이고(compact), 버튼은 "다시 분석"이다
  const saved = { analysis: { primary_cause: "누수" }, saved: { at: "2026-11-29T23:31:00+00:00", by: "", auto: true } };
  const cause = savedCause({ saved_analysis: saved });
  assert.deepEqual(cause, { data: saved.analysis, saved: saved.saved, compact: true });
  assert.deepEqual(causeAction(cause), { label: "다시 분석", refresh: true });
  assert.equal(savedCause({ saved_analysis: null }), undefined);
});

// 화면 조각을 실제로 그려 확인한다(상세 화면 테스트와 같은 방식).
async function rendering(run) {
  const { createServer } = await import("vite");
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const server = await createServer({ server: { middlewareMode: true, ws: false, watch: null }, appType: "custom" });
  try { await run(async (path, props) => renderToStaticMarkup(createElement((await server.ssrLoadModule(path)).default, props))); }
  finally { await server.close(); }
}

test("the bill shows the deposit accounts read from that bill, and says so when it has none", async () => {
  await rendering(async (render) => {
    const bill = (ym, extra = {}) => ({ id: `a:${ym}:정기분`, ym, year: Number(ym.slice(0, 4)), month: Number(ym.slice(5)), gubun: "정기분", 납부금액: 1000, 사용량: 10, ...extra });
    const accounts = [{ 은행: "신한은행", 계좌: "561-000-00000001" }, { 은행: "우체국", 계좌: "700000-01-000001" }];
    const data = (bills) => ({
      meters: [{ id: "a", customer_number: "000000001", station_id: "s", station_name: "테스트역", line: "1", provider: "arisu", active: 1, daily_enabled: 0 }],
      bills: { a: { bills } }, daily: {}, risk: {}, status: {},
    });
    const withAccounts = await render("/src/pages/Detail/DetailPage.jsx", { data: data([bill("2026-09"), bill("2026-10", { 입금전용계좌: accounts })]), hash: "#/detail?meter=a" });
    assert.match(withAccounts, /입금전용계좌/);
    assert.match(withAccounts, /신한은행<\/span><b>561-000-00000001<\/b>/);
    assert.match(withAccounts, /우체국<\/span><b>700000-01-000001<\/b>/);
    assert.match(withAccounts, /예금주 서울아리수/);
    // 계좌를 읽지 못한 청구서에는 다른 청구서의 계좌를 대신 보이지 않고, 없다고 알린다
    const without = await render("/src/pages/Detail/DetailPage.jsx", { data: data([bill("2026-09", { 입금전용계좌: accounts }), bill("2026-10")]), hash: "#/detail?meter=a" });
    assert.match(without, /이 청구서에는 아직 입금계좌 정보가 없습니다/);   // "읽지 못했습니다"는 오류로 읽혔다
    assert.match(without, /정보 업데이트/);
    assert.doesNotMatch(without, /561-000-00000001/);
  });
});

// 같은 달의 사용량과 요금을 5년 치 나란히 본다(사용량은 비슷한데 요금만 달라진 달을 찾는다). 청구월별 평균 그래프를 대신한다.
test("the bill compares the same month over five years by usage and by amount", async () => {
  await rendering(async (render) => {
    const bill = (ym, amount, usage) => ({ id: `a:${ym}:정기분`, ym, year: Number(ym.slice(0, 4)), month: Number(ym.slice(5)), gubun: "정기분", 납부금액: amount, 사용량: usage });
    const data = { meters: [{ id: "a", customer_number: "000000001", station_id: "s", station_name: "테스트역", line: "1", provider: "arisu", active: 1, daily_enabled: 0 }],
      bills: { a: { bills: [bill("2025-10", 1000, 10), bill("2026-10", 1500, 10)] } }, daily: {}, risk: {}, status: {} };
    const page = await render("/src/pages/Detail/DetailPage.jsx", { data, hash: "#/detail?meter=a" });
    assert.match(page, /최근 5년 동월 사용량/);
    assert.match(page, /최근 5년 동월 요금.*전년 대비 <b>\+50\.0%<\/b>/s);   // 사용량은 그대로인데 요금은 50% 늘었다
    assert.doesNotMatch(page, /청구월별 평균 사용량/);
  });
});

// "전월 대비"가 두 번 나와 어느 값의 증감률인지 알 수 없었다. 사용량과 요금을 묶음으로 나누고, 묶음 머리글에 이름과 단위를 한 번만 적는다.
test("the monthly table groups its columns under usage and amount, each named once with its unit", async () => {
  await rendering(async (render) => {
    const row = (value, mom, yoy, yoyBase, partial = false) => ({ value, mom, yoy, yoyBase, partial });
    const props = { months: ["2026-10", "2026-11"], usage: [row(100, null, 25, 80), row(50, null, null, 56, true)], fee: [row(1000, -13.2, 0, 1000), row(1200, 20, -4.4, 1255)] };
    const html = await render("/src/pages/MonthlyChanges.jsx", props);
    assert.match(html, /<th rowSpan="2">월<\/th><th colSpan="4"[^>]*>일일 사용량 \(톤\)<\/th><th colSpan="4"[^>]*>청구 요금 \(원\)<\/th>/);
    assert.equal(html.match(/>전월 대비</g).length, 2);          // 묶음마다 한 번, 그 묶음의 머리글 아래에
    assert.doesNotMatch(html, /전년 같은 달 \((톤|원)\)/);       // 단위는 묶음 머리글에만
    assert.match(html, /<td class="num stats-group-start">50<small>일부<\/small><\/td><td class="num">—<\/td><td class="num">—<\/td><td class="num">56<\/td>/);
    assert.match(html, /<td class="num stats-group-start">1,200<\/td><td class="num">\+20\.0%<\/td><td class="num">-4\.4%<\/td><td class="num">1,255<\/td>/);
    const billing = await render("/src/pages/MonthlyChanges.jsx", { ...props, billingOnly: true });
    assert.doesNotMatch(billing, /일일 사용량/);                  // 청구 전용만 조회하면 요금 묶음만
  });
});

test("the meter list has a checkbox per row and a sum row for usage or paid amount", async () => {
  await rendering(async (render) => {
    const stations = [
      { id: "a", name: "가역", displayName: "가역1", customerNo: "001", lines: ["1"], office: "종로", risk: "ok", usage: 3, delta: 6.3, dailyDate: "2026-11-16", riskDate: "2026-11-16", latestBillMonth: "2026-10", latestBillAmount: 1000 },
      { id: "b", name: "나역", displayName: "나역1", customerNo: "002", lines: ["1"], office: "종로", risk: "warn", usage: 4.5, delta: -6.2, dailyDate: "2026-11-16", riskDate: "2026-11-16", latestBillMonth: "2026-10", latestBillAmount: 2500 },
    ];
    const daily = await render("/src/pages/Dashboard/components/StationTable.jsx", { stations });
    assert.equal(daily.match(/type="checkbox"/g).length, 3);   // 모두 선택 + 행마다 하나
    assert.match(daily, /aria-label="가역 가역1 선택"/);
    assert.match(daily, /<tfoot>.*선택한 0개 합계.*<td class="num">—<\/td>.*<\/tfoot>/s);   // 고르기 전: 0개, 값은 빈칸
    assert.doesNotMatch(daily, /보이는 \d+개 합계|고른 행만 더합니다/);
    const billing = await render("/src/pages/Dashboard/components/StationTable.jsx", { stations, billingOnly: true });
    assert.match(billing, /<tfoot>.*선택한 0개 합계.*<td class="num">—<\/td>.*<\/tfoot>/s);
    const empty = await render("/src/pages/Dashboard/components/StationTable.jsx", { stations: [] });
    assert.doesNotMatch(empty, /<tfoot>/);
  });
});

test("the statistics form lets a station be searched, between the line and the meter", async () => {
  await rendering(async (render) => {
    const data = { offices: [{ id: "종로", name: "종로" }], meters: [{ id: "a", customer_number: "1", station_id: "s1", station_name: "종로3가역", office_id: "종로", line: "1" }], daily: {}, bills: {}, status: {} };
    const page = await render("/src/pages/StatisticsPage.jsx", { data });
    assert.match(page, /호선.*<span>역<\/span>.*<span>계량기<\/span>/s);
  });
});

test("calendar days without a verdict can be opened up to today, the unplaced-station list says when it is empty", async () => {
  await rendering(async (render) => {
    const calendar = await render("/src/pages/Detail/RiskCalendar.jsx", { days: [{ date: "2026-11-10", severity: "정상" }], selected: "2026-11-10", onSelect() {}, today: "2026-11-12" });
    assert.match(calendar, /class="dt-cal-day is-empty" aria-pressed="false" aria-label="11월 11일 판정 없음"/);   // 누를 수 있다
    assert.match(calendar, /disabled="" aria-pressed="false" aria-label="11월 13일 판정 없음"/);   // 아직 오지 않은 날은 막는다
    const station = { id: "m1", stationId: "s1", name: "가역", risk: "ok", dataMode: "daily", lines: ["1"] };
    const placed = await render("/src/pages/Dashboard/components/MapPanel.jsx", { stationMap: new Map([["m1", station]]), locations: { s1: { x: 10, y: 10 } } });
    assert.match(placed, /노선도에 위치가 없는 역은 없습니다/);
    const unplaced = await render("/src/pages/Dashboard/components/MapPanel.jsx", { stationMap: new Map([["m1", station]]), locations: {} });
    assert.match(unplaced, /노선도에 위치가 없는 역 1개/);
    assert.doesNotMatch(unplaced, /위치가 없는 역은 없습니다/);
  });
});

import { comparisonPeriod, monthlyChanges, partialMonths, sumFields } from "../src/pages/statisticsData.js";

// 광화문: 통계에서 월별 사용량·요금의 전월·전년 동기 대비 증감률을 보고 싶다.
test("monthly changes compare with the previous month and the same month a year before, and stay blank without a usable base", () => {
  const changes = monthlyChanges(["2025-11", "2026-09", "2026-10", "2026-11"], [100, 0, 50, 120]);
  assert.deepEqual(changes.map((c) => [c.month, c.mom, c.yoy]),
    [["2025-11", null, null], ["2026-09", null, null], ["2026-10", null, null], ["2026-11", 140, 20]]);   // 10월의 전월(9월)은 0이라 비율이 없다
  assert.equal(monthlyChanges(["2026-01", "2026-02"], [null, 10])[1].mom, null);
  assert.equal(monthlyChanges(["2025-12", "2026-01"], [3, 2])[1].mom, -33.3);   // 해를 넘는 전월
});

// 12개월만 조회해도 전년 같은 달과 비교한다: 조회 기간 앞의 값(earlier)을 기준으로 쓰고, 전년 같은 달의 값(yoyBase)도 함께 준다.
test("monthly changes use months before the queried period as a base and report last year's value", () => {
  const earlier = new Map([["2025-10", 80], ["2025-11", 100], ["2026-09", 40]]);
  const changes = monthlyChanges(["2026-10", "2026-11"], [50, 120], new Set(), earlier);
  assert.deepEqual(changes.map((c) => [c.mom, c.yoy, c.yoyBase]), [[25, -37.5, 80], [140, 20, 100]]);
  assert.deepEqual(monthlyChanges(["2026-10"], [50]).map((c) => [c.yoy, c.yoyBase]), [[null, null]]);   // 전년 값이 없으면 비운다
  // 비교용 자료의 기간: 조회 시작 달의 1년 전 1일부터 조회 시작 전날까지
  assert.deepEqual(comparisonPeriod("2026-01-01"), { start: "2025-01-01", end: "2025-12-31" });
  assert.deepEqual(comparisonPeriod("2026-03-15"), { start: "2025-03-01", end: "2026-03-14" });
});

// 성산: 외부망에서는 Excel을 쓸 수 없어 고른 값의 합계를 화면에서 봐야 한다.
test("sums of chosen rows skip blanks and stay blank when nothing has a value", () => {
  const rows = [{ usage_ton: 1.5, billed_won: 1000 }, { usage_ton: null, billed_won: 2500 }, { usage_ton: 2, billed_won: null }];
  assert.deepEqual(sumFields(rows, ["usage_ton", "billed_won", "bill_count"]), { usage_ton: 3.5, billed_won: 3500, bill_count: null });
});

// 조회 기간이 달 중간에서 끊긴 달(대개 진행 중인 이번 달)은 일부만 더한 값이라, 그 달의 증감률도 그 달을 기준으로 한 증감률도 내지 않는다.
test("a month only partly inside the queried period is never compared", () => {
  const cut = monthlyChanges(["2026-09", "2026-10", "2026-11"], [90, 100, 50], new Set(["2026-11"]));
  assert.deepEqual(cut.map((c) => [c.mom, c.partial]), [[null, false], [11.1, false], [null, true]]);
  assert.equal(monthlyChanges(["2026-10", "2026-11"], [100, 50], new Set(["2026-10"]))[1].mom, null);
  assert.deepEqual([...partialMonths("2026-10-15", "2026-11-16")], ["2026-10", "2026-11"]);
  assert.deepEqual([...partialMonths("2026-10-01", "2026-11-30")], []);
  assert.deepEqual([...partialMonths("2026-02-01", "2026-02-28")], []);
});

// 서버 관리자가 본인에게 보내는 시험 메일: 알림 메일이 실제로 도착하는지 실험하는 용도라 총괄·사업소 관리자에게는 보이지 않는다.
test("the account page offers the test mail only to a server admin", async () => {
  const { createServer } = await import("vite");
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const server = await createServer({ server: { middlewareMode: true, ws: false, watch: null }, appType: "custom" });
  try {
    const { PasswordPage } = await server.ssrLoadModule("/src/components/AuthPanels.jsx");
    const account = (user) => renderToStaticMarkup(createElement(PasswordPage, { user: { name: "홍길동", email: "me@example.com", ...user }, onChanged() {} }));
    const admin = account({ role: "superadmin", server_admin: true });
    assert.match(admin, /시험 메일 보내기/);
    assert.match(admin, /me@example\.com/);
    assert.doesNotMatch(account({ role: "superadmin", server_admin: false }), /시험 메일/);
    assert.doesNotMatch(account({ role: "office_admin", server_admin: false }), /시험 메일/);
    assert.doesNotMatch(account({ role: "superadmin", server_admin: true, must_change_password: true }), /시험 메일/);   // 임시 비밀번호 상태에서는 서버가 거절한다
  } finally { await server.close(); }
});

test("the test mail result tells a server admin where to look and what a missing mail means", () => {
  const sent = mailResult({ sent: true, to: ["me@example.com"] }, "받은편지함과 스팸함을 확인하세요.");
  assert.equal(sent.message, "메일 서버에 전달했습니다 (받는 주소: me@example.com). 받은편지함과 스팸함을 확인하세요.");
});

// 시험 메일에서 고를 수 있는 것: 오늘(최신 분석일)의 주의·경고 하나, 또는 이상징후 내용이 없는 기본 시험 문구.
test("the test mail offers today's caution and alert items first, then the plain test text", () => {
  const summary = { 기준일: "2026-11-16", items: [
    { meter_id: "a", 역명: "면목역7", 심각도: "경고", pct: 217.4, likely_data_error: false },
    { meter_id: "b", 역명: "종로3가역1", 심각도: "주의", pct: -40, likely_data_error: false },
    { meter_id: "c", 역명: "사가정역7", 심각도: "자료 확인", pct: null, likely_data_error: true },   // 자료 확인은 알림을 보낼 수 없다
  ] };
  assert.deepEqual(testMailChoices(summary), [
    { value: "a", label: "경고 · 면목역 7호선 (2026-11-16, 예측 대비 +217.4%)" },
    { value: "b", label: "주의 · 종로3가역 1호선 (2026-11-16, 예측 대비 -40.0%)" },
    { value: "", label: "기본 시험 문구 (이상징후 내용 없이)" },
  ]);
  assert.deepEqual(testMailChoices(null), [{ value: "", label: "기본 시험 문구 (이상징후 내용 없이)" }]);
  assert.deepEqual(testMailChoices({ 기준일: "2026-11-16", items: [] }).map((choice) => choice.value), [""]);
});
