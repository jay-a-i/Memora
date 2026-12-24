import { readFileSync } from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

import * as facts from '../src/legal/facts';
import * as policy from '../src/legal/policy';

const PAGE_FILES = [
  'PrivacyPage.tsx',
  'TermsPage.tsx',
  'RefundPolicyPage.tsx',
  'ContactPage.tsx',
  'PricingPage.tsx',
] as const;

function readPage(file: (typeof PAGE_FILES)[number]): string {
  return readFileSync(path.resolve(process.cwd(), 'src', 'pages', file), 'utf8');
}

/**
 * Extract user-visible copy and literal numbers from a page's TSX. Imports,
 * comments and style-only attributes (`className`) are ignored, and arithmetic
 * counters such as `value + 1` are not treated as policy numbers.
 */
function extractCopyAndLiteralNumbers(source: string, fileName: string): {
  copy: string;
  numericLiterals: number[];
} {
  const sourceFile = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );
  let copy = '';
  const numericLiterals: number[] = [];

  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) || ts.isImportEqualsDeclaration(node)) return;
    if (ts.isJsxText(node)) {
      copy += ` ${node.text}`;
    } else if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      const parent = node.parent;
      const isClassName =
        ts.isJsxAttribute(parent) &&
        ts.isIdentifier(parent.name) &&
        parent.name.text === 'className';
      if (!isClassName) copy += ` ${node.text}`;
    } else if (
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node)
    ) {
      copy += ` ${node.text}`;
    } else if (ts.isNumericLiteral(node)) {
      if (!ts.isBinaryExpression(node.parent)) {
        numericLiterals.push(Number(node.text));
      }
    }
    ts.forEachChild(node, visit);
  };

  visit(sourceFile);
  return {
    copy: copy.replace(/\s+/g, ' ').trim(),
    numericLiterals,
  };
}

function copyContainsStandaloneNumber(copy: string, value: number): boolean {
  const pattern = new RegExp(`(^|[^\\w.])${String(value)}(?![\\w.])`);
  return pattern.test(copy);
}

describe('legal page source consistency', () => {
  const numericFacts = new Map<string, number>();
  for (const [moduleName, module] of [
    ['policy', policy],
    ['facts', facts],
  ] as const) {
    for (const [name, value] of Object.entries(module)) {
      if (typeof value === 'number') numericFacts.set(`${moduleName}.${name}`, value);
    }
  }

  const sharedPhrases: ReadonlyArray<readonly [string, string]> = [
    ['policy.LEGAL_LAST_UPDATED', policy.LEGAL_LAST_UPDATED],
    ['policy.SUPPORT_RESPONSE_TIME', policy.SUPPORT_RESPONSE_TIME],
    ['policy.REFUND_TIMELINE', policy.REFUND_TIMELINE],
    ['facts.OPERATOR_ROLE', facts.OPERATOR_ROLE],
    ['facts.PAYMENT_ID_SOURCE_TEXT', facts.PAYMENT_ID_SOURCE_TEXT],
    ['facts.creditExpiryStatement()', facts.creditExpiryStatement()],
    ['facts.liabilityCapPhrase()', facts.liabilityCapPhrase()],
    ['facts.formatLiabilityFloor()', facts.formatLiabilityFloor()],
    ['facts.processorList()', facts.processorList()],
    ['facts.authTokenPurgeStatement()', facts.authTokenPurgeStatement()],
    ['facts.uploadOrphanCleanupStatement()', facts.uploadOrphanCleanupStatement()],
    ['facts.accountDeletionSummary()', facts.accountDeletionSummary()],
  ];

  it('collects the policy constants that pages must not duplicate', () => {
    expect(numericFacts.size).toBeGreaterThanOrEqual(10);
    expect(numericFacts.get('policy.MINIMUM_AGE')).toBe(policy.MINIMUM_AGE);
    expect(numericFacts.get('policy.UNUSED_CREDIT_REFUND_WINDOW_DAYS')).toBe(
      policy.UNUSED_CREDIT_REFUND_WINDOW_DAYS,
    );
  });

  it.each(PAGE_FILES)(
    '%s does not hard-code a policy number, shared phrase or operator value',
    (file) => {
      const { copy, numericLiterals } = extractCopyAndLiteralNumbers(readPage(file), file);

      for (const [label, value] of numericFacts) {
        const hardCoded =
          numericLiterals.includes(value) || copyContainsStandaloneNumber(copy, value);
        expect(
          hardCoded,
          `${file} hard-codes ${label} (${value}); import it from policy.ts/facts.ts instead`,
        ).toBe(false);
      }

      for (const [label, phrase] of sharedPhrases) {
        expect(
          copy.includes(phrase),
          `${file} hard-codes ${label}; derive it from policy.ts/facts.ts instead`,
        ).toBe(false);
      }

      expect(copy).not.toContain('Memora');
      expect(copy).not.toContain('[SET VITE_');
    },
  );
});
