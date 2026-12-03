#!/usr/bin/env python3
"""맛삐 구내식당 식단 자동 갱신

정부청사관리본부 '구내식당 메뉴(식단표)' 페이지는 식단을 글자가 아닌 이미지 한 장으로 올린다.
이 스크립트는
  1) 페이지를 열어 그 주에 올라온 식단표 이미지 주소를 찾고
  2) 처음 보는 이미지면 내려받아 menu-src/ 에 보관한 뒤
  3) AI 이미지 판독(ANTHROPIC_API_KEY 가 있을 때)으로 날짜·끼니·코너·가격·메뉴를 읽어
  4) 형식을 검사하고 menu.json(중앙동) · oth.json(나머지 건물)에 합친다.
판독 키가 없거나 판독이 검사를 통과하지 못하면 이미지만 보관하고 'needs_review' 로 알린다
(GitHub Actions 가 이슈를 만들어 사람이 확인하게 함).

표준 라이브러리만 사용. Pillow 가 있으면 큰 이미지를 줄여서 보낸다.
사용법:
  python3 scripts/menu_auto.py            # 실제 수집
  python3 scripts/menu_auto.py --html page.html --image x.png --extract ex.json   # 오프라인 시험
"""
import argparse, base64, datetime as dt, hashlib, io, json, os, re, sys, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT, 'menu-src')
STATE = os.path.join(SRC_DIR, 'state.json')
KST = dt.timezone(dt.timedelta(hours=9))
UA = 'Mozilla/5.0 (matppi menu bot; +https://matppi.vercel.app)'
IMG_RE = re.compile(r'(?:https?://gbmo\.go\.kr)?(/NAS/jboss/uploads/chungsa/di/[^"\'\s)<>]+?\.(?:png|jpe?g))', re.I)
MEALS = ('조', '중', '석')
DEFAULT_P = {'조': 4500, '중': 5000, '석': 5000}


def today():
    return dt.datetime.now(KST).date()


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def get(url, binary=False, timeout=30):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    return b if binary else b.decode('utf-8', 'replace')


def load(p, default):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(p, obj, compact=False):
    with open(p, 'w', encoding='utf-8') as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write('\n')


# ---------- 1) 페이지에서 이미지·식당 코드 찾기 ----------
def find_images(html):
    seen = []
    for m in IMG_RE.finditer(html):
        p = m.group(1)
        if p not in seen:
            seen.append(p)
    return ['https://gbmo.go.kr' + p for p in seen]


def find_restaurant_codes(html):
    """페이지의 식당 선택 목록(<option value="코드" title="식당명" data-upper_code="CD002">)에서 rc 코드를 모은다."""
    out = {}
    for m in re.finditer(r'<option[^>]*value="(\d+)"[^>]*title="([^"]+)"[^>]*data-upper_code="CD002"', html):
        out[m.group(2).strip()] = m.group(1)
    return out


# ---------- 2) AI 판독 ----------
PROMPT = """이 이미지는 정부세종청사 '{name}'의 주간 구내식당 식단표입니다. 오늘은 {today}이며, 표에 연도가 없으면 오늘 기준으로 가장 가까운 날짜의 연도를 쓰세요.
표에 적힌 내용만 그대로 옮겨 아래 JSON 하나만 출력하세요(설명·코드블록 없이).
{{"week_start":"YYYY-MM-DD(그 주 월요일)",
 "days":{{"YYYY-MM-DD":[{{"m":"조|중|석","slots":[{{"k":"코너 이름(예: 오늘은 집밥, 오늘은 일품, 특식, 라면코너)","p":가격숫자 또는 null,"d":["주메뉴","반찬",...],"n":"제공 식수 등 비고(없으면 생략)"}}]}}]}}}}
규칙: 평일만. 조식=조, 중식=중, 석식=석. 메뉴 한 칸에 여러 줄이면 줄마다 d 의 항목 하나. 읽을 수 없는 칸은 빼고, 지어내지 마세요. 가격은 '5,000원'이면 5000."""


def shrink(img):
    if len(img) <= 3_500_000:
        return img, 'image/png' if img[:4] == b'\x89PNG' else 'image/jpeg'
    try:
        from PIL import Image
    except ImportError:
        return img, 'image/png' if img[:4] == b'\x89PNG' else 'image/jpeg'
    im = Image.open(io.BytesIO(img)).convert('RGB')
    q = 90
    while True:
        b = io.BytesIO()
        im.save(b, 'JPEG', quality=q)
        if b.tell() <= 3_500_000 or q <= 50:
            return b.getvalue(), 'image/jpeg'
        im = im.resize((int(im.width * .85), int(im.height * .85)))
        q -= 10


