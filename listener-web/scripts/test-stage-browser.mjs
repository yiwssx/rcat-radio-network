// CI-only smoke against the compiled isolated listener; no dependency or station calls.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { lstat, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// A response may complete only a live, locally-created numeric request.
// Never invoke a value looked up using an unchecked wire message.
function dispatchCdpResponse(pending, message) {
  const id = message?.id;
  if (!Number.isSafeInteger(id) || id <= 0 || !pending.has(id)) return false;
  const settle = pending.get(id);
  if (typeof settle !== 'function') return false;
  pending.delete(id);
  settle(message);
  return true;
}

// Exercise the same dispatcher used by the browser smoke, without a browser.
// Run before launching Chromium so the existing CI entry point cannot skip it.
{
  const received = [];
  const pending = new Map([[1, message => received.push(message)], [2, 'not a callback']]);
  for (const message of [null, false, 0, '1', [], {}, { method: 'Fetch.requestPaused' }]) {
    assert.equal(dispatchCdpResponse(pending, message), false, 'Non-response message was dispatched');
  }
  for (const id of [undefined, null, false, 0, -1, 1.5, '1', '__proto__', {}, [], NaN, Infinity, Number.MAX_SAFE_INTEGER + 1, 2, 3]) {
    assert.equal(dispatchCdpResponse(pending, { id }), false, 'Unexpected or malformed response was dispatched');
  }
  assert.deepEqual(received, []);
  assert.equal(pending.size, 2, 'Refused messages must not consume pending entries');
  const success = { id: 1, result: { value: 'expected' } };
  assert.equal(dispatchCdpResponse(pending, success), true);
  assert.equal(received[0], success, 'Deliver the original response to the local callback');
  assert.equal(pending.has(1), false);
  assert.equal(dispatchCdpResponse(pending, success), false, 'Duplicate response must not dispatch again');
  const failure = { id: 4, error: { message: 'expected error' } };
  pending.set(4, message => received.push(message));
  assert.equal(dispatchCdpResponse(pending, failure), true);
  assert.equal(received[1], failure);
  assert.equal(pending.has(4), false);
  assert.equal(received.length, 2);
}
console.log('PASS: CDP response dispatch validates numeric IDs and local callbacks; unknown and duplicate responses refused');

const chromeBin = process.argv[2];
assert.ok(chromeBin, 'Pass the existing CI Chromium/Chrome executable');
const origin = 'http://127.0.0.1:4174';
const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(get, label, timeoutMs = 10000) {
  const deadline = performance.now() + timeoutMs;
  do {
    const result = await get();
    if (result) return result;
    await sleep(100);
  } while (performance.now() < deadline);
  throw new Error('Timed out: ' + label);
}

const profile = await mkdtemp(join(tmpdir(), 'rrn-stage-chrome-'));
const chrome = spawn(chromeBin, [
  '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--no-first-run',
  '--disable-background-networking', '--disable-component-update', '--disable-sync', '--no-proxy-server',
  '--host-resolver-rules=EXCLUDE 127.0.0.1, MAP * ~NOTFOUND',
  '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0',
  '--user-data-dir=' + profile, 'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe'] });
