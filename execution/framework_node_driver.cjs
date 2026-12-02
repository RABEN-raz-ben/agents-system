// Immutable program for registered ESM projects. Runs only in the disposable full-tree job.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const cp = require("node:child_process");
const {pathToFileURL} = require("node:url");

function check(value) {
    if (!value) throw new Error("unsupported project");
}

function jsonValue(value, depth = 0) {
    check(depth <= 24);
    if (value === null || typeof value === "boolean" || typeof value === "string") return value;
    if (typeof value === "number") {
        check(Number.isFinite(value));
        return value;
    }
    check(typeof value === "object" && !Object.getOwnPropertySymbols(value).length);
    if (Array.isArray(value)) {
        check(value.length <= 2048 && Object.keys(value).length === value.length);
        return Array.from({length:value.length}, (_,i) => {
            const field = Object.getOwnPropertyDescriptor(value,i);
            check(field && Object.hasOwn(field,"value"));
            return jsonValue(field.value,depth+1);
        });
    }
    check([Object.prototype,null].includes(Object.getPrototypeOf(value)));
    const fields = Object.getOwnPropertyDescriptors(value);
    check(Object.keys(fields).length <= 2048);
    const result = Object.create(null);
    for (const [k,property] of Object.entries(fields)) {
        check(property.enumerable && Object.hasOwn(property,"value"));
        result[k] = jsonValue(property.value,depth+1);
    }
    return result;
}

async function runFull(ts, root, operation, probe) {
    const temp = fs.mkdtempSync(path.join(os.tmpdir(), "relay-registered-esm-"));
    try {
        const files = [];
        function walk(dir) {
            for (const d of fs.readdirSync(path.join(root, dir), {withFileTypes:true})) {
                if (d.name === ".git") continue;
                const name = path.join(dir,d.name);
                check(!d.isSymbolicLink() && d.name !== "node_modules");
                if (d.isDirectory()) walk(name);
                else {
                    check(d.isFile() && files.length < 4096);
                    files.push(name);
                }
            }
        }
        walk("");
        const pkg = files.includes("package.json") ? JSON.parse(fs.readFileSync(path.join(root,"package.json"),"utf8")) : {};
        const scripts = pkg.scripts ?? {};
        check((pkg.type === "module" || !files.some(p => p.endsWith(".js"))) && !pkg.workspaces && !pkg.imports
            && !Object.hasOwn(scripts,"pretest") && !Object.hasOwn(scripts,"posttest")
            && (scripts.test ?? "node --test") === "node --test");
        check(files.every(p => !p.endsWith(".tsx") && !p.endsWith(".cts") && !p.endsWith(".mts")
            && !p.endsWith(".cjs") && !p.endsWith(".jsx") && !p.endsWith(".d.ts")
            && !p.endsWith("/tsconfig.json") && !p.endsWith("/package.json")));
        const tsfiles = files.filter(p => p.endsWith(".ts"));
        const opts = {strict:true, target:ts.ScriptTarget.ES2020, module:ts.ModuleKind.ES2020,
            moduleResolution:ts.ModuleResolutionKind.NodeJs, skipLibCheck:true, types:[]};
        if (files.includes("tsconfig.json")) {
            const cfg = JSON.parse(fs.readFileSync(path.join(root,"tsconfig.json"),"utf8"));
            const allowed = {strict:[true], noEmit:[true], skipLibCheck:[true], module:["esnext","es2020"],
                target:["es2020"], moduleResolution:["node"]};
            check(Object.keys(cfg).every(k=>["compilerOptions","include","files"].includes(k)));
            check(!cfg.include || JSON.stringify(cfg.include) === '["**/*.ts"]');
            check(!cfg.files || JSON.stringify([...cfg.files].sort()) === JSON.stringify([...tsfiles].sort()));
            check(Object.entries(cfg.compilerOptions ?? {}).every(([k,v]) => Object.hasOwn(allowed,k)
                && allowed[k].includes(typeof v === "string" ? v.toLowerCase() : v)));
        }
        if (tsfiles.length) {
            const program = ts.createProgram(tsfiles.map(p => path.join(root,p)), {...opts,noEmit:true});
            check(!ts.getPreEmitDiagnostics(program).length);
        }
        for (const name of files) {
            if (name === "package.json") continue;
            const filename = path.join(temp,name.replace(/\.ts$/, ".js"));
            fs.mkdirSync(path.dirname(filename),{recursive:true});
            if (name.endsWith(".ts")) {
                const data = fs.readFileSync(path.join(root,name),"utf8");
                fs.writeFileSync(filename,ts.transpileModule(data,{compilerOptions:opts,fileName:name}).outputText,{flag:"wx"});
            } else fs.copyFileSync(path.join(root,name),filename,fs.constants.COPYFILE_EXCL);
        }
        fs.writeFileSync(path.join(temp,"package.json"),JSON.stringify({...pkg,type:"module"}));
        if (operation === "protected") {
            const mod = await import(pathToFileURL(path.join(temp,probe.path.replace(/\.ts$/, ".js"))).href);
            const rows = [];
            for (const args of probe.inputs) rows.push(jsonValue(await mod[probe.symbol](...args)));
            const report = JSON.stringify(rows);
            check(report && report.length <= 16384);
            return {report, status:0};
        }
        // Standard Node discovery runs in a clean built tree with the original project tests.
        const child = cp.spawnSync(process.execPath,["--test","--test-reporter=tap"],{
            cwd:temp,encoding:"utf8",timeout:60000,maxBuffer:128*1024,env:{PATH:"/usr/bin:/bin"},
        });
        check(!child.error && [0,1].includes(child.status));
        const counts = {};
        for (const line of child.stdout.split("\n")) {
            const m = /^# (tests|pass|fail|cancelled|skipped|todo) (\d{1,6})$/.exec(line);
            if (m) { check(!Object.hasOwn(counts,m[1])); counts[m[1]]=Number(m[2]); }
        }
        check(Object.keys(counts).length === 6 && counts.tests > 0
            && counts.pass + counts.fail + counts.cancelled + counts.skipped + counts.todo === counts.tests);
        return {report:JSON.stringify(counts), status:child.status};
    } finally { fs.rmSync(temp,{recursive:true,force:true}); }
}

module.exports = {runFull};
