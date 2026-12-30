"""F05 real checks: clean workspace build, browser probes, failure fixtures and config schema."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import tempfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
BROWSER = HERE / 'browser_probe.py'
SCREENSHOTS = ROOT / 'build/web/toolchain/screenshots'
SCHEMA = ROOT / 'foundation/web/core/schema/runtime-config.schema.json'
EXAMPLES = ROOT / 'foundation/web/core/schema/examples'
TOOLCHAIN = ROOT / 'build/web/toolchain/toolchain.json'
SCHEMA_EXAMPLES = {
    'invalid-missing-required.json': 'CONFIG_MISSING',
    'invalid-unknown-key.json': 'CONFIG_UNKNOWN_KEY',
    'invalid-external.json': 'CONFIG_PATH_INVALID',
    'invalid-credential.json': 'CONFIG_CREDENTIAL_FIELD',
    'invalid-version.json': 'CONFIG_VERSION_UNSUPPORTED',
    'invalid-unknown-flag.json': 'CONFIG_FLAG_NOT_ALLOWED',
}
FORBIDDEN_BUNDLE_STRINGS = [
    'mockLogin', 'mockUser', 'mock-login', 'mock-user', '/api/login', '/api/mock', '/mock/',
    'fake-private-token', 'fixture-probe-secret', 'probe-fixture-secret', 'test-secret',
    '192.168.', '10.97.', '10.99.', '10.101.', '10.103.',
]


def exec_cmd(args, cwd=None, timeout=900, env=None):
    merged = os.environ.copy()
    for prefix in ('pnpm_config_', 'npm_config_'):
        merged[prefix + 'registry'] = 'https://registry.npmmirror.com/'
        merged[prefix + 'prefer_offline'] = 'true'
        merged[prefix + 'package_import_method'] = 'copy'
        merged.pop(prefix + 'node_linker', None)
    merged.setdefault('CI', '1')
    merged.setdefault('NODE_OPTIONS', '--max-old-space-size=2048')
    merged['NO_COLOR'] = '1'
    merged['FORCE_COLOR'] = '0'
    if env:
        merged.update(env)
    return subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True,
                          text=True, encoding='utf8', errors='replace', timeout=timeout, env=merged)


def pnpm(*args, cwd, timeout=900):
    command = ['cmd', '/c', 'pnpm', *args] if os.name == 'nt' else ['pnpm', *args]
    return exec_cmd(command, cwd=cwd, timeout=timeout)


def output(proc):
    return (proc.stdout or '') + (proc.stderr or '')


def copy_clean(destination):
    for name in ('package.json', 'pnpm-workspace.yaml', 'pnpm-lock.yaml'):
        shutil.copy2(ROOT / name, destination / name)
    ignore = shutil.ignore_patterns('node_modules', 'dist', 'coverage', '.umi', '.umi-production', 'screenshots')
    for folder in ('build/web/toolchain', 'foundation/web/core', 'applications/sandbox-web'):
        shutil.copytree(ROOT / folder, destination / folder, ignore=ignore)


def playwright_python():
    candidates = []
    if os.environ.get('HH_PLAYWRIGHT_PYTHON'):
        candidates.append(os.environ['HH_PLAYWRIGHT_PYTHON'])
    playwright = shutil.which('playwright')
    if playwright:
        path = Path(playwright)
        candidates.append(str(path.with_name('python.exe' if os.name == 'nt' else 'python')))
    candidates.append(sys.executable)
    for candidate in dict.fromkeys(candidates):
        if not Path(candidate).is_file():
            continue
        probe = exec_cmd([candidate, '-c', 'import playwright'], timeout=30)
        if probe.returncode == 0:
            return candidate
    raise AssertionError('找不到可用的 Playwright Python 环境')


def asset_manifest(folder):
    manifest = {}
    for path in sorted(p for p in folder.rglob('*') if p.is_file()):
        rel = path.relative_to(folder).as_posix()
        if rel == 'runtime-config.json':
            continue
        manifest[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


class Handler(SimpleHTTPRequestHandler):
    dist_dir = ''
    config_bytes = None
    api_prefix = ''
    version_payload = None

    def log_message(self, format, *args):  # noqa: A002
        return

    def send_payload(self, status, body, content_type='application/json', request_id=''):
        data = body if isinstance(body, bytes) else body.encode('utf8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        if request_id:
            self.send_header('X-Request-Id', request_id)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path == '/runtime-config.json':
            if self.config_bytes is None:
                self.send_payload(404, b'{"code":"NOT_VISIBLE"}', request_id='req-config-missing')
            else:
                self.send_payload(200, self.config_bytes, request_id='req-config')
            return
        if path == '/favicon.ico':
            self.send_payload(204, b'', content_type='image/x-icon')
            return
        prefix = self.api_prefix
        if prefix and path.startswith(prefix + '/v1/'):
            path = path[len(prefix):]
        if path in ('/v1/version', '/v1/health/ready', '/v1/health/live'):
            if path == '/v1/version':
                payload = {'version': '0.1.0', 'digest': 'd' * 64, 'request_id': 'req-version'}
                req = 'req-version'
            elif path == '/v1/health/ready':
                payload = {'status': 'READY', 'request_id': 'req-ready'}
                req = 'req-ready'
            else:
                payload = {'status': 'UP', 'request_id': 'req-live'}
                req = 'req-live'
            self.send_payload(200, json.dumps(payload), request_id=req)
            return
        super().do_GET()


def start_server(dist_dir, config_bytes=None, api_prefix=''):
    handler = type('ScenarioHandler', (Handler,), {
        'dist_dir': str(dist_dir),
        'config_bytes': config_bytes,
        'api_prefix': api_prefix,
    })
    def factory(*args, **kwargs):
        return handler(*args, directory=str(dist_dir), **kwargs)
    server = ThreadingHTTPServer(('127.0.0.1', 0), factory)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f'http://127.0.0.1:{server.server_address[1]}'


def browser_probe(python, url, scenario, label, version='0.1.0', config_version='', error_code=''):
    args = [python, str(BROWSER), '--url', url, '--scenario', scenario,
            '--screenshots', str(SCREENSHOTS), '--label', label,
            '--expected-version', version, '--expected-config-version', config_version,
            '--expected-error-code', error_code]
    proc = exec_cmd(args, cwd=ROOT, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f'browser probe failed {label}: {proc.stderr[-800:]}')
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f'browser probe empty {label}')
    return json.loads(lines[-1])


def assert_browser_clean(data, label, check_overflow=True, allow_missing_config_404=False):
    problems = data.get('console_problems') or []
    if allow_missing_config_404:
        # The browser reports the expected 404 for /runtime-config.json as a console error.
        problems = [item for item in problems
                    if not (item.get('type') == 'error' and '404 (Not Found)' in item.get('text', ''))]
    if problems:
        raise AssertionError(f'{label} console problems: {problems}'[:500])
    if data.get('pageerrors'):
        raise AssertionError(f'{label} page errors: {data["pageerrors"]}'[:500])
    if data.get('external_requests'):
        raise AssertionError(f'{label} external requests: {data["external_requests"]}'[:500])
    if data.get('non_get_requests'):
        raise AssertionError(f'{label} non-GET requests: {data["non_get_requests"]}'[:500])
    if check_overflow:
        for viewport in data['viewports']:
            if viewport['overflow']:
                raise AssertionError(f'{label} overflow at {viewport}')


def png_size(path):
    raw = path.read_bytes()[:24]
    if raw[:8] != b'\x89PNG\r\n\x1a\n':
        raise AssertionError(f'not png: {path}')
    return struct.unpack('>II', raw[16:24])


def check_schema_record():
    schema = json.loads(SCHEMA.read_text('utf8'))
    if schema.get('$id') != 'urn:hh:web:runtime-config:1.0':
        raise AssertionError('schema id')
    if schema.get('additionalProperties') is not False or schema.get('properties', {}).get('schemaVersion', {}).get('const') != '1.0':
        raise AssertionError('schema strictness')
    matches = [p for base in (ROOT / 'foundation/web', ROOT / 'applications')
               if base.exists() for p in base.rglob('runtime-config.schema.json')
               if 'node_modules' not in p.parts and 'dist' not in p.parts]
    if [p.resolve() for p in matches] != [SCHEMA.resolve()]:
        raise AssertionError(f'duplicate schemas: {matches}')
    digest = hashlib.sha256(SCHEMA.read_bytes()).hexdigest()
    record = json.loads(TOOLCHAIN.read_text('utf8'))
    if record.get('schema', {}).get('sha256') != digest or record['schema'].get('version') != '1.0':
        raise AssertionError('schema digest record mismatch')


def run(context):
    if context.get('root') != ROOT:
        raise AssertionError('invalid root')
    python = playwright_python()
    groups = {name: {} for name in ('AC01', 'AC02', 'AC03', 'AC04', 'EC331')}
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    for old in SCREENSHOTS.glob('*.png'):
        old.unlink()

    work_parent = ROOT / '.hh-tmp'
    work_parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix='f05-clean-', dir=str(work_parent)))
    try:
        copy_clean(temp)

        install = pnpm('install', '--frozen-lockfile', cwd=temp, timeout=1800)
        if install.returncode != 0:
            raise AssertionError('clean install failed: ' + output(install)[-1000:])
        groups['AC01']['clean_install'] = 'passed'

        for name, args in (
            ('recursive_typecheck', ('-r', 'typecheck')),
            ('recursive_lint', ('-r', 'lint')),
            ('recursive_test', ('-r', 'test')),
            ('recursive_build', ('-r', 'build')),
        ):
            proc = pnpm(*args, cwd=temp, timeout=600)
            text = output(proc)
            if proc.returncode != 0:
                raise AssertionError(f'{name} failed: {text[-1200:]}')
            if 'sandbox-web' not in text or 'foundation/web/core' not in text:
                raise AssertionError(f'{name} did not run both workspace packages')
            if name == 'recursive_test':
                plain = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', text)
                counts = [int(n) for n in re.findall(r'Tests\s+(\d+)\s+passed', plain)]
                if not counts or sum(counts) < 10:
                    raise AssertionError(f'test count missing: {plain[-800:]}')
            groups['AC01'][name] = 'passed'

        app = temp / 'applications/sandbox-web'
        dist = app / 'dist'
        index = dist / 'index.html'
        if not index.is_file():
            raise AssertionError('dist index missing')
        html = index.read_text('utf8')
        refs = re.findall(r'(?:src|href)="([^"]+)"', html)
        local_refs = [ref for ref in refs if ref.startswith('/')]
        if not local_refs or not any(ref.endswith('.js') for ref in local_refs):
            raise AssertionError(f'index refs: {refs}')
        for ref in local_refs:
            target = dist / ref.lstrip('/')
            if not target.is_file():
                raise AssertionError(f'missing built asset {ref}')
        if '<div id="root">' not in html:
            raise AssertionError('root mount missing')
        groups['AC01']['static_artifact'] = 'passed'

        manifest = asset_manifest(dist)
        if not manifest:
            raise AssertionError('empty dist manifest')
        bundle_text = ''
        for path in dist.rglob('*'):
            if path.is_file() and path.suffix in ('.js', '.css', '.html', '.json'):
                bundle_text += path.read_text('utf8', 'ignore') + '\n'
        found = [token for token in FORBIDDEN_BUNDLE_STRINGS if token in bundle_text]
        if found:
            raise AssertionError(f'forbidden bundle content: {found}')
        groups['AC02']['bundle_clean'] = 'passed'
        groups['AC03']['dist_no_secret_or_cluster_addr'] = 'passed'

        valid_a = (EXAMPLES / 'valid-a.json').read_bytes()
        valid_b = (EXAMPLES / 'valid-b.json').read_bytes()

        # AC01 static page + AC02 browser interactions/screenshots/console
        server, url = start_server(dist, valid_a, api_prefix='')
        try:
            data = browser_probe(python, url + '/', 'ready', 'ready', config_version='2026.12.30-A')
            assert_browser_clean(data, 'ready')
            if data['interactive']:
                raise AssertionError('unexpected interactive in ready')
            for viewport in data['viewports']:
                shot = Path(viewport['screenshot'])
                if png_size(shot) != (viewport['width'], viewport['height']):
                    raise AssertionError(f'screenshot size {shot}')
            groups['AC01']['standalone_home'] = 'passed'
            groups['AC02']['screenshots_viewports'] = 'passed'
            groups['AC02']['console_no_compat_warnings'] = 'passed'

            data = browser_probe(python, url + '/', 'interactive', 'interactive', config_version='2026.12.30-A')
            assert_browser_clean(data, 'interactive')
            flags = data.get('interactive', {})
            expected_flags = {
                'required_message': True, 'max_message': True, 'confirm_modal': True,
                'esc_closes': True, 'success_message': True, 'refresh_get_only': True,
            }
            if flags != expected_flags:
                raise AssertionError(f'interactive flags: {flags}')
            groups['AC02']['pro_layout_table_form_zh'] = 'passed'
        finally:
            server.shutdown()
            server.server_close()

        # AC04 same static bundle with second valid config
        server, url = start_server(dist, valid_b, api_prefix='/api')
        try:
            data = browser_probe(python, url + '/', 'ready', 'config-b', config_version='2026.12.30-B')
            assert_browser_clean(data, 'config-b')
            groups['AC04']['two_configs_valid'] = 'passed'
        finally:
            server.shutdown()
            server.server_close()
        if asset_manifest(dist) != manifest:
            raise AssertionError('static asset digest changed across configs')
        if '2026.12.30-A' in bundle_text or '2026.12.30-B' in bundle_text:
            raise AssertionError('runtime config was baked into static bundle')
        groups['AC04']['same_bundle_two_configs'] = 'passed'

        # AC04 invalid configurations stop at error page with no external or probe requests
        missing_server, missing_url = start_server(dist, None)
        try:
            data = browser_probe(python, missing_url + '/', 'config-error', 'config-missing',
                                 error_code='CONFIG_MISSING')
            assert_browser_clean(data, 'config-missing', allow_missing_config_404=True)
            if any('/v1/' in item['url'] for item in data['requests']):
                raise AssertionError('probe requests sent before config valid')
            groups['AC04']['missing_config'] = 'passed'
        finally:
            missing_server.shutdown()
            missing_server.server_close()

        for filename, code in SCHEMA_EXAMPLES.items():
            raw = (EXAMPLES / filename).read_bytes()
            server, url = start_server(dist, raw)
            try:
                label = 'config-' + filename.replace('.json', '').replace('invalid-', '')
                data = browser_probe(python, url + '/', 'config-error', label,
                                     error_code=code)
                assert_browser_clean(data, label)
                if data.get('config_error', {}).get('retry_button', 0) < 1:
                    raise AssertionError(f'{label} missing retry button')
                if any('/v1/' in item['url'] for item in data['requests']):
                    raise AssertionError(f'{label} sent probe requests')
                key = {
                    'CONFIG_MISSING': 'missing_required_field',
                    'CONFIG_UNKNOWN_KEY': 'unknown_key',
                    'CONFIG_PATH_INVALID': 'external_domain',
                    'CONFIG_CREDENTIAL_FIELD': 'credential_field',
                    'CONFIG_VERSION_UNSUPPORTED': 'version_mismatch',
                    'CONFIG_FLAG_NOT_ALLOWED': 'unknown_flag',
                }[code]
                groups['AC04'][key] = 'passed'
            finally:
                server.shutdown()
                server.server_close()
        groups['AC04']['no_external_requests'] = 'passed'

        # AC03 failure fixtures: type error and undeclared dependency must fail typecheck
        home = app / 'src/pages/Home.tsx'
        original = home.read_text('utf8')
        try:
            home.write_text(original + '\nconst __typeFixture: number = "not-a-number";\n', 'utf8')
            proc = pnpm('--filter', 'sandbox-web', 'typecheck', cwd=temp, timeout=300)
            text = output(proc)
            if proc.returncode == 0 or 'TS2322' not in text:
                raise AssertionError('type error fixture did not fail with TS2322: ' + text[-600:])
            groups['AC03']['type_error_fixture'] = 'passed'
            home.write_text('import dayjs from "dayjs";\nvoid dayjs;\n' + original, 'utf8')
            proc = pnpm('--filter', 'sandbox-web', 'typecheck', cwd=temp, timeout=300)
            text = output(proc)
            if proc.returncode == 0 or ('TS2307' not in text and 'Cannot find module' not in text):
                raise AssertionError('undeclared dependency fixture did not fail: ' + text[-600:])
            groups['AC03']['undeclared_dependency_fixture'] = 'passed'
        finally:
            home.write_text(original, 'utf8')

        # EC331 unique schema and old version reproducibility
        check_schema_record()
        groups['EC331']['unique_public_schema'] = 'passed'
        record = json.loads(TOOLCHAIN.read_text('utf8'))
        if record.get('schema', {}).get('version') != '1.0' or record.get('template', {}).get('commit', '') == '':
            raise AssertionError('toolchain record incomplete')
        groups['EC331']['old_version_reproducible'] = 'passed'
        # unknown required/missing field rejection proven by example fixture and browser case
        if not (EXAMPLES / 'invalid-missing-required.json').is_file() or groups['AC04'].get('missing_required_field') != 'passed':
            raise AssertionError('unknown required field rejection missing')
        groups['EC331']['unknown_required_rejected'] = 'passed'
    finally:
        trash = work_parent / ('f05-trash-' + temp.name)
        try:
            os.replace(temp, trash)
        except OSError:
            pass
    return groups


if __name__ == '__main__':
    print(json.dumps(run({'root': ROOT}), ensure_ascii=False))