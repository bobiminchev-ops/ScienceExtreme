"""Offline tests: dedicated profile configuration and limited Google preview."""
import argparse
import asyncio
import tempfile
from pathlib import Path
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
from playwright.async_api import async_playwright
from core.engine import ScienceExtremeEngine
from core.exporter import ScientificExporter
from connectors.google_maps.connector import GoogleMapsConnector
from test_google_v142 import card, FixturePage, test as pagination_test

async def test_profile():
    with tempfile.TemporaryDirectory() as temp:
        profile = Path(temp) / 'google_profile'
        binary = '/fake/chrome'
        with patch.object(ScienceExtremeEngine, 'get_google_profile_dir', return_value=profile), patch.object(ScienceExtremeEngine, 'find_google_chrome_binary', return_value=binary), patch('core.engine.subprocess.Popen') as popen:
            assert ScienceExtremeEngine.open_google_profile_for_login() == profile
            args = popen.call_args.args[0]
            assert args[0] == binary and f'--user-data-dir={profile}' in args
            assert args[-1] == 'https://accounts.google.com/'
            ctx = object()
            launch = AsyncMock(return_value=ctx)
            pw = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))
            engine = ScienceExtremeEngine('google_maps')
            handle = await engine._open_session_browser(pw, True, None, True, 'en-US', 'en-US')
            assert handle['persistent_ctx'] is ctx
            assert launch.call_args.args[0] == str(profile)
            assert launch.call_args.kwargs['executable_path'] == binary
            assert launch.call_args.kwargs['headless'] is False
            assert 'args' not in launch.call_args.kwargs and 'user_agent' not in launch.call_args.kwargs
    meta = {'Platform':'Google Maps','Browser_Session_Mode':'Google dedicated persistent Chrome profile (authentication not verified)'}
    ex = ScientificExporter()
    assert 'в отделен постоянен браузърен профил' in ex._render_methodology_summary(meta,'bg')
    assert 'in a dedicated persistent browser profile' in ex._render_methodology_summary(meta,'en')
    print('[OK] Profile configuration uses the same dedicated directory and browser; audit describes actual mode.')

async def test_preview(browser):
    page = await browser.new_page()
    await page.set_content('<button role="tab" aria-selected="true">Reviews</button><div style="height:160px;width:450px;overflow-y:auto">'+card('a')+card('b',date='a month ago on Tripadvisor')+'<button>See more reviews (1,286)</button></div>')
    url='https://www.google.com/maps/place/Test'
    logs=[]
    rows=await GoogleMapsConnector().extract_reviews(url,{}, {}, {'max_pages':0}, FixturePage(page,url), property_name='Test', already_on_property_page=True, log_fn=logs.append)
    assert len(rows)==1 and 'GOOGLE_LIMITED_PREVIEW_AUTH_REQUIRED' in logs[-1], (rows,logs)
    assert not any('Wheel result' in l for l in logs)
    await page.close()
    print('[OK] Restricted preview is exported as partial and clearly diagnosed; no attempt to bypass sign-in.')

async def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--chromium'); args=ap.parse_args()
    await test_profile()
    async with async_playwright() as pw:
        opts={'headless':True}
        if args.chromium: opts['executable_path']=args.chromium
        browser=await pw.chromium.launch(**opts)
        try:
            await test_preview(browser)
            await pagination_test(browser)
        finally: await browser.close()
if __name__=='__main__': asyncio.run(main())
