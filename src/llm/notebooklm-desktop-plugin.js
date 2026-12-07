// NotebookLM Mini Desktop bridge (managed, version 1).
// Loaded by OpenCode App. Only its local server connection is published.
import { mkdir, writeFile, rename, unlink } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

export default async function notebooklmDesktop({ serverUrl }) {
  if (process.env.OPENCODE_CLIENT !== 'desktop') return {};
  const password = process.env.OPENCODE_SERVER_PASSWORD;
  if (!password || !serverUrl) return {};
  const url = new URL(serverUrl);
  if (!['http:', 'https:'].includes(url.protocol)
    || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
    || !url.port || url.username || url.password || url.search || url.hash) return {};

  // Use a stable path outside Desktop's private XDG_STATE_HOME. Ports and
  // passwords are refreshed on every app launch; provider keys are never read.
  const root = join(homedir(), '.local', 'state', 'opencode');
  const destination = join(root, 'notebooklm-desktop.json');
  const temporary = `${destination}.${process.pid}.${randomUUID()}.tmp`;
  try {
    await mkdir(root, { recursive: true, mode: 0o700 });
    await writeFile(temporary, JSON.stringify({
      url: url.origin, pid: process.pid, password,
      source: 'notebooklm-desktop-plugin', protocol: 'v1',
    }), { mode: 0o600, flag: 'wx' });
    await rename(temporary, destination);
  } catch {
    // A bridge failure must not prevent OpenCode from starting.
  } finally {
    await unlink(temporary).catch(() => {});
  }

  return {
    config(config) {
      config.agent ??= {};
      config.agent['notebooklm-mini'] = {
        description: 'Answer NotebookLM Mini study questions using the supplied sources.',
        mode: 'subagent', hidden: true, steps: 1,
        permission: { '*': 'deny' },
        prompt: 'You are a study assistant. Answer the supplied question directly using its sources and requested format. Do not use tools or access other files.',
      };
    },
  };
}
