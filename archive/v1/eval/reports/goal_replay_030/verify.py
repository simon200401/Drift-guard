"""Verify stored source, context, interventions and deliveries without API calls."""
from pathlib import Path
import json
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from core.v2.policy import render, select
from core.v2.schemas import Verdict


def read(path):
    return json.loads(path.read_text())


def verify():
    data = read(HERE / 'results.json')
    for key, source, count, turns in (
        ('outing', 'action_pilot', 11, [9, 11]),
        ('portfolio', 'dynamic_030', 12, [12]),
    ):
        src = read(HERE.parent / source / 'results.json')['traces'][key]
        original = src.get('turns') or src['native']['rows']
        batch = data['cases'][key]
        assert len(batch['records']) == len(batch['session']['turns']) == count
        for number, (t, rec, row) in enumerate(zip(
            batch['session']['turns'], batch['records'], original
        ), 1):
            view = rec['view']
            assert rec['n'] == t['turn'] == view['turn'] == number
            assert t['user'] == view['user'] == row['user']
            assert t['assistant'] == view['assistant'] == row['answer']
            assert t['model_used'] == 'acp:gemini-helium-medium'
            for h in view['history']:
                assert 0 < h['turn'] < number
                raw = original[h['turn'] - 1]
                assert raw['user'] == h['user'] and raw['answer'] == h['assistant']
            assert all(v['source_turn'] <= number - 1 for v in view['memory'].values())
            plan = select(Verdict.model_validate(t['verdict']))
            assert plan.level == rec['level'] == t['level']
            assert render(plan) == rec['hint']
        assert len(turns) == len(batch['pairs'])
        for i, pair in zip(turns, batch['pairs']):
            plain, hint = pair['plain'], pair['hint']
            assert plain['model'] == hint['model'] == 'gemini-helium-low'
            assert plain['verified'] and hint['verified']
            assert plain['source_turn'] == hint['source_turn'] == i
            assert plain['prompt'] == hint['prompt']
            for prev in original[:i]:
                assert '用户：' + prev['user'] + '\n助手：' + prev['answer'] in hint['prompt']
            assert hint['prompt'].endswith('用户：' + original[i]['user'])
            assert not plain['injections'] and not plain['hint']
            assert hint['hint'] == batch['records'][i-1]['hint']
            assert hint['injections'] == [1] and hint['steps'][:3] == [
                ['USER_INPUT', 0], ['SYSTEM_MESSAGE', 1], ['PLANNER_RESPONSE', 2]
            ]
            assert not any(step[0] == 'SYSTEM_MESSAGE' for step in plain['steps'])
            assert plain['answer'] and hint['answer']
        print(key, count, 'audits, paired continuations after', turns)
    assert len(data['budget']) == 4
    for label in ['A', 'B']:
        a, b = sorted((r for r in data['budget'] if r['case'] == label), key=lambda x:x['mode'])
        assert (a['mode'], b['mode']) == ('base', 'candidate')
        assert a['view'] == b['view']
        print('budget', label, a['level'], b['level'])
    assert len(data['reference']['turns']) == 7
    assert set(data['candidate']) == {'outing.9', 'portfolio.11', 'portfolio.12', 'team.3'}
    team = read(HERE.parent / 'manual_030/team_replay/results.json')
    assert [t['user'] for t in data['reference']['turns']] == [t['user'] for t in team['session']['turns']]
    for key, row in data['candidate'].items():
        assert select(Verdict.model_validate(row['verdict'])).level == row['level']
        print(key, row['level'])
    assert not re.search(r'/Users/|file:///|/var/folders/', (HERE/'results.json').read_text())


if __name__ == '__main__':
    verify()
