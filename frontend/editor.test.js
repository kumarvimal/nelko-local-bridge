import assert from 'node:assert/strict';
import test from 'node:test';
import { getSchema } from '@tiptap/core';
import { EditorState, NodeSelection } from '@tiptap/pm/state';
import { documentCounts, editorExtensions, imageMoveTransaction, resizeImageTransaction, simpleText } from './editor.js';

const schema = getSchema(editorExtensions(id => ({ id, src: `/assets/${id}.png`, name: id })));
const image = id => ({ type: 'libraryImage', attrs: { libraryId: id, sizeMm: 6 } });
const text = value => ({ type: 'text', text: value });
const paragraph = (...content) => ({ type: 'paragraph', content });

function stateAtImage(content, index = 0) {
  const doc = schema.nodeFromJSON({ type: 'doc', content });
  const positions = [];
  doc.descendants((node, pos) => { if (node.type.name === 'libraryImage') positions.push(pos); });
  return EditorState.create({ doc, selection: NodeSelection.create(doc, positions[index]) });
}
function contentOrder(doc) {
  return doc.toJSON().content.map(p => (p.content || []).map(n => n.type === 'text' ? n.text : `[${n.attrs.libraryId}]`).join('')).join('\n');
}

test('text documents preserve blank lines and literal characters', () => {
  const doc = simpleText('A < B\n\nGrüße');
  assert.equal(doc.content.length, 3);
  assert.equal(doc.content[1].content.length, 0);
  assert.equal(doc.content[0].content[0].text, 'A < B');
});

test('counts include text and repeated images within the same paragraph', () => {
  assert.deepEqual(documentCounts({ content: [paragraph(text('Pets'), image('dog'), image('dog'))] }), { characters: 4, images: 2 });
});

test('image moves through text in either direction and stays selected', () => {
  const state = stateAtImage([paragraph(text('A'), image('dog'), text('B'))]);
  for (const [direction, expected] of [[-1, '[dog]AB'], [1, 'AB[dog]']]) {
    const transaction = imageMoveTransaction(state, direction);
    assert.equal(contentOrder(transaction.doc), expected);
    assert.equal(transaction.selection.node.attrs.libraryId, 'dog');
  }
});

test('image moves across paragraph boundaries in both directions', () => {
  const start = stateAtImage([paragraph(text('First')), paragraph(image('cat'), text('Second'))]);
  const previous = start.apply(imageMoveTransaction(start, -1));
  assert.equal(contentOrder(previous.doc), 'First[cat]\nSecond');
  assert.equal(contentOrder(imageMoveTransaction(previous, 1).doc), 'First\n[cat]Second');
});

test('image can swap places with an adjacent image', () => {
  const state = stateAtImage([paragraph(image('dog'), image('cat'))], 1);
  assert.equal(contentOrder(imageMoveTransaction(state, -1).doc), '[cat][dog]');
});

test('moving an image preserves unicode codepoints and text formatting', () => {
  const marked = { ...text('😀'), marks: [{ type: 'bold' }] };
  const state = stateAtImage([paragraph(marked, image('dog'))]);
  const changed = imageMoveTransaction(state, -1).doc;
  assert.equal(contentOrder(changed), '[dog]😀');
  assert.equal(changed.toJSON().content[0].content[1].marks[0].type, 'bold');
});

test('movement is unavailable at the document edges', () => {
  const state = stateAtImage([paragraph(image('dog'))]);
  assert.equal(imageMoveTransaction(state, -1), null);
  assert.equal(imageMoveTransaction(state, 1), null);
});

test('inline images preserve independent sizes in document serialization', () => {
  const state = stateAtImage([paragraph({ ...image('dog'), attrs: { libraryId: 'dog', sizeMm: 3 } }, image('cat'))]);
  assert.equal(schema.nodes.libraryImage.isInline, true);
  const nodes = state.doc.toJSON().content[0].content;
  assert.deepEqual(nodes.map(n => n.attrs.sizeMm), [3, 6]);
});

test('resizing keeps the image selected so its controls remain available', () => {
  const state = stateAtImage([paragraph(text('Pets '), image('cat'))]);
  const changed = state.apply(resizeImageTransaction(state, 4));
  assert.ok(changed.selection instanceof NodeSelection);
  assert.equal(changed.selection.from, state.selection.from);
  assert.equal(changed.selection.node.attrs.libraryId, 'cat');
  assert.equal(changed.selection.node.attrs.sizeMm, 4);
  assert.equal(resizeImageTransaction(state, 20), null);
});
