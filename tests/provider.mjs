// Run the actual settings handlers against an in-memory dialog. No HTTP or real credentials.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const read = (name) => readFileSync(new URL('../iori/static/' + name, import.meta.url), 'utf8');
const html = read('index.html');
const studio = read('studio.js');
const handlers = studio.slice(studio.indexOf('const prefKey ='), studio.indexOf('function exportReady()'));
const prefKey = 'iori:arrangement-preferences';

function dialog(localModel) {
  const fields = new Map();
  for (const [tag, id] of html.matchAll(/<[^>]*\bid="([^"]+)"[^>]*>/g)) {
    fields.set(id, {
      value: '',
      checked: false,
      disabled: /\bdisabled\b/.test(tag),
      hidden: /\bhidden\b/.test(tag),
    });
  }
  const $ = (id) => {
    assert.ok(fields.has(id), 'Unknown dialog element ' + id);
    return fields.get(id);
  };
  $('model').classList = { toggle() {} };
  $('provider').showModal = () => {};
  $('provider').close = () => $('provider').onclose();
  $('settings').reset = () => {
    for (const id of ['url', 'key', 'llm', 'prefs']) $(id).value = '';
    for (const id of ['remember', 'share']) $(id).checked = false;
  };
  const storage = new Map([[prefKey, 'private-local']]);
  const notices = [];
  const requests = [];
  const context = {
    $,
    config: {},
    capabilities: { local_model: localModel },
    show: (id, visible) => ($(id).hidden = !visible),
    val: (id) => $(id).value,
    text: (id, text) => ($(id).textContent = text),
    icon: () => '',
    toast: (message) => notices.push(message),
    localStorage: {
      getItem: (key) => storage.get(key),
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    task: (_, fn) => fn(),
    api: (path, body) => {
      requests.push({ path, body: structuredClone(body) });
      return { reply: 'ok' };
    },
  };
  runInNewContext(handlers + '\ninitProvider();', context);
  $('model').onclick();
  return {
    $,
    storage,
    notices,
    requests,
    config: () => structuredClone(context.config),
    select(mode) {
      $('assistantMode').value = mode;
      $('assistantMode').onchange();
    },
    setURL(url) {
      $('url').value = url;
      $('url').oninput();
    },
    apply: () => $('settings').onsubmit({ preventDefault() {} }),
  };
}

for (const localModel of [false, true]) {
  const launch = localModel ? 'local AI' : 'standard';
  test(launch + ' launch shows the correct default and only available modes', () => {
    const { $ } = dialog(localModel);
    assert.equal($('model').innerHTML, localModel ? '本机 AI' : '本地规则');
    assert.equal($('assistantMode').value, localModel ? 'local' : 'rules');
    assert.equal($('modeRow').hidden, false);
    assert.equal($('localOption').hidden, !localModel);
    assert.equal($('localOption').disabled, !localModel);
    assert.equal($('apiFields').hidden, true);
    assert.equal($('prefs').value, 'private-local');
    assert.equal($('test').hidden, !localModel);
    assert.equal($('shareRow').hidden, !localModel);
  });

  test(launch + ' launch keeps saved preferences and comment consent out of external calls', async () => {
    const { $, select, setURL, apply, requests, config, storage } = dialog(localModel);
    $('share').checked = true;
    select('api');
    assert.equal($('prefs').value, '');
    assert.equal($('share').checked, false);
    assert.equal($('rememberRow').hidden, true);
    assert.equal($('remember').disabled, true);
    assert.equal($('apiFields').hidden, false);
    setURL('https://example.invalid/v1');
    $('llm').value = 'demo';
    $('key').value = 'temporary-test-key';
    await $('test').onclick();
    const expected = {
      url: 'https://example.invalid/v1',
      model: 'demo',
      key: 'temporary-test-key',
      share_comments: false,
    };
    assert.deepEqual(requests, [{ path: '/api/test', body: expected }]);
    apply();
    assert.deepEqual(config(), { ...expected, preferences: '' });
    $('model').onclick();
    $('prefs').value = 'external-only';
    $('share').checked = true;
    apply();
    assert.deepEqual(config(), { ...expected, preferences: 'external-only', share_comments: true });
    assert.deepEqual([...storage], [[prefKey, 'private-local']]);

    $('model').onclick();
    assert.equal($('prefs').value, 'external-only');
    setURL('https://second.invalid/v1');
    assert.equal($('key').value, '');
    assert.equal($('prefs').value, '');
    assert.equal($('share').checked, false);
    select('rules');
    assert.equal($('prefs').value, 'private-local');
    apply();
    assert.deepEqual(config(), { preferences: 'private-local' });
  });
}

test('unavailable or incomplete API settings do not replace the active configuration', () => {
  const { select, apply, setURL, config, notices } = dialog(false);
  select('local');
  apply();
  select('api');
  apply();
  setURL('https://example.invalid/v1');
  apply();
  assert.equal(notices.length, 3);
  assert.deepEqual(config(), { preferences: 'private-local' });
});

test('local AI sends a mode flag, never external credentials, and can forget local preferences', () => {
  const { $, select, setURL, apply, config, storage } = dialog(true);
  select('api');
  setURL('https://example.invalid/v1');
  $('llm').value = 'demo';
  $('key').value = 'secret';
  $('share').checked = true;
  $('prefs').value = 'external';
  select('local');
  $('remember').checked = false;
  apply();
  assert.deepEqual(config(), { local_model: true, preferences: 'private-local', share_comments: false });
  assert.equal(storage.size, 0);
});


for (const status of [400,409]) {
  test('Failed preview ' + status + ' respects consent and the original revision', async () => {
    const fields = { revise:{}, sheet:{close(){}}, retryRules:{} };
    const requests = [];
    let shown = false, rendered = false;
    const message = {text:'左手轻一点',start:4,end:8,hand:'L'};
    const ctx = {
      $: (id) => fields[id], task: (_,fn) => fn(), stop() {}, changed:false,
      config:{ local_model:true,preferences:'private' }, doc:{rev:3}, preview:null,
      msg:()=>message, base:()=>'/api/projects/song', esc:s=>s,
      sheet:()=>{shown=true;}, previewState:()=>{rendered=true;},
      api:async (path,body)=>{
        requests.push([path,structuredClone(body)]);
        if(requests.length===1)throw Object.assign(new Error('Rejected'),{status});
        return {notes:[]};
      },
    };
    runInNewContext(studio.slice(studio.indexOf('async function requestPreview('), studio.indexOf('function hear(a)')), ctx);
    if(status===409){
      await assert.rejects(fields.revise.onclick(),/Rejected/);
      assert.equal(shown,false);
      assert.equal(requests.length,1);
      return;
    }
    await fields.revise.onclick();
    assert.equal(shown,true);
    assert.equal(requests.length,1);
    assert.equal(rendered,false);
    ctx.doc.rev=4;
    await fields.retryRules.onclick();
    assert.deepEqual(requests[1],['/api/projects/song/preview',{base:3,message,config:{}}]);
    assert.equal(rendered,true);
    assert.equal(ctx.config.local_model,true);
  });
}
