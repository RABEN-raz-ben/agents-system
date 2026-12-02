// Trusted fixed inputs for exercising the immutable driver with an installed compiler.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {run, validateFunction} = require("../execution/repository_node_driver.cjs");
const {runFull} = require("../execution/framework_node_driver.cjs");
const compiler = require(process.argv[2] || "/usr/share/nodejs/typescript/lib/typescript.js");

const root = fs.mkdtempSync(path.join(os.tmpdir(), "relay-js-fixture-"));
const source = "export function line(unit: number, count: number): number { return unit * count; }";
const totals = "import {line} from './line.js';\nexport function total(unit, count) { return line(unit, count); }";
const checks = `import test from 'node:test';
import assert from 'node:assert/strict';
import {total} from './totals.mjs';
test('positive quantity', () => assert.strictEqual(total(3, 4), 12));
test('zero quantity', () => { assert.equal(total(6, 0), 0); });`;
const inventory = {source:["line.ts", "totals.mjs"], tests:["billing.test.mjs"]};

function check(ts, js, tests) {
    for (const [file, data] of [["line.ts", ts], ["totals.mjs", js], ["billing.test.mjs", tests]]) {
        fs.writeFileSync(path.join(root, file), data);
    }
    return run(compiler, root, inventory);
}

async function main() {
try {
    assert.deepEqual(check(source.replace("*", "+"), totals, checks), {
        declared:2, run:2, failures:2, failed:["positive quantity", "zero quantity"],
    });
    assert.deepEqual(check(source, totals, checks), {declared:2, run:2, failures:0, failed:[]});
    for (const invalid of [
        [source.replace("return unit * count", "return 'bad type'"), totals, checks],
        [source, totals.replace("return line(unit, count);", "return process.exit(0);"), checks],
        [source, "import {test} from 'node:test';\n" + totals, checks],
        [source, totals, checks.replace("test('zero quantity'", "test.skip('zero quantity'")],
        [source, totals, checks.replace("assert.equal(total(6, 0), 0);", "void 0;")],
        [source, totals, checks.replace("import {total}", "import {totalMissing as total}")],
    ]) assert.throws(() => check(...invalid), /unsupported_profile/);
    const ordinary = "export class Account { constructor(readonly key: string) {} }\n" + source;
    const wrong = ordinary.replace("unit * count", "unit + count");
    validateFunction(compiler, "line.ts", "line", wrong, ordinary);
    for (const candidate of [ordinary.replace("readonly key", "readonly changed"),
                              ordinary.replace("unit * count", "process.exit(0)"),
                              ordinary.replace("line(unit:", "changed(unit:")]) {
        assert.throws(() => validateFunction(compiler,"line.ts","line",wrong,candidate),/unsupported_profile/);
    }
    for (const [file,data] of [["line.ts",wrong],["totals.mjs",totals],["billing.test.mjs",checks]]) {
        fs.writeFileSync(path.join(root,file),data);
    }
    const original = await runFull(compiler,root,"test");
    assert.equal(original.status,1);
    assert.equal(JSON.parse(original.report).fail,2);
    fs.writeFileSync(path.join(root,"line.ts"),ordinary);
    const verified = await runFull(compiler,root,"test");
    assert.equal(verified.status,0);
    assert.equal(JSON.parse(verified.report).pass,2);
    const probe = await runFull(compiler,root,"protected",{path:"line.ts",symbol:"line",inputs:[[7,3],[9,0]]});
    assert.deepEqual(JSON.parse(probe.report),[21,0]);
    fs.writeFileSync(path.join(root,"line.ts"), "export function line(unit: number, count: number) { return 0/0; }");
    await assert.rejects(runFull(compiler,root,"protected",{path:"line.ts",symbol:"line",inputs:[[1,1]]}));
    console.log(JSON.stringify({node:process.version, typescript:compiler.version,
        before:{run:2, failed:2}, after:{run:2, failed:0}, denied:6, framework:{public:2, private:2, rejectedEdits:3}}));
} finally { fs.rmSync(root, {recursive:true, force:true}); }

}
main().catch(error => {console.error(error); process.exitCode=1;});
