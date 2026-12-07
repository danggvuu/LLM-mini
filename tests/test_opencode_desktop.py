"""Desktop API contract: reuse app models, never import upstream keys or run CLI."""

import io
import json
import os
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

from src.llm import opencode_desktop as desktop


def response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result.headers['Content-Type'] = 'application/json'
    result.raw = io.BytesIO(json.dumps(body).encode())
    return result


def model(**overrides):
    return {'id': 'selected', 'modelID': 'upstream-model', 'providerID': 'app-provider', 'name': 'My app model',
            'enabled': True, 'capabilities': {'output': ['text']}, **overrides}


@pytest.fixture
def app_api(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, '_inherited_desktop_connections', lambda: [])
    registration = tmp_path / 'service.json'
    registration.write_text(json.dumps({'url': 'http://127.0.0.1:49374', 'pid': 1234, 'version': '2.4.5', 'password': 'app-server-secret'}))
    monkeypatch.setattr(desktop, '_registration_paths', lambda: [registration])
    calls = []
    state = {'info': {'version': '2.4.5', 'pid': 1234}, 'models': [model()], 'status': {}, 'text': 'App answer [1]'}

    def request(session, method, url, **kwargs):
        path = url.split(':49374')[-1]
        calls.append((method, path, kwargs, session.auth))
        if path == '/api/info':
            return response(state['info'], state['status'].get(path, 200))
        if path == '/api/model':
            return response({'data': state['models']}, state['status'].get(path, 200))
        if path == '/api/model/default':
            return response({'data': model()})
        if path == '/api/experimental/generate/text':
            return response({'data': {'text': state['text']}}, state['status'].get(path, 200))
        if path == '/auth/connect/pair-code-1234':
            return response({'token': 'paired-secret'})
        pytest.fail(f'Unexpected app request: {method} {path}')
    monkeypatch.setattr(requests.Session, 'request', request)
    return state, calls, registration


def test_discovers_desktop_and_projects_model_labels_without_provider_secrets(app_api):
    state, calls, _ = app_api
    state['models'] = [model(settings={'apiKey': 'UPSTREAM_SECRET'}, headers={'Authorization': 'UPSTREAM_SECRET'}),
                       model(id='disabled', enabled=False), model(id='image', type='image')]
    result = desktop.get_desktop_status()
    assert result['ready'] is True
    assert result['models'] == [{'id': 'app-provider/selected', 'name': 'My app model', 'provider': 'app-provider'}]
    assert result['default_model'] == 'app-provider/selected'
    assert 'SECRET' not in json.dumps(result) and 'app-server-secret' not in json.dumps(result)
    assert all(call[0] == 'GET' and call[3] == ('opencode', 'app-server-secret') for call in calls)


@pytest.mark.parametrize('info', [{'version': '2.4.5', 'pid': 9999}, {'version': '2.5.0', 'pid': 1234}, {'version': '1.19.5', 'pid': 1234}])
def test_rejects_stale_registration_and_old_app_protocol(app_api, info):
    state, calls, _ = app_api
    state['info'] = info
    assert desktop.get_desktop_status()['connected'] is False
    assert len(calls) == 1


def test_generation_uses_app_credentials_and_exact_provider_model_reference(app_api, monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: pytest.fail('Desktop integration must not run CLI'))
    assert ''.join(desktop.generate_desktop('Source question', 'Use citations', 'app-provider/folder/model#fast')) == 'App answer [1]'
    _, calls, _ = app_api
    assert calls[-1][0:2] == ('POST', '/api/experimental/generate/text')
    assert calls[-1][2]['json'] == {'prompt': 'Use citations\n\nSource question', 'model': {'providerID': 'app-provider', 'id': 'folder/model', 'variant': 'fast'}}
    assert calls[-1][3] == ('opencode', 'app-server-secret')
    assert not any('session' in call[1] for call in calls)


def test_empty_model_uses_apps_default_without_guessing_upstream_model(app_api):
    assert ''.join(desktop.generate_desktop('Question', model_name='default'))
    assert app_api[1][-1][2]['json'] == {'prompt': 'Question'}


