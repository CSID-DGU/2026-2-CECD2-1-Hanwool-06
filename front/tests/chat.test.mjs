import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";
import { chatAnswerBlocks, chatDraftReducer, chatHistoryMessages, chatSourceHref, chatStageText, chatWebHref } from "../src/chat.js";
import { getChatStatus, setCsrfToken, streamChat } from "../src/api.js";
import { buildStations, detailHref, isDetailDate } from "../src/pages/Detail/data.js";

test("sending clears the composer immediately and a failed question can be restored and retried", () => {
  const question = "석촌역의 가장 최근 사용량을 알려 주세요";
  let draft = chatDraftReducer("", { type: "edit", value: ` ${question} ` });
  draft = chatDraftReducer(draft, { type: "send", question });
  assert.equal(draft, "");
  draft = chatDraftReducer(draft, { type: "failed", question });
  assert.equal(draft, question);
  draft = chatDraftReducer(draft, { type: "send", question, retry: true });
  assert.equal(draft, "");
});

test("a delayed failure and retry preserve the next question already being composed", () => {
  const question = "최근 7일 동안 경고가 나온 역을 알려 주세요";
  const nextQuestion = "경복궁역의 주의 횟수는?";
  let draft = chatDraftReducer(question, { type: "send", question });
  draft = chatDraftReducer(draft, { type: "edit", value: nextQuestion });
  draft = chatDraftReducer(draft, { type: "failed", question });
  assert.equal(draft, nextQuestion);
  draft = chatDraftReducer(draft, { type: "send", question, retry: true });
  assert.equal(draft, nextQuestion);
  draft = chatDraftReducer(draft, { type: "failed", question });
  assert.equal(draft, nextQuestion);
  draft = chatDraftReducer(draft, { type: "send", question: nextQuestion });
  assert.equal(draft, "");
});

test("answers group '- ' lines into lists and mark only verdicts and counted numbers", () => {
  const blocks = chatAnswerBlocks("최근 7일 결과입니다.\n둘째 줄\n\n- 온수역: 경고 2건\n- 석촌역: 정상, 1,234.5㎥\n\n아리수 누수위험 역은 없습니다.");
  assert.deepEqual(blocks.map((block) => block.type), ["paragraph", "list", "paragraph"]);
  assert.deepEqual(blocks[0].parts, [{ text: "최근 7일 결과입니다.\n둘째 줄" }]);
  assert.deepEqual(blocks[1].items, [
    [{ text: "온수역: " }, { text: "경고", tone: "alert" }, { text: " " }, { text: "2건", strong: true }],
    [{ text: "석촌역: " }, { text: "정상", tone: "ok" }, { text: ", " }, { text: "1,234.5㎥", strong: true }],
  ]);
  // 지표 이름('아리수 누수위험'), 낱말 안의 판정('비정상'), 당부('주의해'), 기간·날짜 숫자는 표시하지 않는다.
  for (const text of ["아리수 누수위험 역은 없습니다.", "비정상 값", "주의해 주세요", "3개월 동안", "2026-10-23 기준"]) {
    assert.deepEqual(chatAnswerBlocks(text), [{ type: "paragraph", parts: [{ text }] }], text);
  }
  assert.deepEqual(chatAnswerBlocks("주의 11곳")[0].parts, [{ text: "주의", tone: "warn" }, { text: " " }, { text: "11곳", strong: true }]);
  // 비율의 부호도 숫자와 함께 굵게 쓴다. 날짜와 범위의 줄표는 부호가 아니다.
  assert.deepEqual(chatAnswerBlocks("예측 대비 +73.3%, 전주 대비 -6.2%")[0].parts,
    [{ text: "예측 대비 " }, { text: "+73.3%", strong: true }, { text: ", 전주 대비 " }, { text: "-6.2%", strong: true }]);
  assert.deepEqual(chatAnswerBlocks("2026-10-21 10-20%")[0].parts, [{ text: "2026-10-21 10-" }, { text: "20%", strong: true }]);
  assert.deepEqual(chatAnswerBlocks(""), []);
  assert.deepEqual(chatAnswerBlocks("<b>경고</b>")[0].parts.map((part) => part.text).join(""), "<b>경고</b>");
});

