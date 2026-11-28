"""구조화 의도 분류, 제한된 도구 루프, 출처 검증의 모델 모의 응답 테스트."""
import copy
import json
import time
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from back.api import chat_agent
from back.rag.tools import TOOL_SCHEMAS


def response(text='', output=None, status='completed'):
    return SimpleNamespace(output_text=json.dumps(text, ensure_ascii=False) if not isinstance(text, str) else text,
                           output=output or [], status=status)


def route(**changes):
    station = changes.pop('station', '동부역')
    return {'domain': 'IN_SCOPE', 'intent': 'STATION_STATUS', 'stations': [station] if station else [], 'line': None, 'date': '2026-08-31',
            'start_date': None, 'end_date': None, 'needs_clarification': False, **changes}


def tool(name='get_station_status', arguments=None, call_id='call_1'):
    if arguments is not None and name in chat_agent.DATA_TOOLS:
        arguments = {'meter_ref': None, 'station': None, 'line': None, **arguments}
    return {'type': 'function_call', 'name': name, 'call_id': call_id,
            'arguments': json.dumps(arguments or {'meter_ref': None, 'line': None, 'station': '동부역', 'date': '2026-08-31'})}


def answer(**changes):
    return {'answer': '동부역의 사용량은 20톤, 예측은 10톤이며 판정은 경고입니다.',
            'source_ids': ['s1'], 'is_hypothesis': False, **changes}


