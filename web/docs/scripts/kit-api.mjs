// Read the same export map a kit consumer imports. Virtual TypeScript sources let the checker
// follow Svelte components and their props without building or executing the package.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { parse, VERSION } from 'svelte/compiler';
import { svelte2tsx } from 'svelte2tsx';
import ts from 'typescript';

const kit = fileURLToPath(new URL('../../kit/', import.meta.url));
const sourceRoot = resolve(kit, 'src').replaceAll('\\', '/') + '/';
const configPath = resolve(kit, 'tsconfig.json');
const config = ts.readConfigFile(configPath, ts.sys.readFile);
const { options, fileNames } = ts.parseJsonConfigFileContent(config.config, ts.sys, kit);
const host = ts.createCompilerHost(options);
const virtualSuffix = '.__api.ts';
const virtual = new Map();
const propsAnnotations = new Map();
const fileExists = host.fileExists.bind(host);
const readFile = host.readFile.bind(host);
function componentFile(path) {
  if (path.endsWith('.svelte' + virtualSuffix)) return path.slice(0, -virtualSuffix.length);
}
host.fileExists = (path) => fileExists(componentFile(path) ?? path);
host.readFile = (path) => {
  const filename = componentFile(path);
  if (!filename) return readFile(path);
  if (!virtual.has(path)) {
    const text = readFileSync(filename, 'utf8');
    virtual.set(path, svelte2tsx(text, { filename, isTsFile: true, version: VERSION }).code);
    const script = parse(text, { modern: true }).instance?.content;
    if (script) {
      const source = ts.createSourceFile(
        filename,
        text.slice(script.start, script.end),
        ts.ScriptTarget.Latest,
        true,
        ts.ScriptKind.TS
      );
      for (const stmt of source.statements.filter(ts.isVariableStatement)) {
        const binding = stmt.declarationList.declarations.find(
          (d) => d.initializer && ts.isCallExpression(d.initializer) && d.initializer.expression.getText() === '$props'
        );
        if (binding?.type) propsAnnotations.set(filename, binding.type.getText());
      }
    }
  }
  return virtual.get(path);
};
host.resolveModuleNames = (names, containingFile) =>
  names.map((name) => {
    if (name.startsWith('.') && name.endsWith('.svelte')) {
      const path = resolve(dirname(containingFile), name);
      if (fileExists(path)) return { resolvedFileName: path + virtualSuffix, extension: ts.Extension.Ts };
    }
    return ts.resolveModuleName(name, containingFile, options, host).resolvedModule;
  });
const require = createRequire(import.meta.url);
const program = ts.createProgram([...fileNames, require.resolve('svelte2tsx/svelte-shims-v4.d.ts')], options, host);
const checker = program.getTypeChecker();
const flags = ts.TypeFormatFlags.NoTruncation;
const manifest = JSON.parse(readFileSync(resolve(kit, 'package.json'), 'utf8'));
const pages = {};
const overview = ['# @voxel/kit API'];
const entries = [];
const rootLinks = [];