test("chat sources link only to the exact server-provided meter and date", () => {
  const source = { meter_id: "meter&a", date: "2026-09-01", href: "#/detail?meter=meter%26a&date=2026-09-01" };
  assert.equal(chatSourceHref(source), source.href);
  assert.equal(chatSourceHref({ ...source, date: null, href: "#/detail?meter=meter%26a" }), "#/detail?meter=meter%26a");
  for (const href of [null, "javascript:alert(1)", "https://example.com/", "//#/detail?meter=meter%26a", "#/users",
    "#/detail?meter=other&date=2026-09-01", "#/detail?meter=meter%26a&date=2026-09-02", "#/detail?meter=meter%26a",
    `${source.href}&meter=other`, `${source.href}&date=2026-09-02`, `${source.href}&next=https://example.com`, `${source.href}#outside`]) {
    assert.equal(chatSourceHref({ ...source, href }), null, String(href));
  }
  assert.equal(chatSourceHref({ ...source, date: "2026-02-30", href: "#/detail?meter=meter%26a&date=2026-02-30" }), null);
  assert.equal(chatSourceHref(null), null);
  assert.equal(chatSourceHref({ ...source, meter_id: null }), null);
});

test("detail links preserve real calendar dates without changing existing meter links", () => {
  assert.equal(detailHref("a&b"), "#/detail?meter=a%26b");
  assert.equal(detailHref("a&b", "2024-02-29"), "#/detail?meter=a%26b&date=2024-02-29");
  for (const value of [null, "2026-02-29", "2026-04-31", "2026-13-01", "2026-9-01", "2026-09-01&meter=other"]) assert.equal(isDetailDate(value), false);
  assert.equal(isDetailDate("2024-02-29"), true);
});

const encoder = new TextEncoder();
const streamOf = (...chunks) => new ReadableStream({ start(controller) { chunks.forEach((chunk) => controller.enqueue(chunk)); controller.close(); } });
const sse = (...events) => encoder.encode(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));

test("chat streams fixed progress stages, then the checked answer, with session CSRF and cancellation", async () => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  const result = { type: "result", conversation_id: "saved-conversation", answer: "확인할 역을 알려 주세요.", sources: [] };
  // 사건이 조각나 오고, 한글 글자가 바이트 중간에서 잘려도 그대로 읽는다
  const bytes = sse({ type: "progress", stage: "classify" }, { type: "progress", stage: "web" }, result);
  const pieces = [bytes.slice(0, 7), bytes.slice(7, 61), bytes.slice(61, bytes.length - 3), bytes.slice(bytes.length - 3)];
  try {
    globalThis.fetch = async (path, options) => { calls.push({ path, ...options }); return { ok: true, status: 200, body: streamOf(...pieces) }; };
    setCsrfToken("chat-csrf");
    const controller = new AbortController();
    const stages = [];
    assert.deepEqual(await streamChat("지난달은요?", "previous-conversation", { signal: controller.signal, onProgress: (stage) => stages.push(stage) }), result);
    assert.deepEqual(stages, ["classify", "web"]);
    await streamChat("오늘 현황을 알려 주세요");
    assert.equal(calls[0].path, "/api/chat/stream");
    assert.equal(calls[0].method, "POST");
    assert.equal(calls[0].credentials, "same-origin");
    assert.equal(calls[0].headers["X-CSRF-Token"], "chat-csrf");
    assert.equal(calls[0].signal, controller.signal);
    assert.deepEqual(JSON.parse(calls[0].body), { message: "지난달은요?", conversation_id: "previous-conversation" });
    assert.deepEqual(JSON.parse(calls[1].body), { message: "오늘 현황을 알려 주세요", conversation_id: null });
    // 대화 한도 같은 오류는 스트림 안에서 상태와 함께 온다
    globalThis.fetch = async () => ({ ok: true, status: 200, body: streamOf(sse({ type: "error", status: 429, detail: "대화는 계정당 한 시간에 20회까지 요청할 수 있습니다." })) });
    await assert.rejects(streamChat("다시 조회"), (error) => error.status === 429 && error.message.startsWith("대화는 계정당"));
    // 스트림을 열기 전의 오류는 평소처럼 읽는다
    globalThis.fetch = async () => ({ ok: false, status: 503, json: async () => ({ detail: "자료 저장소에 연결하지 못했습니다." }) });
    await assert.rejects(streamChat("다시 조회"), (error) => error.status === 503 && error.message === "자료 저장소에 연결하지 못했습니다.");
    // 답 없이 끊기거나 형식이 깨지면 다시 시도하라고 알린다
    globalThis.fetch = async () => ({ ok: true, status: 200, body: streamOf(sse({ type: "progress", stage: "data" })) });
    await assert.rejects(streamChat("다시 조회"), /끝까지 받지 못했습니다/);
    globalThis.fetch = async () => ({ ok: true, status: 200, body: streamOf(encoder.encode("data: {broken\n\n")) });
    await assert.rejects(streamChat("다시 조회"), /형식을 확인하지 못했습니다/);
  } finally { globalThis.fetch = originalFetch; setCsrfToken(); }
});

