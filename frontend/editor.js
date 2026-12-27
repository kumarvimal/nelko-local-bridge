import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import Image from '@tiptap/extension-image';
import { NodeSelection } from '@tiptap/pm/state';

export const simpleText = text => ({ type: 'doc', content: text.split('\n').map(line => ({
  type: 'paragraph', content: line ? [{ type: 'text', text: line }] : [],
})) });

export function documentCounts(doc) {
  let characters = 0, images = 0;
  for (const paragraph of doc.content || []) for (const node of paragraph.content || []) {
    if (node.type === 'text') characters += node.text.length;
    if (node.type === 'libraryImage') images += 1;
  }
  return { characters, images };
}

export function resizeImageTransaction(state, sizeMm) {
  const { selection } = state;
  if (!(selection instanceof NodeSelection) || selection.node.type.name !== 'libraryImage' || !Number.isFinite(sizeMm) || sizeMm < 3 || sizeMm > 10) return null;
  const tr = state.tr.setNodeMarkup(selection.from, undefined, { ...selection.node.attrs, sizeMm });
  tr.setSelection(NodeSelection.create(tr.doc, selection.from));
  return tr;
}

export function imageMoveTransaction(state, direction) {
  const { selection, doc } = state;
  if (!(selection instanceof NodeSelection) || selection.node.type.name !== 'libraryImage') return null;
  const from = selection.from, end = selection.to, $from = doc.resolve(from);
  let target;
  if (direction < 0) {
    if (from > $from.start()) {
      const previous = $from.nodeBefore;
      const length = previous?.isText ? [...previous.text].at(-1).length : 1;
      target = from - length;
    } else if ($from.before() > 0) target = from - 2;
  } else {
    const $end = doc.resolve(end);
    if (end < $end.end()) {
      const next = $end.nodeAfter;
      const length = next?.isText ? [...next.text][0].length : 1;
      target = end + length;
    } else if ($end.after() < doc.content.size) target = end + 2;
  }
  if (target === undefined) return null;
  const tr = state.tr.delete(from, end);
  const position = tr.mapping.map(target, direction < 0 ? -1 : 1);
  tr.insert(position, selection.node);
  tr.setSelection(NodeSelection.create(tr.doc, position));
  return tr.scrollIntoView();
}

export function libraryImageExtension(getItem) {
  return Image.extend({
    name: 'libraryImage',
    addInputRules() { return []; },
    addAttributes() { return {
      libraryId: { default: null },
      sizeMm: { default: 6 },
    }; },
    parseHTML() { return [{ tag: 'img[data-library-id]', getAttrs: element => {
      const id = element.getAttribute('data-library-id');
      const sizeMm = Number(element.getAttribute('data-size-mm') || 6);
      return getItem(id) && Number.isFinite(sizeMm) && sizeMm >= 3 && sizeMm <= 10 ? { libraryId: id, sizeMm } : false;
    } }]; },
    renderHTML({ node }) {
      const item = getItem(node.attrs.libraryId);
      return ['img', { src: item?.src || '', alt: item?.name || 'Library image',
        'data-library-id': node.attrs.libraryId, 'data-size-mm': node.attrs.sizeMm,
        width: Math.round(node.attrs.sizeMm * 8), height: Math.round(node.attrs.sizeMm * 8),
        class: 'inline-image', draggable: 'true' }];
    },
  }).configure({ inline: true, allowBase64: false });
}

export function editorExtensions(getItem) {
  return [StarterKit.configure({
    blockquote: false, bulletList: false, code: false, codeBlock: false,
    heading: false, horizontalRule: false, link: false, listItem: false,
    listKeymap: false, orderedList: false, strike: false, trailingNode: false,
    dropcursor: { color: '#356647', width: 3 },
  }), libraryImageExtension(getItem)];
}

export function createLabelEditor({ element, getItem, onChange, onSelection }) {
  return new Editor({
    element, extensions: editorExtensions(getItem),
    content: simpleText('Hello from home'),
    editorProps: { attributes: { role: 'textbox', 'aria-label': 'Label editor',
      'aria-multiline': 'true', spellcheck: 'false' } },
    onUpdate: onChange, onSelectionUpdate: onSelection, onTransaction: onSelection,
  });
}
