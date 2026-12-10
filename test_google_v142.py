"""Offline Chromium integration test; no traffic to Google (local HTML injected into about:blank).
Run: python test_google_v142.py [--chromium /path/to/chromium]
"""
import argparse
import asyncio
import html
import json
from playwright.async_api import async_playwright
from connectors.google_maps.connector import GoogleMapsConnector, parse_gmaps_reviews_from_html
from core.review_extreme import aggregate_property_reviews


def card(key, date='2 months ago', score='5 stars', text='A useful review.', source='', more=False):
    return (f'<div class="jftiEf" data-review-id="{key}" data-source="{source}" style="min-height:110px">'
            f'<span class="kvMYJc" role="img" aria-label="{score}"></span>'
            f'<span class="rsqaWe">{html.escape(date)}</span>'
            f'<span class="wiI7pd">{html.escape(text)}</span>'
            + ('<button class="w8nwRe" onclick="this.previousElementSibling.textContent=\'Full expanded text.\';this.remove()">More</button>' if more else '')
            + '</div>')


class FixturePage:
    # Use about:blank/set_content so no network navigation is needed.
    def __init__(self, page, url):
        self._page = page
        self.url = url
    async def wait_for_timeout(self, ms):
        # Shortened polling only for the synthetic fixture; production is unchanged.
        await self._page.wait_for_timeout(min(ms, 100))
    def __getattr__(self, name):
        return getattr(self._page, name)


async def test(browser):
    conn = GoogleMapsConnector()
    meta = {'Platform':'Google Maps','Property_Name':'Test'}
    mixed = card('a', text='Same')+card('b', text='Same')+card('c',date='a month ago on Tripadvisor')+card('d',score='',source='Google')+card('e',source='Booking.com')
    rows = parse_gmaps_reviews_from_html(mixed, conn.get_selectors()['reviews'], meta, include_internal_key=True)
    assert [r['_review_key'] for r in rows] == ['a','b'], rows
    assert aggregate_property_reviews(rows)['Negative_Mention_Rate_Pct'] is None
    assert aggregate_property_reviews([dict(rows[0], Platform='Booking.com')])['Negative_Mention_Rate_Pct'] == 0
    notes = {}
    partial = parse_gmaps_reviews_from_html(card('native', date='2 months ago on Google', score=''), conn.get_selectors()['reviews'], meta, include_internal_key=True, diagnostics=notes)
    assert len(partial) == 1 and partial[0]['Guest_Score'] is None and notes == {'missing_or_invalid_score': 1}, (partial, notes)
    print('[OK] Mixed-source filtering, scores, distinct identical reviews and Google-only aggregate.')
    # Browser fixture: an overview and a proper review pane, with a second batch loaded by scrolling.
    initial = card('a',more=True)+card('b',text='')+card('external',date='a month ago on Tripadvisor')
    additional = card('c',text='Another review')+card('d',text='')
    fixture = '''<!doctype html><html><body>
    <button role="tab" aria-selected="true" id="overview">Overview</button>
    <button role="tab" aria-selected="false" id="reviews">Reviews</button>
    <div id="summary">''' + card('bad',date='a month ago on Tripadvisor') + '''</div>
    <div id="pane" style="display:none;height:180px;width:500px;overflow-y:auto">''' + initial + '''</div>
    <script>
    const pane = document.querySelector('#pane');
    document.querySelector('#reviews').onclick = () => {
      document.querySelector('#overview').setAttribute('aria-selected','false');
      document.querySelector('#reviews').setAttribute('aria-selected','true');
      document.querySelector('#summary').style.display='none'; pane.style.display='block';
    };
    let loaded = false;
    pane.onscroll = () => {if(!loaded && pane.scrollTop>0){loaded=true;setTimeout(()=>pane.insertAdjacentHTML('beforeend', ''' + json.dumps(additional) + '''), 250)}};
    </script></body></html>'''
    page = await browser.new_page()
    url = 'https://www.google.com/maps/place/Test'
    await page.set_content(fixture)
    page = FixturePage(page, url)
    logs=[]; progress=[]
    rows = await conn.extract_reviews(url,{}, {}, {'max_pages':0}, page, property_name='Test', already_on_property_page=True, log_fn=logs.append, on_page_progress=progress.append)
    print('\n'.join(logs))
    assert len(rows)==4, rows
    assert sum(progress)==4
    assert rows[0]['Review_General']=='Full expanded text.'
    assert sum(r['Has_Text']==0 for r in rows)==2
    assert all('_review_key' not in r for r in rows)
    assert 'STABLE_PANEL_END_UNVERIFIED' in logs[-1], logs
    assert any('moved=True' in line for line in logs)
    print('[OK] Real Chromium: Reviews tab, source filter, expansion, scroll, new IDs, progress, dedup and stop reason.')
    await page.close()
    page = await browser.new_page()
    await page.set_content('<html><body>'+card('summary')+'</body></html>')
    page = FixturePage(page, url)
    logs=[]
    rows = await conn.extract_reviews(url,{}, {}, {'max_pages':2}, page, property_name='Test', already_on_property_page=True, log_fn=logs.append)
    assert rows==[] and 'REVIEWS_VIEW_NOT_CONFIRMED' in logs[-1], logs
    print('[OK] Real Chromium: overview cannot be exported as a review view.')
    await page.close()


async def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--chromium'); args=ap.parse_args()
    async with async_playwright() as pw:
        opts={'headless':True}
        if args.chromium: opts['executable_path']=args.chromium
        browser=await pw.chromium.launch(**opts)
        try: await test(browser)
        finally: await browser.close()

if __name__=='__main__': asyncio.run(main())
