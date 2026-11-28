"""NCP에 등록된 문서와 화면 도움말의 작은 어휘 검색. 문서 내용은 지시문이 아닌 인용 자료다."""
from __future__ import annotations

import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from .storage import ChatStorageError, decode_json

# 화면 오른쪽 위 "도움말"의 글. 물샘이도 이 파일에서 사용법·메뉴 위치·판정 기준을 찾으므로 버킷에 문서를 올리지 않아도 답한다.
# 실증(종로·태릉): 자료가 어느 메뉴에 있는지, 사용법과 판정 기준을 물었더니 "참고할 안내문이 없다"고 했다.
HELP_FILE = Path(__file__).resolve().parents[2] / 'front/src/help.json'


def _terms(text):
    words = set(re.findall(r'[가-힣a-z0-9]{2,}', text.lower()))
    words -= {'알려줘', '알려주세요', '관련', '대한', '있는', '해주세요', '어떻게', '무엇', '어떤', '경우'}
    grams = {word[i:i + 2] for word in words for i in range(len(word) - 1)}
    return words, grams


def _score(query, text):
    words, grams = _terms(query)
    other_words, other_grams = _terms(text)
    exact = words & other_words
    overlap = grams & other_grams
    if not exact and len(overlap) < 2:
        return 0
    score = (len(exact) * 2 + len(overlap)) / max(1, len(words) * 2 + len(grams))
    return score if score >= .18 else 0


@lru_cache(maxsize=2)
def _help_sections(stamp):
    """도움말의 묶음마다 (주제 id, 순번, 제목, 글, 볼 수 있는 계정). stamp(파일 수정 시각)가 바뀌면 다시 읽는다."""
    topics = json.loads(HELP_FILE.read_text(encoding='utf-8'))
    return [(topic['id'], number, f"도움말: {topic['title']} · {section['heading']}", '\n'.join(section['items']),
             section.get('only') or topic.get('only'))
            for topic in topics for number, section in enumerate(topic['sections'])]


def help_matches(query, office_ids):
    """질문과 맞는 도움말 묶음. 총괄·서버 관리자용 묶음은 전체 범위 계정(office_ids=None)에만 주고,
    서버 관리자 전용 묶음은 물샘이로는 누구에게도 주지 않는다. 파일을 읽을 수 없으면 빈 목록이다."""
    try:
        sections = _help_sections(HELP_FILE.stat().st_mtime_ns)
    except (OSError, ValueError, KeyError, TypeError):
        return []
    matches = []
    for topic, number, title, text, only in sections:
        if only == 'server' or only == 'admin' and office_ids is not None:
            continue
        score = _score(query, title + '\n' + text)
        if score:
            matches.append({'title': title, 'text': text[:1400], 'score': score, 'document': f'help/{topic}',
                            'section': (number, 0), 'kind': 'manual', 'help': True})
    return matches


def _ranked(matches):
    # 점수가 같으면 등록 문서(현장 지침)가 화면 도움말보다 먼저다.
    return sorted(matches, key=lambda row: (-row['score'], bool(row.get('help')), row['document'], row['section']))[:3]


def retrieve(store, query, kind, office_ids, meters):
    helps = help_matches(query, office_ids) if kind == 'manual' else []
    raw = store.read('rag/index.json', 128 * 1024, optional=True)
    if raw is None:
        return {'registered': bool(helps), 'matches': _ranked(helps)}
    index = decode_json(raw)
    docs = index.get('documents') if isinstance(index, dict) else None
    if not isinstance(docs, list) or len(docs) > 24:
        raise ChatStorageError('invalid_corpus_index')
    allowed = {m['id']: m for m in meters}
    matches, registered = [], False
    for doc in docs:
        if not isinstance(doc, dict) or doc.get('kind') != kind:
            continue
        scopes = doc.get('office_ids')
        if scopes is not None and (not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)):
            continue
        if kind == 'case' and not scopes:
            continue
        if scopes is not None and office_ids is not None and not set(scopes).intersection(office_ids):
            continue
        key, title = doc.get('key'), doc.get('title')
        suffix = r'manuals/[A-Za-z0-9_./-]+\.md' if kind == 'manual' else r'cases/[A-Za-z0-9_./-]+\.jsonl'
        if not isinstance(key, str) or not re.fullmatch(suffix, key) or '..' in key.split('/') or not isinstance(title, str):
            raise ChatStorageError('invalid_corpus_index')
        registered = True
        payload = store.read('rag/' + key, 512 * 1024, sha256=doc.get('sha256'))
        try:
            body = payload.decode('utf-8-sig')
        except UnicodeError as exc:
            raise ChatStorageError('invalid_document') from exc
        if kind == 'manual':
            # 긴 문서도 실제로 일치한 문단을 인용하므로 앞부분만 잘라 관련 내용을 잃지 않는다.
            chunks = [part for part in re.split(r'\n\s*\n', body) if part.strip()]
            for number, chunk in enumerate(chunks[:1000]):
                for offset in range(0, len(chunk), 1200):
                    text = chunk[offset:offset + 1400]
                    score = _score(query, title + '\n' + text)
                    if score:
                        matches.append({'title': title[:200], 'text': text, 'score': score,
                                        'document': key, 'section': (number, offset), 'kind': 'manual'})
        else:
            lines = body.splitlines()
            if len(lines) > 2000:
                raise ChatStorageError('corpus_too_large')
            for number, line in enumerate(lines):
                if not line.strip():
                    continue
                row = decode_json(line.encode())
                if not isinstance(row, dict) or row.get('verified') is not True:
                    continue
                meter = allowed.get(row.get('meter_id'))
                # 색인의 범위와 사례의 사업소, 현재 계량기 권한이 모두 일치해야 한다.
                if not meter or row.get('office_id') != meter['office_id'] or row['office_id'] not in scopes:
                    continue
                if office_ids is not None and row['office_id'] not in office_ids:
                    continue
                day = row.get('date')
                try:
                    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                        continue
                except ValueError:
                    continue
                text = row.get('text')
                if not isinstance(text, str) or not text.strip() or not isinstance(row.get('source'), str) or not row['source'].strip():
                    continue
                title = row.get('title') if isinstance(row.get('title'), str) else doc['title']
                score = _score(query, title + '\n' + text)
                if score:
                    matches.append({'title': title[:200], 'text': text[:1400], 'score': score,
                                    'document': key, 'section': number, 'kind': 'case',
                                    'meter_id': meter['id'], 'date': day})
    return {'registered': registered or bool(helps), 'matches': _ranked(matches + helps)}