@pytest.mark.parametrize('status', [401, 403, 404, 429, 500, 502])
def test_app_errors_are_explicit_and_never_expose_raw_secret_body(app_api, status):
    app_api[0]['status']['/api/experimental/generate/text'] = status
    app_api[0]['text'] = 'app-server-secret UPSTREAM_SECRET'
    with pytest.raises(desktop.OpenCodeDesktopError) as error:
        ''.join(desktop.generate_desktop('Question'))
    assert 'app-server-secret' not in str(error.value) and 'UPSTREAM_SECRET' not in str(error.value)


def test_blank_text_is_not_saved_as_an_answer(app_api):
    app_api[0]['text'] = '   '
    with pytest.raises(desktop.OpenCodeDesktopError, match='văn bản'):
        ''.join(desktop.generate_desktop('Question'))


@pytest.mark.parametrize('url', ['https://provider.example/v1', 'file:///tmp/config', 'http://127.0.0.1:49374/v1',
                                 'http://user:secret@127.0.0.1:49374', 'http://127.0.0.1:49374?key=secret',
                                 'http://127.0.0.1', 'http://127.0.0.1:0'])
def test_invalid_server_url_is_rejected_before_connecting(app_api, url):
    with pytest.raises(desktop.OpenCodeDesktopError):
        ''.join(desktop.generate_desktop('Question', base_url=url))
    assert not app_api[1]


def test_pairing_uses_json_token_and_returns_no_provider_credentials(app_api):
    url, token = desktop.redeem_pairing_link('http://127.0.0.1:49374/auth/connect/pair-code-1234')
    assert (url, token) == ('http://127.0.0.1:49374', 'paired-secret')
    assert app_api[1][-1][3] is None


def test_missing_desktop_never_starts_a_cli(app_api, monkeypatch):
    app_api[2].unlink()
    monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: pytest.fail('Must not start anything'))
    result = desktop.get_desktop_status()
    assert result['connected'] is False
    assert 'Thiết lập kết nối' in result['message']
    assert not app_api[1]


def test_discovery_paths_include_windows_desktop_state_without_scanning_processes(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop.sys, 'platform', 'win32')
    monkeypatch.setenv('APPDATA', str(tmp_path / 'AppData' / 'Roaming'))
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    monkeypatch.delenv('RAG_OPENCODE_DESKTOP_SERVICE_FILE', raising=False)
    monkeypatch.setattr(desktop.settings, 'opencode_desktop_service_file', None)
    paths = desktop._registration_paths()
    assert paths[0] == tmp_path / 'state' / 'opencode' / 'service.json'
    assert tmp_path / 'AppData' / 'Roaming' / 'ai.opencode.desktop' / 'opencode' / 'service.json' in paths
    assert paths[-1] == Path.home() / '.local' / 'state' / 'opencode' / 'notebooklm-desktop.json'


def test_installs_self_contained_desktop_plugin_without_replacing_user_file(monkeypatch, tmp_path):
    destination = tmp_path / 'opencode' / 'plugins' / 'notebooklm-mini.js'
    monkeypatch.setattr(desktop, '_plugin_path', lambda: destination)
    result = desktop.setup_desktop_bridge()
    assert result['installed'] and result['restart_required']
    source = destination.read_text()
    assert 'OPENCODE_SERVER_PASSWORD' in source
    assert 'apiKey' not in source and 'tool.execute' not in source
    destination.write_text('// user owned')
    with pytest.raises(desktop.OpenCodeDesktopError, match='Đã có plugin cùng tên'):
        desktop.setup_desktop_bridge()
    assert destination.read_text() == '// user owned'


def test_plugin_discovery_uses_opencode_config_dir_or_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.delenv('OPENCODE_CONFIG_DIR', raising=False)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg-config'))
    assert desktop._plugin_path() == tmp_path / 'xdg-config' / 'opencode' / 'plugins' / 'notebooklm-mini.js'
    override = tmp_path / 'explicit-opencode-config'
    monkeypatch.setenv('OPENCODE_CONFIG_DIR', str(override))
    assert desktop._plugin_path() == override / 'plugins' / 'notebooklm-mini.js'