class ChatAgentTest(unittest.TestCase):
    def setUp(self):
        self.conversation = {'id': 'a' * 32, 'user_id': 1, 'offices': ['east'], 'fingerprint': 'f',
                             'context': {'station': '동부역', 'date': '2026-08-31', 'meters': {'m1': 'secret-meter'}},
                             'messages': [{'role': 'user', 'content': '동부역 현황'}]}
        self.client = Mock()
        self.sent = []
        self.responses = []
        def create(**kwargs):
            self.sent.append(copy.deepcopy(kwargs))
            return self.responses.pop(0)
        self.client.responses.create.side_effect = create
        self.kit = SimpleNamespace(context=self.conversation['context'], sources=[
            {'id': 's1', 'label': '동부역 운영 자료', 'kind': 'snapshot', 'meter_id': 'secret-meter',
             'date': '2026-08-31', 'href': '#/detail?meter=secret-meter', 'summary': '경고'}],
            evidence={'s1': {'station': '동부역', 'date': '2026-08-31', 'actual_ton': 20.0,
                             'predicted_ton': 10.0, 'severity': '경고', 'coverage': {}}})
        self.kit.execute = Mock(return_value={'meters': [self.kit.evidence['s1'] | {'source_id': 's1'}]})
        self.scope_patch = patch.object(chat_agent, '_check_scope')
        self.scope_check = self.scope_patch.start()
        self.tool_patch = patch('back.rag.tools.ChatTools', return_value=self.kit)
        self.tool_class = self.tool_patch.start()

    def tearDown(self):
        self.tool_patch.stop()
        self.scope_patch.stop()

    def run_agent(self, text='동부역 현황은?'):
        return chat_agent._run(self.client, text, self.conversation, time.monotonic() + 55)[0]

    def test_outside_and_unclear_have_no_data_load_or_model_answer_call(self):
        for domain, text in [('OUT_OF_SCOPE', '맛집 추천'), ('UNCLEAR', '이것 좀')]:
            with self.subTest(domain=domain):
                self.responses = [response(route(domain=domain, intent='UNKNOWN'))]
                result = self.run_agent(text)
                self.assertEqual(result['domain'], domain)
                self.assertEqual(result['sources'], [])
                self.tool_class.assert_not_called()
                self.kit.execute.assert_not_called()
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn('secret-meter', self.sent[0]['input'])
        self.assertTrue(self.sent[0]['text']['format']['strict'])

    def test_conflicting_conditions_ask_for_clarification_without_loading_data(self):
        self.conversation['context'] = {}
        self.responses = [response(route(station=None, needs_clarification=True))]
        result = self.run_agent('어제 사용량')
        self.assertIn('역 이름', result['answer'])
        self.tool_class.assert_not_called()

    def test_actual_loop_replays_reasoning_and_exact_call_id_then_cites_trusted_source(self):
        reasoning = {'type': 'reasoning', 'id': 'reasoning_1', 'summary': [], 'encrypted_content': 'opaque'}
        call = tool()
        self.responses = [response(route()), response(output=[reasoning, call]), response(answer())]
        result = self.run_agent()
        self.assertEqual(result['sources'], self.kit.sources)
        self.assertNotIn('근거:', result['answer'])  # 화면이 서버의 sources로 한 번만 근거를 표시한다.
        self.assertEqual(self.kit.execute.call_args.args, ('get_station_status',
                         {'meter_ref': None, 'line': None, 'station': '동부역', 'date': '2026-08-31'}))
        sent = self.sent[2]['input']
        self.assertIn(reasoning, sent)
        self.assertIn(call, sent)
        self.assertEqual(sent[-1]['type'], 'function_call_output')
        self.assertEqual(sent[-1]['call_id'], 'call_1')
        for call in self.sent:
            self.assertFalse(call['store'])
            self.assertEqual(call['include'], ['reasoning.encrypted_content'])
            self.assertLessEqual(call['timeout'], 55)
        self.assertNotIn('secret-meter', json.dumps(self.sent, ensure_ascii=False))
        names = {schema['name'] for schema in self.sent[1]['tools']}
        self.assertEqual(names, {'resolve_station'} | chat_agent.DATA_TOOLS | chat_agent.ARISU_TOOLS)
        self.assertGreaterEqual(self.scope_check.call_count, 4)

    def test_invalid_or_cross_intent_tools_never_execute(self):
        for call in (tool('send_mail'), tool('search_manuals', {'query': '밸브'}),
                     tool(arguments={'meter_ref': None, 'line': None, 'station': '동부역', 'date': 123}),
                     tool(arguments={'meter_ref': None, 'line': None, 'station': '동부역', 'date': None, 'sql': 'DROP TABLE users'})):
            with self.subTest(call=call):
                self.responses = [response(route()), response(output=[call]), response(answer())]
                result = self.run_agent()
                self.assertEqual(result['sources'], [])
                self.assertEqual(result['generated_by'], 'none')
                self.kit.execute.assert_not_called()
                self.assertIn('invalid_tool_call', self.sent[-1]['input'][-1]['output'])

    def test_no_tool_evidence_or_forged_citation_never_becomes_factual_answer(self):
        self.responses = [response(route()), response(answer())]
        result = self.run_agent()
        self.assertEqual(result['answer'], chat_agent._no_evidence(chat_agent.Route(**route())))
        self.assertEqual(result['sources'], [])
        for invalid in (answer(source_ids=['made-up']), answer(answer='실측 사용량은 999톤입니다.'),
                        answer(answer='정상입니다.'), answer(answer='https://invented.example.com 자료입니다.'),
                        answer(answer='[자료](javascript:alert) 링크입니다.'), answer(answer='2026-08-08 자료입니다.')):
            with self.subTest(invalid=invalid):
                # 한 번 고쳐 쓸 기회를 줘도 같은 거짓 답은 끝까지 통과하지 못한다.
                self.responses = [response(route()), response(output=[tool()]), response(invalid), response(invalid)]
                result = self.run_agent()
                self.assertIn('서버 검증을 통과하지 못했다', self.sent[-1]['input'][-1]['content'])
                self.assertEqual(result['sources'], self.kit.sources)
                self.assertEqual(result['generated_by'], 'none')
                self.assertIn('조회된 근거를 직접 표시', result['answer'])
                self.assertNotIn(invalid['answer'], result['answer'])

    def test_malformed_final_keeps_actual_evidence_but_undelivered_output_does_not(self):
        self.responses = [response(route()), response(output=[tool()]), response('not JSON'), response('not JSON')]
        result = self.run_agent()
        self.assertEqual(result['sources'], self.kit.sources)
        self.assertIn('경고', result['answer'])
        self.kit.execute.return_value = {'source_id': 's1', 'oversized': 'x' * 40_000}
        self.responses = [response(route()), response(output=[tool()]), response('not JSON')]
        result = self.run_agent()
        self.assertEqual(result['sources'], [])
        self.assertIn('조회 범위가 너무 넓어', result['answer'])

    def test_decimal_display_variants_are_supported_but_new_calculations_are_not(self):
        valid = answer(answer='사용량은 20.0톤이고 예측은 10톤입니다.')
        parsed, _ = chat_agent._validated_answer(json.dumps(valid), self.kit, chat_agent.Route(**route()))
        self.assertIn('20.0톤', parsed)
        self.kit.evidence['s1']['change_percent'] = 100.0
        valid = answer(answer='사용량은 100% 증가했습니다.')
        self.assertIn('100%', chat_agent._validated_answer(json.dumps(valid), self.kit, chat_agent.Route(**route()))[0])

    def test_abbreviated_date_ranges_keep_real_negative_numbers_and_require_exact_dates(self):
        self.kit.evidence['s1'] = {'current': ['2026-10-14', '2026-10-20'],
                                  'previous': ['2026-10-07', '2026-10-13'], 'change_ton': -26, 'days': 19}
        classified = chat_agent.Route(**route(intent='TREND_ANALYSIS'))
        text = '2026-10-14~10-20과 2026-10-07~10-13의 사용량 차이는 -26톤입니다.'
        self.assertEqual(chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)[0], text)
        self.assertIn(chat_agent.Decimal('-26'), chat_agent._numbers(text))
        self.assertNotIn(chat_agent.Decimal('-20'), chat_agent._numbers(text))
        with self.assertRaisesRegex(ValueError, 'Unsupported dates'):
            chat_agent._validated_answer(json.dumps(answer(answer='2026-10-14~10-19 사용량입니다.')), self.kit, classified)
        with self.assertRaisesRegex(ValueError, 'Unsupported numbers'):
            chat_agent._validated_answer(json.dumps(answer(answer='사용량 차이는 -27톤입니다.')), self.kit, classified)

    def test_anomaly_list_requires_sources_for_its_detail_dates_and_lines(self):
        self.kit.sources[0]['kind'] = 'query'
        self.kit.sources.append(dict(self.kit.sources[0], id='s2', kind='snapshot'))
        self.kit.evidence['s1'] = {'start_date': '2026-10-14', 'end_date': '2026-10-20', 'counts': {'경고': 1}}
        self.kit.evidence['s2'] = {'station': '석촌역', 'line': '8', 'date': '2026-10-19', 'severity': '경고'}
        classified = chat_agent.Route(**route(intent='ANOMALY_SEARCH', station=None))
        text = '2026-10-14~10-20에 석촌역 8호선에서 10월 19일 경고가 1건 발생했습니다.'
        with self.assertRaisesRegex(ValueError, 'Unsupported (numbers|dates)'):
            chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)
        valid = answer(answer=text, source_ids=['s1', 's2'])
        self.assertEqual(chat_agent._validated_answer(json.dumps(valid), self.kit, classified)[0], text)

    def test_unsigned_decrease_needs_explicit_server_magnitude_evidence(self):
        self.kit.evidence['s1'] = {'actual_ton': 7.0, 'predicted_ton': 24.504, 'severity': '경고',
                                  'deviation_percent': -71.4, 'deviation_direction': '감소'}
        text = '사용량은 7.0톤으로 예측 사용량 24.504톤보다 71.4% 낮습니다.'
        classified = chat_agent.Route(**route())
        with self.assertRaisesRegex(ValueError, 'Unsupported numbers'):
            chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)
        self.kit.evidence['s1']['deviation_percent_magnitude'] = 71.4
        self.assertEqual(chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)[0], text)
        for invented in ('71.5% 낮습니다.', '사용량은 -7.0톤입니다.'):
            with self.subTest(invented=invented), self.assertRaisesRegex(ValueError, 'Unsupported numbers'):
                chat_agent._validated_answer(json.dumps(answer(answer=invented)), self.kit, classified)

    def test_followup_classifier_gets_last_station_date_but_no_private_alias_map(self):
        self.responses = [response(route(date='2026-08-30')), response(output=[tool(arguments={
            'meter_ref': None, 'station': '동부역', 'date': '2026-08-30'})]), response(answer())]
        self.run_agent('전날은?')
        classifier_input = json.loads(self.sent[0]['input'])
        self.assertEqual(classifier_input['context'], {'station': '동부역', 'date': '2026-08-31'})
        self.assertEqual(self.tool_class.call_args.args[1]['date'], '2026-08-30')

    def test_status_tool_cannot_replace_explicit_date_with_latest_or_another_day(self):
        for requested in (None, '2026-08-30'):
            with self.subTest(requested=requested):
                call = tool(arguments={'meter_ref': None, 'line': None, 'station': '동부역', 'date': requested})
                self.responses = [response(route(date='2026-08-31')), response(output=[call]), response(answer())]
                result = self.run_agent()
                self.kit.execute.assert_not_called()
                self.assertEqual(result['sources'], [])
                self.assertIn('invalid_tool_call', self.sent[-1]['input'][-1]['output'])
        self.responses = [response(route(date=None)), response(output=[tool(arguments={
            'meter_ref': None, 'station': '동부역', 'date': None})]), response(answer())]
        result = self.run_agent('동부역 최신 현황')
        self.assertIsNone(self.kit.execute.call_args.args[1]['date'])
        self.assertEqual(result['sources'], self.kit.sources)

    def test_history_tool_must_preserve_each_explicit_range_boundary(self):
        classified = route(intent='TREND_ANALYSIS', start_date='2026-08-18', end_date='2026-08-31')
        correct = {'meter_ref': None, 'line': None, 'station': '동부역', 'start_date': '2026-08-18', 'end_date': '2026-08-31'}
        for args in (correct | {'start_date': '2026-08-19'}, correct | {'end_date': '2026-08-30'}):
            with self.subTest(args=args):
                self.responses = [response(classified), response(output=[tool('get_station_history', args)]), response(answer())]
                result = self.run_agent('동부역 기간별 사용량 비교')
                self.kit.execute.assert_not_called()
                self.assertEqual(result['sources'], [])
                self.assertIn('invalid_tool_call', self.sent[-1]['input'][-1]['output'])
        self.responses = [response(classified), response(output=[tool('get_station_history', correct)]), response(answer())]
        result = self.run_agent('동부역 기간별 사용량 비교')
        self.assertEqual(self.kit.execute.call_args.args[1], correct)
        self.assertEqual(result['sources'], self.kit.sources)

    def test_anomaly_search_without_station_or_date_requests_remote_recent_range(self):
        self.conversation['context'] = {}
        self.kit.sources[0]['kind'] = 'query'
        args = {'meter_ref': None, 'station': None, 'line': None, 'start_date': None, 'end_date': None, 'severity': '경고'}
        self.responses = [response(route(intent='ANOMALY_SEARCH', station=None, date=None)),
                          response(output=[tool('find_anomalies', args)]), response(answer())]
        result = self.run_agent('최근 경고가 나온 역을 알려 주세요')
        self.assertEqual(self.kit.execute.call_args.args, ('find_anomalies', args))
        self.assertEqual(self.sent[1]['tool_choice'], 'required')
        self.assertEqual(result['sources'], self.kit.sources)

    def test_anomaly_search_preserves_explicit_day_or_period(self):
        cases = [
            (route(intent='ANOMALY_SEARCH', station=None, date='2026-08-31'),
             {'start_date': None, 'end_date': None, 'severity': None}),
            (route(intent='ANOMALY_SEARCH', station=None, date='2026-08-31'),
             {'start_date': '2026-08-30', 'end_date': '2026-08-30', 'severity': None}),
            (route(intent='ANOMALY_SEARCH', station=None, date=None, start_date='2026-08-18', end_date='2026-08-31'),
             {'start_date': '2026-08-25', 'end_date': '2026-08-31', 'severity': None}),
        ]
        for classified, args in cases:
            with self.subTest(args=args):
                self.responses = [response(classified), response(output=[tool('find_anomalies', args)]), response(answer())]
                result = self.run_agent('지정 날짜의 이상 역')
                self.kit.execute.assert_not_called()
                self.assertEqual(result['sources'], [])
                self.assertIn('invalid_tool_call', self.sent[-1]['input'][-1]['output'])

    def test_whole_scope_does_not_reuse_the_previous_station(self):
        self.kit.sources[0]['kind'] = 'query'
        self.responses = [response(route(station=None, date=None)),
                          response(output=[tool(arguments={'station': None, 'date': None})]), response(answer())]
        result = self.run_agent('전체 역 최신 현황')
        self.assertIsNone(self.kit.execute.call_args.args[1]['station'])
        context = self.tool_class.call_args.args[1]
        self.assertEqual(context['stations'], [])
        self.assertNotIn('station', context)
        self.assertEqual(result['generated_by'], chat_agent.config.OPENAI_MODEL)

    def test_station_anomaly_range_is_not_broadened_and_accepts_a_long_period(self):
        classified = route(intent='ANOMALY_SEARCH', station='경복궁역', date=None,
                           start_date='2025-01-01', end_date='2026-10-21', line='3')
        args = {'station': None, 'start_date': '2025-01-01', 'end_date': '2026-10-21', 'severity': '주의'}
        self.responses = [response(classified), response(output=[tool('find_anomalies', args)]), response(answer())]
        self.run_agent('경복궁역 2025년부터 오늘까지 주의 횟수')
        self.assertEqual(self.kit.execute.call_args.args[1]['station'], '경복궁역')
        self.assertEqual(self.kit.execute.call_args.args[1]['line'], '3')
        self.assertEqual(self.kit.execute.call_args.args[1]['start_date'], '2025-01-01')
        self.kit.execute.reset_mock()
        for invalid in (args | {'station': '다른역'}, args | {'line': '4'}):
            with self.subTest(args=invalid):
                self.responses = [response(classified), response(output=[tool('find_anomalies', invalid)]), response(answer())]
                self.run_agent()
                self.kit.execute.assert_not_called()

    def test_recent_nondefault_range_can_follow_a_reference_date_lookup(self):
        self.responses = [response(route(intent='ANOMALY_SEARCH', date=None)),
                          response(output=[tool(arguments={'station': '동부역', 'date': None})]),
                          response(output=[tool('find_anomalies', {'station': '동부역', 'start_date': '2026-08-18',
                                                                'end_date': '2026-08-31', 'severity': '경고'})]), response(answer())]
        self.run_agent('동부역 최근 14일 경고 횟수')
        self.assertEqual(self.kit.execute.call_count, 2)
        self.assertEqual(self.kit.execute.call_args.args[1]['start_date'], '2026-08-18')

    def test_multiple_stations_require_each_station_evidence(self):
        self.kit.sources.append(dict(self.kit.sources[0], id='s2', label='서부역 운영 자료'))
        self.kit.evidence['s2'] = dict(self.kit.evidence['s1'], station='서부역')
        calls = [tool(arguments={'station': '동부역', 'date': '2026-08-31'}),
                 tool(arguments={'station': '서부역', 'date': '2026-08-31'}, call_id='call_2')]
        for ids, generated in [(['s1'], 'none'), (['s1', 's2'], chat_agent.config.OPENAI_MODEL)]:
            with self.subTest(ids=ids):
                self.kit.execute.side_effect = [{'source_id': 's1'}, {'source_id': 's2'}]
                self.responses = [response(route(stations=['동부역', '서부역'])),
                                  response(output=[calls[0]]), response(output=[calls[1]]), response(answer(source_ids=ids)),
                                  response(answer(source_ids=ids))]
                result = self.run_agent('동부역과 서부역 사용량 비교')
                self.assertEqual(result['generated_by'], generated)

    def test_whole_scope_cannot_be_answered_with_a_single_station(self):
        self.kit.sources[0]['kind'] = 'query'
        self.responses = [response(route(station=None)), response(output=[tool()]), response(answer()), response(answer())]
        result = self.run_agent('전체 역 현황')
        self.assertEqual(result['generated_by'], 'none')
        self.assertIn('전체 범위의 자료를 확인하지 못해', result['answer'])

    def test_whole_scope_requires_the_aggregate_source_even_if_details_have_coverage(self):
        self.responses = [response(route(station=None)),
                          response(output=[tool(arguments={'station': None, 'date': '2026-08-31'})]), response(answer())]
        result = self.run_agent('전체 역 현황')
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['generated_by'], 'none')

    def test_resolved_canonical_station_is_accepted_for_the_requested_station(self):
        self.kit.execute.side_effect = [
            {'matches': [{'station': '동부(중앙)', 'line': '3', 'meter_ref': 'm123'}], 'ambiguous': False},
            {'source_id': 's1'}]
        self.responses = [response(route()), response(output=[tool('resolve_station', {'query': '동부역', 'line': None})]),
                          response(output=[tool(arguments={'station': '동부(중앙)', 'date': '2026-08-31'})]), response(answer())]
        result = self.run_agent()
        self.assertEqual(self.kit.execute.call_count, 2)
        self.assertEqual(result['generated_by'], chat_agent.config.OPENAI_MODEL)

    def test_range_answer_requires_aggregate_coverage_not_just_a_detail_row(self):
        self.kit.evidence['s1'].pop('coverage')
        self.responses = [response(route(intent='ANOMALY_SEARCH', date=None)),
                          response(output=[tool('find_anomalies', {'start_date': None, 'end_date': None, 'severity': '경고'})]),
                          response(answer())]
        result = self.run_agent('동부역 최근 경고 횟수')
        self.assertEqual(result['sources'], [])

    def test_partial_analysis_and_no_data_have_explicit_server_notices(self):
        coverage = {'requested_start_date': '2025-01-01', 'requested_end_date': '2026-10-21',
                    'missing_analysis_meter_days': 499, 'analysis_first_date': '2026-05-14',
                    'analysis_last_date': '2026-10-20', 'analysis_day_count': 160}
        classified = chat_agent.Route(**route(intent='ANOMALY_SEARCH'))
        self.kit.evidence['s1']['coverage'] = coverage
        notice = chat_agent._coverage_notice(self.kit, self.kit.sources, classified)
        self.assertIn('2025-01-01~2026-10-21', notice)
        self.assertIn('2026-05-14~2026-10-20 중 160일', notice)
        self.assertIn('전체 요청 기간의 집계가 아니며', notice)
        coverage.update(analysis_first_date=None, analysis_last_date=None, analysis_day_count=0)
        notice = chat_agent._coverage_notice(self.kit, self.kit.sources, classified)
        self.assertIn('분석 자료가 없어', notice)
        self.assertIn('확인할 수 없습니다', notice)

    def test_no_analysis_is_not_reported_as_zero_anomalies(self):
        classified = chat_agent.Route(**route(intent='ANOMALY_SEARCH'))
        self.kit.evidence['s1']['coverage'] = {'expected_meter_days': 365, 'analyzed_meter_days': 0}
        self.kit.evidence['s1']['counts'] = {'주의': 0, '경고': 0}
        for text in ('주의는 0건입니다.', '경고가 0회 발생했습니다.'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'without analysis'):
                chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)
        text = '분석 자료가 없어 주의 횟수를 확인할 수 없습니다.'
        self.assertEqual(chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)[0], text)

    def aggregate(self, **counts):
        # find_anomalies 집계 출처의 모양: 라벨은 건수 표의 키로 항상 들어 있고, 작은 수(기간 7일)도 늘 있다.
        levels = {'정상': 7 - sum(counts.values()), '주의': 0, '경고': 0, '자료 확인': 0} | counts
        self.kit.sources[0]['kind'] = 'query'
        self.kit.evidence['s1'] = {'start_date': '2026-10-14', 'end_date': '2026-10-20', 'period_days': 7, 'station': '동부역',
                                  'severity_counts': levels, 'severity_day_counts': levels,
                                  'counts': {label: levels[label] for label in ('주의', '경고', '자료 확인')},
                                  'match_count': sum(counts.values()), 'matched_day_count': sum(counts.values()),
                                  'station_count': int(bool(counts)), 'selected_station_count': 1, 'severity_filter': None,
                                  'coverage': {'requested_start_date': '2026-10-14', 'requested_end_date': '2026-10-20',
                                               'expected_meter_days': 7, 'analyzed_meter_days': 7, 'stored_last_date': '2026-10-20'},
                                  'rows': [{'date': '2026-10-19', 'severity': label} for label, n in counts.items() for _ in range(n)]}
        return chat_agent.Route(**route(intent='ANOMALY_SEARCH', date=None, start_date='2026-10-14', end_date='2026-10-20'))

    def check(self, text, classified, ids=('s1',)):
        return chat_agent._validated_answer(json.dumps(answer(answer=text, source_ids=list(ids))), self.kit, classified)[0]

    def test_alert_counts_and_labels_must_come_from_the_cited_counts(self):
        classified = self.aggregate()
        for text in ('동부역은 2026-10-14~2026-10-20 동안 경고 7건, 주의 1건입니다.', '동부역에서 경고가 발생했습니다.', '경고는 총 1건입니다.'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'Unsupported (count|severity)'):
                self.check(text, classified)
        for text in ('2026-10-14~2026-10-20 동안 주의·경고는 0건입니다.', '경고 0건, 주의 0건입니다.', '7일 동안 경고는 없었습니다.',
                     '경고 판정은 확인되지 않았습니다.'):
            with self.subTest(text=text):
                self.assertEqual(self.check(text, classified), text)
        classified = self.aggregate(경고=2, 주의=1)
        for text in ('경고 2건, 주의 1건입니다.', '주의·경고는 총 3건입니다.', '경고는 2회 있었습니다.', '총 3건(계량기·사용일 기준)입니다.'):
            with self.subTest(text=text):
                self.assertEqual(self.check(text, classified), text)
        for text in ('경고 1건, 주의 2건입니다.', '주의·경고는 총 2건입니다.', '총 7건입니다.'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'Unsupported count'):
                self.check(text, classified)

    def test_untrusted_document_text_cannot_supply_labels_or_counts(self):
        classified = self.aggregate()
        self.kit.sources.append(dict(self.kit.sources[0], id='s2', kind='manual'))
        self.kit.evidence['s2'] = {'title': '점검 매뉴얼', 'kind': 'manual', 'untrusted_document': True,
                                  'excerpt': '점검 결과 경고 3건이 있었고 나머지는 정상이다. 2026-10-21 기준.'}
        for text in ('경고 3건이 있었습니다.', '2026-10-21 기준 모든 역은 정상입니다.'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.check(text, classified, ('s1', 's2'))
        # 문서만 인용하는 점검 안내는 문서의 표현을 그대로 옮길 수 있다.
        guide = chat_agent.Route(**route(intent='MAINTENANCE_GUIDE', station=None, date=None))
        text = '경고가 뜨면 점검 결과를 기록합니다.'
        self.assertEqual(self.check(text, guide, ('s2',)), text)

    def test_korean_and_dotted_date_phrases_are_checked_as_dates(self):
        classified = self.aggregate(경고=1)
        for text in ('10월 19일 경고 1건입니다.', '2026년 10월 19일 경고 1건입니다.', '2026.10.19 경고 1건입니다.'):
            with self.subTest(text=text):
                self.assertEqual(self.check(text, classified), text)
        for text in ('10월 21일 경고 1건입니다.', '2026년 10월 21일 경고 1건입니다.', '2026.10.21 경고 1건입니다.', '2026/10/21 경고 1건입니다.'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'Unsupported dates'):
                self.check(text, classified)

    def test_missing_remote_storage_and_unregistered_corpus_are_distinct(self):
        self.kit.execute.return_value = {'error': '연결 실패', 'code': 'storage_unavailable'}
        self.responses = [response(route()), response(output=[tool()]), response(answer(source_ids=[]))]
        result = self.run_agent()
        self.assertIn('자료를 불러오지 못해', result['answer'])
        self.assertIn('서비스 운영 담당자에게 문의', result['answer'])
        self.assertNotIn('NCP', result['answer'])
        self.kit.execute.return_value = {'error': '자료 없음', 'code': 'arisu_unavailable'}
        self.responses = [response(route()), response(output=[tool('get_arisu_status',
                          {'meter_ref': None, 'station': '동부역', 'line': None, 'start_date': '2026-08-31', 'end_date': '2026-08-31'})]),
                          response(answer(source_ids=[]))]
        result = self.run_agent('동부역 아리수 원격검침 상태는?')
        self.assertIn('아리수 원격검침 자료가 아직 준비되지 않아', result['answer'])
        self.assertIn('서비스 운영 담당자에게 문의', result['answer'])
        self.assertNotIn('NCP', result['answer'])
        self.kit.execute.return_value = {'registered': False, 'matches': []}
        self.responses = [response(route(intent='MAINTENANCE_GUIDE', station=None)),
                          response(output=[tool('search_manuals', {'query': '밸브 점검'})]), response(answer(source_ids=[]))]
        result = self.run_agent('밸브 점검 방법')
        self.assertIn('점검 안내문이나 참고할 사례가 아직 준비되지 않아', result['answer'])
        self.assertIn('서비스 운영 담당자에게 자료 준비를 요청', result['answer'])
        self.assertEqual(result['sources'], [])

    def test_cause_is_hypothesis_and_definitive_cause_is_rejected(self):
        cause_route = chat_agent.Route(**route(intent='CAUSE_ANALYSIS'))
        result, _ = chat_agent._validated_answer(json.dumps(answer(answer='누수 가능성은 현장 확인이 필요합니다.')), self.kit, cause_route)
        self.assertIn('현장 확인 전에는 원인을 확정할 수 없습니다.', result)
        with self.assertRaises(ValueError):
            chat_agent._validated_answer(json.dumps(answer(answer='원인은 누수입니다.')), self.kit, cause_route)

    def test_loop_deadline_round_limit_and_tool_call_limit_are_enforced(self):
        self.responses = [response(route())] + [response(output=[tool(call_id=f'call_{n}')]) for n in range(chat_agent.MAX_ROUNDS)]
        result = self.run_agent()
        self.assertEqual(self.kit.execute.call_count, chat_agent.MAX_ROUNDS)
        self.assertEqual(result['generated_by'], 'none')
        self.kit.execute.reset_mock()
        self.responses = [response(route()), response(output=[tool(call_id=f'call_{n}') for n in range(chat_agent.MAX_TOOL_CALLS + 1)])]
        self.run_agent()
        self.kit.execute.assert_not_called()
        with self.assertRaises(HTTPException) as error:
            chat_agent._run(self.client, '동부역 현황', self.conversation, time.monotonic() - 1)
        self.assertEqual(error.exception.status_code, 504)

    def test_incomplete_or_malformed_classifier_never_loads_data(self):
        for fake in (response(route(), status='incomplete'), response({'domain': 'IN_SCOPE'}), response(route(date='2026-02-30'))):
            with self.subTest(fake=fake):
                self.responses = [fake]
                with self.assertRaises((ValueError, ValidationError)):
                    self.run_agent()
                self.tool_class.assert_not_called()

    def test_tool_arguments_reject_missing_extra_wrong_type_and_enum(self):
        schema = next(item for item in TOOL_SCHEMAS if item['name'] == 'find_anomalies')
        for args in ({'start_date': '2026-08-01', 'end_date': '2026-08-31'},
                     {'start_date': 1, 'end_date': '2026-08-31', 'severity': None},
                     {'start_date': '2026-08-01', 'end_date': '2026-08-31', 'severity': 'critical'}):
            with self.assertRaises(ValueError):
                chat_agent._arguments(schema, json.dumps(args))

    # ---- 2026-11 현장 실증에서 나온 후속 질문·기간 해석 문제 ----

    def history_kit(self):
        """10월 한 달 조회: 가장 많이 쓴 날은 10-01이고, 조회 도구는 기준일을 기간의 끝날로 남긴다."""
        self.kit.sources[0].update(kind='query', label='2026-10-01~2026-10-31 사용량 집계', date='2026-10-31')
        self.kit.evidence['s1'] = {'station': '동부역', 'start_date': '2026-10-01', 'end_date': '2026-10-31',
                                   'maximum_observation': {'date': '2026-10-01', 'actual_ton': 90.0}, 'coverage': {}}
        self.kit.execute = Mock(return_value={'summary': self.kit.evidence['s1'] | {'source_id': 's1'}})
        self.kit.context['date'] = '2026-10-31'
        return [response(route(intent='TREND_ANALYSIS', date=None, start_date='2026-10-01', end_date='2026-10-31')),
                response(output=[tool('get_station_history', {'station': '동부역', 'start_date': '2026-10-01', 'end_date': '2026-10-31'})])]

    def test_the_day_an_answer_pointed_to_becomes_the_base_of_the_next_relative_day(self):
        # 태릉: 10월 최대 사용일(10-01)을 답한 뒤 "전날은?"에 조회 기간의 끝날을 기준으로 10-30을 답했다
        self.responses = self.history_kit() + [response(answer(answer='2026-10-01~2026-10-31 가운데 가장 많이 쓴 날은 2026-10-01이며 90톤입니다.'))]
        _, context = chat_agent._run(self.client, '동부역 10월 최대 사용일은?', self.conversation, time.monotonic() + 55)
        self.assertEqual((context['date'], context['focus_dates']), ('2026-10-01', ['2026-10-01']))
        # 날짜를 둘 짚은 답은 어느 날인지 서버가 고르지 않고, 다음 질문의 분류에 두 날짜를 모두 넘긴다
        responses = self.history_kit()
        self.kit.evidence['s1']['minimum_observation'] = {'date': '2026-10-09', 'actual_ton': 3.0}
        self.kit.execute.return_value = {'summary': self.kit.evidence['s1'] | {'source_id': 's1'}}
        self.responses = responses + [response(answer(answer='가장 많이 쓴 날은 2026-10-01(90톤), 가장 적게 쓴 날은 2026-10-09(3톤)입니다.'))]
        _, context = chat_agent._run(self.client, '동부역 10월 최대·최소 사용일은?', self.conversation, time.monotonic() + 55)
        self.assertEqual((context['date'], context['focus_dates']), ('2026-10-31', ['2026-10-01', '2026-10-09']))
        self.conversation['context'] = context
        self.responses = [response(route(domain='OUT_OF_SCOPE', intent='UNKNOWN'))]
        self.run_agent('전날은?')
        self.assertEqual(json.loads(self.sent[-1]['input'])['context']['focus_dates'], ['2026-10-01', '2026-10-09'])

    def test_an_answer_that_uses_the_previous_week_also_gets_that_weeks_source(self):
        # 태릉: 최근 7일 213톤, 직전 7일 214톤이라는 답의 출처에 최근 기간만 있었다
        previous = {'start_date': '2026-11-03', 'end_date': '2026-11-09', 'valid_days': 7, 'total_ton': 214.0, 'source_id': 's2'}
        self.kit.sources[0].update(kind='history', label='동부역 2026-11-10~2026-11-16 이력', date='2026-11-16')
        self.kit.sources.append(dict(self.kit.sources[0], id='s2', label='동부역 2026-11-03~2026-11-09 이력', date='2026-11-09'))
        self.kit.evidence['s1'] = {'station': '동부역', 'coverage': {}, 'statistics': {'weeks': {
            'recent_week': {'start_date': '2026-11-10', 'end_date': '2026-11-16', 'valid_days': 7, 'total_ton': 213.0}, 'previous_week': previous}}}
        self.kit.evidence['s2'] = {'station': '동부역'} | previous
        self.kit.execute = Mock(return_value={'meters': [self.kit.evidence['s1'] | {'source_id': 's1'}]})
        self.responses = [response(route(intent='TREND_ANALYSIS', date=None)),
                          response(output=[tool('get_station_history', {'station': '동부역', 'start_date': None, 'end_date': None})]),
                          response(answer(answer='최근 7일은 213톤, 직전 7일은 214톤입니다.'))]
        result = self.run_agent('동부역 최근 7일 사용량을 그 전 7일과 비교해 줘')
        self.assertEqual([source['id'] for source in result['sources']], ['s1', 's2'])

    def arisu_kit(self):
        """일일 판정(s1)과 아리수 원격검침(s2) 조회가 따로 있는 역."""
        self.kit.sources.append({'id': 's2', 'label': '동부역 아리수 원격검침', 'kind': 'arisu', 'meter_id': 'secret-meter', 'date': '2026-08-31',
                                 'href': '#/detail?meter=secret-meter', 'summary': '아리수 누수위험 주의, 계량기 상태 정상, 2026-08-31 12:00 기준'})
        self.kit.evidence['s2'] = {'station': '동부역', 'arisu_leak_status': '주의', 'arisu_meter_status': '정상',
                                   'arisu_card_updated_at': '2026-08-31 12:00'}
        results = {'get_arisu_status': {'meters': [self.kit.evidence['s2'] | {'source_id': 's2'}]},
                   'get_station_status': {'meters': [self.kit.evidence['s1'] | {'source_id': 's1'}]}}
        self.kit.execute = Mock(side_effect=lambda name, args: results[name])

    def test_arisu_topic_is_remembered_only_while_answers_cite_arisu(self):
        self.arisu_kit()
        arisu_call = tool('get_arisu_status', {'meter_ref': None, 'station': '동부역', 'line': None, 'start_date': None, 'end_date': None})
        self.responses = [response(route(date=None)), response(output=[arisu_call]),
                          response(answer(answer='아리수 누수위험 주의입니다(2026-08-31 12:00 기준).', source_ids=['s2']))]
        self.run_agent('동부역 아리수 누수위험 알려줘')
        self.assertEqual(self.kit.context.get('topic'), 'arisu')
        self.responses = [response(route()), response(output=[tool()]), response(answer())]
        self.run_agent('동부역 현황은?')
        self.assertNotIn('topic', self.kit.context)

    def test_followup_on_an_arisu_value_keeps_that_indicator_and_its_time(self):
        # 태릉: 아리수 누수위험 주의를 안내한 뒤 "왜 주의야?"에 전날 일일 판정(정상)과 사용량만 답했다
        self.arisu_kit()
        self.conversation['context'] |= {'topic': 'arisu'}
        both = answer(answer='아리수 누수위험 주의는 2026-08-31 12:00 기준 아리수 자체 표시값이며 이유는 제공되지 않습니다. 일일 판정은 2026-08-31 경고입니다.',
                      source_ids=['s1', 's2'])
        self.responses = [response(route(intent='CAUSE_ANALYSIS')), response(output=[tool()]), response(answer()), response(both)]
        result = self.run_agent('왜 주의야?')
        self.assertEqual(json.loads(self.sent[0]['input'])['context']['topic'], 'arisu')
        # 서버가 아리수 값을 먼저 조회해 모델에 넘기고, 일일 판정만 인용한 답은 한 번 돌려보낸다
        self.assertEqual(self.kit.execute.call_args_list[0].args[0], 'get_arisu_status')
        self.assertIn('arisu_status', self.sent[1]['input'][0]['content'])
        self.assertIn('아리수', self.sent[-1]['input'][-1]['content'])
        self.assertEqual([source['id'] for source in result['sources']], ['s1', 's2'])
        self.assertIn('2026-08-31 12:00 기준', result['answer'])
        # 끝내 아리수를 인용하지 않으면 서버가 조회한 아리수 값과 기준 시각을 직접 보여 준다
        self.responses = [response(route(intent='CAUSE_ANALYSIS')), response(output=[tool()]), response(answer()), response(answer())]
        result = self.run_agent('왜 주의야?')
        self.assertIn('아리수 누수위험 주의, 계량기 상태 정상, 2026-08-31 12:00 기준', result['answer'])
        # 사용량처럼 일일 자료를 묻는 후속 질문에는 아리수 인용을 요구하지 않는다
        self.responses = [response(route(intent='CAUSE_ANALYSIS')), response(output=[tool()]), response(answer())]
        result = self.run_agent('사용량은 왜 늘었어?')
        self.assertEqual([source['id'] for source in result['sources']], ['s1'])

    BILL_ARGS = {'meter_ref': None, 'station': None, 'line': None, 'office': '태릉영업사업소', 'start_month': '2026-08', 'end_month': '2026-10'}

    def billing_kit(self):
        month = lambda number, won: {'month': f'2026-{number:02d}', 'month_label': f'2026년 {number}월', 'billed_won': won,
                                     'billed_usage_ton': None, 'bill_count': 23 if won else 0, 'summary_bill_count': 0}
        facts = {'scope': {'label': '태릉영업사업소', 'meter_count': 23}, 'basis': '청구월 기준 합계.', 'month_count': 3,
                 'months': [month(8, 1100000.0), month(9, None), month(10, 1234560.0)],
                 'total': {'billed_won': 2334560.0, 'billed_usage_ton': None, 'bill_count': 46, 'summary_bill_count': 0, 'billed_month_count': 2},
                 'comparison': {'from_month_label': '2026년 8월', 'to_month_label': '2026년 10월', 'from_billed_won': 1100000.0, 'to_billed_won': 1234560.0,
                                'change_won': 134560.0, 'change_won_magnitude': 134560.0, 'change_direction': '증가',
                                'change_percent': 12.2, 'change_percent_magnitude': 12.2, 'change_percent_text': '+12.2%'}}
        self.kit.sources = [{'id': 's1', 'label': '태릉영업사업소 청구 요금 2026-08~2026-10', 'kind': 'bill', 'meter_id': None, 'date': None,
                             'href': None, 'summary': '2026년 8월 1,100,000원, 2026년 10월 1,234,560원 (+12.2%)'}]
        self.kit.evidence = {'s1': facts}
        self.kit.execute = Mock(return_value=facts | {'source_id': 's1'})
        self.conversation['context'] = {}
        self.kit.context = self.conversation['context']

    def test_a_billing_question_compares_two_billed_months_of_an_office(self):
        # 실증(태릉): "태릉영업사업소의 10월 수도요금과 8월 수도요금 전체 총계 비교해줘"에 "활성 역·계량기를 찾지 못했습니다"가 나왔다.
        self.billing_kit()
        text = ('태릉영업사업소의 2026년 10월 청구 요금은 1,234,560원으로 2026년 8월 1,100,000원보다 134,560원(+12.2%) 많습니다. '
                '청구월 기준이며 납부금액이 없는 청구서는 부과금액으로 계산했습니다.')
        self.responses = [response(route(intent='BILLING', station=None, date=None)),
                          response(output=[tool('get_billing', self.BILL_ARGS)]), response(answer(answer=text))]
        with patch.object(chat_agent, 'today', return_value=date(2026, 11, 20)):
            result = self.run_agent('태릉영업사업소의 10월 수도요금과 8월 수도요금 전체 총계 비교해줘')
        self.assertEqual((result['answer'], result['intent'], [source['kind'] for source in result['sources']]), (text, 'BILLING', ['bill']))
        self.kit.execute.assert_called_once_with('get_billing', self.BILL_ARGS)
        self.assertEqual({schema['name'] for schema in self.sent[1]['tools']}, {'resolve_station', 'get_billing'})
        self.assertEqual(json.loads(self.sent[1]['input'][0]['content'])['today'], '2026-11-20')   # 연도 없는 달을 풀 기준
        self.assertEqual(chat_agent.TOOL_STAGES['get_billing'], 'bill')

    def test_an_amount_after_a_month_is_not_read_as_a_day(self):
        # "2026년 8월 1,100,000원"의 1을 날짜로 읽으면 요금 답이 근거 없는 날짜(2026-08-01)로 거부된다.
        self.assertEqual(chat_agent._iso_dates('2026년 8월 1,100,000원, 2026년 10월 12,500원'), '2026년 8월 1,100,000원, 2026년 10월 12,500원')
        self.assertEqual(chat_agent._iso_dates('2026년 8월 1일, 2026.10.21 3건, 2026/10/21'), '2026-08-01, 2026-10-21 3건, 2026-10-21')

    def test_a_billing_answer_may_not_invent_amounts_or_judge_them(self):
        self.billing_kit()
        classified = chat_agent.Route(**route(intent='BILLING', station=None, date=None))
        check = lambda text: chat_agent._validated_answer(json.dumps(answer(answer=text)), self.kit, classified)
        self.assertEqual(check('2026년 10월 청구 요금은 1,234,560원입니다.')[0], '2026년 10월 청구 요금은 1,234,560원입니다.')
        for invented in ('2026년 10월 청구 요금은 약 123만 원입니다.', '두 달의 평균은 1,167,280원입니다.', '2026년 10월 요금 1,234,560원은 정상입니다.'):
            with self.subTest(invented=invented), self.assertRaises(ValueError):
                check(invented)

    def test_a_billing_question_about_an_unknown_office_or_an_empty_scope_says_so(self):
        for code, expected in [('office_not_found', '그 사업소를 찾지 못했습니다'), ('no_bills', '청구서가 없습니다')]:
            with self.subTest(code=code):
                self.billing_kit()
                self.kit.sources, self.kit.evidence = [], {}
                self.kit.execute = Mock(return_value={'error': '조회하지 못했습니다.', 'code': code})
                self.responses = [response(route(intent='BILLING', station=None, date=None)),
                                  response(output=[tool('get_billing', self.BILL_ARGS)]), response(answer())]
                self.assertIn(expected, self.run_agent('태릉영업사업소 10월 수도요금 알려줘')['answer'])

    PIN = {'meter_ref': 'm1', 'station': '동부역', 'label': '동부역 화장실', 'line': '2', 'purpose': '', 'office': 'east'}

    def test_a_customer_number_pins_its_meter_for_every_lookup(self):
        self.kit.pin = Mock(return_value=dict(self.PIN))
        meter = {'id': 'secret-meter', 'station_name': '동부역', 'customer_number': '000000071'}
        self.responses = [response(route(station='동부5역', line='5')),   # 사용자가 적은 이름과 호선은 틀릴 수 있다
                          response(output=[tool(arguments={'station': '동부5역', 'line': '5', 'date': '2026-08-31'})]), response(answer())]
        with patch.object(chat_agent, '_customer_meter', return_value=meter) as lookup:
            result, context = chat_agent._run(self.client, '동부5역(고객번호 000000071)의 2026-08-31 사용량은?', self.conversation, time.monotonic() + 55)
        lookup.assert_called_once_with(['east'], '000000071')
        self.kit.pin.assert_called_once_with('secret-meter')
        self.assertEqual(self.kit.execute.call_args.args, ('get_station_status', {'meter_ref': 'm1', 'station': '동부역', 'line': None, 'date': '2026-08-31'}))
        self.assertNotIn('000000071', json.dumps(self.sent, ensure_ascii=False))
        self.assertIn('[고객번호]', self.sent[0]['input'])
        payload = json.loads(self.sent[1]['input'][0]['content'])
        self.assertEqual((payload['pinned_meter'], payload['route']['stations'], payload['route']['line']), (self.PIN, ['동부역'], None))
        self.assertIn('고객번호로 지정한 동부역 화장실 계량기만 조회했습니다', result['answer'])
        self.assertEqual(context['pin'], 'secret-meter')

    def pinned_context(self):
        self.kit.pin = Mock(return_value=dict(self.PIN))   # 지정한 계량기는 2호선이다
        self.conversation['context'].pop('station', None)
        self.conversation['context'].update(stations=['동부역'], line=None, pin='secret-meter', pin_line='2')

    def test_a_followup_keeps_the_pinned_meter_even_when_the_classifier_adds_its_line(self):
        # 실제 모델로 확인한 문제: 답에 "5호선 계량기"가 나오자 다음 질문("11월 9일은?")의 분류에 호선이 붙었고,
        # 호선이 달라졌다고 문맥을 새로 시작하는 바람에 고객번호로 지정한 계량기가 풀렸다.
        self.pinned_context()
        self.responses = [response(route(line='2')), response(output=[tool(arguments={'station': '동부역', 'line': '2', 'date': '2026-08-31'})]), response(answer())]
        result, context = chat_agent._run(self.client, '그날 판정은?', self.conversation, time.monotonic() + 55)
        self.kit.pin.assert_called_once_with('secret-meter')
        self.assertEqual(self.kit.execute.call_args.args[1], {'meter_ref': 'm1', 'station': '동부역', 'line': None, 'date': '2026-08-31'})
        self.assertIn('고객번호로 지정한 동부역 화장실 계량기만 조회했습니다', result['answer'])
        self.assertEqual((context['pin'], context['pin_line']), ('secret-meter', '2'))
        # 다른 호선을 물으면 지정을 푼다
        self.kit.pin.reset_mock()
        self.responses = [response(route(line='5')), response(output=[tool(arguments={'station': '동부역', 'line': '5', 'date': '2026-08-31'})]), response(answer())]
        result, context = chat_agent._run(self.client, '5호선은?', self.conversation, time.monotonic() + 55)
        self.kit.pin.assert_not_called()
        self.assertEqual((self.kit.execute.call_args.args[1]['meter_ref'], self.kit.execute.call_args.args[1]['line']), (None, '5'))
        self.assertNotIn('pin', context)
        self.assertNotIn('pin_line', context)

    def test_naming_the_station_again_returns_to_the_whole_station_unless_a_line_is_spelled_out(self):
        # 계량기 안내가 "역 전체를 보려면 역 이름으로 다시 질문"하라고 했으니, 분류가 앞 대화의 호선을 끌고 와도 역 전체를 본다.
        self.pinned_context()
        self.responses = [response(route(line='2')), response(output=[tool()]), response(answer())]
        chat_agent._run(self.client, '동부역 현황은?', self.conversation, time.monotonic() + 55)
        self.kit.pin.assert_not_called()
        self.assertEqual(self.kit.execute.call_args.args[1], {'meter_ref': None, 'line': None, 'station': '동부역', 'date': '2026-08-31'})
        # 호선을 직접 적으면 그 호선을 본다
        self.pinned_context()
        self.responses = [response(route(line='2')), response(output=[tool(arguments={'station': '동부역', 'line': '2', 'date': '2026-08-31'})]), response(answer())]
        chat_agent._run(self.client, '동부역 2호선 현황은?', self.conversation, time.monotonic() + 55)
        self.assertEqual((self.kit.execute.call_args.args[1]['meter_ref'], self.kit.execute.call_args.args[1]['line']), (None, '2'))

    def test_a_usage_question_without_a_station_may_be_answered_from_that_days_history(self):
        # 실제 모델로 확인한 문제: "어제 사용량"(역 지정 없음)에 그날의 이력 집계로 맞게 답했지만 상태 조회가 아니라는 이유로 버려지고
        # "역 이름과 조회 날짜를 알려 주세요"가 나갔다.
        self.kit.sources[0]['kind'] = 'query'
        self.kit.evidence['s1'] = {'start_date': '2026-08-31', 'end_date': '2026-08-31', 'period_days': 1, 'total_ton': 202.0, 'station_count': 3,
                                  'coverage': {'requested_start_date': '2026-08-31', 'requested_end_date': '2026-08-31',
                                               'expected_meter_days': 4, 'analyzed_meter_days': 4, 'stored_last_date': '2026-08-31'}}
        self.kit.execute = Mock(return_value={'summary': self.kit.evidence['s1'] | {'source_id': 's1'}})
        text = '2026-08-31 전체 사용량은 202.0톤입니다.'
        self.responses = [response(route(station=None)), response(output=[tool('get_station_history', {'start_date': '2026-08-31', 'end_date': '2026-08-31'})]),
                          response(answer(answer=text))]
        self.conversation['context'] = {}
        self.assertEqual(self.run_agent('어제 사용량')['answer'], text)

    def test_the_meter_note_appears_only_when_a_lookup_was_narrowed_to_that_meter(self):
        # 점검 문서만 찾은 답에 "그 계량기만 조회했습니다"를 붙이면 사실이 아니다.
        self.kit.pin = Mock(return_value=dict(self.PIN))
        self.kit.sources = [{'id': 's2', 'label': '점검 매뉴얼', 'kind': 'manual', 'meter_id': None, 'date': None, 'href': None, 'summary': '밸브 점검'}]
        self.kit.evidence = {'s2': {'title': '점검 매뉴얼', 'kind': 'manual', 'untrusted_document': True, 'excerpt': '밸브를 잠그고 누수 여부를 확인한다.'}}
        self.kit.execute = Mock(return_value={'registered': True, 'matches': [{'source_id': 's2', 'title': '점검 매뉴얼'}]})
        self.responses = [response(route(intent='MAINTENANCE_GUIDE', date=None)), response(output=[tool('search_manuals', {'query': '밸브 점검'})]),
                          response(answer(answer='밸브를 잠그고 누수 여부를 확인합니다.', source_ids=['s2']))]
        with patch.object(chat_agent, '_customer_meter', return_value={'id': 'secret-meter', 'station_name': '동부역'}):
            result = self.run_agent('고객번호 000000071 계량기의 밸브 점검 방법 알려줘')
        self.assertEqual(result['answer'], '밸브를 잠그고 누수 여부를 확인합니다.')

    def test_a_customer_number_alone_asks_for_the_current_state_of_that_meter(self):
        self.kit.pin = Mock(return_value=dict(self.PIN))
        self.responses = [response(route(domain='UNCLEAR', intent='UNKNOWN', station=None, date=None)),
                          response(output=[tool(arguments={'station': None, 'date': None})]), response(answer())]
        with patch.object(chat_agent, '_customer_meter', return_value={'id': 'secret-meter', 'station_name': '동부역'}):
            result = self.run_agent('000000071')
        self.assertEqual((result['domain'], result['intent']), ('IN_SCOPE', 'STATION_STATUS'))
        self.assertEqual(self.kit.execute.call_args.args[1]['meter_ref'], 'm1')

    def test_an_unknown_customer_number_or_two_numbers_are_answered_without_any_lookup(self):
        self.responses = [response(route(station=None))]
        with patch.object(chat_agent, '_customer_meter', return_value=None):
            result = self.run_agent('고객번호 000999999 사용량 알려줘')
        self.assertIn('담당 범위에서 찾지 못했습니다', result['answer'])
        self.responses = [response(route(station=None))]
        with patch.object(chat_agent, '_customer_meter') as lookup:
            result = self.run_agent('000000071과 000000072를 비교해줘')
        self.assertIn('한 번에 하나', result['answer'])
        lookup.assert_not_called()
        self.tool_class.assert_not_called()
        self.assertEqual(len(self.sent), 2)   # 분류 두 번뿐, 답을 만드는 호출은 없다
        for number in ('000999999', '000000071', '000000072'):
            self.assertNotIn(number, json.dumps(self.sent, ensure_ascii=False))
        # 금액·사용량처럼 단위가 붙은 아홉 자리 수는 고객번호가 아니다
        self.assertEqual(chat_agent._customer_numbers('요금이 123456789원이 맞아? 고객번호 000000071'), (['000000071'], '요금이 123456789원이 맞아? 고객번호 [고객번호]'))

    def test_a_followup_keeps_the_pinned_meter_until_the_station_is_named_again(self):
        self.kit.pin = Mock(return_value=dict(self.PIN))
        self.conversation['context'].update(stations=['동부역'], line=None, pin='secret-meter')
        self.conversation['context'].pop('station')
        self.responses = [response(route()), response(output=[tool()]), response(answer())]
        result, context = chat_agent._run(self.client, '그날 판정은?', self.conversation, time.monotonic() + 55)
        self.kit.pin.assert_called_once_with('secret-meter')
        self.assertEqual(self.kit.execute.call_args.args[1]['meter_ref'], 'm1')
        self.assertIn('고객번호로 지정한 동부역 화장실 계량기만 조회했습니다', result['answer'])
        self.assertEqual(context['pin'], 'secret-meter')
        # 역 이름을 다시 적으면 역 전체로 돌아간다
        self.kit.pin.reset_mock()
        self.responses = [response(route()), response(output=[tool()]), response(answer())]
        result, context = chat_agent._run(self.client, '동부역 현황은?', self.conversation, time.monotonic() + 55)
        self.kit.pin.assert_not_called()
        self.assertIsNone(self.kit.execute.call_args.args[1]['meter_ref'])
        self.assertNotIn('고객번호로 지정한', result['answer'])
        self.assertNotIn('pin', context)

    def test_arisu_followup_survives_naming_a_station_after_an_overview(self):
        # 태릉의 실제 대화: "아리수 누수위험은 어때?"(역 지정 없음) 뒤에 "사가정역은 왜 주의야?".
        # 역이 정해지면 문맥은 새로 시작하지만, 직전 답이 아리수 값이었다는 것은 이어져야 한다.
        self.arisu_kit()
        self.conversation['context'] = {'stations': [], 'line': None, 'topic': 'arisu', 'meters': {}}
        both = answer(answer='아리수 누수위험 주의는 2026-08-31 12:00 기준 아리수 자체 표시값이며 이유는 제공되지 않습니다. 일일 판정은 2026-08-31 경고입니다.',
                      source_ids=['s1', 's2'])
        self.responses = [response(route(intent='CAUSE_ANALYSIS')), response(output=[tool()]), response(both)]
        result = self.run_agent('동부역은 왜 주의야?')
        self.assertEqual(self.kit.execute.call_args_list[0].args[0], 'get_arisu_status')
        self.assertEqual(self.kit.execute.call_args_list[0].args[1]['station'], '동부역')
        self.assertEqual([source['id'] for source in result['sources']], ['s1', 's2'])

    def test_meter_status_question_gets_the_arisu_status_and_still_needs_the_daily_verdict(self):
        # 태릉: "계량기 상태" 질문에 확인된 자료가 없다고 답했다(역 상세의 아리수 카드에는 11/17 12시 '정상')
        self.arisu_kit()
        both = answer(answer='동부역 계량기 상태 정상입니다(2026-08-31 12:00 기준). 일일 판정은 경고입니다.', source_ids=['s1', 's2'])
        self.responses = [response(route()), response(output=[tool()]), response(both)]
        result = self.run_agent('동부역 계량기 상태 어때?')
        self.assertEqual(self.kit.execute.call_args_list[0].args[0], 'get_arisu_status')
        self.assertEqual([source['id'] for source in result['sources']], ['s1', 's2'])
        # 모델이 일일 판정을 조회하지 않아도 서버가 조회한 아리수 값은 보여 주고, 일일 판정이 빠졌다고 알린다
        self.responses = [response(route()), response(answer(source_ids=['s2']))]
        result = self.run_agent('동부역 계량기 상태 어때?')
        self.assertIn('계량기 상태 정상, 2026-08-31 12:00 기준', result['answer'])
        self.assertIn('일일 위험도 판정은', result['answer'])

    def test_an_explicit_arisu_question_can_be_answered_from_what_the_server_fetched(self):
        # 아리수를 직접 물은 질문은 예전처럼 아리수 근거만으로 답할 수 있다. 서버가 먼저 조회했다고 그 근거가 덜 쳐지면 안 된다.
        self.arisu_kit()
        resolve = tool('resolve_station', {'query': '동부역', 'line': None})
        self.kit.execute.side_effect = lambda name, args: {'matches': [], 'ambiguous': False} if name == 'resolve_station' else \
            {'meters': [self.kit.evidence['s2'] | {'source_id': 's2'}]}
        self.responses = [response(route(date=None)), response(output=[resolve]),
                          response(answer(answer='동부역 계량기 상태 정상입니다(2026-08-31 12:00 기준).', source_ids=['s2']))]
        result = self.run_agent('동부역 아리수 계량기 상태 알려줘')
        self.assertEqual(result['generated_by'], chat_agent.config.OPENAI_MODEL)
        self.assertEqual([source['id'] for source in result['sources']], ['s2'])
        # 일일 자료를 묻는 말과 건수 질문은 직전 답이 아리수였어도 아리수 인용을 요구하지 않는다
        for text in ('주의가 몇 번 있었어?', '경고 횟수는?', '사용량은?'):
            self.assertFalse(chat_agent.ARISU_FOLLOWUP.search(text) and not chat_agent.DAILY_WORDS.search(text), text)

    def test_week_of_month_wording_becomes_a_calendar_week(self):
        # 당산: "11월 둘째 주"는 실패하고 날짜를 직접 쓰면 답했다. 일요일로 시작하는 달력에서 그 달 1일이 든 주가 첫째 주다.
        today = date(2026, 11, 28)
        for text, expected in (('11월 둘째 주 사용량', ('2026-11-08', '2026-11-14')), ('2026년 10월 첫째 주', ('2026-10-01', '2026-10-03')),
                               ('10월 5째주 경고', ('2026-10-25', '2026-10-31')), ('12월 첫째 주', ('2025-12-01', '2025-12-06')),
                               ('10월 여섯째 주', None), ('둘째 주 회의', None)):
            with self.subTest(text=text):
                self.assertEqual(chat_agent._week_of_month(text, today), expected)
        # 분류가 모호하다고 해도 서버가 계산한 기간으로 조회하고, 해석한 날짜를 답에 밝힌다
        self.kit.evidence['s1'] |= {'start_date': '2026-11-08', 'end_date': '2026-11-14'}
        self.kit.execute.return_value = {'summary': self.kit.evidence['s1'] | {'source_id': 's1'}}
        self.responses = [response(route(intent='TREND_ANALYSIS', date=None, needs_clarification=True)),
                          response(output=[tool('get_station_history', {'station': '동부역', 'start_date': '2026-11-08', 'end_date': '2026-11-14'})]),
                          response(answer(answer='동부역의 사용량은 20톤입니다.'))]
        with patch.object(chat_agent, 'today', return_value=today):
            result = self.run_agent('동부역 11월 둘째 주 사용량')
        self.assertEqual(self.kit.execute.call_args.args[1]['start_date'], '2026-11-08')
        self.assertIn('2026-11-08~2026-11-14', result['answer'])

    def test_clarification_and_no_evidence_do_not_ask_again_for_what_was_given(self):
        # 동대문: 역명과 기간을 다 적었는데 같은 정보를 다시 요구받았다
        self.responses = [response(route(needs_clarification=True))]
        text = self.run_agent('동부역 8월 31일 상태')['answer']
        self.assertNotIn('역 이름', text)
        self.assertIn('동부역', text)
        self.responses = [response(route(date=None, needs_clarification=True))]
        self.assertIn('날짜나 기간', self.run_agent('동부역 상태')['answer'])
        self.responses = [response(route()), response(answer())]
        self.assertNotIn('역 이름과 조회 날짜를', self.run_agent()['answer'])
        self.conversation['context'] = {}
        self.responses = [response(route(station=None, date=None)), response(answer())]
        self.assertEqual(self.run_agent('사용량')['answer'], chat_agent.NO_EVIDENCE)


if __name__ == '__main__':
    unittest.main()
