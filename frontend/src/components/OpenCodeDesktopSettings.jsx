import { useState } from 'react';
import { RefreshCw } from 'lucide-react';

export default function OpenCodeDesktopSettings({ settings, onChange, onConnect, onSetup, setupResult, onTest, status, busy, connecting, settingUp, testing, result, isDark }) {
  const [pairingLink, setPairingLink] = useState('');
  const muted = isDark ? 'text-gray-400' : 'text-slate-600';
  const input = `w-full rounded-xl border px-3 py-2.5 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500 ${isDark ? 'bg-[#121316] border-white/15 text-white' : 'bg-white border-slate-300 text-slate-900'}`;
  const button = `px-3 py-2 rounded-lg text-xs font-medium disabled:opacity-50 ${isDark ? 'bg-white/10 hover:bg-white/15' : 'bg-slate-200 hover:bg-slate-300'}`;
  const models = status?.models || [];
  const model = settings.opencode_desktop_model || '';

  const connect = async () => {
    const connected = await onConnect(pairingLink.trim());
    if (connected) setPairingLink('');
  };

  return (
    <section aria-label="Kết nối OpenCode App" className={`p-4 border rounded-xl space-y-4 ${isDark ? 'border-white/10 bg-white/[0.03]' : 'border-slate-200 bg-slate-50'}`}>
      <h3 className="text-sm font-semibold">Dùng model đã gắn trong OpenCode App</h3>
      <ol className={`list-decimal pl-4 space-y-2 text-xs leading-relaxed ${muted}`}>
        <li>Mở OpenCode Desktop, thêm nhà cung cấp/API key và chọn model trong app.</li>
        <li>Giữ app mở trên cùng máy và tài khoản chạy NotebookLM, rồi bấm Kết nối app.</li>
        <li>Chọn model bên dưới, kiểm tra phản hồi và chọn OpenCode App làm nhà cung cấp mặc định.</li>
      </ol>
      <p className={`text-xs leading-relaxed ${muted}`}>NotebookLM dùng tài khoản và model do app quản lý. App v1 cần cài cầu nối một lần để NotebookLM tự nhận địa chỉ server và mật khẩu local; app v2 có thể tự nhận đăng ký server.</p>
      <button type="button" onClick={onSetup} disabled={busy} className={`${button} flex items-center gap-2`}>
        {settingUp && <RefreshCw size={13} className="animate-spin" />}
        {settingUp ? 'Đang thiết lập cầu nối...' : 'Thiết lập cầu nối trên máy này'}
      </button>
      {setupResult && <p role={setupResult.installed ? 'status' : 'alert'} className={`text-xs leading-relaxed break-words ${setupResult.installed ? isDark ? 'text-green-300' : 'text-green-800' : isDark ? 'text-amber-300' : 'text-amber-800'}`}>{setupResult.message}</p>}
      <button type="button" onClick={connect} disabled={busy} className={`${button} flex items-center gap-2`}>
        {connecting && <RefreshCw size={13} className="animate-spin" />}
        {connecting ? 'Đang kết nối app...' : 'Kết nối app & tải model'}
      </button>
      {status && <p role={status.connected ? 'status' : 'alert'} className={`text-xs leading-relaxed break-words ${status.connected ? isDark ? 'text-green-300' : 'text-green-800' : isDark ? 'text-amber-300' : 'text-amber-800'}`}>{status.message}</p>}
      {status?.url && <p className={`text-[11px] break-all ${muted}`}>App đang kết nối: {status.url}</p>}

      <div className="space-y-2">
        <label htmlFor="settings-desktop-model" className={`block text-xs ${muted}`}>Model trong OpenCode App</label>
        <select id="settings-desktop-model" value={model} onChange={event => onChange('opencode_desktop_model', event.target.value)} className={input}>
          <option value="">Theo model mặc định của OpenCode App{status?.default_model ? ` (${status.default_model})` : ''}</option>
          {model && !models.some(item => item.id === model) && <option value={model}>Đã lưu: {model}</option>}
          {models.map(item => <option key={item.id} value={item.id}>{item.name} — {item.provider}</option>)}
        </select>
      </div>
      <button type="button" onClick={onTest} disabled={busy || !status?.connected} className={button}>{testing ? 'Đang chờ model trong app...' : 'Kiểm tra model qua app'}</button>
      {result && <p role={result.success ? 'status' : 'alert'} className={`text-xs leading-relaxed break-words ${result.success ? isDark ? 'text-green-300' : 'text-green-800' : isDark ? 'text-rose-300' : 'text-rose-800'}`}>{result.message}</p>}

      <details className={`text-xs space-y-3 ${muted}`}>
        <summary className="cursor-pointer">Kết nối thủ công khi không tự tìm thấy app</summary>
        <p className="pt-2 leading-relaxed">Dùng địa chỉ và mật khẩu server, hoặc link ghép nối local nếu bản app có cung cấp. Đây là thông tin kết nối tới app, không phải API key của model. Để trống địa chỉ để tự tìm app sau mỗi lần khởi động.</p>
        <div><label htmlFor="settings-desktop-url" className="block mb-1">Địa chỉ server của app (tùy chọn)</label><input id="settings-desktop-url" value={settings.opencode_desktop_url} onChange={event => onChange('opencode_desktop_url', event.target.value)} placeholder="Tự tìm app trên máy" className={input} /></div>
        <div><label htmlFor="settings-desktop-token" className="block mb-1">Mật khẩu server (tùy chọn)</label><input id="settings-desktop-token" type="password" autoComplete="off" value={settings.opencode_desktop_token} onChange={event => onChange('opencode_desktop_token', event.target.value)} placeholder={settings.opencode_desktop_token_configured ? 'Đã lưu mật khẩu; để trống để giữ nguyên' : 'Nhập khi app yêu cầu'} className={input} /></div>
        <div><label htmlFor="settings-desktop-pairing" className="block mb-1">Link ghép nối từ app (tùy chọn)</label><input id="settings-desktop-pairing" type="password" autoComplete="off" value={pairingLink} onChange={event => setPairingLink(event.target.value)} placeholder="http://127.0.0.1:PORT/auth/connect/…" className={input} /></div>
        <p className="leading-relaxed">Bấm Kết nối app để xác nhận và lưu kết nối. Model mặc định được lưu bằng nút Lưu Cài Đặt.</p>
      </details>
    </section>
  );
}