def test_v1_desktop_discovers_models_and_generates_in_a_tool_disabled_session(monkeypatch):
    calls = []
    providers = {'providers': [{
        'id': 'account', 'key': 'never-forward-this',
        'models': {
            'study-model': {'id': 'study-model', 'name': 'Study model', 'capabilities': {'output': {'text': True}}},
            'image-model': {'id': 'image-model', 'name': 'Image', 'capabilities': {'output': {'text': False}}},
        },
    }]}
    config = {'model': 'account/study-model'}
    session_id = 'ses_' + 'a' * 26

    def request(session, method, url, **kwargs):
        path = url.split(':49374')[-1]
        calls.append((method, path, kwargs.get('json')))
        if path == '/api/info':
            return response({}, 404)
        if path == '/global/health':
            return response({'healthy': True, 'version': '1.19.5'})
        if path == '/config/providers':
            return response(providers)
        if path == '/config':
            return response(config)
        if path == '/agent':
            return response([{'name': 'notebooklm-mini'}])
        if path == '/session':
            return response({'id': session_id})
        if path == f'/session/{session_id}/message':
            return response({'info': {'role': 'assistant'}, 'parts': [{'type': 'text', 'text': 'Study answer [1]'}]})
        if path in {f'/session/{session_id}/abort', f'/session/{session_id}'}:
            return response(True) if method == 'DELETE' else response(True)
        pytest.fail(f'Unexpected v1 app request: {method} {path}')

    monkeypatch.setattr(requests.Session, 'request', request)
    monkeypatch.setattr(desktop, '_registration_paths', lambda: [Path('/unused/service.json')])
    monkeypatch.setattr(desktop, '_inherited_desktop_connections', lambda: [{'url': 'http://127.0.0.1:49374', 'pid': 4321, 'password': 'v1-secret'}])

    result = desktop.get_desktop_status()
    assert result['connected'] and result['protocol'] == 'v1'
    assert result['version'] == '1.19.5'
    assert result['models'] == [{'id': 'account/study-model', 'name': 'Study model', 'provider': 'account'}]
    assert 'never-forward-this' not in json.dumps(result)
    assert ''.join(desktop.generate_desktop('Question', 'Use citations', 'default')) == 'Study answer [1]'
    message = next(body for method, path, body in calls if path.endswith('/message') and method == 'POST')
    assert message['agent'] == 'notebooklm-mini'
    assert message['model'] == {'providerID': 'account', 'modelID': 'study-model'}
    assert message['tools'] == {'*': False}
    create = next(body for method, path, body in calls if path == '/session')
    assert create['permission'] == [{'permission': '*', 'pattern': '*', 'action': 'deny'}]
    assert calls[-1][1] == f'/session/{session_id}'


@pytest.mark.parametrize('name', ['upstream-only', 'provider/', '/model', 'provider/model#'])
def test_model_must_be_selected_by_its_app_identity_before_any_request(app_api, name):
    with pytest.raises(desktop.OpenCodeDesktopError):
        ''.join(desktop.generate_desktop('Question', model_name=name))
    assert not app_api[1]


