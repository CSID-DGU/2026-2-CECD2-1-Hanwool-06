// 화면 안 도움말(오른쪽 위 "도움말"). 사용 설명서(2026-10-27)에서 날마다 쓰는 것만 추리고, 그 뒤에 바뀐 화면에 맞춰 고쳐 썼다.
// 실증(23): 메뉴를 찾기 어렵고 화면 안에 도움말이 없다.
// - 글은 글자 그대로 그린다(HTML이 아니다). 화면의 메뉴·버튼 이름은 화면에 적힌 그대로 쓴다.
// - only: "admin"은 총괄·서버 관리자, "server"는 서버 관리자에게만 보인다. 주제에도, 묶음에도 붙일 수 있다.
// - ordered: 순서가 있는 절차. terms: "이름: 설명" 꼴이라 이름을 굵게 그린다.
// 화면이나 제한(횟수·길이·시각)을 바꾸면 도움말 글(help.json)도 함께 고친다.
// 글은 help.json에 둔다. 물샘이(챗봇)도 같은 파일을 읽어 사용법 질문에 답한다(back/rag/retrieval.py).
import HELP from "./help.json" with { type: "json" };

export const HELP_TOPICS = HELP;

const allowed = (item, user) => !item.only || (item.only === "admin" ? user?.role === "superadmin" : Boolean(user?.server_admin));

// 이 계정이 볼 수 있는 주제와 묶음.
export function helpTopics(user) {
  return HELP_TOPICS.filter((topic) => allowed(topic, user))
    .map((topic) => ({ ...topic, sections: topic.sections.filter((section) => allowed(section, user)) }))
    .filter((topic) => topic.sections.length);
}

// 지금 보는 화면에 맞는 주제. 도움말을 열면 이 주제부터 보인다.
export function helpTopicFor(hash = "") {
  const routes = [["#/detail", "detail"], ["#/statistics", "statistics"], ["#/meters", "meters"], ["#/users", "users"], ["#/account", "account"]];
  return routes.find(([prefix]) => hash.startsWith(prefix))?.[1] || "overview";
}
