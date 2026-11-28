// 화면 안 도움말(실증 23: 메뉴를 찾기 어렵고 화면 안에 도움말이 없다).
import test from "node:test";
import assert from "node:assert/strict";
import { HELP_TOPICS, helpTopicFor, helpTopics } from "../src/help.js";

const office = { role: "office_admin", server_admin: false };
const chief = { role: "superadmin", server_admin: false };
const server = { role: "superadmin", server_admin: true };
const text = (topics) => JSON.stringify(topics);

test("help topics are complete, uniquely named, and written as plain text", () => {
  assert.equal(new Set(HELP_TOPICS.map((topic) => topic.id)).size, HELP_TOPICS.length);
  for (const topic of HELP_TOPICS) {
    assert.ok(topic.title && topic.sections.length, topic.id);
    for (const section of topic.sections) {
      assert.ok(section.heading && section.items.length, `${topic.id}: ${section.heading}`);
      for (const item of section.items) assert.ok(typeof item === "string" && item.trim() && !/[<>]/.test(item), `${topic.id}: ${item}`);
      if (section.terms) for (const item of section.items) assert.ok(item.indexOf(": ") > 0, `${topic.id}: ${item}`);   // "이름: 설명" 꼴
    }
  }
});

test("help shows only what the account can use", () => {
  const ids = (user) => helpTopics(user).map((topic) => topic.id);
  assert.ok(!ids(office).includes("users"));          // 사용자 관리는 총괄·서버 관리자만
  assert.ok(ids(chief).includes("users") && ids(server).includes("users"));
  assert.doesNotMatch(text(helpTopics(office)), /시험 메일/);   // 시험 메일은 서버 관리자만
  assert.doesNotMatch(text(helpTopics(chief)), /시험 메일/);
  assert.match(text(helpTopics(server)), /시험 메일/);
  assert.doesNotMatch(text(helpTopics(office)), /노선도에서 고르기/);   // 노선도 위치 지정은 총괄·서버 관리자만
  assert.match(text(helpTopics(chief)), /노선도에서 고르기/);
  // 권한에 따라 묶음을 빼도 빈 주제는 남기지 않는다
  for (const user of [office, chief, server]) for (const topic of helpTopics(user)) assert.ok(topic.sections.length, topic.id);
});

test("help opens on the topic of the screen being viewed", () => {
  const topic = (hash) => helpTopicFor(hash);
  assert.equal(topic(""), "overview");
  assert.equal(topic("#/"), "overview");
  assert.equal(topic("#/detail?meter=a&date=2026-11-16"), "detail");
  assert.equal(topic("#/statistics"), "statistics");
  assert.equal(topic("#/meters"), "meters");
  assert.equal(topic("#/users"), "users");
  assert.equal(topic("#/account"), "account");
  for (const id of ["overview", "detail", "statistics", "meters", "users", "account"]) assert.ok(HELP_TOPICS.some((item) => item.id === id), id);
});

test("help states the current rules of the screens, not the old ones", () => {
  const all = text(helpTopics(server));
  assert.match(all, /\+73\.3%/);            // 비율은 부호와 소수 첫째 자리
  assert.match(all, /지난 대화/);            // 물샘이 대화는 계정에 남는다
  assert.match(all, /묶는 단위/);            // 통계의 역·계량기 단위
  assert.match(all, /매일 08:30부터 그날의 주의·경고를 자동으로 분석/);   // 원인 분석은 자동으로 해 두고 저장된다
  assert.match(all, /원인 분석이 있으면 메일에 함께/);                      // 알림 메일에 원인 분석이 실린다
  assert.match(all, /시간대별/);              // 실증(동묘): 심야 사용량을 물었다. 하루 단위만 있다는 것을 알린다
  assert.match(all, /입금전용계좌/);          // 청구서에 입금계좌가 나온다
  assert.match(all, /상위 3%/);               // 실증(태릉): 정상 범위와 판정 기준을 물었다
  assert.match(all, /사용법이나 판정 기준도 물샘이/);   // 물샘이가 이 도움말로 사용법 질문에 답한다
  assert.match(all, /인근 사업소\(조회 전용\)/);        // 인근 사업소의 역은 조회만 한다(back/api/neighbors.py)
  assert.match(all, /3개월·6개월·12개월·전체 기간/);    // 기간 바로가기
  assert.match(all, /선택한 N개 합계/);                 // 합계 줄은 고른 행만 더한다
  assert.match(all, /모두 삭제/);                       // 지난 대화는 30일을 기다리지 않고 바로 지울 수 있다
  assert.match(all, /최근 5년 동월 요금/);              // 청구서의 비교 그래프
  assert.doesNotMatch(all, /최근 13개월|보이는 행 전체의 합계|청구월별 평균|바꾼 까닭|저장된 분석 보기|일일 사용량 합계:/);   // 바뀌기 전의 문장
  assert.doesNotMatch(all, /로그아웃하면 화면의 대화가 지워집니다\./);   // 설명서의 옛 문장
});

test("the help dialog lists the topics and shows the one for the current screen", async () => {
  const { createServer } = await import("vite");
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const vite = await createServer({ server: { middlewareMode: true, ws: false, watch: null }, appType: "custom" });
  try {
    const { default: HelpDialog } = await vite.ssrLoadModule("/src/components/HelpDialog.jsx");
    const markup = renderToStaticMarkup(createElement(HelpDialog, { user: office, hash: "#/statistics", onClose() {} }));
    assert.match(markup, /<h2 id="help-title">도움말<\/h2>/);
    assert.match(markup, /aria-current="true"[^>]*>통계</);
    assert.match(markup, /<h3[^>]*>통계<\/h3>/);
    assert.match(markup, /묶는 단위/);
    assert.doesNotMatch(markup, />사용자 관리</);
  } finally { await vite.close(); }
});
