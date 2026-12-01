"""Verify the archived rubric, evidence joins, weighted scores, tables, links and file hashes."""
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

root = Path(__file__).resolve().parent
data = json.loads((root / 'scorecard.json').read_text())
evidence = json.loads((root / 'evidence.json').read_text())['records']
ids = [row['id'] for row in evidence]
assert len(ids) == len(set(ids))
card = (root / 'CAPABILITY_SCORECARD.md').read_text()
report = (root / 'FINAL_AUDIT_REPORT.md').read_text()
index = (root / 'EVIDENCE_INDEX.md').read_text()
assert set(ids) == set(re.findall(r'^### (EV-[A-Z0-9-]+)$', index, re.M))

def grade(criteria):
    by = {k: sum(c['weight'] for c in criteria if c['status'] == k) for k in
          ('PASS', 'FAIL', 'BLOCKED', 'NOT_RUN', 'NOT_IMPLEMENTED', 'NOT_APPLICABLE')}
    passed = by['PASS']
    tested = passed + by['FAIL'] + by['NOT_IMPLEMENTED']
    relevant = sum(by.values()) - by['NOT_APPLICABLE']
    def ratio(n, d):
        return float(round(Decimal(n) / Decimal(d), 2)) if d else None
    return dict(passed_weight=passed, assessed_weight=tested, relevant_weight=relevant,
                A=ratio(10*passed, tested), B=ratio(100*tested, relevant), C=ratio(100*passed, relevant))

all_rows = []
for name in ('criteria', 'protocol'):
    assert hashlib.sha256((root / (name+'.txt')).read_bytes()).hexdigest() == data[name+'_sha256']
for registration, domain in zip((root / 'criteria.txt').read_text().splitlines(), data['domains'], strict=True):
    label, name, *rules = registration.split('|')
    assert (label, name, grade(domain['criteria'])) == (domain['id'], domain['name'], domain['scores'])
    summary, = [line for line in card.splitlines() if line.startswith('| '+label+' ·')]
    assert [float(v.strip().rstrip('%')) for v in summary.split('|')[3:6]] == [domain['scores'][s] for s in 'ABC']
    for i, (r, c) in enumerate(zip(rules, domain['criteria'], strict=True)):
        assert c['id'] == 'D'+label+chr(97+i)
        assert r == str(c['weight'])+('!' if c['mandatory'] else '')+c['required_evidence']+' '+c['threshold']
        assert c['evidence'] and set(c['evidence']) <= set(ids) and c['scores'] == grade([c])
        detail, = [line for line in card.splitlines() if line.startswith('| '+c['id']+' |')]
        assert c['threshold'] in detail and '| '+c['status']+' |' in detail
        all_rows.append(c)
assert grade(all_rows) == data['overall']
assert len(data['domains']) == 21 and len(all_rows) == len({c['id'] for c in all_rows}) == 56
assert {k:sum(c['status']==k for c in all_rows) for k in data['criteria_counts']} == data['criteria_counts']
for key in 'ABC':
    assert str(data['overall'][key]) in card and str(data['overall'][key]) in report
for doc in root.glob('*.md'):
    for link in re.findall(r'\]\(([^)\s]+)\)',doc.read_text()):
        path, _, anchor = link.partition('#')
        if path and '://' not in path:
            target = root/path
            assert target.exists(), (doc.name,link)
            if anchor.startswith('L') and anchor[1:].isdigit():
                assert 1 <= int(anchor[1:]) <= len(target.read_text().splitlines()), link
            if path == 'EVIDENCE_INDEX.md' and anchor.startswith('ev-'):
                assert anchor.upper() in ids
for name, expected in json.loads((root/'manifest.json').read_text())['sha256'].items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest() == expected, name
print('PASS: rubric, 21 domains, 56 criteria, evidence joins, weighted totals, Markdown scores, links and SHA-256 manifest')