test("chat stage codes map only to fixed Korean labels", () => {
  assert.equal(chatStageText("classify"), "질문 해석 중…");
  assert.equal(chatStageText("web"), "웹 검색 중…");
  assert.equal(chatStageText("bill"), "청구서 확인 중…");
  assert.equal(chatStageText("compare"), "자료 비교·답변 구성 중…");
  for (const stage of [null, undefined, "constructor", "__proto__", "<b>"]) assert.equal(chatStageText(stage), "질문 보내는 중…");
});

test("chat connection checks use a cancellable authenticated GET and preserve inactive responses", async () => {
  const originalFetch = globalThis.fetch;
  const controller = new AbortController();
  const calls = [];
  try {
    globalThis.fetch = async (path, options) => {
      calls.push({ path, ...options });
      return { ok: true, status: 200, json: async () => ({ active: false }) };
    };
    assert.deepEqual(await getChatStatus(controller.signal), { active: false });
    assert.equal(calls[0].path, "/api/chat/status");
    assert.equal(calls[0].method, "GET");
    assert.equal(calls[0].credentials, "same-origin");
    assert.equal(calls[0].signal, controller.signal);
    assert.equal(calls[0].body, undefined);
    globalThis.fetch = async (_, { signal }) => new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
    const pending = getChatStatus(controller.signal);
    controller.abort();
    await assert.rejects(pending, { name: "AbortError" });
  } finally { globalThis.fetch = originalFetch; }
});

const meter = { id: "meter-a", customer_number: "001", station_id: "station", station_name: "테스트역", office_id: "office", line: "1", active: true, daily_enabled: true };
const data = {
  meters: [meter], offices: [{ id: "office", name: "시험 영업사업소" }], stations: {}, bills: {},
  daily: { "meter-a": { usage: [{ date: "2026-09-01", value: 20 }, { date: "2026-10-01", value: 10 }] } },
  risk: { "meter-a": [{ date: "2026-09-01", pred: 10, actual: 20, residual: 10, severity: "경고" }, { date: "2026-10-01", pred: 10, actual: 10, residual: 0, severity: "정상" }] },
};
const errorDay = { date: "2026-09-01", actual: 0, pred: null, residual: null, err: true, reason: "값 그대로", since: "2026-08-01", days: 32, usual: 10 };

test("error-only risk history stays inspectable without becoming a normal verdict", () => {
  const line = buildStations({}, {}, data.daily, { "meter-a": [errorDay] }, [meter])[0].lines[0];
  assert.equal(line.risk, null);
  assert.equal(line.riskError, true);
  assert.deepEqual(line.riskDays.map((day) => [day.date, day.severity, day.pct, day.note.reason]), [["2026-09-01", "자료 확인", null, "값 그대로"]]);
});

