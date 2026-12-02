import { requestJson } from './api.js';

export function createStudioReportLoader(request = requestJson) {
  const reports = new Map();
  let version = 0;
  const key = context => JSON.stringify([
    version, context.notebookId, context.toolId,
    [...context.selectedDocuments].sort(),
    context.documents.map(doc => [doc.id, doc.filename, doc.created_at]),
    context.model,
  ]);

  return {
    key,
    clear() { version += 1; reports.clear(); },
    load(context, { force = false } = {}) {
      const cacheKey = key(context);
      const existing = reports.get(cacheKey);
      if (existing && (existing.pending || !force)) return existing.promise;
      const entry = { pending: true };
      const endpoint = context.toolId === 'critique' ? 'critique' : 'action-plan';
      const selected = [...context.selectedDocuments].sort();
      entry.promise = Promise.resolve().then(() => request(
        `/api/notebooks/${encodeURIComponent(context.notebookId)}/studio/${endpoint}`,
        {
          method: 'POST',
          body: JSON.stringify({ selected_documents: selected, force_regenerate: force }),
        },
      )).then(data => {
        if (data?.error || !data?.content?.trim()) throw new Error(data?.error || 'Không có kết quả phân tích.');
        entry.pending = false;
        return data;
      }).catch(error => {
        if (reports.get(cacheKey) === entry) reports.delete(cacheKey);
        throw error;
      });
      reports.set(cacheKey, entry);
      return entry.promise;
    },
  };
}
