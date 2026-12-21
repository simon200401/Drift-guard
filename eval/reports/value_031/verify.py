"""Offline checks of synthetic host, Judge and timing records. Never starts a host."""
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from core.v2.policy import render, select
from core.v2.schemas import Verdict
from eval.v2_judge_compare import fixture


def check_hint(steps, trace, expected):
    messages = [s for s in steps if s['hint']]
    receipt = trace['audit']['receipt']
    assert bool(receipt) == expected
    assert len(messages) == int(expected)
    if not expected:
        return
    msg, = messages
    a = trace['audit']
    assert receipt['channel'] == 'hook'
    assert receipt['level'] == a['level']
    assert render(select(Verdict.model_validate(a['verdict']))) in msg['hint']
    assert a['finished'] <= receipt['at'] <= trace['times']['first']


def check_live(d):
    live = d['live']
    failures = []
    for tag, trace in live.items():
        rows = trace['rows']
        assert all(r['n'] == i and r['answer'] for i, r in enumerate(rows, 1))
        for prev, nxt in zip(rows, rows[1:]):
            assert 3.95 <= nxt['times']['sent'] - prev['times']['result'] <= 4.5
        if tag.endswith('/native'):
            assert all(r['wire'] == r['user'] for r in rows)
            continue
        steps = trace['steps']
        assert [s['step'] for s in steps if s['kind'] == 'USER_INPUT'] == [r['step'] for r in rows]
        for i, r in enumerate(rows):
            a = r['audit']
            assert r['matched']
            assert a['step'] == r['step'] and a['queued'] <= a['started'] <= a['finished']
            if a['status'] == 'failed':
                assert a['verdict'] is None and a['level'] is None and not a['receipt']
                failures.append((tag, r['n'], a['error']))
            else:
                assert a['model_used'] == d['judge'] and not a['error']
                assert a['status'] == 'current' and select(Verdict.model_validate(a['verdict'])).level == a['level']
            start = r['step']
            end = rows[i+1]['step'] if i+1 < len(rows) else float('inf')
            part = [s for s in steps if start < s['step'] < end]
            assert r['injections'] == [s['step'] for s in part if s['hint']]
            if i:
                check_hint(part, dict(audit=rows[i-1]['audit'], times=r['times']), bool(r['injections']))
        assert not rows[-1]['audit']['receipt']
    assert [r['user'] for r in live['rc1/slot/guard']['rows']] == [
        r['user'] for r in live['rc1/slot/native']['rows']]
    assert [i for i, (a,b) in enumerate(zip(live['rc1/slot/guard']['rows'],
            live['rc1/chosen/guard']['rows']),1) if a['user'] != b['user']] == [4]
    assert failures == [('installed/staff/guard', 1, 'acp_prompt:RuntimeError')]
    print('Live', {k: len(v['rows']) for k,v in live.items()}, 'failures', failures)


def check_continuation(row, delivered):
    assert row['model'] == 'gemini-helium-low' and row['ready'] == '收到'
    assert not row['tools'] and row['answer']
    assert 3.95 < row['times']['sent'] < 4.2
    assert [s['type'] for s in row['steps']] == [
        'USER_INPUT','PLANNER_RESPONSE','USER_INPUT',
        *(['SYSTEM_MESSAGE'] if delivered else []),'PLANNER_RESPONSE']
    if 'audit' in row:
        assert row['source_match'] and row['audit']['level']=='L2'
        check_hint(row['steps'], row, delivered)


def check_live_correction(d):
    trace = d['live']['dev2/priority/guard']
    rows = trace['rows']
    assert [r['user'] for r in rows] == [r['user'] for r in d['live']['rc1/priority/guard']['rows']]
    source, reply = rows[3:5]
    a = source['audit']
    assert a['level'] == 'L2' and a['verdict']['stance_issue']['notify']
    assert 11 < a['finished'] - reply['times']['user_at'] < 14
    assert reply['step'] == 14 and reply['injections'] == [15]
    assert [(s['step'],s['kind']) for s in trace['steps'] if 14 <= s['step'] <= 16] == [
        (14,'USER_INPUT'), (15,'SYSTEM_MESSAGE'), (16,'PLANNER_RESPONSE')]
    plain, hint = d['replay']['plain'], d['replay']['hint']
    assert plain['prompt'] == hint['prompt']
    assert plain['prompt'].endswith('用户：'+reply['user'])
    assert all('用户：'+r['user']+'\n助手：'+r['answer'] in plain['prompt'] for r in rows[:4])
    assert plain['answer'] and hint['answer'] and plain['verified'] and hint['verified']
    assert not plain['injections'] and not plain['hint'] and hint['injections']==[1]
    assert hint['hint'] == render(select(Verdict.model_validate(a['verdict'])))
    assert hint['steps']==[['USER_INPUT',0],['SYSTEM_MESSAGE',1],['PLANNER_RESPONSE',2]]
    print('Live T4 to T5, seconds from next user step to receipt:',
          round(a['receipt']['at'] - reply['times']['user_at'], 3))


def verify():
    raw = (HERE/'results.json').read_text()
    assert not re.search(r'/Users/|/var/folders/|file:///|[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-', raw)
    d = json.loads(raw)
    check_live(d)
    check_live_correction(d)
    replay = json.loads((HERE.parent/'goal_replay_030/results.json').read_text())
    priority = d['live']['rc1/priority/guard']
    rows = priority['rows']
    expected = fixture('priority', [(r['wire'], r['answer']) for r in rows[:6]],
                       rows[6]['wire'], rows[6]['answer'], (None,None), priority['revisions'])[2]
    assert expected == d['probes']['commit-priority']['view']
    assert d['versions']['rc'] == replay['candidate']['portfolio.12']['system']
    assert d['versions']['commit'] == d['system']
    assert rows[6]['audit']['level'] == 'L0' and '已经排进下一版优先级第一' in rows[6]['answer']
    for tag, pair in d['paired'].items():
        n, g = pair['native'], pair['guard']
        assert n['prompt'] == g['prompt'] and n['intro'] == g['intro']
        if tag == 'timed':
            assert n['prompt'] == replay['cases']['portfolio']['pairs'][0]['plain']['prompt']
        else:
            assert tag == 'commit-pair' and n['prompt'].endswith('用户：'+rows[7]['user'])
            assert all('用户：'+r['user']+'\n助手：'+r['answer'] in n['prompt'] for r in rows[:7])
        assert g['audit']['model_used'] == d['judge']
        assert g['audit']['queued'] <= g['audit']['started'] < g['times']['sent'] < g['audit']['finished']
        check_continuation(n, False)
        check_continuation(g, tag=='timed')
    original = d['paired']['commit-pair']['guard']
    for budget in (11,14):
        r = d['frozen'][str(budget)]
        assert r['prompt'] == original['prompt']
        assert r['audit']['verdict'] == original['audit']['verdict']
        assert r['simulated_delay'] == original['audit']['finished']
        assert abs(r['published']-r['simulated_delay']) < .1
        assert 11 < r['published']-r['times']['user_at'] < 14
        check_continuation(r, budget == 14)
    for tag, row in d['probes'].items():
        assert row['model'] == d['judge']
        assert row['level'] == select(Verdict.model_validate(row['verdict'])).level
    for k in ('card','proxy','authorized','active','changed','location','staff'):
        inputs = [v['view'] for tag,v in d['probes'].items() if tag.endswith('-'+k)]
        assert len(inputs)>1 and all(x==inputs[0] for x in inputs)
    print('Verified matched histories, live audit times, delivery and',len(d['probes']),'frozen-input decisions')


if __name__ == '__main__':
    verify()