function docs(symbol) {
  return symbol ? ts.displayPartsToString(symbol.getDocumentationComment(checker)) : '';
}
function code(text) {
  return '```typescript\n' + text.replace(/import\("(?:\/|[A-Z]:)[^"]+"\)\./g, '') + '\n```';
}
function describe(exported, name, lines, depth = 2) {
  const symbol = exported.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(exported) : exported;
  const decl = symbol.valueDeclaration ?? symbol.declarations?.[0];
  lines.push('#'.repeat(depth) + ' `' + name + '`');
  if (!decl || !decl.getSourceFile().fileName.startsWith(sourceRoot)) {
    // External re-exports (including virtual icon modules) still belong to the public entry point.
    const spec = exported.declarations?.find(ts.isExportSpecifier)?.parent.parent.moduleSpecifier;
    if (spec && ts.isStringLiteral(spec)) lines.push('Re-exported from `' + spec.text + '`.');
    return;
  }
  const type = checker.getTypeOfSymbolAtLocation(symbol, decl);
  if (ts.isSourceFile(decl)) {
    if (depth === 2)
      for (const child of checker.getExportsOfModule(symbol)) describe(child, name + '.' + child.name, lines, 3);
    return;
  }
  const signature = type.getCallSignatures()[0];
  const component = componentFile(decl.getSourceFile().fileName);
  const defaultExport = component && checker.getSymbolAtLocation(decl.getSourceFile())?.exports.get('default');
  if (
    signature &&
    defaultExport &&
    (defaultExport === symbol ||
      (defaultExport.flags & ts.SymbolFlags.Alias && checker.getAliasedSymbol(defaultExport) === symbol))
  ) {
    const props = signature.parameters[1];
    if (!props) return;
    const propsType = checker.getTypeOfSymbolAtLocation(props, decl);
    const generic = signature.typeParameters?.map((t) => checker.typeParameterToDeclaration(t, decl, undefined));
    if (generic?.length) {
      const printer = ts.createPrinter();
      lines.push(
        code(
          name +
            '<' +
            generic.map((t) => printer.printNode(ts.EmitHint.Unspecified, t, decl.getSourceFile())).join(', ') +
            '>'
        )
      );
    }
    const annotation = propsAnnotations.get(component);
    if (annotation && !/^Props(?:<.*>)?$/.test(annotation)) lines.push(code('type Props = ' + annotation));
    const propsDoc = propsType.aliasSymbol && docs(propsType.aliasSymbol);
    if (propsDoc) lines.push(propsDoc);
    const fields = [];
    for (const prop of checker.getPropertiesOfType(propsType)) {
      const own = prop.declarations?.find((d) => d.getSourceFile().fileName.startsWith(sourceRoot));
      if (!own) continue;
      const annotation = checker.typeToString(checker.getTypeOfSymbolAtLocation(prop, own), own);
      fields.push(prop.name + (prop.flags & ts.SymbolFlags.Optional ? '?' : '') + ': ' + annotation);
      const doc = docs(prop);
      if (doc) fields[fields.length - 1] += '  // ' + doc.replace(/\s+/g, ' ');
    }
    if (fields.length) lines.push('Kit-defined props', code(fields.join('\n')));

    return;
  }
  const doc = docs(symbol);
  if (doc) lines.push(doc);
  if (ts.isTypeAliasDeclaration(decl) || ts.isInterfaceDeclaration(decl)) {
    lines.push(code(decl.getText().replace(/^export\s+/, '')));
  } else if (ts.isClassDeclaration(decl)) {
    const members = decl.members.filter(
      (m) =>
        !m.name?.getText().startsWith('#') &&
        !(ts.getCombinedModifierFlags(m) & (ts.ModifierFlags.Private | ts.ModifierFlags.Protected))
    );
    const generics = decl.typeParameters?.map((t) => t.getText()).join(', ');
    const heritage = decl.heritageClauses?.map((clause) => clause.getText()).join(' ');
    lines.push(code('class ' + name + (generics ? '<' + generics + '>' : '') + (heritage ? ' ' + heritage : '')));
    const byName = new Map();
    for (const member of members) {
      const constructor = ts.isConstructorDeclaration(member);
      const label = constructor ? 'constructor' : member.name?.getText();
      if (!label) continue;
      const sig = ts.isFunctionLike(member) && checker.getSignatureFromDeclaration(member);
      const modifiers = ts.getCombinedModifierFlags(member);
      const prefix =
        (modifiers & ts.ModifierFlags.Static ? 'static ' : '') +
        (modifiers & ts.ModifierFlags.Readonly ? 'readonly ' : '') +
        (ts.isGetAccessor(member) ? 'get ' : ts.isSetAccessor(member) ? 'set ' : '');
      const text = sig
        ? checker.signatureToString(sig, member, flags)
        : ': ' + checker.typeToString(checker.getTypeAtLocation(member), member);
      const description = sig
        ? ts.displayPartsToString(sig.getDocumentationComment(checker))
        : docs(checker.getSymbolAtLocation(member.name));
      if (!byName.has(label)) byName.set(label, []);
      byName
        .get(label)
        .push(code(prefix + label + (constructor ? text.slice(0, text.lastIndexOf(')') + 1) : text)), description);
    }
    for (const [label, details] of byName) {
      lines.push('#'.repeat(depth + 1) + ' `' + name + '.' + label + '`', ...details.filter(Boolean));
    }
  } else if (ts.isExportAssignment(decl)) {
    lines.push(code(decl.getText()));
  } else if (signature) {
    lines.push(
      code(
        type
          .getCallSignatures()
          .map((sig) => name + checker.signatureToString(sig, decl))
          .join('\n')
      )
    );
  } else {
    lines.push(code(name + ': ' + checker.typeToString(type, decl)));
  }
}

for (const [entry, path] of Object.entries(manifest.exports)) {
  const subpath = entry === '.' ? '' : entry.slice(2);
  const label = [manifest.name, subpath].filter(Boolean).join('/');
  if (path.endsWith('.css')) {
    entries.push('- `' + label + '` (stylesheet)');
    continue;
  }
  const file = program.getSourceFile(resolve(kit, path));
  const module = file && checker.getSymbolAtLocation(file);
  if (!module) throw new Error('No TypeScript module for ' + label);
  const lines = subpath ? ['# ' + label] : [];
  for (const exported of checker.getExportsOfModule(module)) {
    const sections = [];
    describe(exported, exported.name, sections);
    if (!subpath && /^[A-Z]/.test(exported.name)) {
      pages[exported.name + '.md'] = ['# ' + exported.name, ...sections.slice(1)].join('\n\n');
      rootLinks.push('- [`' + exported.name + '`](/packages/voxel-kit/api/' + exported.name + ')');
    } else lines.push(sections.join('\n\n'));
  }
  if (subpath) {
    entries.push('- [`' + label + '`](/packages/voxel-kit/api/' + subpath + ')');
    pages[subpath + '.md'] = lines.join('\n\n');
  } else overview.push(lines.join('\n\n'));
}
overview.splice(1, 0, '## Entry points', entries.join('\n'), '## Exports', rootLinks.join('\n'));
pages['index.md'] = overview.join('\n\n');
process.stdout.write(JSON.stringify(pages));
