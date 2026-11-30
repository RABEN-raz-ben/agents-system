import asyncio
import tempfile
import unittest

import httpx

from backend.app import create_app
from integrations.recipes import RECIPE_PAYLOAD_VERSION, trigger


class RecipeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tokens = {role: c * 40 for role, c in (("admin", "a"), ("viewer", "v"), ("operator", "o"))}
        app = create_app({**{r.upper() + "_TOKEN": t for r, t in self.tokens.items()},
                          "DATA_DIR": self.tmp.name})
        self.lifespan = app.router.lifespan_context(app)
        await self.lifespan.__aenter__()
        self.store = app.state.store
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.base = "/api/projects/one/recipes"
        self.value = {"title": "Weekly review", "prompt": "Uniqueprivateword review the local tasks.",
                      "workers": ["research", "software_engineer"]}

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.lifespan.__aexit__(None, None, None)
        self.tmp.cleanup()

    async def api(self, method, path, data=None, role="operator"):
        return await self.client.request(method, path, json=data,
                                         headers={"Authorization": "Bearer " + self.tokens[role]})

    async def make(self):
        response = await self.api("POST", self.base, self.value)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    async def test_crud_run_and_scope_separation(self):
        recipe = await self.make()
        url = self.base + "/" + recipe
        self.assertEqual((await self.api("GET", self.base)).json()[0]["id"], recipe)
        self.assertEqual((await self.api("GET", "/api/projects/two/recipes")).json(), [])
        self.assertEqual(self.store.list_notes("one", "user"), [])
        self.assertEqual(self.store.export_notes("one", "user"), [])
        self.assertEqual(self.store.search("one", "research", "Uniqueprivateword"), [])
        with self.assertRaises(KeyError):
            self.store.update_note(recipe, "one", "user", "oops", "replacement")
        with self.assertRaises(KeyError):
            self.store.delete_note(recipe, "one", "user")
        changed = {**self.value, "title": "Revised", "prompt": "Check local context."}
        self.assertEqual((await self.api("PUT", url, changed)).json()["title"], "Revised")
        self.assertEqual((await self.api("POST", url.replace("/one/", "/two/") + "/run")).status_code, 404)
        response = await self.api("POST", url + "/run")
        self.assertEqual(response.status_code, 202)
        task = response.json()["id"]
        async with asyncio.timeout(5):
            while self.store.task(task)["status"] in {"running", "queued"}:
                await asyncio.sleep(.005)
        result = self.store.task(task)
        self.assertEqual((result["project"], result["status"], result["prompt"]),
                         ("one", "completed", changed["prompt"]))
        self.assertEqual(result["usage"]["calls"], 4)
        self.assertIn(("recipe.run", recipe),
                      [(r["kind"], r["detail"].get("recipe_id")) for r in self.store.events(task)])
        run_audit, = [r for r in self.store.audits() if r["action"] == "recipe.run"]
        self.assertEqual((run_audit["actor"], run_audit["detail"]),
                         ("operator", {"recipe_id": recipe, "id": task, "project": "one"}))
        self.assertEqual((await self.api("POST", url + "/delete", {"confirm_id": recipe})).status_code, 403)
        self.assertEqual((await self.api("POST", url + "/delete", {"confirm_id": "wrong"}, "admin")).status_code, 409)
        self.assertEqual((await self.api("POST", url + "/delete", {"confirm_id": recipe}, "admin")).status_code, 200)
        self.assertEqual((await self.api("GET", self.base)).json(), [])

    async def test_no_implicit_permissions_or_actions(self):
        for fields in [{"workers": ["manager"]}, {"workers": ["unregistered"]}, {"workers": ["qa", "qa"]},
                       {"prompt": " "}, {"project": "two"}, {"allow_external": True}]:
            with self.subTest(fields=list(fields)):
                self.assertEqual((await self.api("POST", self.base, {**self.value, **fields})).status_code, 422)
        for method, path in [("GET", self.base), ("POST", self.base), ("POST", self.base + "/" + "a"*32 + "/run")]:
            self.assertEqual((await self.api(method, path, self.value, "viewer")).status_code, 403)
        with self.assertRaises(ValueError):
            self.store.create_note("one", "shared", "user", "wrong interface", "unsafe", "automation")

    async def test_legacy_recipe_remains_runnable_and_unknown_version_is_rejected(self):
        data = {"prompt": self.value["prompt"], "workers": self.value["workers"]}
        legacy = self.store.save_recipe("one", "Old", data, "operator")["id"]
        future = self.store.save_recipe("one", "Future", dict(data, version=2), "operator")["id"]
        saved = await self.make()
        self.assertEqual(self.store.recipe("one", saved)["content"]["version"], RECIPE_PAYLOAD_VERSION)
        self.assertEqual((await self.api("POST", f"{self.base}/{legacy}/run")).status_code, 202)
        self.assertEqual((await self.api("POST", f"{self.base}/{future}/run")).status_code, 422)

    async def test_independent_quotas_and_ordinary_note_cannot_execute(self):
        note = self.store.create_note("one", "private", "user", "recipe text", "plain content")
        self.assertEqual((await self.api("POST", self.base + "/" + note["id"] + "/run")).status_code, 404)
        for _ in range(32):
            await self.make()
        self.assertEqual((await self.api("POST", self.base, self.value)).status_code, 422)
        note2 = self.store.create_note("one", "private", "user", "More", "normal content")
        self.assertEqual(self.store.note(note2["id"], "one", "user")["title"], "More")

    def test_loopback_trigger_binds_token_to_local_endpoint(self):
        seen = []
        recipe = "a" * 32

        def handler(req):
            seen.append(str(req.url))
            self.assertEqual(req.headers["authorization"], "Bearer " + self.tokens["operator"])
            return httpx.Response(202, json={"id": "b"*32})

        transport = httpx.MockTransport(handler)
        self.assertEqual(trigger("one", recipe, self.tokens["operator"], transport=transport), "b"*32)
        self.assertEqual(seen, [f"http://127.0.0.1:8780/api/projects/one/recipes/{recipe}/run"])
        with self.assertRaisesRegex(ValueError, "identifier"):
            trigger("other/project", recipe, self.tokens["operator"], transport=transport)
        with self.assertRaisesRegex(ValueError, "HTTP 307"):
            trigger("one", recipe, self.tokens["operator"], transport=httpx.MockTransport(
                lambda req: httpx.Response(307, headers={"location": "https://unused.invalid"})))
