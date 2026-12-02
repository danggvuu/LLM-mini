import assert from 'node:assert/strict';
import test from 'node:test';
import { createStudioReportLoader } from './studioReports.js';

const context = {
  notebookId: 'notebook-a', toolId: 'critique', selectedDocuments: ['a.txt', 'b.txt'],
  documents: [{ id: 1, filename: 'a.txt' }, { id: 2, filename: 'b.txt' }],
  model: ['opencode', 'test-model', 'http://localhost/v1', false],
};

test('reopening a completed report reuses its result and preserves other report types', async () => {
  let requests = 0;
  const loader = createStudioReportLoader(async () => ({ content: `Report ${++requests}` }));
  assert.equal((await loader.load(context)).content, 'Report 1');
  assert.equal((await loader.load({ ...context, toolId: 'action_plan' })).content, 'Report 2');
  assert.equal((await loader.load({ ...context, selectedDocuments: ['b.txt', 'a.txt'] })).content, 'Report 1');
  assert.equal(requests, 2);
});

test('reopening while generation is pending shares one request, including repeated regenerate clicks', async () => {
  let finish;
  let requests = 0;
  const loader = createStudioReportLoader(() => {
    requests += 1;
    return new Promise(resolve => { finish = resolve; });
  });
  const first = loader.load(context);
  assert.equal(loader.load(context), first);
  assert.equal(loader.load(context, { force: true }), first);
  await Promise.resolve();
  finish({ content: 'Generated once' });
  assert.equal((await first).content, 'Generated once');
  assert.equal(requests, 1);
});

test('regenerate explicitly requests a fresh report and failures can be retried', async () => {
  const bodies = [];
  const loader = createStudioReportLoader(async (url, options) => {
    assert.equal(url, '/api/notebooks/notebook-a/studio/critique');
    bodies.push(JSON.parse(options.body));
    if (bodies.length === 2) throw new Error('Provider unavailable');
    return { content: `Report ${bodies.length}` };
  });
  await loader.load(context);
  await assert.rejects(loader.load(context, { force: true }), /Provider unavailable/);
  assert.equal((await loader.load(context)).content, 'Report 3');
  assert.deepEqual(bodies.map(body => body.force_regenerate), [false, true, false]);
});

test('changing sources, model, notebook or settings cannot reuse an earlier report', async () => {
  let requests = 0;
  const loader = createStudioReportLoader(async () => ({ content: `Report ${++requests}` }));
  const oldKey = loader.key(context);
  await loader.load(context);
  await loader.load({ ...context, documents: [{ id: 3, filename: 'a.txt' }] });
  await loader.load({ ...context, selectedDocuments: ['a.txt'] });
  await loader.load({ ...context, model: ['opencode', 'other-model'] });
  await loader.load({ ...context, notebookId: 'notebook-b' });
  loader.clear();
  assert.notEqual(loader.key(context), oldKey);
  await loader.load(context);
  assert.equal(requests, 6);
});

test('blank and provider error responses are never kept as successful reports', async () => {
  for (const response of [{ content: '  ' }, { error: 'Unavailable' }]) {
    let requests = 0;
    const loader = createStudioReportLoader(async () => {
      requests += 1;
      return response;
    });
    await assert.rejects(loader.load(context));
    await assert.rejects(loader.load(context));
    assert.equal(requests, 2);
  }
});
