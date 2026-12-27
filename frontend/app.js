import { createLabelEditor, documentCounts, imageMoveTransaction, resizeImageTransaction } from './editor.js';

  const $ = id => document.getElementById(id);
  const incoming = new URLSearchParams(location.hash.slice(1)).get('token');
  if (incoming) localStorage.setItem('p21-token', incoming);
  const token = incoming || localStorage.getItem('p21-token') || '';
  let previewUrl, previewTimer, generation = 0, fileGeneration = 0;
  let imageData = '', busy = false, previewReady = false;
  let connectionState = { connected: false, ready: false, activity: 'idle' };
  let localActivity = 'idle', connectionGeneration = 0, connectionTimer, lastRollKey = '';
  let libraryItems = [], libraryCategory = 'All', selectedLibrary = '';
  let editor, insertionSelection = { from: 1, to: 1 };
  let historyEntries = [], historyHasMore = false, historyGeneration = 0;
  const historyUrls = new Map(), historyImageRequests = new Map();
  function syncButtons() {
    document.querySelectorAll('button').forEach(button => button.disabled = busy || button.dataset.unavailable === 'true');
    const active = localActivity !== 'idle' || connectionState.activity !== 'idle';
    $('disconnect').disabled = busy || active;
    const deviceReady = !busy && !active && connectionState.connected && connectionState.ready;
    $('print').disabled = !deviceReady || !previewReady;
    document.querySelectorAll('.history-reprint').forEach(button => button.disabled = !deviceReady);
    if (editor && editor.isEditable === busy) editor.setEditable(!busy, false);
    $('selected-image-tools').disabled = busy || !$('text-mode').checked || !editor?.isActive('libraryImage');
  }
  function invalidatePreview() {
    ++generation; previewReady = false; $('preview').dataset.state = 'loading';
    if (!$('preview').querySelector('img')) $('preview').textContent = 'Preparing preview…';
    syncButtons();
  }
  function showContent() {
    const isLibrary = $('library-mode').checked;
    const isImage = $('image-mode').checked || isLibrary;
    $('text-panel').hidden = isImage; $('text-formatting').disabled = isImage;
    $('image-panel').hidden = !isImage; $('upload-controls').hidden = isLibrary;
    $('library-controls').hidden = !isLibrary;
    $('selected-image-tools').disabled = isImage || !editor.isActive('libraryImage');
  }
  function notice(message, error = false) { $('notice').textContent = message; $('notice').className = error ? 'error' : ''; $('library-feedback').textContent = message; }
  async function api(path, data, method) {
    const response = await fetch('/api/' + path, { method: method || (data === undefined ? 'GET' : 'POST'), headers: { 'X-Print-Token': token, 'Content-Type': 'application/json' }, body: data === undefined ? undefined : JSON.stringify(data) });
    if (!response.ok) { const result = await response.json().catch(() => ({})); throw new Error(result.error || (response.status === 404 ? 'Restart the bridge to load the updated interface.' : 'Request failed.')); }
    return response;
  }
  function label() {
    const data = Object.fromEntries(['length_mm', 'width_mm', 'copies', 'gap_mm', 'density'].map(id => [id, Number($(id).value)]));
    if ($('image-mode').checked || $('library-mode').checked) {
      if ($('library-mode').checked) {
        if (!selectedLibrary) throw new Error('Select an image from the library.');
        data.library_id = selectedLibrary;
      } else {
        if (!imageData) throw new Error('Choose an image to upload.');
        data.image = imageData;
      }
      Object.assign(data, { image_fit: $('image_fit').value,
        image_mode: $('image_mode').value, image_rotation: Number($('image_rotation').value) });
    } else {
      data.document = editor.getJSON();
      Object.assign(data, { font_family: $('font_family').value, font_size: Number($('font_size').value),
        text_align: $('text_align').value, line_spacing: Number($('line_spacing').value) });
    }
    return data;
  }
  async function updatePreview() {
    invalidatePreview();
    const current = generation;
    try {
      $('paper-size').textContent = $('length_mm').value + ' × ' + $('width_mm').value + ' mm';
      if (!$('label-form').checkValidity()) throw new Error('Check the label settings. Font size must be 6–72 pt or empty; image size must be 3–10 mm.');
      const response = await api('preview', label());
      const blob = await response.blob();
      if (current !== generation) return;
      const nextUrl = URL.createObjectURL(blob);
      const image = new Image(); image.alt = 'Label print preview'; image.src = nextUrl;
      try { await image.decode(); } catch { URL.revokeObjectURL(nextUrl); throw new Error('Cannot display this preview.'); }
      if (current !== generation) { URL.revokeObjectURL(nextUrl); return; }
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = nextUrl;
      $('preview').dataset.state = 'ready'; $('preview').replaceChildren(image);
      previewReady = true; syncButtons();
    } catch (error) { if (current === generation) { $('preview').dataset.state = 'error'; $('preview').textContent = error.message; } }
  }
  async function loadImage(blob, name) {
    const current = ++fileGeneration;
    imageData = ''; invalidatePreview();
    $('image-name').textContent = name;
    $('preview').textContent = 'Loading image…';
    try {
      if (blob.size > 5 * 1024 * 1024) throw new Error('Choose an image no larger than 5 MiB.');
      const data = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error('Cannot read this image. Please choose it again.'));
        reader.readAsDataURL(blob);
      });
      if (current !== fileGeneration) return;
      imageData = data; await updatePreview();
    } catch (error) {
      if (current === fileGeneration) { $('preview').textContent = error.message; notice(error.message, true); }
    }
  }
  async function action(fn) {
    busy = true; syncButtons();
    notice('Working…');
    try { await fn(); } catch (error) { notice(error.message, true); }
    finally { busy = false; syncButtons(); }
  }
  function renderConnection() {
    const info = connectionState;
    const activity = info.activity !== 'idle' ? info.activity : localActivity;
    const active = activity !== 'idle';
    $('connect').hidden = info.connected || active;
    $('scan').hidden = info.connected || active;
    $('disconnect').hidden = !info.connected;
    $('printer-state').hidden = !info.connected && !active;
    $('printer-name').textContent = info.connected ? 'Connected to ' + (info.name || 'P21') : active ? 'P21' : 'Not connected';
    const descriptions = [];
    if (info.connected && info.battery !== undefined) descriptions.push(info.battery + '% battery' + (info.charging ? ' · charging' : ''));
    if (info.connected && info.roll) descriptions.push(info.roll.width_mm + ' × ' + info.roll.length_mm + ' mm roll');
    $('printer-details').textContent = descriptions.join(' · ') || (info.connected ? 'Bluetooth connected' : active ? 'Connecting to your printer…' : 'Turn on your P21 and close the Nelko app.');
    $('printer-error').hidden = !info.error;
    $('printer-error').textContent = info.error || '';
    const phases = { connecting: 'Connecting…', preparing: 'Preparing label…', sending: 'Sending label…', disconnecting: 'Disconnecting…' };
    const status = phases[activity] || info.status || 'Checking status…';
    if ($('printer-status').textContent !== status) $('printer-status').textContent = status;
    $('printer-state').dataset.tone = active || [2, 16, 32].includes(info.status_code) ? 'busy' : info.ready ? 'ready' : 'error';
    if (info.connected) $('choices').hidden = true;
    if (info.connected && info.roll && info.roll.width_mm >= 12 && info.roll.width_mm <= 15 && info.roll.length_mm >= 10 && info.roll.length_mm <= 100) {
      const key = info.id + ':' + info.roll.width_mm + ':' + info.roll.length_mm;
      if (key !== lastRollKey) {
        lastRollKey = key;
        if (Number($('width_mm').value) !== info.roll.width_mm || Number($('length_mm').value) !== info.roll.length_mm) {
          $('width_mm').value = info.roll.width_mm; $('length_mm').value = info.roll.length_mm; updatePreview();
        }
      }
    } else if (!info.connected && !active) lastRollKey = '';
    syncButtons();
  }
  function showConnection(info) { connectionState = info; renderConnection(); }
  async function refreshConnection() {
    const current = ++connectionGeneration;
    try {
      const info = await (await api('connection')).json();
      if (current === connectionGeneration) showConnection(info);
    } catch (error) {
      if (current === connectionGeneration) showConnection({ connected: false, ready: false, activity: 'idle', error: error.message });
    }
  }
  async function pollConnection() {
    clearTimeout(connectionTimer);
    if (!document.hidden) await refreshConnection();
    connectionTimer = setTimeout(pollConnection, connectionState.activity === 'sending' || localActivity === 'preparing' ? 1000 : 3000);
  }
  function printerAction(activity, fn) {
    return action(async () => {
      ++connectionGeneration; localActivity = activity; renderConnection();
      try { await fn(); }
      finally { localActivity = 'idle'; await refreshConnection(); }
    });
  }
  $('connect').onclick = () => printerAction('connecting', async () => {
    const info = await (await api('status')).json(); showConnection(info);
    notice(info.ready ? 'Connected. Ready to print.' : 'Connected. ' + info.status + '.');
  });
  $('disconnect').onclick = () => printerAction('disconnecting', async () => {
    showConnection(await (await api('disconnect', {})).json());
    notice('Disconnected. The printer is available to other devices.');
  });
  $('scan').onclick = () => action(async () => {
    const result = await (await api('printers')).json();
    $('devices').replaceChildren(...result.printers.map(device => { const option = new Option((device.name || 'P21') + ' · ' + device.id.slice(-8), device.id); return option; }));
    $('choices').hidden = result.printers.length === 0;
    notice(result.printers.length ? 'Choose your printer below.' : 'No P21 found. Turn it on and fully close the Nelko app. Restart the printer if another device is connected.');
  });
  $('select').onclick = () => printerAction('connecting', async () => { showConnection(await (await api('select', { id: $('devices').value })).json()); notice('Printer connected.'); });
  $('image-file').onchange = () => {
    const file = $('image-file').files[0];
    if (file) loadImage(file, file.name);
  };
  function schedulePreview() {
    if (!busy) notice('');
    syncEditorAppearance(); invalidatePreview();
    clearTimeout(previewTimer); previewTimer = setTimeout(updatePreview, 250);
  }
  function syncEditorAppearance() {
    if (!editor) return;
    editor.view.dom.style.fontFamily = { sans: 'Arial, sans-serif', serif: '"Times New Roman", serif', mono: '"Courier New", monospace' }[$('font_family').value];
    editor.view.dom.style.fontSize = ($('font_size').value ? Number($('font_size').value) * 203 / 72 : 30) + 'px';
    editor.view.dom.style.textAlign = $('text_align').value;
    editor.view.dom.style.lineHeight = 'calc(1.2em + ' + Number($('line_spacing').value) + 'px)';
  }
  function syncEditorControls() {
    if (!editor) return;
    const counts = documentCounts(editor.getJSON());
    $('editor-count').textContent = counts.characters + '/500 · ' + counts.images + '/8 images';
    for (const style of ['bold', 'italic', 'underline']) $(style).setAttribute('aria-pressed', editor.isActive(style));
    $('undo').dataset.unavailable = String(!editor.can().undo());
    $('redo').dataset.unavailable = String(!editor.can().redo());
    const selection = editor.state.selection;
    const node = selection.node?.type.name === 'libraryImage' ? selection.node : null;
    $('selected-image-tools').hidden = !node;
    $('selected-image-tools').disabled = !node || busy || !$('text-mode').checked;
    $('image-earlier').dataset.unavailable = String(!node || !imageMoveTransaction(editor.state, -1));
    $('image-later').dataset.unavailable = String(!node || !imageMoveTransaction(editor.state, 1));
    if (node) {
      $('selected-image-name').textContent = (libraryItems.find(item => item.id === node.attrs.libraryId)?.name || 'Selected image');
      if (document.activeElement !== $('image_size')) $('image_size').value = node.attrs.sizeMm;
    }
    for (const id of ['undo', 'redo', 'image-earlier', 'image-later']) $(id).disabled = busy || $(id).dataset.unavailable === 'true';
  }
  editor = createLabelEditor({ element: $('editor'), getItem: id => libraryItems.find(item => item.id === id),
    onChange: () => { syncEditorControls(); schedulePreview(); }, onSelection: syncEditorControls });
  syncEditorControls(); syncEditorAppearance();
  document.querySelector('.editor-toolbar').addEventListener('mousedown', event => {
    if (event.target.closest('button')) event.preventDefault();
  });
  for (const [id, command] of [['bold', 'toggleBold'], ['italic', 'toggleItalic'], ['underline', 'toggleUnderline'], ['undo', 'undo'], ['redo', 'redo']]) {
    $(id).onclick = () => { if (!busy) editor.chain().focus()[command]().run(); };
  }
  for (const [id, direction] of [['image-earlier', -1], ['image-later', 1]]) $(id).onclick = () => {
    if (busy) return;
    const transaction = imageMoveTransaction(editor.state, direction);
    if (transaction) { editor.view.dispatch(transaction); editor.commands.focus(); }
  };
  $('image-remove').onclick = () => { if (!busy) editor.chain().focus().deleteSelection().run(); };
  $('image_size').oninput = () => {
    if (!editor.isActive('libraryImage')) return;
    if (!$('image_size').checkValidity() || !$('image_size').value) {
      invalidatePreview(); $('preview').dataset.state = 'error'; $('preview').textContent = 'Image size must be 3–10 mm.'; return;
    }
    const transaction = resizeImageTransaction(editor.state, Number($('image_size').value));
    if (transaction) editor.view.dispatch(transaction);
  };
  function openLibrary() {
    if (busy) return;
    const selection = editor.state.selection;
    insertionSelection = selection.node ? { from: selection.to, to: selection.to } : { from: selection.from, to: selection.to };
    $('library-title').textContent = $('text-mode').checked ? 'Insert library image' : 'Choose library image';
    $('library-picker-help').textContent = $('text-mode').checked ? 'Insert an image at your cursor, then continue typing.' : 'Choose an image and check the preview before printing.';
    $('library-feedback').textContent = '';
    renderLibrary(); $('library-dialog').showModal();
  }
  $('add-text-images').onclick = openLibrary;
  $('choose-library').onclick = openLibrary;
  $('library-close').onclick = () => $('library-dialog').close();
  $('library-search').oninput = renderLibrary;

  function renderLibrary() {
    $('library-categories').replaceChildren(...['All', ...new Set(libraryItems.map(item => item.category))].map(category => {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = category;
      button.setAttribute('aria-pressed', category === libraryCategory);
      button.onclick = () => { libraryCategory = category; renderLibrary(); };
      return button;
    }));
    const query = $('library-search').value.trim().toLowerCase();
    const matches = libraryItems.filter(item => (libraryCategory === 'All' || item.category === libraryCategory) &&
      (item.name + ' ' + item.id + ' ' + item.keywords).toLowerCase().includes(query));
    $('library-count').textContent = matches.length ? matches.length + (matches.length === 1 ? ' image' : ' images') : 'No images match. Try another word or category.';
    $('library-grid').replaceChildren(...matches.map(item => {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'library-image';
      if ($('text-mode').checked) button.setAttribute('aria-label', 'Add ' + item.name + ' to text label');
      else button.setAttribute('aria-pressed', item.id === selectedLibrary);
      const image = new Image(); image.src = item.src; image.alt = ''; image.loading = 'lazy';
      const name = document.createElement('span'); name.textContent = item.name;
      button.append(image, name); button.onclick = () => selectLibrary(item); return button;
    }));
    const selected = libraryItems.find(item => item.id === selectedLibrary);
    $('library-current').textContent = selected ? selected.name + ' selected' : 'Choose a library image.';
    syncButtons();
  }
  async function selectLibrary(item) {
    if ($('text-mode').checked) {
      if (documentCounts(editor.getJSON()).images >= 8) { notice('A label can contain up to 8 library images. Remove one to add another.', true); return; }
      $('library-dialog').close();
      editor.chain().focus().setTextSelection(insertionSelection).insertContent({ type: 'libraryImage', attrs: { libraryId: item.id, sizeMm: 6 } }).setNodeSelection(insertionSelection.from).run();
      return;
    }
    selectedLibrary = item.id; $('library-mode').checked = true; showContent();
    $('image_fit').value = 'contain'; $('image_mode').value = 'threshold'; $('image_rotation').value = '0';
    $('library-dialog').close(); renderLibrary(); await updatePreview();
  }
  async function loadLibrary() {
    try { libraryItems = (await (await api('library')).json()).images; renderLibrary(); }
    catch (error) { $('library-count').textContent = error.message; }
  }
  function pruneHistoryImages() {
    for (const [id, url] of historyUrls) {
      if (!historyEntries.some(entry => entry.id === id)) { URL.revokeObjectURL(url); historyUrls.delete(id); }
    }
  }
  function loadHistoryImage(entry, image) {
    image.dataset.historyImage = entry.id;
    if (historyUrls.has(entry.id)) { image.src = historyUrls.get(entry.id); return; }
    if (!historyImageRequests.has(entry.id)) {
      const pending = api('history/' + entry.id + '/image').then(response => response.blob()).then(blob => {
        if (!historyEntries.some(item => item.id === entry.id)) return;
        const url = URL.createObjectURL(blob); historyUrls.set(entry.id, url);
        document.querySelectorAll('[data-history-image="' + entry.id + '"]').forEach(target => target.src = url);
      }).catch(() => { image.alt = 'Preview unavailable'; }).finally(() => historyImageRequests.delete(entry.id));
      historyImageRequests.set(entry.id, pending);
    }
  }
  function renderHistory() {
    pruneHistoryImages();
    $('history-grid').replaceChildren(...historyEntries.map(entry => {
      const card = document.createElement('article'); card.className = 'history-item';
      const image = new Image(); image.alt = 'Preview of ' + entry.title; loadHistoryImage(entry, image);
      const title = document.createElement('p'); title.className = 'history-title'; title.textContent = entry.title;
      const detail = document.createElement('small');
      detail.textContent = entry.width_mm + ' × ' + entry.length_mm + ' mm · sent ' + entry.copies + (entry.copies === 1 ? ' copy' : ' copies') + ' · ' + new Date(entry.sent_at).toLocaleString();
      const buttons = document.createElement('div'); buttons.className = 'row';
      const reprint = document.createElement('button'); reprint.type = 'button'; reprint.className = 'history-reprint'; reprint.textContent = 'Reprint 1 copy';
      reprint.setAttribute('aria-label', 'Reprint ' + entry.title + ', 1 copy');
      reprint.onclick = () => printerAction('preparing', async () => {
        const result = await (await api('history/' + entry.id + '/print', {copies:1})).json();
        notice(result.warning || 'Sent one saved label to the printer.'); await loadHistory();
      });
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'delete'; remove.textContent = 'Delete';
      remove.setAttribute('aria-label', 'Delete ' + entry.title + ' from history');
      remove.onclick = () => action(async () => {
        await api('history/' + entry.id, undefined, 'DELETE'); await loadHistory();
        $('history-notice').textContent = 'Saved label deleted.'; notice('Saved label deleted.');
      });
      buttons.append(reprint, remove); card.append(image, title, detail, buttons); return card;
    }));
    $('history-more').hidden = !historyHasMore;
    if (!historyEntries.length) $('history-notice').textContent = 'No saved labels yet. Sent labels will appear here.';
    syncButtons();
  }
  async function loadHistory(append = false) {
    const current = ++historyGeneration;
    try {
      const result = await (await api('history?limit=12&offset=' + (append ? historyEntries.length : 0))).json();
      if (current !== historyGeneration) return;
      historyEntries = append ? [...historyEntries, ...result.entries.filter(entry => !historyEntries.some(old => old.id === entry.id))] : result.entries;
      historyHasMore = result.has_more; $('history-notice').textContent = ''; renderHistory();
    } catch (error) { if (current === historyGeneration) $('history-notice').textContent = error.message; }
  }
  $('history-refresh').onclick = () => action(() => loadHistory());
  $('history-more').onclick = () => action(() => loadHistory(true));
  $('history-clear').onclick = () => {
    if (!confirm('Delete all saved labels from print history?')) return;
    action(async () => { await api('history', undefined, 'DELETE'); await loadHistory(); notice('Print history cleared.'); });
  };
  function printCurrent(event) {
    if (event) event.preventDefault();
    if (busy || !previewReady || !connectionState.connected || !connectionState.ready || !$('label-form').reportValidity()) return;
    printerAction('preparing', async () => {
      const result = await (await api('print', label())).json();
      notice(result.warning || 'Sent to the printer. Check your label.'); await loadHistory();
    });
  }
  $('label-form').onsubmit = printCurrent;
  $('label-form').oninput = event => {
    if (event.target.closest('#editor') || event.target.id === 'image_size' || event.target.id === 'image-file') return;
    showContent();
    if (event.target.name === 'content' && $('library-mode').checked) openLibrary();
    schedulePreview();
  };
  if (!token) notice('Open the private print link shown on the bridge computer to get started.', true);
  else { updatePreview(); pollConnection(); loadLibrary(); loadHistory(); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && token) pollConnection(); });
