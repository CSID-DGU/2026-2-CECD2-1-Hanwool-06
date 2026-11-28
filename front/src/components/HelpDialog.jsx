import { useEffect, useRef, useState } from "react";
import { helpTopicFor, helpTopics } from "../help.js";

// 오른쪽 위 "도움말"로 여는 창. 왼쪽에서 주제를 고르고, 처음에는 지금 보는 화면(hash)의 주제를 보여 준다.
// 내용은 help.js의 글을 그대로 그린다. user의 역할에 따라 보이는 주제가 다르다.
export default function HelpDialog({ user, hash, onClose }) {
  const dialog = useRef(null);
  const pressedOutside = useRef(false);
  const topics = helpTopics(user);
  const [picked, setPicked] = useState(() => helpTopicFor(hash));
  const topic = topics.find((item) => item.id === picked) || topics[0];
  useEffect(() => { dialog.current.showModal(); }, []);
  // 창 바깥(배경)을 누르면 닫는다. 창 안에서 글자를 끌어 선택하다 바깥에서 놓은 경우는 닫지 않는다(업무 요약과 같다).
  return <dialog ref={dialog} className="ag-dialog help-dialog" onCancel={onClose} aria-labelledby="help-title"
    onMouseDown={(event) => { pressedOutside.current = event.target === event.currentTarget; }}
    onClick={(event) => { if (pressedOutside.current && event.target === event.currentTarget) onClose(); }}>
    <header className="dialog-head">
      <h2 id="help-title">도움말</h2>
      <button type="button" className="dialog-close" onClick={onClose} aria-label="닫기">×</button>
    </header>
    <div className="help-body">
      <nav className="help-topics" aria-label="도움말 주제">
        {topics.map((item) => <button key={item.id} type="button" aria-current={item.id === topic.id ? "true" : undefined} onClick={() => setPicked(item.id)}>{item.title}</button>)}
      </nav>
      {/* key: 주제를 바꾸면 내용을 맨 위부터 보여 준다 */}
      <article key={topic.id} className="help-topic" tabIndex={0} aria-labelledby="help-topic-title">
        <h3 id="help-topic-title">{topic.title}</h3>
        {topic.sections.map((section) => <section key={section.heading}>
          <h4>{section.heading}</h4>
          {section.terms ? <dl>{section.items.map((item) => {
            const at = item.indexOf(": ");
            return <div key={item}><dt>{item.slice(0, at)}</dt><dd>{item.slice(at + 2)}</dd></div>;
          })}</dl>
            : section.ordered ? <ol>{section.items.map((item) => <li key={item}>{item}</li>)}</ol>
            : <ul>{section.items.map((item) => <li key={item}>{item}</li>)}</ul>}
        </section>)}
      </article>
    </div>
    <footer className="dialog-actions">
      <span className="form-hint">더 궁금한 것은 오른쪽 아래 물샘이에게 묻거나 오류 보고로 문의하세요.</span>
      <button type="button" className="secondary-button" onClick={onClose}>닫기</button>
    </footer>
  </dialog>;
}