def test_native_server_contract_with_local_provider_only(tmp_path, monkeypatch):
    """Exercise the real server packaged with OpenCode against a local test model.

    Starting an isolated test server is test setup; the adapter itself only uses
    HTTP, exactly as when Desktop owns the server. No real keys/model calls.
    """
    from src.llm.opencode_bridge import find_opencode
    binary = find_opencode()
    if not binary or os.name == 'nt':
        pytest.skip('Native server fixture requires installed OpenCode on POSIX')
    calls = []
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
            calls.append((self.path, body))
            answer = {'id': 'response_test', 'object': 'response', 'created_at': 1, 'model': 'upstream-model', 'status': 'completed',
                      'output': [{'id': 'msg_test', 'type': 'message', 'role': 'assistant', 'status': 'completed',
                                  'content': [{'type': 'output_text', 'text': 'Desktop bridge OK', 'annotations': []}]}],
                'usage': {'input_tokens': 1, 'output_tokens': 3, 'total_tokens': 4}}
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if body.get('stream') else 'application/json')
            self.end_headers()
            if body.get('stream'):
                message = answer['output'][0]
                events = [
                    {'type': 'response.created', 'response': {**answer, 'status': 'in_progress', 'output': []}},
                    {'type': 'response.output_item.added', 'output_index': 0, 'item': {**message, 'status': 'in_progress', 'content': []}},
                    {'type': 'response.content_part.added', 'item_id': 'msg_test', 'output_index': 0, 'content_index': 0,
                     'part': {'type': 'output_text', 'text': '', 'annotations': [], 'logprobs': []}},
                    {'type': 'response.output_text.delta', 'item_id': 'msg_test', 'output_index': 0, 'content_index': 0, 'delta': 'Desktop bridge OK'},
                    {'type': 'response.output_text.done', 'item_id': 'msg_test', 'output_index': 0, 'content_index': 0, 'text': 'Desktop bridge OK'},
                    {'type': 'response.output_item.done', 'output_index': 0, 'item': message},
                    {'type': 'response.completed', 'response': answer},
                ]
                for index, event in enumerate(events):
                    event['sequence_number'] = index
                    self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
            else:
                self.wfile.write(json.dumps(answer).encode())
    provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    worker = threading.Thread(target=provider.serve_forever, daemon=True)
    worker.start()
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.startswith('OPENCODE_')}
    for key in ('CONFIG', 'STATE', 'DATA', 'CACHE'):
        root = tmp_path / key.lower()
        root.mkdir()
        env[f'XDG_{key}_HOME'] = str(root)
    env.update(OPENCODE_PASSWORD='server-test-secret', OPENCODE_DB=str(tmp_path / 'test.sqlite'), NO_COLOR='1')
    config_dir = tmp_path / 'config' / 'opencode'
    config_dir.mkdir()
    config = {'model': 'app-provider/selected', 'update': 'disable', 'snapshots': False,
              'providers': {'app-provider': {'name': 'Test app model', 'package': '@opencode/ai/providers/openai-compatible/responses',
                            'settings': {'baseURL': f'http://127.0.0.1:{provider.server_port}/v1', 'apiKey': 'upstream-test-only'},
                            'models': {'selected': {'modelID': 'upstream-model', 'name': 'My app model',
                                                   'capabilities': {'input': ['text'], 'output': ['text'], 'tools': False}}}}}}
    (config_dir / 'opencode.json').write_text(json.dumps(config))
    process = subprocess.Popen([binary, 'serve', '--hostname', '127.0.0.1', '--port', str(port)], cwd=workspace, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    url = f'http://127.0.0.1:{port}'
    try:
        deadline = time.monotonic() + 15
        last = None
        while time.monotonic() < deadline:
            last = desktop.get_desktop_status(url, 'server-test-secret')
            if last['connected'] or process.poll() is not None:
                break
            time.sleep(0.1)
        assert last and last['connected'], last
        assert 'app-provider/selected' in {row['id'] for row in last['models']}
        registration = tmp_path / 'service.json'
        registration.write_text(json.dumps({'url': url, 'pid': process.pid, 'version': last['version'], 'password': 'server-test-secret'}))
        monkeypatch.setattr(desktop, '_registration_paths', lambda: [registration])
        monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: pytest.fail('Adapter must only connect to the existing server'))
        result = ''.join(desktop.generate_desktop('Return Desktop bridge OK.', model_name='app-provider/selected', timeout=15))
        assert result == 'Desktop bridge OK'
        assert len(calls) == 1 and calls[0][0] == '/v1/responses'
        assert calls[0][1]['model'] == 'upstream-model'
        assert not calls[0][1].get('tools')
    finally:
        process.terminate()
        try:
            process.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=3)
        provider.shutdown()
        provider.server_close()
        worker.join(timeout=2)
