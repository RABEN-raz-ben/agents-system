import json
import unittest

from execution.development_lock import CATALOG
from execution.development_profiles import commands, detect, server
from execution.protocol import ExecutionError


def data(value):
    return json.dumps(value).encode()


def bottle_project():
    wheel = CATALOG["bottle", "0.13.4"]
    return {
        "app.py": b"from bottle import Bottle\napp = Bottle()\n",
        "app.js": b"document.querySelector('h1').textContent = 'ready';",
        "index.html": b"<!doctype html><html><head><title>Ready</title></head><body><h1></h1></body></html>",
        "test_app.py": b"import unittest\nfrom app import app\n",
        "requirements.txt": b"bottle==0.13.4\n",
        "requirements.lock": f"bottle==0.13.4 --hash=sha256:{wheel.sha256}\n".encode(),
    }


class DevelopmentProfileTests(unittest.TestCase):
    def test_full_stack_plan_comes_from_trusted_policy(self):
        files = bottle_project()
        self.assertEqual(detect(files), {
            "profile": "bottle-web", "status": "supported", "actions": ["build", "test", "lint", "serve"],
            "languages": ["HTML", "JavaScript", "Python"], "frameworks": ["Bottle"], "diagnostics": [],
        })
        self.assertEqual(commands(files, "bottle-web", "build"), [
            ("python", "-m", "compileall", "-q", "."), ("node", "--check", "app.js"), ("dev-check-html", "index.html"),
        ])
        self.assertEqual(commands(files, "bottle-web", "test"), [("python", "-m", "unittest", "discover")])
        self.assertEqual(commands(files, "bottle-web", "lint"), [("dev-lint-py",), ("dev-lint-js", "app.js")])
        self.assertEqual(server(files, "bottle-web"), ("python", "app.py"))

    def test_unpinned_bottle_and_shadowed_runtime_never_receive_actions(self):
        base = bottle_project()
        for changes, reason in (
            ({"requirements.lock": b""}, "invalid_lock"), ({"bottle.py": b""}, "dependency_shadowed"),
            ({"unittest.py": b""}, "runtime_module_shadowed"), ({"sitecustomize.py": b""}, "runtime_module_shadowed"),
            ({"index.html": b'<script src="https://fixture.invalid/client.js"></script>'}, "external_web_asset"),
        ):
            files = {**base, **changes}
            with self.subTest(reason=reason):
                self.assertIn(reason, detect(files)["diagnostics"])
                self.assertEqual(detect(files)["actions"], [])
                with self.assertRaises(ExecutionError):
                    commands(files, "bottle-web", "test")
                with self.assertRaises(ExecutionError):
                    server(files, "bottle-web")

    def test_supported_secondary_profiles_have_distinct_command_surfaces(self):
        cases = [
            ({"main.py": b"def run(): return 1\n"}, "python", ["build", "lint"]),
            ({"ui.js": b"const enabled = true;"}, "javascript", ["build", "lint"]),
            ({"index.html": b"<html></html>"}, "static", ["build", "serve"]),
            ({"server.mjs": b"import http from 'node:http';",
              "api.test.mjs": b"import test from 'node:test';"}, "node", ["build", "test", "lint"]),
            ({"index.ts": b"const x: number = 1;", "tsconfig.json": data({"compilerOptions": {"strict": True}})},
             "typescript", ["build"]),
        ]
        for files, profile, actions in cases:
            with self.subTest(profile=profile):
                result = detect(files)
                self.assertEqual((result["profile"], result["actions"]), (profile, actions))
                with self.assertRaises(ExecutionError):
                    commands(files, profile, "npm install")
                with self.assertRaises(ExecutionError):
                    commands(files, "other", "build")
        self.assertEqual(server(cases[2][0], "static"), ("static", "."))
        self.assertEqual(commands(cases[3][0], "node", "test"), [("node", "--test", "api.test.mjs")])
        self.assertEqual(commands(cases[4][0], "typescript", "build"), [("tsc", "--noEmit")])

    def test_manifests_config_and_source_supply_framework_hints(self):
        samples = [
            ({"app.py": b"from fastapi import FastAPI\n"}, "FastAPI"),
            ({"app.py": b"pass", "requirements.txt": b"Flask>=3"}, "Flask"),
            ({"src/main.js": b"import {x} from 'react';"}, "React"),
            ({"package.json": data({"dependencies": {"express": "^5"}})}, "Express"),
            ({"package.json": b"{}", "package-lock.json": data({
                "lockfileVersion": 3, "packages": {"node_modules/next": {"version": "1.0.0"}},
            })}, "Next.js"),
            ({"main.ts": b"let i=0", "vite.config.ts": b""}, "Vite"),
            ({"App.vue": b"<template></template>"}, "Vue"),
        ]
        for files, framework in samples:
            with self.subTest(framework=framework):
                result = detect(files)
                self.assertIn(framework, result["frameworks"])
                self.assertIsNone(result["profile"])
                self.assertEqual(result["actions"], [])

    def test_project_scripts_are_data_and_dependency_sources_cannot_enter_the_plan(self):
        package = {"name": "demo", "version": "1.0.0", "scripts": {"build": "untrusted_project_script"}}
        files = {"server.js": b"const port = 15555", "package.json": data(package),
                 "package-lock.json": data({"lockfileVersion": 3, "packages": {"": {"name": "demo"}}})}
        self.assertEqual(detect(files)["diagnostics"], ["project_scripts_ignored"])
        self.assertEqual(commands(files, "node", "build"), [("node", "--check", "server.js")])
        changes = [
            {"package.json": data({"workspaces": []})}, {"child/package.json": b"{}"},
            {"pnpm-workspace.yaml": b"packages: []"}, {"npm-shrinkwrap.json": b"{}"},
            {"package.json": data({"dependencies": {"any": "file:../elsewhere"}})},
            {"package-lock.json": data({"lockfileVersion": 3, "packages": {"": {}, "node_modules/pkg": {}}})},
            {"package-lock.json": data({"lockfileVersion": 3, "packages": {"": {"dependencies": {"x": "1.0.0"}}}})},
            {"package-lock.json": data({"lockfileVersion": 3, "packages": {}, "version": "2.0.0"})},
            {"package.json": b'{"name":"a","name":"b"}'}, {"package.json": b" " * 33000},
            {"tsconfig.json": b"{}"}, {"src/Cargo.toml": b""}, {"requirements-dev.txt": b""},
        ]
        for update in changes:
            with self.subTest(update=list(update)):
                self.assertEqual(detect({**files, **update})["actions"], [])
        combined = {**bottle_project(), "server.js": b"const http = require('node:http');"}
        self.assertIsNone(detect(combined)["profile"])

    def test_typescript_config_must_check_all_source_and_never_extend_or_load_plugins(self):
        files = {"alpha.ts": b"const a = 1", "beta.ts": b"const b = 2"}
        for config in ({"extends": "../outside"}, {"exclude": ["beta.ts"]}, {"files": ["alpha.ts"]},
                       {"compilerOptions": {"plugins": [{"name": "project-plugin"}]}},
                       {"compilerOptions": {"outDir": "/elsewhere"}}, {"include": ["../outside/**/*.ts"]}):
            with self.subTest(config=config):
                result = detect({**files, "tsconfig.json": data(config)})
                self.assertIn("unsupported_typescript_config", result["diagnostics"])
                self.assertEqual(result["actions"], [])

    def test_discovery_roots_caps_and_path_validation(self):
        files = {"app.py": b"pass\n", "tests/test_use.py": b"import unittest"}
        self.assertEqual(commands(files, "python", "test"), [("python", "-m", "unittest", "discover", "-s", "tests")])
        unsupported = {**files, "test_root.py": b"import unittest"}
        self.assertNotIn("test", detect(unsupported)["actions"])
        self.assertIn("unsupported_test_layout", detect(unsupported)["diagnostics"])
        self.assertIn("source_count_limit", detect({f"file{i}.js": b"" for i in range(9)})["diagnostics"])
        for path in ("../fake.js", "-flag.js"):
            self.assertEqual(detect({path: b""})["actions"], [])
