"""Build the two scripted, standalone product walkthroughs without model calls."""
import json
from pathlib import Path

here = Path(__file__).resolve().parent
stories = json.loads((here/'scenes.json').read_text(encoding='utf8'))
for story in stories:
    assert len(story['turns']) >= 2
    assert all(len(t) == 2 and all(t) for t in story['turns'] + story['options'])
template = (here/'template.html.in').read_text(encoding='utf8')
payload = json.dumps(stories, ensure_ascii=False, indent=2).replace('<', r'\u003c')
assert template.count('__CASES__') == 1
(here/'index.html').write_text(template.replace('__CASES__', payload), encoding='utf8')
