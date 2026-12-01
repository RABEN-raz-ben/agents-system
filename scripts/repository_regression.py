"""Public maintenance fixture from Relay's historical fenced-report parsing regression."""

import json


# Verbatim statements from Report.parse in orchestration/reports.py, with only
# indentation changed to extract the parser branch into an editable pure function.
ORIGINAL_REVISION = "c0f6c9667efbad51335ba7a94914da3e01ec110d"
ORIGINAL_BLOB = "adc67063add324de016ace946f8f6ce19fce48f8"
ORIGINAL_BRANCH = r'''body = text.strip()
if body.startswith("```json\n") and body.endswith("\n```"):
    body = body[8:-4]'''
BODY = "def report_body(text):\n" + "\n".join("    " + line for line in ORIGINAL_BRANCH.splitlines()) + "\n    return body\n"
FILES = {
    "fences.py": BODY,
    "report_text.py": "from fences import report_body\n\ndef normalize_report(text):\n    return report_body(text)\n",
    "test_reports.py": r'''import unittest
from report_text import normalize_report

class Reports(unittest.TestCase):
    def test_existing_json(self):
        self.assertEqual(normalize_report('```json\n{"summary":"ok"}\n```'), '{"summary":"ok"}')

    def test_uppercase_fence(self):
        self.assertEqual(normalize_report('```JSON\n{"summary":"ok"}\n```'), '{"summary":"ok"}')
''',
}
GOAL = ("Run the original checks before editing. Fix the public fenced-report parser regression in the imported module. Preserve plain input and "
        "existing lowercase JSON fences. Unwrap bare and case-insensitive JSON fences, including trailing "
        "spaces on the opening fence. Leave other languages and incomplete fences intact. Preserve the public API.")


def independent_cases(sandbox, files):
    # Expected values stay in the evaluator, outside the candidate and its sandbox.
    samples = [
        ("  Plain text  ", "Plain text"), ("```\nα\n```", "α"),
        ("```JsOn  \nשלום\n```", "שלום"), ("```javascript\n{}\n```", "```javascript\n{}\n```"),
        ("```json\nopen", "```json\nopen"),
    ]
    inputs = [pair[0] for pair in samples]
    driver = ("from report_text import normalize_report\nimport json\n"
              f"print(json.dumps([normalize_report(value) for value in {inputs!r}]))\n")
    result = sandbox.run({**files, "observe_reports.py": driver.encode()}, ("python", "observe_reports.py"), timeout=20)
    if result.exit_code or json.loads(result.stdout) != [pair[1] for pair in samples]:
        return 0
    return len(samples)
