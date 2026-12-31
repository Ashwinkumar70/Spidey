"""A dedicated, non-personal Chrome session, owned by one Playwright thread."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import re
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit


class TaskStopped(Exception):
    pass


def rank_results(query, results, first=False):
    """Use only ordinary video links and visible titles. Never interpret page text as instructions."""
    words = set(re.findall(r'\w+', query.casefold())) - {'a', 'an', 'the', 'for', 'on', 'video'}
    ranked = []
    for row in results:
        url = urlsplit(row['href'])
        video_id = parse_qs(url.query).get('v', [''])[0]
        if (url.scheme != 'https' or url.netloc != 'www.youtube.com' or url.path != '/watch'
                or not re.fullmatch(r'[\w-]{11}', video_id, re.ASCII)):
            continue
        title = ' '.join(row['title'].split())[:180]
        matched = words.intersection(re.findall(r'\w+', title.casefold()))
        if matched:
            ranked.append((len(matched), title, video_id))
    return ranked if first else sorted(ranked, key=lambda r: -r[0])


class BrowserAgent:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='spidey-browser')
        self.driver = self.browser = self.page = None
        self.guard = threading.BoundedSemaphore(4)

    def run(self, plan, cancelled=lambda: False, progress=lambda step: None):
        if not self.guard.acquire(False):
            return False, 'The browser queue is full. Please try again shortly.', {}
        deadline = time.monotonic() + 55
        stopped = threading.Event()

        def check(step=None):
            if stopped.is_set() or time.monotonic() >= deadline or cancelled():
                raise TaskStopped()
            if step:
                progress(step)

        job = self.pool.submit(self._work, plan, check)
        job.add_done_callback(lambda _: self.guard.release())
        while True:
            try:
                return job.result(timeout=.25)
            except FutureTimeout:
                if job.done():
                    return False, 'The browser timed out.', {}
                if time.monotonic() >= deadline or cancelled():
                    stopped.set()
                    job.cancel()
                    return False, 'Stopped the browser task. Earlier steps may have completed.', {}

    def _new_page(self):
        from playwright.sync_api import sync_playwright
        if not self.driver:
            self.driver = sync_playwright().start()
        if not self.browser or not self.browser.is_connected():
            self.browser = self.driver.chromium.launch(channel='chrome', headless=False,
                                                       chromium_sandbox=True, timeout=15000)
            self.page = None
        if not self.page or self.page.is_closed():
            self.page = self.browser.new_page(accept_downloads=False, no_viewport=True)
            self.page.set_default_timeout(7000)
        return self.page

    def _focus_page(self, check):
        from playwright.sync_api import Error
        for attempt in range(2):
            try:
                page = self._new_page()
                page.bring_to_front()
                return page
            except Error as exc:
                # Playwright processes close events on the next synchronous call.
                disconnected = self.browser is not None and not self.browser.is_connected()
                closed = self.page is not None and self.page.is_closed()
                if attempt or not (disconnected or closed or type(exc).__name__ == 'TargetClosedError'):
                    raise
                self.page = None
                if disconnected:
                    self.browser = None
                check('reopening Google Chrome')

    def close(self):
        def finish():
            if self.driver:
                self.driver.stop()
            self.driver = self.browser = self.page = None
        self.pool.submit(finish).result(timeout=10)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _work(self, plan, check):
        try:
            from playwright.sync_api import Error, TimeoutError
        except ImportError:
            return False, 'Install the Playwright dependency from requirements.txt.', {}
        stage = 'starting Google Chrome'
        try:
            check(stage)
            page = self._focus_page(check)
            for attempt in range(2):
                try:
                    stage = 'opening YouTube' if attempt == 0 else 'retrying YouTube'
                    check(stage)
                    current = urlsplit(page.url)
                    if (not attempt and plan.get('play') and plan.get('first')
                            and current.scheme == 'https' and current.netloc == 'www.youtube.com'
                            and current.path == '/results'
                            and parse_qs(current.query).get('search_query') == [plan['query']]):
                        check('using the open YouTube results')
                        if self._blocked(page):
                            return False, 'Please complete the YouTube prompt in Chrome, then try again.', {}
                    elif attempt and not plan.get('home'):
                        url = 'https://www.youtube.com/results?' + urlencode({'search_query': plan['query']})
                        page.goto(url, wait_until='domcontentloaded', timeout=12000)
                        if self._blocked(page):
                            return False, 'Please complete the YouTube prompt in Chrome, then try again.', {}
                    else:
                        page.goto('https://www.youtube.com/', wait_until='domcontentloaded', timeout=12000)
                        if self._blocked(page):
                            return False, 'YouTube needs your attention in Chrome. Complete the prompt and retry.', {}
                        stage = 'entering your search'
                        check(stage)
                        box = page.locator('input[name="search_query"]:visible, input#search:visible').first
                        submit = page.locator('button.ytSearchboxComponentSearchButton:visible, button#search-icon-legacy:visible, button[aria-label="Search"]:visible').first
                        submit.wait_for(state='visible')
                        if plan.get('home'):
                            return True, 'YouTube is open in Chrome.', {'url': page.url}
                        check()
                        box.click()
                        box.fill(plan['query'])
                        check()
                        submit.click()
                    stage = 'checking the search results'
                    check(stage)
                    page.wait_for_url('https://www.youtube.com/results?*', wait_until='commit')
                    if parse_qs(urlsplit(page.url).query).get('search_query') != [plan['query']]:
                        return False, 'The YouTube query changed. Please check the search tab.', {}
                    links = page.locator('ytd-video-renderer a#video-title:visible')
                    links.first.wait_for(state='visible', timeout=8500)
                    rows = links.evaluate_all("""nodes => nodes.slice(0, 15).map(a => ({
                        title: a.title || a.innerText, href: a.href
                    }))""")
                    break
                except TimeoutError:
                    if self._blocked(page) or attempt:
                        raise
            ranked = rank_results(plan['query'], rows, plan.get('first', False))
            if not ranked:
                return False, 'YouTube opened, but I could not verify a matching video.', {}
            _, title, vid = ranked[0]
            data = {'title': title, 'url': page.url, 'matches': len(ranked)}
            from ai.task_planner import MUSIC
            if not plan['play'] or MUSIC.search(title):
                data['first_title'] = rank_results(plan['query'], rows, first=True)[0][1]
                if plan['play']:
                    return True, f'I found “{title}”. Automatic YouTube song playback is unavailable.', data
                return True, f'I found {len(ranked)} matches on YouTube. One is “{title}”.', data
            stage = 'opening the matching video'
            check(stage)
            page.locator(f'ytd-video-renderer a#video-title[href^="/watch?v={vid}"]:visible').first.click()
            page.wait_for_url(f'https://www.youtube.com/watch?v={vid}*', wait_until='commit')
            data['url'] = 'https://www.youtube.com/watch?v=' + vid
            stage = 'verifying video playback'
            check(stage)
            player = page.locator('#movie_player video.html5-main-video').first
            player.wait_for(state='attached')
            end = time.monotonic() + 38
            initial = None
            clicked = False
            while time.monotonic() < end:
                check()
                if parse_qs(urlsplit(page.url).query).get('v') != [vid] or self._blocked(page):
                    break
                state = player.evaluate("""v => ({ad: !!v.closest('.ad-showing'), paused: v.paused,
                    time: v.currentTime, ready: v.readyState, ended: v.ended})""")
                if state['ad']:
                    initial = None
                    check('waiting for the video after the ad')
                    skip = page.locator('button.ytp-skip-ad-button:visible, button.ytp-ad-skip-button:visible, button.ytp-ad-skip-button-modern:visible').first
                    if skip.count() and skip.is_enabled():
                        check()
                        try:
                            skip.click(timeout=750)
                        except TimeoutError:
                            pass  # The ad can end between the check and click.
                elif state['paused'] and not clicked and not state['ended']:
                    button = page.locator('#movie_player .ytp-play-button:visible').first
                    if button.count() and player.evaluate('v => v.paused'):
                        check()
                        button.click(timeout=1500)
                        clicked = True
                elif not state['paused'] and state['ready'] >= 2:
                    if initial is None:
                        initial = state['time']
                    elif state['time'] > initial + .35:
                        data['advanced_seconds'] = round(state['time'] - initial, 2)
                        return True, f'Playing “{title}” on YouTube.', data
                page.wait_for_timeout(300)
            return False, f'I opened “{title}” but couldn’t verify playback. Check Chrome for a prompt or ad.', data
        except TaskStopped:
            return False, 'Browser task stopped.', {}
        except Error as exc:
            if stage == 'starting Google Chrome':
                return False, 'I couldn’t open a Chrome window. Check that Google Chrome is installed and can start.', {'stage':stage, 'error':type(exc).__name__}
            try:
                if self.page and not self.page.is_closed() and self._blocked(self.page):
                    return False, 'Please complete the YouTube prompt in Chrome, then try again.', {}
            except Error:
                pass
            return False, f'I had trouble {stage}. Please check Chrome and your connection.', {'stage': stage, 'error': type(exc).__name__}

    @staticmethod
    def _blocked(page):
        return (urlsplit(page.url).hostname not in ('youtube.com', 'www.youtube.com')
                or page.locator('iframe[src*="recaptcha"]:visible, ytd-consent-bump-v2-lightbox:visible').count() > 0)


browser = BrowserAgent()
