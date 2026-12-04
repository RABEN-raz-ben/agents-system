"""Operator-level Phase 12 scenarios on real Relay APIs/SQLite and an injected GitHub transport."""

import asyncio
from contextlib import AsyncExitStack
import json
import secrets
from tempfile import TemporaryDirectory
import unittest

import httpx

from backend.app import create_app
from integrations.net import HTTPResponse
from tests.project_retrieval_cohort import score


class GitHubFixture:
    def __init__(self, credential):
        self.credential = credential
        self.requests = []

    async def request(self, method, url, *, allowed_hosts, headers=None, **kwargs):
        expected = 'https://api.github.com/repos/fixture-studio/thread/branches/relay%2Fpreview'
        if method != 'GET' or url != expected or set(allowed_hosts) != {'api.github.com'}:
            raise AssertionError('Unexpected remote method or destination')
        if headers.get('Authorization') != 'Bearer ' + self.credential:
            raise AssertionError('Unexpected fake credential')
        self.requests.append((method, url))
        body = {'name': 'relay/preview', 'commit': {'sha': '5c' * 20}}
        return HTTPResponse(200, {'content-type': 'application/json'}, json.dumps(body).encode(), url)


class ProjectSkillAcceptance(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.keys = {role + '_TOKEN': secrets.token_urlsafe(32) for role in ('ADMIN', 'OPERATOR', 'VIEWER')}
        self.env = dict(self.keys, DATA_DIR=temp.name, MODEL_PROVIDER='mock')
        self.provider = GitHubFixture(secrets.token_urlsafe(32))
        self.scope = '/api/projects/thames'
        self.other = '/api/projects/rhine'
        await self.start()
        for name in ('thames', 'rhine'):
            await self.send('POST', '/api/projects', {'id': name, 'title': name}, status=201)

    async def start(self):
        self.life = AsyncExitStack()
        self.addAsyncCleanup(self.life.aclose)
        app = create_app(self.env, integration_transport=self.provider)
        await self.life.enter_async_context(app.router.lifespan_context(app))
        self.api = await self.life.enter_async_context(httpx.AsyncClient(
            base_url='http://relay.test', transport=httpx.ASGITransport(app=app)))

    async def send(self, method, path, body=None, *, status=200, role='OPERATOR', params=None):
        response = await self.api.request(method, path, json=body, params=params,
            headers={'Authorization': 'Bearer ' + self.keys[role + '_TOKEN']})
        self.assertEqual(response.status_code, status, (method, path, response.status_code))
        self.assertNotIn(self.provider.credential, response.text)
        return response.json()

    @staticmethod
    def definition():
        return {'schema_version': 1, 'title': 'Read the project brief', 'description': 'Find approved project context',
                'instructions': 'Read the project summary and search the approved project context for the provided query.',
                'triggers': ['project review', 'סקירת פרויקט'], 'inputs': {'query': {'type': 'text', 'required': True}},
                'steps': [{'action': 'project.summary', 'arguments': {}},
                         {'action': 'project.memory_search', 'arguments': {'query': {'input': 'query'}}}],
                'tests': [{'inputs': {'query': 'local example'}, 'expect': [{'step': 0, 'field': 'project', 'equals': 'skill-fixture'},
                                                                    {'step': 1, 'field': 'count', 'equals': 0}]}]}

    async def draft(self, slug, scope='project'):
        path = self.scope + '/skills/' + scope + '/' + slug
        body = {'expected_generation': 0, 'definition': self.definition()}
        await self.send('POST', path + '/draft', body, status=403)
        value = await self.send('POST', path + '/draft', body, status=201, role='ADMIN')
        return path, value

    async def enable(self, path, state):
        for operation in ('validate', 'test', 'enable'):
            state = await self.send('POST', path + '/' + operation,
                {'version': state['version'], 'expected_generation': state['generation']}, role='ADMIN')
        return state

    async def note(self, project, title, content, *, allow):
        return await self.send('POST', project + '/memory', {'category': 'decision', 'title': title,
            'content': content, 'model_context': allow}, status=201)

    async def test_engineering_catalog_and_read_only_contract(self):
        path = self.scope + "/skills/engineering"
        await self.send("GET", path, role="VIEWER", status=403)
        await self.send("GET", "/api/projects/absent/skills/engineering", status=404)
        catalog = (await self.send("GET", path))["items"]
        pin = next(item for item in catalog if item["slug"] == "quality-improvement")
        self.assertEqual(set(pin), {"slug", "version", "digest", "description"})
        chat = (await self.send("POST", self.scope + "/conversations", {"title":"Review"}, status=201))["id"]
        messages = self.scope + "/conversations/" + chat + "/messages"
        for body in ({"mode":"engineering_consult"},
                     {"mode":"repository", "engineering_skill":"feature-engineering"},
                     {"mode":"repository_inspect", "editable_paths":["a.py"]},
                     {"mode":"engineering_consult", "engineering_skill":"auto", "performance_experiment":True},
                     {"mode":"engineering_consult", "engineering_skill":"performance-engineering", "performance_experiment":"yes"},
                     {"mode":"engineering_consult", "engineering_skill":"../outside"}):
            await self.send("POST", messages, dict(body, prompt="Review"), status=422)

    async def test_scope_discovery_provenance_derived_reuse_and_privileges(self):
        term = 'signal-marsh-47'
        main = await self.note(self.scope, 'Marsh station', term + ' is kept in this project.', allow=True)
        private = await self.note(self.scope, 'Hidden station', term + ' PRIVATE-NO-MODEL', allow=False)
        foreign = await self.note(self.other, 'Marsh station', term + ' OTHER-RIVER', allow=True)
        path, draft = await self.draft('station-brief')
        payload = {'version': draft['version'], 'inputs': {'query': term}}
        await self.send('POST', path + '/run', payload, status=409)
        enabled = await self.enable(path, draft)
        for query in ('project review', 'סקירת פרויקט'):
            hits = await self.send('GET', self.scope + '/skills/discover', params={'q': query})
            self.assertEqual([(item['slug'], item['digest']) for item in hits['items']], [('station-brief', enabled['digest'])])
            self.assertEqual((await self.send('GET', self.other + '/skills/discover', params={'q': query}))['items'], [])
        await self.send('POST', path + '/run', payload, role='VIEWER', status=403)
        received = await self.send('POST', path + '/run', payload)
        self.assertEqual((received['status'], received['digest'], received['steps'][0]['result']['project']),
                         ('completed', enabled['digest'], 'thames'))
        self.assertEqual([hit['id'] for hit in received['output']['items']], [main['id']])
        for secret in (private['id'], foreign['id'], 'PRIVATE-NO-MODEL', 'OTHER-RIVER'):
            self.assertNotIn(secret, json.dumps(received))
        derive = {'slug': 'station-copy', 'receipt_id': received['receipt_id'], 'expected_generation': 0}
        await self.send('POST', self.scope + '/skills/derive', derive, status=403)
        await self.send('POST', self.other + '/skills/derive', derive, role='ADMIN', status=404)
        copied = await self.send('POST', self.scope + '/skills/derive', derive, role='ADMIN', status=201)
        self.assertIsNone(copied['active_version'])
        self.assertEqual(copied['origin']['receipt_id'], received['receipt_id'])
        for private_value in (term, main['id'], private['id'], foreign['id']):
            self.assertNotIn(private_value, json.dumps(copied['definition']))
        copy_path = self.scope + '/skills/project/station-copy'
        await self.send('POST', copy_path + '/run', payload, status=409)
        await self.enable(copy_path, copied)
        rerun = await self.send('POST', copy_path + '/run', payload)
        self.assertEqual(rerun['output'], received['output'])
        self.assertNotEqual(rerun['receipt_id'], received['receipt_id'])
        await self.send('POST', path + '/disable', {'version': enabled['version'], 'expected_generation': enabled['generation']}, role='ADMIN')
        await self.send('POST', self.scope + '/skills/derive', dict(derive, slug='old-copy'), role='ADMIN', status=409)
        await self.send('POST', path + '/run', payload, status=409)

    async def test_creator_generalizes_a_literal_after_receipt_and_requires_separate_review(self):
        source = self.definition()
        source.update(inputs={}, steps=[{"action": "text.normalize", "arguments": {"text": "  Ship A ", "lowercase": True}}],
                      tests=[{"inputs": {}, "expect": [{"step": 0, "field": "text", "equals": "ship a"}]}])
        path = self.scope + "/skills/project/fixed-label"
        draft = await self.send("POST", path + "/draft", {"definition": source, "expected_generation": 0}, status=201, role="ADMIN")
        await self.enable(path, draft)
        receipt = await self.send("POST", path + "/run", {"version": 1, "inputs": {}})
        route = self.scope + "/skills/derive"
        params = {"step": 0, "argument": "text", "trigger": "normalize dispatch labels"}
        request = {"receipt_id": receipt["receipt_id"], "expected_generation": 0, "slug": "dispatch-label", "parameterize": params}
        await self.send("POST", route, request, status=403)
        await self.send("POST", route, dict(request, parameterize=dict(params, argument="shell")), status=422, role="ADMIN")
        await self.send("POST", self.other + "/skills/derive", request, status=404, role="ADMIN")
        derived = await self.send("POST", route, request, role="ADMIN", status=201)
        self.assertEqual(derived["origin"]["parameterize"], params)
        self.assertEqual(derived["creator"]["slug"], "skill-creator")
        self.assertEqual(derived["capabilities"], ["text.transform"])
        self.assertIsNone(derived["active_version"])
        self.assertNotEqual(derived["digest"], receipt["digest"])
        next_path = self.scope + "/skills/project/dispatch-label"
        run = {"version": 1, "inputs": {"text": "  NEW    LABEL 42  "}}
        await self.send("POST", next_path + "/run", run, status=409)
        await self.enable(next_path, derived)
        result = await self.send("POST", next_path + "/run", run)
        self.assertEqual(result["output"], {"text": "new label 42"})
        await self.send("POST", next_path + "/run", {"version": 1, "inputs": {}}, status=422)
        await self.send("POST", route, dict(request, slug="duplicate"), role="ADMIN", status=409)
        self.assertEqual((await self.send("GET", self.scope + "/skills/discover", params={"q": "sailboat"}))["items"], [])

    async def test_global_skill_resolves_each_project_data_and_schedule_redelivery_survives_restart(self):
        path, draft = await self.draft('river-survey', scope='global')
        active = await self.enable(path, draft)
        marker = 'ledger-mooring'
        inputs = {'query': marker}
        for project in (self.scope, self.other):
            note = await self.note(project, marker, marker + ' note', allow=True)
            result = await self.send('POST', project + '/skills/global/river-survey/run', {'version': 1, 'inputs': inputs})
            self.assertEqual([row['id'] for row in result['output']['items']], [note['id']])
            self.assertEqual(result['steps'][0]['result']['project'], project.rsplit('/', 1)[-1])
        await self.send('POST', '/api/automations/kill-switch', {'enabled': True}, role='ADMIN')
        base = self.scope + '/automations'
        args = {'scope': 'global', 'slug': 'river-survey', 'version': 1, 'inputs': inputs}
        schedule = {'title': 'Run the approved survey', 'trigger': {'kind': 'event', 'event': 'survey.ready'},
                    'steps': [{'id': 'fetch', 'action': 'skill.run', 'arguments': args}]}
        review = await self.send('POST', base + '/review', schedule)
        approval = {'definition': review['definition'], 'approval': review['approval']}
        await self.send('POST', base, approval, status=403)
        created = await self.send('POST', base, approval, role='ADMIN', status=201)
        target = base + '/' + created['id'] + '/run'
        first, replay = await asyncio.gather(*[self.send('POST', target, {'idempotency_key': 'survey-event-8'}, status=202) for _ in range(2)])
        self.assertEqual(first['id'], replay['id'])
        async with asyncio.timeout(8):
            while True:
                row = await self.send('GET', base + '/runs/' + first['id'])
                if row['status'] not in {'queued', 'running'}:
                    break
                await asyncio.sleep(.025)
        self.assertEqual(row['status'], 'completed', row.get('error'))
        step, = row['steps']
        self.assertEqual((step['attempts'], step['result']['digest']), (1, active['digest']))
        self.assertRegex(step['result']['receipt_id'], '^[a-f0-9]{32}$')
        await self.life.aclose()
        await self.start()
        repeated = await self.send('POST', target, {'idempotency_key': 'survey-event-8'}, status=202)
        self.assertEqual(repeated['id'], first['id'])
        history = await self.send('GET', base + '/runs/' + first['id'])
        self.assertEqual(history['steps'], row['steps'])
        self.assertEqual(self.provider.requests, [])

    async def test_fake_github_branch_inspection_requires_exact_approval_and_reuses_receipt(self):
        base = self.scope + '/integrations'
        await self.send('POST', base, {'id': 'hosted', 'kind': 'github', 'config': {'repository': 'fixture-studio/thread'}}, role='ADMIN', status=201)
        await self.send('PUT', base + '/hosted/credential', {'secret': self.provider.credential}, role='ADMIN')
        await self.send('POST', base + '/hosted/state', {'enabled': True}, role='ADMIN')
        body = {'integration': 'hosted', 'capability': 'branch.inspect', 'arguments': {'name': 'relay/preview'}, 'idempotency_key': 'view-preview-4'}
        pending = await self.send('POST', base + '/actions', body, status=202)
        self.assertEqual(pending['status'], 'pending')
        decision = '/integrations/approvals/' + pending['id'] + '/decision'
        await self.send('POST', self.scope + decision, {'approve': True}, status=403)
        await self.send('POST', self.other + decision, {'approve': True}, role='ADMIN', status=404)
        self.assertEqual(self.provider.requests, [])
        completed = await self.send('POST', self.scope + decision, {'approve': True}, role='ADMIN')
        self.assertEqual(completed['result'], {'name': 'relay/preview', 'sha': '5c'*20})
        repeated = await self.send('POST', base + '/actions', body, status=202)
        self.assertEqual((repeated['id'], repeated['status']), (pending['id'], 'completed'))
        self.assertEqual(len(self.provider.requests), 1)


class IndependentRetrievalAcceptance(unittest.IsolatedAsyncioTestCase):
    async def test_frozen_project_corpus_meets_all_declared_thresholds(self):
        self.assertEqual((await score())['status'], 'VERIFIED')
