// Fixed OCI verifier. Parse project text as data before loading any application byte.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const cp = require("node:child_process");

function requireProfile(condition) {
    if (!condition) throw new Error("unsupported_profile");
}

function languagePolicy(ts) {
    const K = ts.SyntaxKind;
    const binops = new Set(["+", "-", "*", "/", "%", "===", "!==", ">", ">=", "<", "<=", "&&", "||", "??"]);
    const methods = new Set(["trim", "toUpperCase", "toLowerCase", "slice", "includes", "startsWith", "endsWith"]);
    const types = new Set([K.NumberKeyword, K.StringKeyword, K.BooleanKeyword, K.VoidKeyword]);

    function validType(node) {
        return !node || types.has(node.kind) || ts.isArrayTypeNode(node) && validType(node.elementType);
    }

    function identifier(node) {
        requireProfile(ts.isIdentifier(node) && /^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(node.getText())
            && !["eval", "arguments", "__proto__", "constructor", "prototype"].includes(node.text));
        return node.text;
    }

    function expr(node, bindings, calls) {
        if (ts.isStringLiteral(node) || ts.isNumericLiteral(node) || [K.TrueKeyword, K.FalseKeyword, K.NullKeyword].includes(node.kind)) return;
        if (ts.isIdentifier(node)) return requireProfile(bindings.has(identifier(node)));
        if (ts.isParenthesizedExpression(node)) return expr(node.expression, bindings, calls);
        if (ts.isPrefixUnaryExpression(node)) {
            requireProfile([K.MinusToken, K.PlusToken, K.ExclamationToken].includes(node.operator));
            return expr(node.operand, bindings, calls);
        }
        if (ts.isBinaryExpression(node)) {
            requireProfile(binops.has(node.operatorToken.getText()));
            expr(node.left, bindings, calls);
            return expr(node.right, bindings, calls);
        }
        if (ts.isConditionalExpression(node)) {
            for (const value of [node.condition, node.whenTrue, node.whenFalse]) expr(value, bindings, calls);
            return;
        }
        if (ts.isArrayLiteralExpression(node)) {
            for (const element of node.elements) expr(element, bindings, calls);
            return;
        }
        if (ts.isPropertyAccessExpression(node) && node.name.text === "length") return expr(node.expression, bindings, calls);
        if (ts.isCallExpression(node)) {
            requireProfile(!node.typeArguments && !node.questionDotToken);
            const target = node.expression;
            if (ts.isIdentifier(target)) requireProfile(calls.has(identifier(target)) && !bindings.has(target.text));
            else {
                requireProfile(ts.isPropertyAccessExpression(target) && methods.has(target.name.text));
                expr(target.expression, bindings, calls);
            }
            for (const arg of node.arguments) expr(arg, bindings, calls);
            return;
        }
        requireProfile(false);
    }

    function body(statements, bindings, calls) {
        for (const statement of statements) {
            if (ts.isReturnStatement(statement) && statement.expression) expr(statement.expression, bindings, calls);
            else if (ts.isVariableStatement(statement)) {
                requireProfile(!statement.modifiers && statement.declarationList.flags & ts.NodeFlags.Const);
                for (const item of statement.declarationList.declarations) {
                    const name = identifier(item.name);
                    requireProfile(item.initializer && !bindings.has(name) && !calls.has(name) && validType(item.type));
                    expr(item.initializer, bindings, calls);
                    bindings.add(name);
                }
            } else if (ts.isIfStatement(statement)) {
                expr(statement.expression, bindings, calls);
                for (const arm of [statement.thenStatement, statement.elseStatement].filter(Boolean)) {
                    body(ts.isBlock(arm) ? arm.statements : [arm], new Set(bindings), calls);
                }
            } else requireProfile(false);
        }
    }

    return {identifier, expr, body, validType};
}