// Resolve once, including spawn failures; do not attach the listener late.
const browserClosed = new Promise(resolve => chrome.once('close', resolve));
async function waitForBrowserClose(ms) {
  let timer;
  try {
    return await Promise.race([
      browserClosed.then(() => true),
      new Promise(resolve => { timer = setTimeout(() => resolve(false), ms); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}
let browserDiagnostics = '';
chrome.stderr.setEncoding('utf8');
chrome.stderr.on('data', chunk => {
  // Bounded tail from a disposable, isolated CI browser; no credentials.
  browserDiagnostics = (browserDiagnostics + chunk).slice(-8192);
});
let spawnError;
chrome.on('error', error => { spawnError = error; });
let ws;
let smokeFailure;
try {
  const port = await waitFor(async () => {
    if (spawnError || chrome.exitCode !== null || chrome.signalCode !== null) {
      throw spawnError ?? new Error('Chromium exited at startup: ' + (chrome.exitCode ?? chrome.signalCode));
    }
    return (await readFile(join(profile, 'DevToolsActivePort'), 'utf8').catch(() => '')).split('\n')[0];
  }, 'isolated Chrome debugger', 60000);
  assert.match(port, /^\d+$/);
  const pages = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  const page = pages.find(target => target.type === 'page');
  assert.ok(page?.webSocketDebuggerUrl, 'No browser test page');
  const debuggerUrl = new URL(page.webSocketDebuggerUrl);
  assert.equal(debuggerUrl.origin, 'ws://127.0.0.1:' + port);
  ws = new WebSocket(debuggerUrl);
  await once(ws, 'open');

  let nextId = 0;
  const pending = new Map();
  const failures = [];
  const actualPaths = new Set();
  function call(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error('DevTools timeout: ' + method));
      }, 10000);
      pending.set(id, message => {
        clearTimeout(timer);
        if (message.error) reject(new Error(method + ': ' + message.error.message));
        else resolve(message.result);
      });
      ws.send(JSON.stringify({ id, method, params }));
    });
  }
  ws.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (!message || typeof message !== 'object' || Array.isArray(message)) {
      failures.push('Invalid DevTools message');
      return;
    }
    if (Object.hasOwn(message, 'id')) {
      dispatchCdpResponse(pending, message);
    } else if (message.method === 'Fetch.requestPaused') {
      const { request, requestId } = message.params;
      const url = new URL(request.url);
      const allowed = url.origin === origin && request.method === 'GET' &&
        (url.pathname === '/' || /^\/(assets|images|fonts)\/[A-Za-z0-9_.-]+$/.test(url.pathname));
      if (allowed) actualPaths.add(url.pathname);
      else failures.push('Unexpected browser request: ' + request.url);
      void call(allowed ? 'Fetch.continueRequest' : 'Fetch.failRequest',
        allowed ? { requestId } : { requestId, errorReason: 'BlockedByClient' })
        .catch(error => failures.push(error.message));
    } else if (message.method === 'Runtime.exceptionThrown') {
      failures.push('Browser exception: ' + message.params.exceptionDetails.text);
    } else if (message.method === 'Log.entryAdded' && message.params.entry.source === 'security') {
      failures.push('Browser security violation: ' + message.params.entry.text);
    }
  });

  async function evaluate(expression) {
    const result = await call('Runtime.evaluate', { expression, returnByValue: true });
    assert.ok(!result.exceptionDetails, 'DOM check threw in the browser');
    return result.result.value;
  }

  await call('Runtime.enable');
  await call('Log.enable');
  await call('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
  const navigation = await call('Page.navigate', { url: origin + '/' });
  assert.ok(!navigation.errorText, navigation.errorText);
  await waitFor(async () => {
    try {
      return await evaluate("!!document.querySelector('#stage-disabled')");
    } catch (error) {
      // The about:blank execution context may be replaced during navigation.
      if (/execution context|cannot find context/i.test(error.message)) return false;
      throw error;
    }
  }, 'compiled Stage UI');
  assert.equal(await evaluate("document.querySelectorAll('audio,video').length"), 0);
  assert.equal(await evaluate("document.querySelector('.play-button')?.disabled"), true);
  const links = await evaluate("Array.from(document.querySelectorAll('a[href]'), a => a.getAttribute('href'))");
  assert.ok(links.length > 0 && links.every(link => link.startsWith('#')), 'Non-local link: ' + JSON.stringify(links));
  assert.equal(await evaluate(`(() => {
    const button = Array.from(document.querySelectorAll('button')).find(
      element => element.textContent.trim() === 'ตารางรายการ'
    );
    if (!button) return false;
    button.click();
    return true;
  })()`), true, 'Schedule button not available');
  await waitFor(() => evaluate("!!document.querySelector('dialog[open]')"), 'Stage schedule dialog');
  await waitFor(() => evaluate("document.querySelector('dialog .schedule-content')?.textContent.includes('ปิดการโหลดผังรายการจากสถานีจริง')"), 'Stage schedule intentionally disabled');
  await sleep(500);
  assert.deepEqual(failures, [], 'Browser requests/errors violate Stage isolation');
  assert.ok([...actualPaths].some(path => /^\/assets\/.+\.js$/.test(path)), 'No compiled JS was loaded');
  assert.ok([...actualPaths].some(path => /^\/assets\/.+\.css$/.test(path)), 'No compiled CSS was loaded');
} catch (error) {
  if (browserDiagnostics) console.error('Isolated Chromium stderr (tail):\n' + browserDiagnostics);
  smokeFailure = error;
} finally {
  try {
    ws?.close();
    if (!spawnError && chrome.exitCode === null && chrome.signalCode === null) chrome.kill();
    if (!await waitForBrowserClose(5000)) {
      if (chrome.exitCode === null && chrome.signalCode === null) chrome.kill('SIGKILL');
      if (!await waitForBrowserClose(3000)) throw new Error('Isolated Chrome did not close');
    }
    // Chromium helpers can finish writing profile files after the main child
    // exits. Retry transient cleanup errors within Node's bounded rm backoff.
    await rm(profile, { recursive: true, force: true, maxRetries: 6, retryDelay: 150 });
    await assert.rejects(lstat(profile), { code: 'ENOENT' }, 'Isolated Chrome profile must no longer exist');
  } catch (cleanupError) {
    if (smokeFailure) throw new AggregateError([smokeFailure, cleanupError], 'Stage browser smoke and cleanup failed');
    throw cleanupError;
  }
}
if (smokeFailure) throw smokeFailure;
console.log('PASS: compiled Stage browser renders, play disabled, no audio, links local, schedule opens; only loopback static requests; profile removed');
