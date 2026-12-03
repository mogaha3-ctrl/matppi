// 정부청사관리본부 구내식당 식단표 이미지를 찾아 주는 함수(서울 지역에서 실행).
// GET /api/gbmo?rc=1111        → {ok, img, page, codes, sites, at}
// GET /api/gbmo?gbd=CD001&rc=… → 다른 청사(서울·과천·대전 등) 식당 — sites 에 청사 코드 목록
// GET /api/gbmo?rc=1111&img=1  → 식단표 이미지 자체(같은 주소로 보여 주기 위해 중계)
// GET /api/gbmo?rc=1111&img=1&b64=1 → 이미지를 base64 JSON 으로(자동 판독 스크립트용)
const PAGE = (gbd, rc) => `https://gbmo.go.kr/chungsa/dv/dietView/selectDietCalendarView.do?mi=1277&gbd=${gbd}&rc=${rc}`;
const IMG_RE = /\/NAS\/jboss\/uploads\/chungsa\/di\/[A-Za-z0-9_.\-]+?\.(?:png|jpe?g)/i;
const UA = 'Mozilla/5.0 (matppi; +https://matppi.vercel.app)';

async function find(gbd, rc) {
  const r = await fetch(PAGE(gbd, rc), { headers: { 'User-Agent': UA, 'Accept-Language': 'ko-KR' }, signal: AbortSignal.timeout(12000) });
  if (!r.ok) throw new Error('page ' + r.status);
  const html = await r.text();
  const m = html.match(IMG_RE);
  const codes = {};
  for (const x of html.matchAll(/<option[^>]*value="(\d+)"[^>]*title="([^"]+)"[^>]*data-upper_code="([A-Z]{2}\d{3})"/g)) if (x[3] === gbd) codes[x[2].trim()] = x[1];
  const sites = {};
  for (const x of html.matchAll(/<option[^>]*value="(CD\d{3})"[^>]*title="([^"]+)"/g)) sites[x[2].trim()] = x[1];
  return { img: m ? 'https://gbmo.go.kr' + m[0] : null, codes, sites };
}

module.exports = async (req, res) => {
  const q = req.query || {};
  const gbd = /^CD\d{3}$/.test(String(q.gbd || '')) ? String(q.gbd) : 'CD002';   // 청사 코드(기본: 정부세종청사)
  const rc = String(q.rc || (gbd === 'CD002' ? '1111' : '')).replace(/\D/g, '').slice(0, 6);
  try {
    const f = await find(gbd, rc);
    if (req.query && req.query.img) {
      if (!f.img) { res.statusCode = 404; return res.end('no image'); }
      const ir = await fetch(f.img, { headers: { 'User-Agent': UA }, signal: AbortSignal.timeout(15000) });
      if (!ir.ok) { res.statusCode = 502; return res.end('image ' + ir.status); }
      const buf = Buffer.from(await ir.arrayBuffer());
      res.setHeader('Cache-Control', 'public, s-maxage=3600, stale-while-revalidate=86400');
      if (req.query.b64) {
        res.setHeader('Content-Type', 'application/json; charset=utf-8');
        return res.end(JSON.stringify({ ok: true, img: f.img, type: ir.headers.get('content-type'), b64: buf.toString('base64') }));
      }
      res.setHeader('Content-Type', ir.headers.get('content-type') || 'image/png');
      return res.end(buf);
    }
    res.setHeader('Cache-Control', 'public, s-maxage=1800, stale-while-revalidate=86400');
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.end(JSON.stringify({ ok: !!f.img, gbd, rc, img: f.img, page: PAGE(gbd, rc), codes: f.codes, sites: f.sites, at: new Date().toISOString() }));
  } catch (e) {
    res.statusCode = 502;
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.setHeader('Cache-Control', 'no-store');
    res.end(JSON.stringify({ ok: false, error: String(e && e.message || e), cause: String(e && e.cause && (e.cause.code || e.cause.message) || '') }));
  }
};