function validateFunction(ts, name, symbol, before, after) {
    const {identifier, body} = languagePolicy(ts);
    function locate(text) {
        requireProfile(Buffer.byteLength(text) <= 32000 && !/^\s*\/\/\//m.test(text));
        const tree = ts.createSourceFile(name, text, ts.ScriptTarget.ES2020, true);
        requireProfile(!tree.parseDiagnostics.length && !tree.checkJsDirective && !tree.commentDirectives?.length);
        const fns = tree.statements.filter(node => ts.isFunctionDeclaration(node) && node.name?.text === symbol);
        requireProfile(fns.length === 1 && fns[0].body && fns[0].modifiers?.some(m => m.kind === ts.SyntaxKind.ExportKeyword)
            && !fns[0].modifiers.some(m => m.kind === ts.SyntaxKind.DefaultKeyword));
        const fn = fns[0];
        const start = fn.body.getStart(tree) + 1;
        const end = fn.body.end - 1;
        return {fn, prefix:text.slice(0,start), suffix:text.slice(end)};
    }
    const source = locate(before);
    const candidate = locate(after);
    requireProfile(source.prefix === candidate.prefix && source.suffix === candidate.suffix);
    const params = new Set(candidate.fn.parameters.map(p => identifier(p.name)));
    requireProfile(params.size === candidate.fn.parameters.length);
    body(candidate.fn.body.statements, params, new Set());
}

function checkProject(ts, root, inventory, temp) {
    const K = ts.SyntaxKind;
    const {identifier, expr, body, validType} = languagePolicy(ts);
    const modules = new Map();
    const cases = new Set();
    const tests = [];

    function relativeImport(from, spec) {
        requireProfile(/^\.\.?\/(?:[A-Za-z_][\w.-]*\/)*[A-Za-z_][\w.-]*\.(?:js|mjs)$/.test(spec));
        const dest = path.posix.normalize(path.posix.join(path.posix.dirname(from), spec));
        const target = inventory.source.includes(dest) ? dest : dest.replace(/\.js$/, ".ts");
        requireProfile(inventory.source.includes(target));
        return target;
    }

    for (const file of [...inventory.source, ...inventory.tests]) {
        const text = fs.readFileSync(path.join(root, file), "utf8");
        requireProfile(Buffer.byteLength(text) <= 32000 && !/^\s*\/\/\//m.test(text));
        const tree = ts.createSourceFile(file, text, ts.ScriptTarget.ES2020, true);
        requireProfile(tree.parseDiagnostics.length === 0 && !tree.checkJsDirective && !tree.commentDirectives?.length);
        let count = 0;
        function bound(node) {
            requireProfile(++count <= 1600);
            ts.forEachChild(node, bound);
        }
        bound(tree);
        const names = new Set();
        const exports = new Set();
        const imports = [];
        const funcs = [];
        const testBodies = [];
        const isTest = inventory.tests.includes(file);
        const testBuiltins = new Set();
        for (const node of tree.statements) {
            if (ts.isImportDeclaration(node)) {
                const spec = node.moduleSpecifier;
                const clause = node.importClause;
                requireProfile(ts.isStringLiteral(spec) && clause && !clause.isTypeOnly && !node.assertClause && !node.attributes);
                if (isTest && ["node:test", "node:assert/strict"].includes(spec.text)) {
                    const name = spec.text === "node:test" ? "test" : "assert";
                    requireProfile(clause.name && identifier(clause.name) === name && !clause.namedBindings && !testBuiltins.has(name));
                    testBuiltins.add(name);
                } else {
                    const target = relativeImport(file, spec.text);
                    requireProfile(!clause.name && clause.namedBindings && ts.isNamedImports(clause.namedBindings));
                    for (const item of clause.namedBindings.elements) {
                        const name = identifier(item.name);
                        requireProfile(!item.isTypeOnly && !names.has(name) && !["test", "assert"].includes(name));
                        names.add(name);
                        imports.push([target, identifier(item.propertyName || item.name)]);
                    }
                }
            } else if (!isTest && ts.isFunctionDeclaration(node)) {
                const name = identifier(node.name);
                requireProfile(!names.has(name) && node.body && !node.typeParameters && !node.asteriskToken && !node.decorators
                    && validType(node.type) && (!node.modifiers || node.modifiers.every(m => m.kind === K.ExportKeyword)));
                names.add(name);
                funcs.push(node);
                if (node.modifiers?.length) exports.add(name);
            } else if (isTest && ts.isExpressionStatement(node)) testBodies.push(node.expression);
            else requireProfile(false);
        }
        for (const fn of funcs) {
            const params = new Set();
            for (const param of fn.parameters) {
                const name = identifier(param.name);
                requireProfile(!names.has(name) && !params.has(name) && validType(param.type)
                    && !param.decorators && !param.modifiers && !param.dotDotDotToken);
                if (param.initializer) expr(param.initializer, new Set(), new Set());
                params.add(name);
            }
            body(fn.body.statements, params, names);
        }
        if (isTest) {
            requireProfile(testBuiltins.size === 2 && testBodies.length);
            for (const call of testBodies) {
                requireProfile(ts.isCallExpression(call) && ts.isIdentifier(call.expression) && call.expression.text === "test"
                    && call.arguments.length === 2 && ts.isStringLiteral(call.arguments[0]));
                const label = call.arguments[0].text;
                const fn = call.arguments[1];
                requireProfile(/^[\p{L}\p{N} ._-]{1,80}$/u.test(label) && !cases.has(label) && cases.size < 200
                    && ts.isArrowFunction(fn) && !fn.parameters.length && !fn.modifiers);
                cases.add(label);
                const assertions = ts.isBlock(fn.body) ? Array.from(fn.body.statements, statement => {
                    requireProfile(ts.isExpressionStatement(statement));
                    return statement.expression;
                }) : [fn.body];
                requireProfile(assertions.length > 0);
                for (const assertion of assertions) {
                    requireProfile(ts.isCallExpression(assertion) && ts.isPropertyAccessExpression(assertion.expression)
                        && ts.isIdentifier(assertion.expression.expression) && assertion.expression.expression.text === "assert"
                        && ["equal", "strictEqual", "deepEqual", "deepStrictEqual"].includes(assertion.expression.name.text)
                        && assertion.arguments.length === 2);
                    for (const value of assertion.arguments) expr(value, new Set(), names);
                }
            }
            tests.push(file);
        }
        modules.set(file, {imports, exports, text});
    }
    for (const mod of modules.values()) {
        for (const [target, name] of mod.imports) requireProfile(modules.get(target)?.exports.has(name));
    }
    requireProfile(tests.length > 0 && cases.size > 0);
    const opts = {strict: true, noEmit: true, target: ts.ScriptTarget.ES2020,
        module: ts.ModuleKind.ES2020, moduleResolution: ts.ModuleResolutionKind.NodeJs, types: [], skipLibCheck: true};
    const typed = inventory.source.filter(file => file.endsWith(".ts")).map(file => path.join(root, file));
    if (typed.length) {
        const program = ts.createProgram(typed, opts);
        requireProfile(ts.getPreEmitDiagnostics(program).length === 0);
    }
    fs.writeFileSync(path.join(temp, "package.json"), '{"type":"module"}');
    for (const [file, mod] of modules) {
        const dest = path.join(temp, file.replace(/\.ts$/, ".js"));
        fs.mkdirSync(path.dirname(dest), {recursive:true});
        const text = file.endsWith(".ts") ? ts.transpileModule(mod.text, {
            fileName:file, compilerOptions:{target:opts.target, module:opts.module},
        }).outputText : mod.text;
        fs.writeFileSync(dest, text, {flag:"wx"});
    }
    const child = cp.spawnSync(process.execPath, ["--test", "--test-reporter=tap", "--", ...tests], {
        cwd:temp, encoding:"utf8", timeout:15000, maxBuffer:96 * 1024, env:{PATH:"/usr/bin:/bin"},
    });
    requireProfile(!child.error && [0, 1].includes(child.status));
    const seen = new Set();
    const failed = [];
    for (const line of child.stdout.split("\n")) {
        const match = /^(ok|not ok) [0-9]+ - (.+)$/.exec(line);
        if (!match) continue;
        requireProfile(cases.has(match[2]) && !seen.has(match[2]));
        seen.add(match[2]);
        if (match[1] === "not ok") failed.push(match[2]);
    }
    requireProfile(seen.size === cases.size && (child.status === 0) === (failed.length === 0));
    return {declared:cases.size, run:seen.size, failures:failed.length, failed:failed.slice(0, 4)};
}

function run(ts, root, inventory) {
    const temp = fs.mkdtempSync(path.join(os.tmpdir(), "relay-node-test-"));
    try { return checkProject(ts, root, inventory, temp); }
    finally { fs.rmSync(temp, {recursive:true, force:true}); }
}

module.exports = {run, validateFunction};

function runEnrollment(args, compiler) {
    try {
        const ts = compiler || require("/usr/share/nodejs/typescript/lib/typescript.js");
        const [operation, filename, target, symbol] = args;
        if (operation === "framework-node-policy") {
            validateFunction(ts,filename,target,fs.readFileSync("original.txt","utf8"),fs.readFileSync("candidate.txt","utf8"));
            console.log("validated");
        } else {
            const temp = fs.mkdtempSync(path.join(os.tmpdir(),"relay-node-assert-"));
            try {
                for (const [name,data] of [[target,`export function ${symbol}(){return null;}`],
                                           [filename,fs.readFileSync("input.txt","utf8")]]) {
                    const dest = path.join(temp,name);
                    fs.mkdirSync(path.dirname(dest),{recursive:true});
                    fs.writeFileSync(dest,data,{flag:"wx"});
                }
                const result = run(ts,temp,{source:[target],tests:[filename]});
                console.log(result.declared);
            } finally { fs.rmSync(temp,{recursive:true,force:true}); }
        }
    } catch { process.exitCode = 2; }
}