def extract(img, name):
    key = os.environ.get('ANTHROPIC_API_KEY')
    if not key:
        return None, 'ANTHROPIC_API_KEY 가 없어 판독을 건너뜀'
    data, mt = shrink(img)
    body = {
        'model': os.environ.get('MENU_MODEL', 'claude-sonnet-5-5'),
        'max_tokens': 8000,
        'messages': [{'role': 'user', 'content': [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': mt, 'data': base64.b64encode(data).decode()}},
            {'type': 'text', 'text': PROMPT.format(name=name, today=today().isoformat())}]}]}
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=json.dumps(body).encode(),
                                 headers={'x-api-key': key, 'anthropic-version': '2023-06-01',
                                          'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            res = json.load(r)
    except Exception as e:  # noqa: BLE001
        return None, f'판독 요청 실패: {e}'
    text = ''.join(c.get('text', '') for c in res.get('content', []))
    m = re.search(r'\{.*\}', text, re.S)
    if not m:
        return None, '판독 결과에서 JSON 을 찾지 못함'
    try:
        return json.loads(m.group(0)), None
    except json.JSONDecodeError as e:
        return None, f'판독 결과 JSON 오류: {e}'


# ---------- 3) 검사 ----------
def validate(ex):
    """판독 결과를 앱 형식({날짜:[{m,slots}]})으로 정리하고 문제를 모은다."""
    probs, days = [], {}
    t = today()
    raw = (ex or {}).get('days') or {}
    for d, meals in raw.items():
        try:
            dd = dt.date.fromisoformat(d)
        except ValueError:
            probs.append(f'날짜 형식 오류: {d}')
            continue
        if dd.weekday() > 4:
            continue
        if not (-21 <= (dd - t).days <= 35):
            probs.append(f'오늘과 너무 먼 날짜: {d}')
            continue
        clean = []
        for mm in meals or []:
            meal = mm.get('m')
            if meal not in MEALS:
                continue
            slots = []
            for s in mm.get('slots') or []:
                dish = [str(x).strip() for x in (s.get('d') or []) if str(x).strip()]
                if not dish:
                    continue
                k = str(s.get('k') or '').strip() or '오늘의 메뉴'
                p = s.get('p')
                if not isinstance(p, (int, float)) or not 1000 <= p <= 30000:
                    p = 7000 if '일품' in k or '특식' in k else DEFAULT_P[meal]
                slot = {'k': k, 'p': int(p), 'd': dish}
                if s.get('n'):
                    slot['n'] = str(s['n']).strip()
                slots.append(slot)
            if slots:
                clean.append({'m': meal, 'slots': slots})
        if clean:
            clean.sort(key=lambda x: MEALS.index(x['m']))
            days[d] = clean
    if len(days) < 3:
        probs.append(f'평일 식단이 {len(days)}일치뿐(3일 이상 필요)')
    if days and not any(any(x['m'] == '중' for x in v) for v in days.values()):
        probs.append('중식이 하나도 없음')
    return days, probs


# ---------- 4) 합치기 ----------
def first(meal_list, meal, want):
    for x in meal_list:
        if x['m'] != meal:
            continue
        for s in x['slots']:
            if want in s['k']:
                return s['d'][0]
    return ''


def to_hist(date, meals):
    soup = ''
    for x in meals:
        if x['m'] == '조':
            for s in x['slots']:
                if '집밥' in s['k'] or '국' in s['k']:
                    soup = next((d for d in s['d'] if re.search(r'국|탕|찌개', d)), s['d'][0])
                    break
    return [date, soup, first(meals, '중', '집밥'), first(meals, '중', '일품'), first(meals, '석', '집밥')]


def md(d):
    return f'{d.month}/{d.day}'


def merge_menu(menu, days):
    lo = min(days)
    hist = {r[0]: r for r in menu['hist']}
    keep = {}
    for d, v in menu['cur'].items():
        if d < lo:
            if d not in hist:
                hist[d] = to_hist(d, v)
        elif d not in days:
            keep[d] = v
    keep.update(days)
    menu['cur'] = dict(sorted(keep.items()))
    menu['hist'] = [hist[k] for k in sorted(hist)]
    a, b = dt.date.fromisoformat(min(days)), dt.date.fromisoformat(max(days))
    menu['base'] = f'{md(a)}~{md(b)} 주 식단표(정부청사관리본부 게시 이미지 자동 판독 {today().isoformat()})'
    menu['auto'] = True
    if menu['hist']:
        menu['hist_note'] = re.sub(r'~\d{4}-\d{2}-\d{2}', '~' + menu['hist'][-1][0], menu['hist_note'], count=1)
    return menu


def merge_oth(oth, key, days):
    ds = set(days)
    oth['rows'] = [r for r in oth['rows'] if not (r[0] == key and r[1] in ds)]
    for d, meals in sorted(days.items()):
        for x in meals:
            for s in x['slots']:
                k = s['k'].replace('오늘은', '').strip() or s['k']
                oth['rows'].append([key, d, x['m'], k, s['p'], s['d'][0]] + ([s['d'][1]] if len(s['d']) > 1 else []))
    mon = (dt.date.fromisoformat(min(days)) - dt.timedelta(days=dt.date.fromisoformat(min(days)).weekday())).isoformat()
    weeks = sorted(set(oth['weeks']) | {mon}, reverse=True)[:4]
    oth['weeks'] = weeks
    oth['rows'] = [r for r in oth['rows'] if any(w <= r[1] <= (dt.date.fromisoformat(w) + dt.timedelta(days=6)).isoformat() for w in weeks)]
    oth['rows'].sort(key=lambda r: (int(r[0]), r[1], '조중석'.index(r[2])))
    w0 = weeks[0]
    w4 = (dt.date.fromisoformat(w0) + dt.timedelta(days=4)).isoformat()
    n = len({r[0] for r in oth['rows'] if w0 <= r[1] <= w4})
    tot = len(oth['names'])
    oth['note'] = (f'{w0} 주 식단표 자동 판독' + ('' if n >= tot else f' {n}곳, 나머지는 이전 주') + ' 기준, 주요 메뉴만')
    return oth


# ---------- 실행 ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--html')
    ap.add_argument('--image')
    ap.add_argument('--extract')
    ap.add_argument('--only')
    a = ap.parse_args()

    cfg = load(os.path.join(ROOT, 'scripts', 'menu_sources.json'), {})
    state = load(STATE, {'seen': {}})
    menu = load(os.path.join(ROOT, 'menu.json'), None)
    oth = load(os.path.join(ROOT, 'oth.json'), None)
    report = {'updated': [], 'needs_review': [], 'errors': [], 'skipped': []}
    os.makedirs(SRC_DIR, exist_ok=True)

    for r in cfg['restaurants']:
        if a.only and r['key'] != a.only:
            continue
        if not r.get('rc') and not a.html:
            report['skipped'].append(r['name'])
            continue
        proxy = None
        try:
            if a.html:
                html = open(a.html, encoding='utf-8').read()
            elif cfg.get('proxy'):
                # 서울 지역 중계 함수: {ok, img, codes}
                pj = json.loads(get(f"{cfg['proxy']}?rc={r['rc']}"))
                html = f'<img src="{pj.get("img") or ""}">'
                proxy = f"{cfg['proxy']}?rc={r['rc']}&img=1"
                if pj.get('codes'):
                    save(os.path.join(SRC_DIR, 'restaurants.json'), pj['codes'])
            else:
                html = get(cfg['page'].format(rc=r['rc']))
        except Exception as e:  # noqa: BLE001
            report['errors'].append(f"{r['name']}: 페이지 열기 실패 ({e})")
            continue
        codes = find_restaurant_codes(html)
        if codes:
            save(os.path.join(SRC_DIR, 'restaurants.json'), codes)
        imgs = find_images(html)
        if not imgs:
            report['errors'].append(f"{r['name']}: 식단표 이미지를 찾지 못함(페이지 구조가 바뀌었을 수 있음)")
            continue
        for url in imgs:
            seen = state['seen'].setdefault(r['key'], [])
            if url in seen and not a.image:
                continue
            try:
                img = open(a.image, 'rb').read() if a.image else get(proxy or url, binary=True, timeout=60)
            except Exception as e:  # noqa: BLE001
                report['errors'].append(f"{r['name']}: 이미지 내려받기 실패 ({e})")
                continue
            h = hashlib.sha1(img).hexdigest()[:10]
            ext = '.png' if img[:4] == b'\x89PNG' else '.jpg'
            fn = f"{today().isoformat()}_{r['key']}_{h}{ext}"
            with open(os.path.join(SRC_DIR, fn), 'wb') as f:
                f.write(img)
            if a.extract:
                ex, err = load(a.extract, None), None
            else:
                ex, err = extract(img, r['name'])
            if err:
                report['needs_review'].append(f"{r['name']}: {err} — 이미지 menu-src/{fn}")
                seen.append(url)
                continue
            save(os.path.join(SRC_DIR, fn.rsplit('.', 1)[0] + '.json'), ex)
            days, probs = validate(ex)
            if probs:
                report['needs_review'].append(f"{r['name']}: 판독 검사 불통과({'; '.join(probs)}) — 이미지 menu-src/{fn}")
                seen.append(url)
                continue
            if r['target'] == 'menu':
                menu = merge_menu(menu, days)
            else:
                oth = merge_oth(oth, r['key'], days)
            seen.append(url)
            report['updated'].append(f"{r['name']}: {min(days)}~{max(days)} {len(days)}일")
        state['seen'][r['key']] = state['seen'].get(r['key'], [])[-20:]

    if report['updated']:
        save(os.path.join(ROOT, 'menu.json'), menu, compact=True)
        save(os.path.join(ROOT, 'oth.json'), oth, compact=True)
    save(STATE, state)  # 새 이미지를 봤을 때만 내용이 바뀜(매번 커밋이 생기지 않게)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    gh = os.environ.get('GITHUB_OUTPUT')
    if gh:
        with open(gh, 'a', encoding='utf-8') as f:
            f.write(f"updated={'1' if report['updated'] else ''}\n")
            f.write(f"review={'1' if report['needs_review'] or report['errors'] else ''}\n")
    return 0


if __name__ == '__main__':
    sys.exit(main())
