import { test } from 'node:test';
import assert from 'node:assert/strict';
import { markdownBlocks } from '../../ui/markdown.ts';

test('a javascript: link has no href', () => {
  const [b] = markdownBlocks('[x](javascript:alert(1))');
  assert.deepEqual(b, { type: 'paragraph', inline: [{ type: 'link', text: 'x', href: null }] });
});

test('an http(s) link keeps its href', () => {
  const [b] = markdownBlocks('see [site](https://example.com/a?b=1)');
  assert.deepEqual(b, { type: 'paragraph', inline: [{ type: 'text', text: 'see ' }, { type: 'link', text: 'site', href: 'https://example.com/a?b=1' }] });
});

test('headings: # is level 2 up to #### level 5; five hashes are a paragraph', () => {
  assert.deepEqual(markdownBlocks('## h'), [{ type: 'heading', level: 3, inline: [{ type: 'text', text: 'h' }] }]);
  assert.equal((markdownBlocks('# a')[0] as { level: number }).level, 2);
  assert.equal((markdownBlocks('#### a')[0] as { level: number }).level, 5);
  assert.equal(markdownBlocks('##### a')[0]!.type, 'paragraph');
});

test('bold, code and wikilinks (alias wins) inside a paragraph', () => {
  const [b] = markdownBlocks('a **b** `c` [[Note|alias]] [[Plain]]');
  assert.deepEqual(b, {
    type: 'paragraph',
    inline: [
      { type: 'text', text: 'a ' },
      { type: 'bold', children: [{ type: 'text', text: 'b' }] },
      { type: 'text', text: ' ' },
      { type: 'code', text: 'c' },
      { type: 'text', text: ' ' },
      { type: 'wiki', text: 'alias' },
      { type: 'text', text: ' ' },
      { type: 'wiki', text: 'Plain' },
    ],
  });
});

test('list items group into one list; a blank line ends it', () => {
  const blocks = markdownBlocks('- one\n* two\n  - three\n\nafter');
  assert.equal(blocks.length, 2);
  assert.deepEqual(blocks[0], {
    type: 'list',
    items: [[{ type: 'text', text: 'one' }], [{ type: 'text', text: 'two' }], [{ type: 'text', text: 'three' }]],
  });
  assert.equal(blocks[1]!.type, 'paragraph');
});

test('code fences keep their lines raw', () => {
  const blocks = markdownBlocks('```\n**not bold**\n# not a heading\n```\nx');
  assert.deepEqual(blocks[0], { type: 'code', text: '**not bold**\n# not a heading' });
  assert.equal(blocks[1]!.type, 'paragraph');
});

test('an unclosed fence still yields its code', () => {
  assert.deepEqual(markdownBlocks('```\nabc'), [{ type: 'code', text: 'abc' }]);
});

test('tables: separator row dropped, first row is the header', () => {
  const [t] = markdownBlocks('| a | b |\n|---|:-:|\n| 1 | **2** |');
  assert.deepEqual(t, {
    type: 'table',
    header: [[{ type: 'text', text: 'a' }], [{ type: 'text', text: 'b' }]],
    rows: [[[{ type: 'text', text: '1' }], [{ type: 'bold', children: [{ type: 'text', text: '2' }] }]]],
  });
});

test('markup characters stay plain text; empty input has no blocks', () => {
  assert.deepEqual(markdownBlocks('<script>alert("x")</script> 😀'), [{ type: 'paragraph', inline: [{ type: 'text', text: '<script>alert("x")</script> 😀' }] }]);
  assert.deepEqual(markdownBlocks(''), []);
  assert.deepEqual(markdownBlocks('\n  \n'), []);
});
