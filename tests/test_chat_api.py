"""대화의 인증·소유권·권한 변경·동시 요청을 외부 호출 없이 검증한다."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from back.api import auth, chat_agent, config, db, main


class ChatApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(config, 'APP_DB_PATH', Path(self.temp.name) / 'chat.sqlite3'),
                        patch.object(config, 'OPENAI_API_KEY', 'mock'), patch.object(config, 'COOKIE_SECURE', False),
                        patch.object(chat_agent, 'OpenAI')]
        for item in self.patches:
            item.start()
        db.init_db()
        with db.connect() as c:
            for office in ('east', 'west'):
                c.execute('INSERT INTO offices VALUES(?,?)', (office, office))
            c.execute("INSERT INTO stations VALUES('station','동부역',NULL,NULL)")
            c.execute('''INSERT INTO meters(id,provider,customer_number,station_id,office_id,display_name,created_at,updated_at)
                         VALUES('private-meter','arisu','private-customer','station','east','동부역',?,?)''', (db.now(), db.now()))
            for user_id in (1, 2):
                c.execute('''INSERT INTO users(id,email,name,password_hash,role,created_at)
                             VALUES(?,?,?,'unused','office_admin',?)''', (user_id, f'{user_id}@example.com', '담당자', db.now()))
                c.execute('INSERT INTO office_members VALUES(?,?)', (user_id, 'east'))
                c.execute('INSERT INTO sessions VALUES(?,?,?,?)', (auth.token_hash(f'session-{user_id}'), user_id, f'csrf-{user_id}', time.time() + 3600))
        self.client = TestClient(main.app, base_url='http://localhost')
        self.client.cookies.set(auth.COOKIE, 'session-1')
        self.client.headers['X-CSRF-Token'] = 'csrf-1'
        self.run_patch = patch.object(chat_agent, '_run', side_effect=self.answer)
        self.runner = self.run_patch.start()

    def tearDown(self):
        self.run_patch.stop()
        self.client.close()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    @staticmethod
    def answer(client, message, conversation, deadline, progress=None):
        if progress:
            progress('classify')
            progress('data')
        return ({'answer': '동부역 기준 자료입니다.' + ' 자세한 내용은 출처를 확인하세요.' * 60, 'sources': [], 'domain': 'IN_SCOPE',
                 'intent': 'STATION_STATUS', 'generated_by': 'none'},
                {'station': '동부역', 'date': '2026-08-31', 'meters': {'meter_a': 'private-meter'}})

    def post(self, message='동부역 현황', conversation_id=None):
        return self.client.post('/api/chat', json={'message': message, 'conversation_id': conversation_id})

    @staticmethod
    def events(response):
        return [json.loads(block[len('data: '):]) for block in response.text.split('\n\n') if block.startswith('data: ')]

    def test_stream_sends_fixed_stage_codes_then_the_checked_answer_unbuffered(self):
        response = self.client.post('/api/chat/stream', json={'message': '동부역 현황'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers['content-type'].startswith('text/event-stream'))
        self.assertEqual(response.headers['x-accel-buffering'], 'no')   # nginx가 모았다 보내지 않는다
        self.assertNotIn('content-encoding', response.headers)          # gzip도 모았다 보내지 않는다(답이 1KB를 넘어도)
        events = self.events(response)
        self.assertEqual([event['stage'] for event in events[:-1]], ['classify', 'data'])
        self.assertEqual((events[-1]['type'], len(events[-1]['conversation_id'])), ('result', 32))
        self.assertTrue(events[-1]['answer'].startswith('동부역 기준 자료입니다.'))
        self.assertNotIn('private-meter', response.text)
        # 대화 소유권·한도 같은 오류는 스트림 안에서 상태와 함께 보낸다
        foreign = self.events(self.client.post('/api/chat/stream', json={'message': '동부역 현황', 'conversation_id': 'f' * 32}))
        self.assertEqual([(event['type'], event['status']) for event in foreign], [('error', 404)])
        # 입력·인증 오류는 스트림을 열기 전에 평소처럼 답한다
        self.assertEqual(self.client.post('/api/chat/stream', json={'message': '   '}).status_code, 422)
        self.client.headers.pop('X-CSRF-Token')
        self.assertEqual(self.client.post('/api/chat/stream', json={'message': '동부역 현황'}).status_code, 403)

    def test_status_requires_login_and_a_usable_account_before_openai(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/chat/status').status_code, 401)
        self.client.cookies.set(auth.COOKIE, 'session-1')
        with db.connect() as c:
            c.execute('UPDATE users SET must_change_password=1 WHERE id=1')
        self.assertEqual(self.client.get('/api/chat/status').status_code, 403)
        chat_agent.OpenAI.assert_not_called()

    def test_status_returns_only_active_shares_cache_and_preserves_public_health(self):
        with patch.object(chat_agent, '_status_cache', None):
            self.client.headers.pop('X-CSRF-Token')
            active = self.client.get('/api/chat/status')
            self.assertEqual(active.status_code, 200)
            self.assertEqual(active.json(), {'active': True})
            self.assertEqual(active.headers['cache-control'], 'no-store')
            self.client.cookies.set(auth.COOKIE, 'session-2')
            self.assertEqual(self.client.get('/api/chat/status').json(), {'active': True})
            chat_agent.OpenAI.assert_called_once()
            with patch.object(config, 'OPENAI_API_KEY', ''):
                self.assertEqual(self.client.get('/api/chat/status').json(), {'active': False})
            chat_agent.OpenAI.return_value.__enter__.return_value.models.retrieve.side_effect = RuntimeError('private-key')
            inactive = self.client.get('/api/chat/status')
            self.assertEqual(inactive.status_code, 200)
            self.assertEqual(inactive.json(), {'active': False})
            self.assertNotIn('private-key', inactive.text)
            self.client.cookies.clear()
            self.assertEqual(self.client.get('/api/health').json(), {'ok': True, 'setup_required': False})
            self.runner.assert_not_called()

    def test_input_authentication_csrf_and_foreign_conversation_fail_before_openai(self):
        for body in ({'message': ''}, {'message': '   '}, {'message': 'a' * 2001},
                     {'message': 'x\x00'}, {'message': 'x', 'history': []},
                     {'message': 'x', 'conversation_id': 'not-an-id'}):
            self.assertEqual(self.client.post('/api/chat', json=body).status_code, 422)
        self.assertEqual(self.post(conversation_id='f' * 32).status_code, 404)
        chat_agent.OpenAI.assert_not_called()
        self.client.headers.pop('X-CSRF-Token')
        self.assertEqual(self.post().status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.post().status_code, 401)

    def test_owner_context_persists_and_foreign_id_is_hidden(self):
        first = self.post().json()
        self.assertEqual(len(first['conversation_id']), 32)
        second = self.post('전날은?', first['conversation_id'])
        self.assertEqual(second.status_code, 200, second.text)
        previous = self.runner.call_args.args[2]
        self.assertEqual(previous['context']['date'], '2026-08-31')
        self.assertEqual(previous['messages'][0]['content'], '동부역 현황')
        with db.connect() as c:
            audit = json.loads(c.execute("SELECT details FROM audit_log WHERE action='chat_complete' LIMIT 1").fetchone()[0])
            self.assertNotIn('answer', audit)
            self.assertNotIn('동부역', json.dumps(audit, ensure_ascii=False))
        self.client.cookies.set(auth.COOKIE, 'session-2')
        self.client.headers['X-CSRF-Token'] = 'csrf-2'
        count = chat_agent.OpenAI.call_count
        missing, foreign = self.post(conversation_id='a' * 32), self.post(conversation_id=first['conversation_id'])
        self.assertEqual((missing.status_code, missing.json()), (foreign.status_code, foreign.json()))
        self.assertEqual(count, chat_agent.OpenAI.call_count)

    def test_reassigned_deactivated_deleted_meter_or_scope_clears_history(self):
        for change in ("UPDATE meters SET office_id='west'", 'UPDATE meters SET active=0',
                       "UPDATE meters SET deleted_at='2026-09-01'", "UPDATE office_members SET office_id='west' WHERE user_id=1",
                       "UPDATE meters SET provider='other'", "UPDATE meters SET customer_number='replacement-customer'"):
            with self.subTest(change=change):
                with db.connect() as c:
                    c.execute("UPDATE meters SET office_id='east',active=1,deleted_at=NULL,provider='arisu',customer_number='private-customer'")
                    c.execute("UPDATE office_members SET office_id='east' WHERE user_id=1")
                first = self.post().json()
                with db.connect() as c:
                    c.execute(change)
                second = self.post('왜 경고야?', first['conversation_id'])
                self.assertEqual(second.status_code, 200, second.text)
                previous = self.runner.call_args.args[2]
                self.assertEqual(previous['context'], {})
                self.assertEqual(previous['messages'], [])

    def test_changed_scope_during_generation_cannot_commit_answer(self):
        def changed(*args):
            result = self.answer(*args)
            with db.connect() as c:
                c.execute("UPDATE meters SET office_id='west'")
            return result
        self.runner.side_effect = changed
        result = self.post()
        self.assertEqual(result.status_code, 409, result.text)
        with db.connect() as c:
            row = c.execute('SELECT * FROM chat_conversations').fetchone()
            self.assertEqual(json.loads(row['messages']), [])
            self.assertEqual(row['lease_until'], 0)

    def test_concurrent_turn_is_rejected_and_expired_lease_recovers(self):
        first = self.post().json()
        conversation = chat_agent._acquire(1, first['conversation_id'])
        self.assertEqual(self.post(conversation_id=first['conversation_id']).status_code, 409)
        with db.connect() as c:
            c.execute('UPDATE chat_conversations SET lease_until=?', (time.time() - 1,))
        self.assertEqual(self.post('전날은?', first['conversation_id']).status_code, 200)
        chat_agent._release(conversation)
        with db.connect() as c:
            self.assertEqual(len(json.loads(c.execute('SELECT messages FROM chat_conversations').fetchone()[0])), 4)

    def test_rate_limit_and_bounded_history(self):
        conversation_id = None
        for _ in range(20):
            result = self.post('현황 ' * 500, conversation_id)
            self.assertEqual(result.status_code, 200, result.text)
            conversation_id = result.json()['conversation_id']
        self.assertEqual(self.post(conversation_id=conversation_id).status_code, 429)
        with db.connect() as c:
            messages = json.loads(c.execute('SELECT messages FROM chat_conversations').fetchone()[0])
            self.assertLessEqual(len(messages), 8)
            self.assertLessEqual(sum(len(item['content']) for item in messages), chat_agent.MAX_HISTORY_CHARS)

    def test_api_failure_releases_lease_without_secret_details(self):
        self.runner.side_effect = RuntimeError('private-api-key')
        result = self.post()
        self.assertEqual(result.status_code, 502)
        self.assertNotIn('private-api-key', result.text)
        with db.connect() as c:
            self.assertEqual(c.execute('SELECT lease_until FROM chat_conversations').fetchone()[0], 0)

    def test_api_real_tool_loop_uses_only_remote_facts_and_persists_followup_date(self):
        self.run_patch.stop()
        with db.connect() as c:
            c.execute('UPDATE meters SET daily_enabled=1')
        snapshot = {'version': 'remote-version', 'manifest': {'generated_at': '2026-09-01T00:00:00Z'},
                    'daily': {'private-customer': {'usage': [{'date': '2026-08-31', 'value': 7}], 'ridership': []}},
                    'risk': {'private-customer': [{'date': '2026-08-31', 'actual': 7, 'pred': 24.504, 'residual': -17.504, 'severity': '경고'},
                                                  {'date': '2026-08-30', 'actual': 15, 'pred': 10, 'severity': '주의'}]}}
        store = Mock()
        store.snapshot.return_value = snapshot
        sent = []
        def model_response(day, text):
            classified = {'domain': 'IN_SCOPE', 'intent': 'STATION_STATUS', 'stations': ['동부역'], 'line': None, 'date': day,
                          'start_date': None, 'end_date': None, 'needs_clarification': False}
            call = {'type': 'function_call', 'name': 'get_station_status', 'call_id': 'call_status',
                    'arguments': json.dumps({'station': '동부역', 'meter_ref': None, 'line': None, 'date': day})}
            final = {'answer': text, 'source_ids': ['s1'], 'is_hypothesis': False}
            return [SimpleNamespace(output_text=json.dumps(classified), output=[], status='completed'),
                    SimpleNamespace(output_text='', output=[call], status='completed'),
                    SimpleNamespace(output_text=json.dumps(final), output=[], status='completed')]
        replies = model_response('2026-08-31', '동부역 사용량은 7톤으로 예측 24.504톤보다 71.4% 낮으며 경고입니다.') + \
                  model_response('2026-08-30', '동부역 사용량은 15톤이며 주의입니다.')
        def create(**kwargs):
            sent.append(json.loads(json.dumps(kwargs)))
            return replies.pop(0)
        chat_agent.OpenAI.return_value.responses.create.side_effect = create
        with patch('back.rag.tools.RemoteStore', return_value=store), \
             patch('back.api.catalog.data_sources', side_effect=AssertionError('local snapshots are forbidden')) as local:
            first = self.post()
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIn('7톤', first.json()['answer'])
            self.assertIn('71.4% 낮으며', first.json()['answer'])
            self.assertEqual(first.json()['generated_by'], config.OPENAI_MODEL)
            second = self.post('전날은?', first.json()['conversation_id'])
            self.assertEqual(second.status_code, 200, second.text)
            self.assertIn('15톤', second.json()['answer'])
            self.assertEqual(second.json()['sources'][0]['date'], '2026-08-30')
            self.assertEqual(second.json()['sources'][0]['meter_id'], 'private-meter')
            local.assert_not_called()
        self.assertNotIn('private-customer', json.dumps(sent))
        self.assertNotIn('private-meter', json.dumps(sent))
        self.assertEqual(json.loads(sent[3]['input'])['context']['date'], '2026-08-31')
        with db.connect() as c:
            context = json.loads(c.execute('SELECT context FROM chat_conversations').fetchone()[0])
            self.assertEqual(context['date'], '2026-08-30')

    def test_past_conversations_are_kept_per_account_and_can_be_reopened(self):
        # 실증(5): 로그아웃하거나 새로 고치면 물샘이와 나눈 대화가 사라졌다. 화면에 보였던 질문·답·출처를 계정별로 남기고 다시 열 수 있게 한다.
        source = {'id': 's1', 'label': '동부역 운영 자료', 'kind': 'snapshot', 'meter_id': 'private-meter', 'date': '2026-08-31',
                  'href': '#/detail?meter=private-meter&date=2026-08-31', 'summary': '경고'}
        self.runner.side_effect = lambda *args, **kwargs: ({'answer': '동부역은 경고입니다.', 'sources': [source], 'domain': 'IN_SCOPE',
                                                           'intent': 'STATION_STATUS', 'generated_by': 'none'}, {'station': '동부역'})
        first = self.post('동부역 현황').json()['conversation_id']
        self.post('전날은?', first)
        second = self.post('고객번호 000000071 사용량').json()['conversation_id']
        listed = self.client.get('/api/chat/conversations').json()['conversations']
        self.assertEqual([(item['id'], item['title'], item['turns']) for item in listed],
                         [(second, '고객번호 [고객번호] 사용량', 1), (first, '동부역 현황', 2)])   # 최근 대화부터, 고객번호는 남기지 않는다
        self.assertTrue(all(item['updated_at'] for item in listed))
        opened = self.client.get(f'/api/chat/conversations/{first}').json()
        self.assertEqual(opened, {'conversation_id': first, 'messages': [
            {'role': 'user', 'content': '동부역 현황'}, {'role': 'assistant', 'content': '동부역은 경고입니다.', 'sources': [source]},
            {'role': 'user', 'content': '전날은?'}, {'role': 'assistant', 'content': '동부역은 경고입니다.', 'sources': [source]}]})
        # 다른 계정에는 보이지 않는다
        other = TestClient(main.app, base_url='http://localhost')
        other.cookies.set(auth.COOKIE, 'session-2')
        self.assertEqual(other.get('/api/chat/conversations').json()['conversations'], [])
        self.assertEqual(other.get(f'/api/chat/conversations/{first}').status_code, 404)
        other.close()
        self.assertEqual(self.client.get('/api/chat/conversations/not-an-id').status_code, 404)
        # 30일 동안 쓰지 않아 정리된 대화는 기록도 함께 지운다
        with db.connect() as c:
            c.execute('UPDATE chat_conversations SET updated_at=0 WHERE id=?', (second,))
        self.post('이어서 질문', first)
        self.assertEqual([item['id'] for item in self.client.get('/api/chat/conversations').json()['conversations']], [first])
        with db.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM chat_turns WHERE conversation_id=?', (second,)).fetchone()[0], 0)
            # 담당 사업소가 바뀌면 그 전의 대화는 목록에서 빠진다
            c.execute("UPDATE office_members SET office_id='west' WHERE user_id=1")
        self.assertEqual(self.client.get('/api/chat/conversations').json()['conversations'], [])
        self.assertEqual(self.client.get(f'/api/chat/conversations/{first}').status_code, 404)

    def test_past_conversations_can_be_deleted_at_once_one_by_one_or_all(self):
        # 지난 대화는 30일 뒤에 지워지지만, 기다리지 않고 바로 지울 수 있어야 한다. 화면의 기록과 모델에 다시 보내던 문맥을 함께 지운다.
        first = self.post('동부역 현황').json()['conversation_id']
        second = self.post('동부역 어제 사용량').json()['conversation_id']
        third = self.post('동부역 이번 주').json()['conversation_id']
        other = TestClient(main.app, base_url='http://localhost')
        other.cookies.set(auth.COOKIE, 'session-2')
        other.headers['X-CSRF-Token'] = 'csrf-2'
        theirs = other.post('/api/chat', json={'message': '동부역 현황', 'conversation_id': None}).json()['conversation_id']
        listed = lambda client: [item['id'] for item in client.get('/api/chat/conversations').json()['conversations']]
        # 하나만 지운다
        deleted = self.client.delete(f'/api/chat/conversations/{first}')
        self.assertEqual((deleted.status_code, deleted.json()), (200, {'deleted': 1}))
        self.assertEqual(listed(self.client), [third, second])
        self.assertEqual(self.client.get(f'/api/chat/conversations/{first}').status_code, 404)
        self.assertEqual(self.post('전날은?', first).status_code, 404)   # 지운 대화는 이어지지 않는다
        with db.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM chat_conversations WHERE id=?', (first,)).fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM chat_turns WHERE conversation_id=?', (first,)).fetchone()[0], 0)
        # 남의 대화는 지워지지 않고, 이미 지운 대화를 또 지워도 오류가 아니다
        self.assertEqual(self.client.delete(f'/api/chat/conversations/{theirs}').json(), {'deleted': 0})
        self.assertEqual(self.client.delete(f'/api/chat/conversations/{first}').json(), {'deleted': 0})
        self.assertEqual(listed(other), [theirs])
        self.assertEqual(self.client.delete('/api/chat/conversations/not-an-id').status_code, 404)
        self.assertEqual(self.client.delete(f'/api/chat/conversations/{second}', headers={'X-CSRF-Token': 'wrong'}).status_code, 403)
        # 답을 쓰는 중인 대화는 지우지 않는다(끝난 답이 지운 대화에 다시 쌓이지 않게)
        writing = chat_agent._acquire(1, second)
        self.assertEqual(self.client.delete(f'/api/chat/conversations/{second}').status_code, 409)
        self.assertEqual(self.client.delete('/api/chat/conversations').status_code, 409)
        self.assertEqual(listed(self.client), [third, second])
        chat_agent._release(writing)
        # 모두 지운다: 내 대화만
        self.assertEqual(self.client.delete('/api/chat/conversations').json(), {'deleted': 2})
        self.assertEqual(listed(self.client), [])
        self.assertEqual(listed(other), [theirs])
        with db.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM chat_conversations WHERE user_id=1').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM chat_turns WHERE user_id=1').fetchone()[0], 0)
            # 누가 언제 지웠는지만 남는다(대화 내용은 남지 않는다)
            self.assertEqual([(r['target'], json.loads(r['details'])) for r in c.execute(
                "SELECT target,details FROM audit_log WHERE actor_id=1 AND action='chat_delete' ORDER BY id")],
                [(first, {'conversations': 1}), ('all', {'conversations': 2})])
        other.close()

    def test_api_billing_question_about_an_office_compares_two_months_from_the_bills_in_the_database(self):
        # 실증(태릉)의 실제 질문. 청구서는 NCP 스냅샷이 아니라 통계 화면이 읽는 서버 DB에서 읽는다.
        self.run_patch.stop()
        with db.connect() as c:
            c.execute("UPDATE offices SET name='태릉영업사업소' WHERE id='east'")
            for period, paid in (('2026-08', 1100000), ('2026-10', 1234560)):
                c.execute('INSERT INTO bills(id,meter_id,period,gubun,payload,source) VALUES(?,?,?,?,?,?)',
                          (f'private-meter:{period}:정기분', 'private-meter', period, '정기분', json.dumps({'ym': period, '사용량': 30, '납부금액': paid}), 'test'))
        classified = {'domain': 'IN_SCOPE', 'intent': 'BILLING', 'stations': [], 'line': None, 'date': None,
                      'start_date': None, 'end_date': None, 'needs_clarification': False}
        call = {'type': 'function_call', 'name': 'get_billing', 'call_id': 'call_bill', 'arguments': json.dumps(
            {'meter_ref': None, 'station': None, 'line': None, 'office': '태릉영업사업소', 'start_month': '2026-08', 'end_month': '2026-10'})}
        text = '태릉영업사업소의 2026년 10월 청구 요금은 1,234,560원으로 2026년 8월 1,100,000원보다 134,560원(+12.2%) 많습니다.'
        replies = [SimpleNamespace(output_text=json.dumps(classified), output=[], status='completed'),
                   SimpleNamespace(output_text='', output=[call], status='completed'),
                   SimpleNamespace(output_text=json.dumps({'answer': text, 'source_ids': ['s1'], 'is_hypothesis': False}), output=[], status='completed')]
        sent = []
        def create(**kwargs):
            sent.append(json.loads(json.dumps(kwargs)))
            return replies.pop(0)
        chat_agent.OpenAI.return_value.responses.create.side_effect = create
        with patch('back.rag.tools.RemoteStore', return_value=Mock()) as store:
            response = self.post('태릉영업사업소의 10월 수도요금과 8월 수도요금 전체 총계 비교해줘')
            self.assertEqual(response.status_code, 200, response.text)
            store.return_value.snapshot.assert_not_called()
        self.assertEqual((response.json()['answer'], response.json()['intent']), (text, 'BILLING'))
        self.assertEqual([(source['kind'], source['href'], source['label']) for source in response.json()['sources']],
                         [('bill', None, '태릉영업사업소 청구 요금 2026-08~2026-10')])
        self.assertIn('2026년 10월 1,234,560원 (+12.2%)', response.json()['sources'][0]['summary'])
        for private in ('private-customer', 'private-meter'):
            self.assertNotIn(private, json.dumps(sent, ensure_ascii=False))

    def test_a_typed_customer_number_pins_that_meter_and_stays_out_of_the_model_and_the_stored_history(self):
        # 실증(동대문): "을지로4가5역(고객번호 000000071)의 사용량"에 역과 날짜를 다시 물었다. 고객번호는 서버가 담당 범위의 계량기로 바꾼다.
        self.run_patch.stop()
        with db.connect() as c:
            c.execute("UPDATE meters SET daily_enabled=1, customer_number='000000071'")
            c.execute("""INSERT INTO meters(id,provider,customer_number,station_id,office_id,display_name,daily_enabled,created_at,updated_at)
                         VALUES('other-meter','arisu','000000072','station','east','동부역 화장실',1,?,?)""", (db.now(), db.now()))
            c.execute("INSERT INTO stations VALUES('station-w','서부역',NULL,NULL)")
            c.execute("""INSERT INTO meters(id,provider,customer_number,station_id,office_id,display_name,daily_enabled,created_at,updated_at)
                         VALUES('west-meter','arisu','000999999','station-w','west','서부역',1,?,?)""", (db.now(), db.now()))
        day = lambda actual, severity, date='2026-08-31': {'date': date, 'actual': actual, 'pred': 10, 'residual': actual - 10, 'severity': severity}
        snapshot = {'version': 'remote-version', 'manifest': {'generated_at': '2026-09-01T00:00:00Z'},
                    'daily': {number: {'usage': [{'date': '2026-08-31', 'value': value}], 'ridership': []} for number, value in (('000000071', 7), ('000000072', 3))},
                    'risk': {'000000071': [day(7, '경고'), day(15, '주의', '2026-08-30')], '000000072': [day(3, '정상'), day(4, '정상', '2026-08-30')]}}
        store = Mock()
        store.snapshot.return_value = snapshot
        sent = []
        def model_response(station, date, text):
            classified = {'domain': 'IN_SCOPE', 'intent': 'STATION_STATUS', 'stations': [station], 'line': None, 'date': date,
                          'start_date': None, 'end_date': None, 'needs_clarification': False}
            call = {'type': 'function_call', 'name': 'get_station_status', 'call_id': 'call_status',
                    'arguments': json.dumps({'station': station, 'meter_ref': None, 'line': None, 'date': date})}   # 모델은 역 전체를 조회하려 한다
            return [SimpleNamespace(output_text=json.dumps(classified), output=[], status='completed'),
                    SimpleNamespace(output_text='', output=[call], status='completed'),
                    SimpleNamespace(output_text=json.dumps({'answer': text, 'source_ids': ['s1'], 'is_hypothesis': False}), output=[], status='completed')]
        replies = model_response('동부5역', '2026-08-31', '사용량은 7톤이며 경고입니다.') + model_response('동부역', '2026-08-30', '사용량은 15톤이며 주의입니다.')
        def create(**kwargs):
            sent.append(json.loads(json.dumps(kwargs)))
            return replies.pop(0)
        chat_agent.OpenAI.return_value.responses.create.side_effect = create
        with patch('back.rag.tools.RemoteStore', return_value=store):
            first = self.post('동부5역(고객번호 000000071)의 2026-08-31 사용량 알려줘')
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIn('7톤', first.json()['answer'])
            self.assertIn('고객번호로 지정한 동부역 계량기만 조회했습니다', first.json()['answer'])
            self.assertEqual([source['meter_id'] for source in first.json()['sources']], ['private-meter'])   # 같은 역의 다른 계량기는 넣지 않는다
            # 역 이름 없이 잇는 질문은 지정한 계량기를 유지한다
            second = self.post('전날은?', first.json()['conversation_id'])
            self.assertEqual(second.status_code, 200, second.text)
            self.assertIn('15톤', second.json()['answer'])
            self.assertEqual([(source['meter_id'], source['date']) for source in second.json()['sources']], [('private-meter', '2026-08-30')])
            # 담당 범위 밖의 번호는 없는 번호와 같은 답을 받고, 조회도 하지 않는다
            replies.extend(model_response('서부역', None, '쓰이지 않는 답')[:1])
            outside = self.post('고객번호 000999999 사용량 알려줘')
            self.assertIn('담당 범위에서 찾지 못했습니다', outside.json()['answer'])
            self.assertEqual((outside.json()['sources'], replies), ([], []))
        for private in ('000000071', '000999999', 'private-meter'):
            self.assertNotIn(private, json.dumps(sent, ensure_ascii=False))
        self.assertIn('[고객번호]', json.dumps(sent[0], ensure_ascii=False))
        with db.connect() as c:
            stored = ' '.join(row[0] for row in c.execute('SELECT messages FROM chat_conversations'))
        self.assertNotIn('000000071', stored)
        self.assertNotIn('000999999', stored)

    def test_recent_anomalies_need_no_station_or_date_and_use_remote_scoped_latest_day(self):
        self.run_patch.stop()
        with db.connect() as c:
            c.execute('UPDATE meters SET daily_enabled=1')
            c.execute('''INSERT INTO meters(id,provider,customer_number,station_id,office_id,display_name,daily_enabled,created_at,updated_at)
                         VALUES('foreign-meter','arisu','foreign-customer','station','west','서부역',1,?,?)''', (db.now(), db.now()))
        snapshot = {'version': 'remote-version', 'manifest': {'generated_at': '2026-09-01T00:00:00Z'},
                    'daily': {'private-customer': {'usage': [{'date': '2026-08-31', 'value': 20}], 'ridership': []}},
                    'risk': {'private-customer': [{'date': '2026-08-31', 'actual': 20, 'pred': 10, 'severity': '경고'},
                                                  {'date': '2026-08-20', 'actual': 15, 'pred': 10, 'severity': '주의'}],
                             'foreign-customer': [{'date': '2026-09-20', 'actual': 999, 'pred': 10, 'severity': '경고'}]}}
        store = Mock()
        store.snapshot.return_value = snapshot
        replies, sent = [], []
        for day, start, end, severity in [(None, None, None, '경고'),
                                          ('2026-08-20', '2026-08-20', '2026-08-20', None)]:
            classified = {'domain': 'IN_SCOPE', 'intent': 'ANOMALY_SEARCH', 'stations': [], 'line': None, 'date': day,
                          'start_date': None, 'end_date': None, 'needs_clarification': False}
            call = {'type': 'function_call', 'name': 'find_anomalies', 'call_id': 'call_anomaly',
                    'arguments': json.dumps({'station': None, 'meter_ref': None, 'line': None, 'start_date': start, 'end_date': end, 'severity': severity})}
            final = {'answer': ('최근 7일인 2026-08-25~2026-08-31에 경고는 1건이며 동부역입니다.' if day is None
                                else '2026-08-20에 주의는 1건이며 동부역입니다.'),
                     'source_ids': ['s1', 's2'], 'is_hypothesis': False}
            replies.extend([SimpleNamespace(output_text=json.dumps(classified), output=[], status='completed'),
                            SimpleNamespace(output_text='', output=[call], status='completed'),
                            SimpleNamespace(output_text=json.dumps(final), output=[], status='completed')])
        def create(**kwargs):
            sent.append(json.loads(json.dumps(kwargs)))
            return replies.pop(0)
        chat_agent.OpenAI.return_value.responses.create.side_effect = create
        with patch('back.rag.tools.RemoteStore', return_value=store), \
             patch('back.api.catalog.data_sources', side_effect=AssertionError('local snapshots are forbidden')) as local:
            recent = self.post('최근 경고가 나온 역을 알려 주세요')
            self.assertEqual(recent.status_code, 200, recent.text)
            self.assertIn('2026-08-25~2026-08-31', recent.json()['answer'])
            self.assertEqual([source['date'] for source in recent.json()['sources']], ['2026-08-31', '2026-08-31'])
            self.assertEqual(recent.json()['generated_by'], config.OPENAI_MODEL)
            explicit = self.post('2026년 8월 20일에 경고나 주의가 나온 역 있어?')
            self.assertEqual(explicit.status_code, 200, explicit.text)
            self.assertIn('2026-08-20에 주의는 1건', explicit.json()['answer'])
            self.assertEqual(explicit.json()['generated_by'], config.OPENAI_MODEL)
            local.assert_not_called()
        self.assertNotIn('foreign-customer', json.dumps(sent))
        self.assertNotIn('2026-09-20', json.dumps(sent))
        self.assertEqual(sent[1]['tool_choice'], 'required')
        with db.connect() as c:
            saved = json.loads(c.execute('SELECT context FROM chat_conversations WHERE id=?', (recent.json()['conversation_id'],)).fetchone()[0])
            self.assertEqual(saved['date'], '2026-08-31')


if __name__ == '__main__':
    unittest.main()