let server, DetailPage;
before(async () => {
  server = await createServer({ server: { middlewareMode: true, ws: false, watch: null }, appType: "custom" });
  DetailPage = (await server.ssrLoadModule("/src/pages/Detail/DetailPage.jsx")).default;
});
after(async () => { await server?.close(); });
const detail = (date, snapshot = data) => renderToStaticMarkup(createElement(DetailPage, { data: snapshot, hash: detailHref("meter-a", date) }));

test("date-linked detail shows the requested day, while an ordinary link still shows latest", () => {
  const earlier = detail("2026-09-01");
  assert.match(earlier, /<input[^>]+type="date"[^>]+value="2026-09-01"/);
  assert.match(earlier, /aria-pressed="true" aria-label="9월 1일 경고"/);
  assert.match(earlier, /예측보다 10톤/);
  assert.match(earlier, /2026년 9월/);
  const latest = detail();
  assert.match(latest, /<input[^>]+type="date"[^>]+value="2026-10-01"/);
  assert.match(latest, /aria-pressed="true" aria-label="10월 1일 정상"/);
  assert.match(latest, /사용량이 예측 범위 안에 있습니다/);
});

test("missing dates and error-only dates never fall back to a newer normal analysis", () => {
  const missing = detail("2026-08-15");
  assert.match(missing, /수집된 사용량이 없어 위험도를 판정하지 않았습니다\(자료 없음\)/);
  assert.match(missing, /<input[^>]+type="date"[^>]+value="2026-08-15"/);
  assert.match(missing, /2026년 8월/);
  assert.doesNotMatch(missing, /사용량이 예측 범위 안에 있습니다/);
  const onlyError = detail("2026-09-01", { ...data, risk: { "meter-a": [errorDay] } });
  assert.match(onlyError, /원격검침 값이 그대로라\(0톤\) 판정하지 않았습니다/);
  assert.match(onlyError, /aria-pressed="true" aria-label="9월 1일 자료 확인"/);
  const noAnalysis = detail("2026-09-01", { ...data, risk: {} });
  assert.match(noAnalysis, /사용량 20톤은 수집됐지만 이 날의 위험도 판정은 없습니다/);   // 사용량은 있고 판정만 없는 날
  assert.match(noAnalysis, /2026년 9월/);
});

test("web search sources open only server-checked https addresses, and never through the internal link rule", () => {
  const web = { id: "s9", kind: "web", label: "단수 안내", url: "https://example.go.kr/notice/1", href: null, meter_id: null, date: null };
  assert.equal(chatWebHref(web), "https://example.go.kr/notice/1");
  assert.equal(chatSourceHref(web), null);
  for (const url of ["http://example.go.kr/a", "javascript:alert(1)", "https://user:pass@example.go.kr/", "//example.go.kr/a",
    `https://example.go.kr/${"a".repeat(500)}`, "", null]) {
    assert.equal(chatWebHref({ ...web, url }), null, String(url));
  }
  assert.equal(chatWebHref({ ...web, kind: "snapshot" }), null);
  assert.equal(chatWebHref({ id: "s1", kind: "snapshot", href: "#/detail?meter=a&date=2026-10-23", meter_id: "a", date: "2026-10-23" }), null);
});

// 지난 대화를 다시 열 때: 서버가 준 질문·답 목록만 화면에 올린다.
test("a reopened conversation keeps only well-formed questions and answers", () => {
  const source = { id: "s1", label: "동부역 운영 자료", kind: "snapshot" };
  assert.deepEqual(chatHistoryMessages({ messages: [{ role: "user", content: "동부역 현황" }, { role: "assistant", content: "경고입니다.", sources: [source] }] }),
    [{ role: "user", content: "동부역 현황" }, { role: "assistant", content: "경고입니다.", sources: [source] }]);
  // 출처가 목록이 아니면 빈 목록으로 본다
  assert.deepEqual(chatHistoryMessages({ messages: [{ role: "assistant", content: "답", sources: "x" }] }), [{ role: "assistant", content: "답", sources: [] }]);
  for (const broken of [null, {}, { messages: "x" }, { messages: [] }, { messages: [{ role: "system", content: "x" }] }, { messages: [{ role: "user", content: 3 }] }]) {
    assert.equal(chatHistoryMessages(broken), null);
  }
});
