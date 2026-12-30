"""Playwright probe for the built sandbox-web artifact. Run with a Python that has playwright."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

VIEWPORTS = [(1440, 900), (1280, 720), (390, 844)]


def same_origin(url: str, origin: str) -> bool:
    if url.startswith(('data:', 'blob:', 'about:')):
        return True
    parsed = urlparse(url)
    base = urlparse(origin)
    return (parsed.scheme, parsed.netloc) == (base.scheme, base.netloc)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', required=True)
    parser.add_argument('--scenario', choices=['ready', 'interactive', 'config-error'], required=True)
    parser.add_argument('--screenshots', required=True)
    parser.add_argument('--label', default='')
    parser.add_argument('--expected-version', default='0.1.0')
    parser.add_argument('--expected-config-version', default='')
    parser.add_argument('--expected-error-code', default='')
    args = parser.parse_args()

    screenshots = Path(args.screenshots)
    screenshots.mkdir(parents=True, exist_ok=True)
    origin = f"{urlparse(args.url).scheme}://{urlparse(args.url).netloc}"
    result = {
        'console': [], 'pageerrors': [], 'requests': [], 'viewports': [],
        'interactive': {}, 'config_error': {},
    }

    token = f"hhf05p{os.getpid()}"
    profile_dir = Path(tempfile.gettempdir()) / token
    profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = None
        last_error = None
        local = os.environ.get('LOCALAPPDATA', '')
        candidates = [
            None,
            str(Path(local) / 'ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-win64/chrome-headless-shell.exe'),
            str(Path(local) / 'ms-playwright/chromium-1248/chrome-win64/chrome.exe'),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]
        for candidate in candidates:
            if candidate is not None and not Path(candidate).is_file():
                continue
            try:
                options = {'headless': True, 'user_data_dir': str(profile_dir),
                           'locale': 'zh-CN', 'device_scale_factor': 1,
                           'viewport': {'width': VIEWPORTS[0][0], 'height': VIEWPORTS[0][1]},
                           'args': ['--disable-gpu', '--no-sandbox',
                                    '--disable-extensions', '--disable-background-networking']}
                if candidate is not None:
                    options['executable_path'] = candidate
                context = p.chromium.launch_persistent_context(**options)
                break
            except Exception as error:  # noqa: BLE001
                last_error = error
        if context is None:
            raise last_error or RuntimeError('chromium unavailable')
        try:
            for width, height in VIEWPORTS:
                page = context.new_page()
                page.set_viewport_size({'width': width, 'height': height})
                page.on('console', lambda msg: result['console'].append(
                    {'type': msg.type, 'text': msg.text, 'url': page.url}))
                page.on('pageerror', lambda error: result['pageerrors'].append(str(error)))
                page.on('request', lambda request: result['requests'].append(
                    {'url': request.url, 'method': request.method}))
                page.goto(args.url, wait_until='load', timeout=30000)
                if args.scenario == 'config-error':
                    page.get_by_text('运行配置不可用', exact=True).wait_for(timeout=15000)
                    body = page.locator('body').inner_text()
                    if '基础运行页' in body:
                        raise AssertionError('invalid config mounted the app page')
                    if args.expected_error_code and args.expected_error_code not in body:
                        raise AssertionError(f"missing error code {args.expected_error_code}: {body[:300]}")
                    if '请求编号' not in body:
                        raise AssertionError('missing request id')
                    result['config_error'] = {
                        'body': body[:500],
                        'retry_button': page.get_by_role('button', name='重试').count(),
                    }
                else:
                    page.locator('#page-title').wait_for(timeout=20000)
                    if args.expected_config_version:
                        page.get_by_text(args.expected_config_version, exact=False).first.wait_for(timeout=15000)
                    page.get_by_text(args.expected_version, exact=True).first.wait_for(timeout=20000)
                    page.get_by_text('READY', exact=True).first.wait_for(timeout=20000)
                    if args.scenario == 'interactive' and width == 1280:
                        page.get_by_role('button', name='提交检查备注').click()
                        page.get_by_text('请输入检查备注', exact=True).wait_for(timeout=10000)
                        result['interactive']['required_message'] = True
                        field = page.get_by_placeholder('请输入检查备注')
                        field.fill('备注' * 21)
                        page.get_by_role('button', name='提交检查备注').click()
                        page.get_by_text('检查备注不能超过40个字符', exact=True).wait_for(timeout=10000)
                        result['interactive']['max_message'] = True
                        field.fill('巡检完成')
                        page.get_by_role('button', name='提交检查备注').click()
                        page.locator('.ant-modal-confirm-title').wait_for(state='visible', timeout=10000)
                        if '确认提交检查备注？' not in page.locator('.ant-modal-confirm-title').inner_text():
                            raise AssertionError('confirm title mismatch')
                        dialog = page.get_by_role('dialog')
                        dialog.locator('.ant-btn-primary').wait_for(timeout=5000)
                        result['interactive']['confirm_modal'] = True
                        page.keyboard.press('Escape')
                        page.locator('.ant-modal-confirm-title').wait_for(state='hidden', timeout=5000)
                        result['interactive']['esc_closes'] = True
                        page.get_by_role('button', name='提交检查备注').click()
                        page.locator('.ant-modal-confirm-title').wait_for(state='visible', timeout=10000)
                        page.locator('.ant-modal-confirm-btns .ant-btn-primary').click()
                        page.get_by_text('已提交检查备注', exact=True).wait_for(timeout=10000)
                        result['interactive']['success_message'] = True
                        before_refresh = len(result['requests'])
                        page.get_by_role('button', name='刷新').click()
                        page.wait_for_timeout(1000)
                        refresh_calls = result['requests'][before_refresh:]
                        result['interactive']['refresh_get_only'] = len(refresh_calls) > 0 and all(
                            item['method'] == 'GET' for item in refresh_calls)
                metrics = page.evaluate(
                    '() => ({innerWidth: window.innerWidth, scrollWidth: document.documentElement.scrollWidth, bodyScrollWidth: document.body.scrollWidth})')
                shot = None
                if args.scenario != 'config-error' or width == 1280:
                    shot = screenshots / f"{args.label or args.scenario}-{width}x{height}.png"
                    page.screenshot(path=str(shot), full_page=False)
                result['viewports'].append({
                    'width': width, 'height': height,
                    'screenshot': str(shot) if shot else None,
                    **metrics,
                    'overflow': max(metrics['innerWidth'], metrics['scrollWidth'], metrics['bodyScrollWidth']) > metrics['innerWidth'],
                })
                page.close()
        finally:
            # browser.close() can hang on this Windows host; terminate only this profile's processes.
            script = (
                "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^chrome' -and $_.CommandLine -like '*"
                + token + "*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
            )
            try:
                subprocess.run(['powershell', '-NoProfile', '-Command', script],
                               capture_output=True, timeout=20)
            except Exception:  # noqa: BLE001
                pass
            for _ in range(5):
                try:
                    shutil.rmtree(profile_dir)
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            shutil.rmtree(profile_dir, ignore_errors=True)

    result['external_requests'] = [
        item for item in result['requests'] if not same_origin(item['url'], origin)
    ]
    result['console_problems'] = [
        item for item in result['console'] if item['type'] in ('warning', 'error')
    ]
    result['non_get_requests'] = [item for item in result['requests'] if item['method'] != 'GET']
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        sys.exit(1)