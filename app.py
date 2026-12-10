"""SN Voice LR - bolkar Transport LR (Bilty) bharein.
Mic -> Whisper (Hindi) -> Claude (fields) -> editable form -> SQLite -> PDF."""
import io, json, re, sqlite3, difflib, datetime as dt
import pandas as pd
import re
import streamlit as st
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

st.set_page_config(page_title="SN Voice LR", page_icon="🚚", layout="centered")
try:
    S = dict(st.secrets)
except Exception:
    S = {}
COMPANY = S.get("COMPANY_NAME", "Your Transport Company")
ADDRESS = S.get("COMPANY_ADDRESS", "")
PREFIX = S.get("LR_PREFIX", "LR")
import os
PW_ROW = "__APP_PASSWORD__"   # Supabase mein password ka hash isi naam ki row mein (LR list mein nahi dikhti)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lr.db")

# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists parties(name text primary key)")
    c.execute("create table if not exists settings(k text primary key, v text)")
    c.execute("""create table if not exists lr(id integer primary key autoincrement,
        lr_no text, date text, consignor text, consignee text, frm text, to_ text,
        truck text, packages text, packing text, descr text, weight text, cweight text,
        ftype text, freight text, advance text, created text)""")
    have = [r[1] for r in c.execute("pragma table_info(lr)")]
    for col in ("rate", "stch", "gench", "value", "invoice", "items", "data", "updated"):
        if col not in have:
            c.execute(f"alter table lr add column {col} text")
    return c

def parties():
    with db() as c:
        return [r[0] for r in c.execute("select name from parties order by name")]

def cfg(key, default=""):
    """Pehle app ki Company Details (database), phir secrets.toml, phir default."""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] not in (None, "") else str(S.get(key, default))

# ---------- LR storage (laptop: SQLite file | online: Supabase, taaki restart par LR na mitein) ----------
def _sb():
    u, k = str(S.get("SUPABASE_URL", "")).strip().rstrip("/"), str(S.get("SUPABASE_KEY", "")).strip()
    if not (u and k):
        return None
    h = {"apikey": k, "Content-Type": "application/json"}
    if not k.startswith("sb_"):   # purani (JWT) keys ko Authorization bhi chahiye; naye sb_secret_/sb_publishable_ keys ko nahi
        h["Authorization"] = "Bearer " + k
    return u, h

def storage_mode():
    return "Supabase (online, surakshit)" if _sb() else "Is computer ki file (lr.db)"

def _chk(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")

def lr_pack(d):
    o = {k: d.get(k, "") for k in KEYS + ["cweight", "date", "ftype", "wunit", "cunit", "consignor_gst", "consignee_gst"]}
    o["sign"] = bool(d.get("sign", True)); o["items"] = d.get("items") or []
    if d.get("bill"):
        o["bill"] = d["bill"]
    return o

def _from_row(r):
    if r.get("data"):
        d = json.loads(r["data"])
    else:   # purane LR (jo naye format se pehle save hue)
        d = {k: r.get(k) or "" for k in KEYS + ["date", "ftype"]}
        d["frm"], d["to"] = r.get("frm") or "", r.get("to_") or ""
        d["items"] = json.loads(r["items"]) if r.get("items") else [{"packages": r.get("packages") or "", "packing": r.get("packing") or "", "descr": r.get("descr") or ""}]
        d["sign"] = True
    d.setdefault("wunit", "KG"); d.setdefault("cunit", "KG")
    for k in KEYS + ["date", "ftype"]:
        d.setdefault(k, "")
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["_updated"] = r.get("updated") or r.get("created") or ""
    return d

def lr_all():
    """Saare saved LR, sabse naya pehle."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + "/rest/v1/lr_store?select=lr_no,data,updated&order=updated.desc&limit=2000", headers=sb[1], timeout=20)
        _chk(r)
        return [_from_row({"data": x["data"], "updated": x.get("updated")}) for x in r.json() if not str(x.get("lr_no", "")).startswith("__")]
    with db() as c:
        c.row_factory = sqlite3.Row
        rows = [dict(x) for x in c.execute("select * from lr order by coalesce(updated, created) desc, id desc")]
    return [_from_row(x) for x in rows]

def _norm_no(no):
    return str(no or "").strip().upper()

def lr_exists(no):
    n = _norm_no(no)
    return bool(n) and any(_norm_no(x["lr_no"]) == n for x in lr_all())

@st.cache_data(ttl=60, show_spinner=False)
def lr_numbers():
    """Live duplicate warning ke liye saved LR numbers (1 min cache, save par turant refresh)."""
    try:
        return {_norm_no(x["lr_no"]) for x in lr_all()}
    except Exception:
        return set()

def lr_get(no):
    """Ek saved LR (ya None)."""
    n = _norm_no(no)
    try:
        return next((x for x in lr_all() if _norm_no(x["lr_no"]) == n), None)
    except Exception:
        return None

def lr_save(d):
    """Naya LR jodta hai ya wahi LR number ho to usi ko update karta hai."""
    if "bill" not in d:   # LR edit karne par uska bana hua bill na mite
        old = lr_get(d.get("lr_no"))
        if old and old.get("bill"):
            d = dict(d); d["bill"] = old["bill"]
    data = json.dumps(lr_pack(d), ensure_ascii=False)
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db() as c:
        for p in (d["consignor"], d["consignee"]):
            c.execute("insert or ignore into parties values(?)", (p,))
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/lr_store?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": d["lr_no"], "data": data, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        lr_numbers.clear()
        remember_gst(d)
        return
    cols = ["lr_no", "date", "consignor", "consignee", "frm", "to_", "truck", "packages", "packing", "descr",
            "weight", "cweight", "ftype", "freight", "advance", "value", "invoice"]
    vals = [wtxt(d, "weight") if c_ == "weight" else wtxt(d, "cweight") if c_ == "cweight" else d.get("to" if c_ == "to_" else c_, "") for c_ in cols]
    vals += [json.dumps(d.get("items") or [], ensure_ascii=False), data, now]
    with db() as c:
        row = c.execute("select id from lr where lr_no=?", (d["lr_no"],)).fetchone()
        if row:
            c.execute("update lr set " + ",".join(f"{x}=?" for x in cols + ["items", "data", "updated"]) + " where id=?", vals + [row[0]])
        else:
            c.execute(f"insert into lr({','.join(cols)},items,data,updated,created) values({','.join('?' * (len(cols) + 4))})", vals + [now])
    lr_numbers.clear()
    remember_gst(d)

def next_lr_no():
    pre = cfg("LR_PREFIX", "LR")
    try:
        nums = [int(m.group(1)) for x in lr_all() if x["lr_no"].startswith(pre) and (m := re.search(r"(\d+)$", x["lr_no"]))]
    except Exception:
        nums = []
    return f"{pre}{max(nums + [1000]) + 1}"

def match_party(name):
    if not name:
        return name
    p = parties()
    low = {x.lower(): x for x in p}
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.75)
    return low[m[0]] if m else name

# ---------- voice + AI ----------
# Model band ho jaaye (404) to agle model par apne aap chala jaata hai
GEM_MODELS = [m for m in [S.get("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-flash-latest"] if m]

@st.cache_resource
def _gem():
    # client ko cache mein sambhal ke rakhte hain, warna request ke beech band ho jaata hai
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def _gen(**kw):
    last = None
    for m in GEM_MODELS:
        try:
            return _gem().models.generate_content(model=m, **kw)
        except Exception as e:
            last = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            raise
    raise last

def transcribe(audio_bytes, mime="audio/wav", name="voice.wav"):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=[
            "Transcribe this Hindi/Hinglish/Marathi transport LR dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=(name, audio_bytes), language="hi",
        prompt="Transport LR bilty: from, to, consignor, consignee, packages, wooden box, "
               "weight kg, freight, TBB, To Pay, Paid, truck number, advance")
    return r.text

PROMPT = """Extract transport LR (consignment note) fields from the spoken text (Hindi/Hinglish/Marathi/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no, date (YYYY-MM-DD or ""), consignor, consignee, frm, to, truck (uppercase, no spaces, e.g. MH31AB1234),
items (LIST, one entry per different goods/item mentioned; each entry is an object with: packages (number), packing (e.g. wooden box, bori, drum), descr (goods name); example: "2 wooden box copper rod aur 5 bori chawal" gives two entries), weight (actual weight, number exactly as said, do NOT convert), wunit (unit of actual weight: "KG", "MT" (ton/tonne/metric ton) or "Fixed" if the weight is said to be fixed; "" if not said), cweight (charged weight, number exactly as said), cunit (unit of charged weight: "KG", "MT" or "Fixed"; "" if not said),
ftype (one of TBB, To Pay, Paid, or ""), freight (rupees number), advance (rupees number), value (declared value of goods as said, text, e.g. "As per challan" or an amount), invoice (INVOICE NUMBER(S) / bill number as text, exactly as said, e.g. INV-2456; several invoices separated by comma).
Charged weight is not needed: put the weight in weight and leave cweight empty. If a weight has no unit said, leave its unit "". Write names in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=PROMPT + text,
            config=types.GenerateContentConfig(response_mime_type="application/json"))
        raw = r.text
    else:
        import anthropic
        cl = anthropic.Anthropic(api_key=S["ANTHROPIC_API_KEY"])
        m = cl.messages.create(model=S.get("CLAUDE_MODEL", "claude-haiku-5-5"), max_tokens=500,
                               messages=[{"role": "user", "content": PROMPT + text}])
        raw = m.content[0].text
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    return json.loads(raw)

# ---------- Party GST (ek baar daala to yaad rehta hai) ----------
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

def _pkey(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().upper()

def gst_master():
    """{PARTY NAAM: GSTIN} - bill wali party list se."""
    try:
        return {k: v.get("gstin", "") for k, v in bill_parties().items() if v.get("gstin")}
    except Exception:
        return {}

def remember_gst(d):
    """LR save hone par Consignor/Consignee ka GSTIN party list mein yaad rakho (address/GST type wahi rehte hain)."""
    try:
        p = bill_parties(); changed = False
        for who in ("consignor", "consignee"):
            nm, g = str(d.get(who, "") or "").strip(), str(d.get(who + "_gst", "") or "").strip().upper()
            if not nm or not g:
                continue
            rec = p.get(_pkey(nm), {"name": nm, "addr": "", "tax": "NONE"})
            if rec.get("gstin") != g:
                rec["gstin"] = g
                code = state_of(g)[0]
                if code in GST_STATES:
                    rec["state"] = code
                p[_pkey(nm)] = rec; changed = True
        if changed:
            kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False))
    except Exception:
        pass   # GST yaad na rahe to bhi LR save ho jaana chahiye

def _party_gst_cb(who):
    """Consignor/Consignee ka naam badla to uska saved GSTIN bhar do (na mile to khaali)."""
    ss = st.session_state
    k = "f_cnor_gst" if who == "consignor" else "f_cnee_gst"
    gm = gst_master()
    g = gm.get(_pkey(ss.get("f_" + who)), "")
    cur = str(ss.get(k, "")).strip().upper()
    if g:
        ss[k] = g
    elif cur and cur in set(gm.values()):   # pichhli (doosri) party ka GSTIN tha - hatao; haath se daala naya GSTIN rehne do
        ss[k] = ""

def _gst_upper_cb(k):
    st.session_state[k] = re.sub(r"\s+", "", str(st.session_state.get(k, ""))).upper()

# ---------- form state ----------
MAXI = 8   # ek LR mein max item lines
KEYS = ["lr_no", "consignor", "consignee", "frm", "to", "truck",
        "weight", "freight", "advance", "value", "invoice"]
def init():
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("n_items", 1)
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state.setdefault(f"f_{p}_{i}", "")
    st.session_state.setdefault("f_ftype", "TBB")
    st.session_state.setdefault("f_date", dt.date.today())
    st.session_state.setdefault("f_cnor_gst", ""); st.session_state.setdefault("f_cnee_gst", "")
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()

LABEL = {"lr_no": "LR No.", "consignor": "Consignor", "consignee": "Consignee", "frm": "From", "to": "To",
         "truck": "Truck No.",
         "weight": "Weight Actual", "cweight": "Weight Charged", "freight": "Freight Rs.", "advance": "Advance",
         "value": "Value", "invoice": "Invoice No."}

def apply(d):
    """Sirf wahi fields bharta hai jo bole gaye; baaki jaise hain waise rehte hain."""
    filled = []
    for k in KEYS:
        v = str(d.get(k, "") or "").strip()
        if k in ("consignor", "consignee"):
            v = match_party(v)
        if v:
            st.session_state["f_" + k] = v
            filled.append(LABEL[k])
    items = d.get("items")
    if not isinstance(items, list):
        items = []
    if not items and any(d.get(x) for x in ("packages", "packing", "descr")):
        items = [{"packages": d.get("packages", ""), "packing": d.get("packing", ""), "descr": d.get("descr", "")}]
    items = [it for it in items if isinstance(it, dict) and any(str(it.get(x, "") or "").strip() for x in ("packages", "packing", "descr"))][:MAXI]
    if items:
        st.session_state["n_items"] = len(items)
        for i in range(MAXI):
            it = items[i] if i < len(items) else {}
            st.session_state[f"f_ipk_{i}"] = str(it.get("packages", "") or "").strip()
            st.session_state[f"f_ipack_{i}"] = str(it.get("packing", "") or "").strip()
            st.session_state[f"f_idesc_{i}"] = str(it.get("descr", "") or "").strip()
        filled.append(f"Items ({len(items)})")
    w = str(d.get("weight", "") or "").strip() or str(d.get("cweight", "") or "").strip()
    u = str(d.get("wunit", "") or "").strip() or str(d.get("cunit", "") or "").strip()
    if w or u:
        st.session_state["f_weight"] = parse_wt(f"{w} {u}")[0]
        if "Weight Actual" not in filled:
            filled.append("Weight Actual")
    if d.get("ftype") in ("TBB", "To Pay", "Paid"):
        st.session_state["f_ftype"] = d["ftype"]
        filled.append("Freight type")
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass
    for who in ("consignor", "consignee"):
        if str(d.get(who, "") or "").strip():
            _party_gst_cb(who)
    return filled

def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

def get_items(ss):
    out = []
    for i in range(int(ss.get("n_items", 1))):
        it = {"packages": str(ss.get(f"f_ipk_{i}", "")).strip(), "packing": str(ss.get(f"f_ipack_{i}", "")).strip(),
              "descr": str(ss.get(f"f_idesc_{i}", "")).strip()}
        if any(it.values()):
            out.append(it)
    return out

def parse_wt(text):
    """Actual Wt box ka text ('2 MT', '500 kg', '2.5 ton', 'Fixed', '5 MT fixed') ->
    (chhapne wala text, unit 'KG'/'MT'/'Fixed'). Unit na likha ho to KG."""
    t = str(text or "").strip()
    if not t:
        return "", "KG"
    low = t.lower()
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    n = m.group(0).replace(",", "") if m else ""
    fixed = "fix" in low
    low = re.sub(r"fix(ed)?", " ", low)   # '3mtfixed' jaisa likha ho to bhi MT pakde
    # number se chipka unit bhi chalega: 3MT, 3mt, 2.5ton, 500kg
    if re.search(r"(?<![a-z])(mt|m\.\s*t\.?|tons?|tonnes?|tn)(?![a-z])|टन", low):
        base = "MT"
    elif re.search(r"(kg|kgs|kilo|किलो)", low):
        base = "KG"
    else:
        base = "KG" if n else ""
    if fixed:
        return (f"{n} {base} FIXED".replace("  ", " ") if n else "FIXED"), "Fixed"
    return (f"{n} {base}" if n else t), (base or "KG")

def wtxt(d, which="weight"):
    """Chhapa jaane wala text. Actual: '2 MT', '500 KG', 'Fixed'. Charged: sirf unit - 'MT', 'KG' ya 'FIXED'."""
    wunit = d.get("wunit") or "KG"
    v = str(d.get("weight", "") or "").strip()
    if which == "weight":
        if wunit == "Fixed" and not v:
            return "FIXED"
        if v and not re.search(r"[A-Za-z\u0900-\u097F]", v):   # purane LR: sirf number + alag unit
            return f"{v} {wunit}"
        return v
    unit = d.get("cunit") or wunit
    if not v and unit != "Fixed":
        return ""
    return {"Fixed": "FIXED"}.get(unit, unit)

def items_summary(items):
    """DB / list / WhatsApp ke liye chhota saar."""
    pk = [it["packages"] for it in items if it["packages"]]
    try:
        total = f"{sum(float(x) for x in pk):g}" if pk else ""
    except ValueError:
        total = " + ".join(pk)
    packing = ", ".join(dict.fromkeys(it["packing"] for it in items if it["packing"]))
    descr = "; ".join(it["descr"] for it in items if it["descr"])
    return total, packing, descr

# ---------- QR code ----------
def lr_qr_text(d):
    """QR mein LR ki zaroori details (scan karne par text dikhta hai)."""
    try:
        dd = dt.date.fromisoformat(d["date"]).strftime("%d-%m-%Y")
    except ValueError:
        dd = d["date"]
    goods = "; ".join(" ".join(x for x in (it["packages"], it["packing"], it["descr"]) if x) for it in (d.get("items") or []))
    rows = [("LR No", d["lr_no"]), ("Date", dd), ("From", d["frm"]), ("To", d["to"]), ("Consignor", d["consignor"]),
            ("Consignee", d["consignee"]), ("Truck", d["truck"]), ("Goods", goods[:70]),
            ("Wt", wtxt(d)), ("Freight", (d["ftype"] + " " + d["freight"]).strip()),
            ("Inv", d.get("invoice", "")[:40])]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

import re, base64, hmac, hashlib, zlib

_F = ["lr_no", "date", "frm", "to", "consignor", "consignee", "truck", "weight", "cweight", "ftype",
      "freight", "advance", "rate", "stch", "gench", "value", "invoice"]

def _qr_secret():
    return str(S.get("QR_SECRET") or "sn-voice-lr").encode()

def _clean(x):
    return str(x or "").replace("\x1f", " ").replace("\x1e", " ").replace("\x1d", " ")

def lr_token(d, descr_max=None):
    """LR ki saari details ek chhote, signed token mein (database ke bina link se LR wapas ban jaata hai)."""
    items = d.get("items") or []
    rows = []
    for it in items:
        ds = _clean(it["descr"])
        rows.append("\x1f".join([_clean(it["packages"]), _clean(it["packing"]), ds[:descr_max] if descr_max else ds]))
    head = "\x1f".join(_clean(d.get(k, "")) for k in _F) + "\x1f" + ("1" if d.get("sign", True) else "0") + "\x1f" + _clean(d.get("wunit") or "KG") + "\x1f" + _clean(d.get("cunit") or "KG")
    head += "\x1f" + _clean(d.get("consignor_gst", "")) + "\x1f" + _clean(d.get("consignee_gst", ""))   # purane QR mein ye nahi the - koi dikkat nahi
    raw = (head + "\x1d" + "\x1e".join(rows)).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def lr_from_token(tok):
    b = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = b[:6], b[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    do = zlib.decompressobj(-15)
    raw = do.decompress(comp, 20000).decode("utf-8")
    head, _, rest = raw.partition("\x1d")
    p = head.split("\x1f")
    d = {k: p[i] if i < len(p) else "" for i, k in enumerate(_F)}
    d["sign"] = (p[len(_F)] != "0") if len(p) > len(_F) else True
    d["wunit"] = p[len(_F) + 1] if len(p) > len(_F) + 1 and p[len(_F) + 1] else "KG"
    d["cunit"] = p[len(_F) + 2] if len(p) > len(_F) + 2 and p[len(_F) + 2] else "KG"
    d["consignor_gst"] = p[len(_F) + 3] if len(p) > len(_F) + 3 else ""
    d["consignee_gst"] = p[len(_F) + 4] if len(p) > len(_F) + 4 else ""
    items = []
    for r in rest.split("\x1e") if rest else []:
        q = (r.split("\x1f") + ["", "", ""])[:3]
        items.append({"packages": q[0], "packing": q[1], "descr": q[2]})
    d["items"] = items
    d["packages"], d["packing"], d["descr"] = items_summary(items)
    return d

def lr_qr_payload(d):
    """APP_URL ho to QR mein LR kholne ka link, warna LR ki details ka text."""
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if base:
        if not base.startswith("http"):
            base = "https://" + base
        url = base + "/?lr=" + lr_token(d)
        if len(url) > 520:
            url = base + "/?lr=" + lr_token(d, descr_max=40)
        return url
    return lr_qr_text(d)

def pdf_name(d):
    """PDF ki file ka naam = Consignor + LR number + date (search karna aasaan)."""
    import unicodedata
    def clean(x, n):
        t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(x or ""))
        return re.sub(r"\s+", " ", t).strip(" .")[:n]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (clean(d.get("consignor"), 50), clean(d.get("lr_no"), 20), ds) if x) + ".pdf"

def print_button(pdf_bytes, label="🖨️ Print", key="p"):
    """Button dabate hi browser ka Print dialog khulta hai (PDF chhupi frame mein load hoti hai).
    Mobile par PDF naye tab mein khulti hai, wahan se Share > Print karein."""
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(f"""
<style>
 body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
 button{{width:100%;height:40px;border-radius:8px;border:1px solid rgba(49,51,63,.25);background:#fff;
   font-size:15px;cursor:pointer;color:#31333F}}
 button:hover{{border-color:#ff4b4b;color:#ff4b4b}}
</style>
<button id="b">{label}</button>
<script>
const b64 = "{b64}";
function blobUrl(){{
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([arr], {{type: "application/pdf"}}));
}}
document.getElementById("b").onclick = function(){{
  const url = blobUrl();
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ window.open(url, "_blank"); return; }}
  let f = document.getElementById("pf");
  if (f) f.remove();
  f = document.createElement("iframe");
  f.id = "pf"; f.style.position = "fixed"; f.style.width = "1px"; f.style.height = "1px";
  f.style.border = "0"; f.style.opacity = "0"; f.src = url;
  f.onload = function(){{
    setTimeout(function(){{
      try {{ f.contentWindow.focus(); f.contentWindow.print(); }}
      catch (e) {{ window.open(url, "_blank"); }}
    }}, 300);
  }};
  document.body.appendChild(f);
}};
</script>""", height=44)

def pdf_to_png(pdf_bytes):
    try:
        try:
            import pymupdf as fz
        except ImportError:
            import fitz as fz
        doc = fz.open(stream=pdf_bytes, filetype="pdf")
        return doc[0].get_pixmap(dpi=140).tobytes("png")
    except Exception:
        return None

def _qr(text):
    """QR banata hai reportlab ke apne encoder se (koi extra library nahi chahiye)."""
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.L)
    q.addData(text)
    q.make()
    return q

def qr_matrix(text):
    q = _qr(text)
    n = q.getModuleCount()
    return [[bool(q.isDark(r, c)) for c in range(n)] for r in range(n)]

def qr_png(text, box=12, border=4):
    from PIL import Image
    m = qr_matrix(text)
    n = len(m)
    im = Image.new("1", ((n + 2 * border) * box,) * 2, 1)
    px = im.load()
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                for y in range((r + border) * box, (r + border + 1) * box):
                    for x in range((c + border) * box, (c + border + 1) * box):
                        px[x, y] = 0
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return buf.getvalue()

# ---------- PDF (white LR, original format) ----------
# Code string mein hai taaki Streamlit ka 'magic' har draw call ka None screen par na chhape.
_PDF_SRC = r'''
from reportlab.lib.utils import simpleSplit, ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
GSTIN = S.get("GSTIN", "")
MOBILES = [m.strip() for m in str(S.get("MOBILES", "")).split(",") if m.strip()]
EMAIL = S.get("EMAIL", "")
TAGLINE = S.get("TAGLINE", "FLEET OWNER, TRANSPORT CONTRACTORS & COMMISSION AGENT")
JURIS = S.get("JURISDICTION", "")
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")
SIGN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "signature.png")
K = 0.726
PW, PH = 1159 * K, 1020 * K
PINK = (0.97, 0.78, 0.95); RED = (1.0, 0.42, 0.0); INK = (0, 0, 0)   # RED = company naam ka rang (orange)

def make_pdf(d):
    COMPANY = cfg("COMPANY_NAME", "Your Transport Company")
    ADDRESS = cfg("COMPANY_ADDRESS")
    GSTIN = cfg("GSTIN")
    MOBILES = [m.strip() for m in cfg("MOBILES").split(",") if m.strip()]
    EMAIL = cfg("EMAIL")
    TAGLINE = cfg("TAGLINE", "FLEET OWNER, TRANSPORT CONTRACTORS & COMMISSION AGENT")
    JURIS = cfg("JURISDICTION")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(PW, PH))
    X = lambda x: x * K
    Y = lambda y: PH - y * K
    def T(x, y, s, sz=8, f="Helvetica", rgb=(0, 0, 0), al="l", maxw=None):
        s = str(s or "")
        if not s:
            return
        while maxw and stringWidth(s, f, sz) > maxw * K and sz > 4:
            sz -= 0.5
        c.setFillColorRGB(*rgb); c.setFont(f, sz)
        {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[al](X(x), Y(y), s)
    def L(x1, y1, x2, y2, w=0.8, dash=None):
        c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(w); c.setDash(*(dash or [])) if dash else c.setDash()
        c.line(X(x1), Y(y1), X(x2), Y(y2)); c.setDash()
    def R(x1, y1, x2, y2, w=0.8):
        c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(w)
        c.rect(X(x1), Y(y2), (x2 - x1) * K, (y2 - y1) * K, stroke=1, fill=0)
    def para(x, y, text, sz, width, step):
        for ln in simpleSplit(text, "Helvetica", sz, width * K):
            T(x, y, ln, sz); y += step

    c.setFillColorRGB(1, 1, 1); c.rect(0, 0, PW, PH, fill=1, stroke=0)   # safed LR
    # header
    T(16, 82, "GSTIN -: " + GSTIN, 13.5, "Helvetica-Bold")
    T(570, 80, f"All Subject to {JURIS} Jurisdiction", 8, "Helvetica-Bold", al="c")
    L(455, 84, 685, 84, 0.6)
    for i, m in enumerate(MOBILES[:3]):
        T(1100, 70 + i * 23, ("Mob.: " if i == 0 else "") + m, 14, "Helvetica-Bold", (0, 0, 0), "r")
    if os.path.exists(LOGO):
        c.drawImage(ImageReader(LOGO), X(14), Y(223), 140 * K, 134 * K, preserveAspectRatio=True, anchor="c", mask="auto")
    T(570, 133, COMPANY, 40, "Helvetica-Bold", RED, "c", maxw=700)
    T(570, 177, TAGLINE, 11, "Helvetica-Bold", al="c", maxw=760)
    T(570, 200, ADDRESS, 10, "Helvetica-Bold", al="c", maxw=760)
    if EMAIL:
        T(570, 218, "E-Mail:-" + EMAIL, 10, "Helvetica-Bold", al="c")
    L(0, 226, 1105, 226, 1.2)
    # caution / insurance / notice
    T(190, 250, "CAUTION", 9, "Helvetica-Bold", al="c")
    para(10, 268, "This Consignment Will not be detained diverted re-routed re- booked without Consignee Bank's written Permssion. will be delivered at the destination", 6.5, 375, 10)
    T(575, 246, "AT OWNER'S RISK", 9, "Helvetica-Bold", al="c")
    R(396, 255, 752, 418)
    T(575, 277, "INSURANCE", 9.5, "Helvetica-Bold", al="c")
    for y, t in [(298, "The Customer has stated that"), (320, "He has not Insured the Consignment      OR"),
                 (342, "He has insured the Consignment"), (364, "Company ............................................................"),
                 (386, "Policy No. ......................................  Date ................"), (408, "Risk .......................................................................")]:
        T(404, y, t, 8)
    R(758, 265, 1105, 413)
    T(932, 288, "NOTICE", 9, "Helvetica-Bold", al="c")
    para(764, 302, "The Consignment Covered by this set of special Lorry Receipt from Shall be Stored at the Destination Under the Control of the Transport Operator and shall be delivered to or to the order of the Consignee Bank whole name is mentioned in the Lorry Receipt. It will under no circumstance be delivered to any one without the written authority from the Consignee Bank or its orderendorsed on the consignee copy or on a seperate latter of authority", 6, 336, 11)
    # consignment note box
    R(8, 310, 387, 425); L(8, 358, 387, 358)
    T(200, 342, "CONSIGNMENT NOTE", 10.5, al="c")
    T(22, 398, "No.", 9); T(52, 398, d["lr_no"], 12, "Helvetica-Bold", INK, maxw=135)
    T(200, 398, "DATE :", 9)
    try:
        dd = dt.date.fromisoformat(d["date"]).strftime("%d-%m-%Y")
    except ValueError:
        dd = d["date"]
    T(255, 398, dd, 12, "Helvetica-Bold", INK)
    # consignor / consignee
    T(8, 468, "Consignor", 9.5); T(8, 531, "Consignee", 9.5)
    for y in (469, 497, 534):
        L(118, y, 755, y, 0.5, [1, 2])
    for y_, who in ((462, "consignor"), (528, "consignee")):   # naam, aur GSTIN usi line par daayein
        g_ = str(d.get(who + "_gst", "") or "").strip().upper()
        T(125, y_, d[who], 13, "Helvetica-Bold", INK, maxw=420 if g_ else 620)
        if g_:
            T(752, y_, "GSTIN: " + g_, 11, "Helvetica-Bold", INK, "r", maxw=190)
    # truck / from / to
    for y1, y2, lab, val in [(415, 460, "Truck No. :", d["truck"]), (460, 505, "From", d["frm"]), (505, 543, "To :", d["to"])]:
        R(765, y1, 1108, y2)
        T(775, y2 - 17, lab, 9.5, "Helvetica-Bold")
        T(865, y2 - 17, val, 13, "Helvetica-Bold", INK, maxw=235)
    # table
    R(3, 557, 1122, 880)
    for x in (98, 200, 625, 812):
        L(x, 557, x, 880)
    L(718, 585, 718, 828); L(625, 828, 812, 828); L(938, 557, 938, 880); L(1083, 557, 1083, 880)
    L(3, 636, 812, 636); L(625, 585, 1122, 585)
    T(50, 612, "Packages", 8.5, "Helvetica-Bold", al="c"); T(149, 604, "Method", 8.5, "Helvetica-Bold", al="c"); T(149, 620, "of Packing", 8.5, "Helvetica-Bold", al="c")
    T(412, 598, "DESCRIPTION (said to contain)", 9.5, "Helvetica-Bold", al="c")
    T(718, 574, "WEIGHT", 9, "Helvetica-Bold", al="c"); T(671, 607, "Actual", 8.5, al="c"); T(765, 607, "Charged", 8.5, al="c")
    T(1010, 577, "Rs.", 10, "Helvetica-Bold", al="c"); T(1102, 577, "Ps.", 10, "Helvetica-Bold", al="c")
    freight, adv = num(d["freight"]), num(d["advance"])
    total = freight
    rows = [(585, 666, "Freight", d["freight"]), (666, 747, "Advance", d["advance"]),
            (747, 828, "Balance", f"{total - adv:g}" if (total or adv) else ""), (828, 880, "Total", f"{total:g}" if total else "")]
    for y1, y2, lab, val in rows:
        L(812, y2, 1122, y2) if y2 < 880 else None
        T(820, (y1 + y2) / 2 + 5, lab, 10)
        T(1074, (y1 + y2) / 2 + 6, val, 12, "Helvetica-Bold", INK, "r", maxw=130)
    # body values (multiple items)
    items = d.get("items")
    if items is None:
        items = [{"packages": d.get("packages", ""), "packing": d.get("packing", ""), "descr": d.get("descr", "")}]
    n = max(len(items), 1)
    step = min(34, 190 / n)
    y = 668
    for it in items:
        lines = [it["descr"]]
        if n <= 4:
            lines = simpleSplit(it["descr"], "Helvetica-Bold", 13, 405 * K)[:2] or [""]
        T(50, y, it["packages"], 13, "Helvetica-Bold", INK, "c", maxw=85)
        T(104, y, it["packing"], 11.5, "Helvetica-Bold", INK, maxw=90)
        for k, ln in enumerate(lines):
            T(212, y + k * 19, ln, 13 if n <= 6 else 11.5, "Helvetica-Bold", INK, maxw=405)
        y += max(step, 19 * len(lines) + 8)
    T(671, 668, wtxt(d, "weight"), 12, "Helvetica-Bold", INK, "c", maxw=86)
    T(765, 668, wtxt(d, "cweight"), 12, "Helvetica-Bold", INK, "c", maxw=86)
    T(718, 866, d["ftype"], 25, "Helvetica-Bold", INK, "c", maxw=170)   # TBB / To Pay / Paid: Weight ke dono column ke beech, sabse niche
    # footer
    # Invoice aur Value: label ke saamne chhota box, dono upar-neeche
    T(5, 914, "Invoice", 9.5); R(62, 892, 330, 926)
    T(70, 914, d.get("invoice", ""), 12, "Helvetica-Bold", INK, maxw=252)
    T(5, 958, "Value", 9.5); R(62, 936, 330, 970)
    T(70, 958, d["value"], 12, "Helvetica-Bold", INK, maxw=252)
    try:    # QR code (LR details)
        mat = qr_matrix(lr_qr_payload(d)); nq = len(mat); qs = 108.0; cq = qs / nq; qx, qy = 465, 893
        c.setFillColorRGB(0, 0, 0)
        for r_, row_ in enumerate(mat):
            for k_, v_ in enumerate(row_):
                if v_:
                    c.rect(X(qx + k_ * cq), Y(qy + (r_ + 1) * cq), cq * K + 0.15, cq * K + 0.15, stroke=0, fill=1)
        T(qx + qs / 2, 1016, "Scan to open LR", 7.5, "Helvetica-Bold", (0, 0, 0), "c")
    except Exception:
        pass
    T(640, 968, "Signature of Booking Official ...............................................", 9.5)
    if d.get("sign", True) and os.path.exists(SIGN):
        c.drawImage(ImageReader(SIGN), X(805), Y(964), 205 * K, 76 * K, preserveAspectRatio=True, anchor="c", mask="auto")
    T(5, 1000, "Goods accepted for carriage on the terms and conditions printed overleaf .", 8.5)
    c.save()
    return buf.getvalue()
'''
exec(compile(_PDF_SRC, 'pdf_code', 'exec'), globals())

def prep_png(data, ink=None, max_w=700):
    """Logo/signature ki photo ko transparent PNG banata hai (light ya kaale background se)."""
    from PIL import Image, ImageFilter, ImageDraw
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > 1100:
        im = im.resize((1100, int(im.height * 1100 / im.width)), Image.LANCZOS)
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
        out = im.convert("RGBA")
    else:
        g = im.convert("L")
        mean = g.resize((1, 1), Image.BOX).getpixel((0, 0))
        if mean > 100:      # halka background (safed/copy ka kaagaz), gehri lakeer
            import numpy as np
            a = np.asarray(im.convert("RGB")).astype(np.float32)
            gg = a.mean(axis=2)
            gi = Image.fromarray(gg.astype(np.uint8))
            bg = np.asarray(gi.filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)
            al = np.clip((np.clip(bg - gg, 0, 255) - 38) / 45.0, 0, 1)
            al = al ** 0.7                               # halki lakeer thodi gehri
            strong = al > 0.8
            if ink:
                col = tuple(ink)                         # signature: tay kiya hua ink rang
            else:                                        # logo: photo ka apna rang (aam taur par kaala)
                col = tuple(int(x) for x in (np.median(a[strong], axis=0) if strong.sum() > 50 else (0, 0, 0)))
            out = Image.new("RGBA", im.size, col + (0,))
            out.putalpha(Image.fromarray((al * 255).astype(np.uint8)))
        else:               # kaala background, patli outline wali lakeer
            mask = g.point(lambda v: 255 if v > 8 else 0).filter(ImageFilter.MaxFilter(3))
            fl = mask.copy()
            ImageDraw.floodfill(fl, (0, 0), 128)
            filled = fl.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(3))
            alpha = filled.filter(ImageFilter.GaussianBlur(1.2))
            out = Image.new("RGBA", im.size, tuple(ink or (10, 25, 140)) + (0,))
            out.putalpha(alpha)
    box = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        m = 6
        out = out.crop((max(0, box[0] - m), max(0, box[1] - m), min(out.width, box[2] + m), min(out.height, box[3] + m)))
    if out.width > max_w:
        out = out.resize((max_w, int(out.height * max_w / out.width)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()

# ---------- WhatsApp par PDF bhejna (Meta WhatsApp Cloud API) ----------
def wa_ready():
    return bool(S.get("WA_TOKEN") and S.get("WA_PHONE_ID"))

def wa_number(raw):
    n = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return "91" + n if len(n) == 10 else n

def send_wa(pdf_bytes, fname, to, caption, summary):
    """PDF ko WhatsApp par bhejta hai. WA_TEMPLATE ho to approved template (kabhi bhi chalta hai),
    warna seedha document (sirf tab jab samne wale ne pichhle 24 ghante mein business number ko message kiya ho)."""
    import requests
    ver = S.get("WA_API_VERSION", "v25.0")
    base = f"https://graph.facebook.com/{ver}/{S['WA_PHONE_ID']}"
    head = {"Authorization": "Bearer " + str(S["WA_TOKEN"])}
    r = requests.post(base + "/media", headers=head, timeout=60,
                      data={"messaging_product": "whatsapp", "type": "application/pdf"},
                      files={"file": (fname, pdf_bytes, "application/pdf")})
    if r.status_code >= 300:
        raise RuntimeError("PDF upload fail: " + r.text[:300])
    media_id = r.json()["id"]
    to = wa_number(to)
    if S.get("WA_TEMPLATE"):
        msg = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": S["WA_TEMPLATE"], "language": {"code": S.get("WA_LANG", "en")},
                            "components": [
                                {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": fname}}]},
                                {"type": "body", "parameters": [{"type": "text", "text": summary}]}]}}
    else:
        msg = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "document",
               "document": {"id": media_id, "filename": fname, "caption": caption}}
    r = requests.post(base + "/messages", headers=head, json=msg, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(r.text[:400])
    return r.json()

def wa_after_download(pdf_bytes, fname, to, caption, summary):
    try:
        send_wa(pdf_bytes, fname, to, caption, summary)
        st.session_state["msg2"] = ("success", f"PDF WhatsApp par {wa_number(to)} ko bhej diya gaya.")
    except Exception as e:
        st.session_state["msg2"] = ("error", f"WhatsApp par nahi gaya: {e}")

MIME = {"wav": "audio/wav", "mp3": "audio/mp3", "m4a": "audio/aac", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "oga": "audio/ogg", "flac": "audio/flac"}

def do_fill():
    ss = st.session_state
    text = ss.get("spoken", "").strip()
    g = ss.get("audio_gen", 0)
    up, mic = ss.get(f"upl_{g}"), ss.get(f"mic_{g}")
    src = up or mic
    try:
        if not (S.get("GEMINI_API_KEY") or S.get("ANTHROPIC_API_KEY")):
            ss["msg"] = ("error", "API key nahi mili. .streamlit/secrets.toml mein GEMINI_API_KEY daalein, phir app dobara chalayein. Tab tak form haath se bhar sakte hain.")
            return
        if src is not None:
            data = src.getvalue()
            h = hash(data)
            if ss.get("last_audio") != h or not text:
                ext = (src.name.rsplit(".", 1)[-1].lower() if up else "wav")
                mime = MIME.get(ext, "audio/wav")
                fname = "voice." + ("ogg" if ext in ("opus", "oga") else ext)
                ss["spoken"] = text = transcribe(data, mime, fname)
                ss["last_audio"] = h
        if not text:
            ss["msg"] = ("warning", "Pehle bolein, audio file upload karein ya likhein.")
            return
        filled = apply(extract(text))
        empty = [LABEL[k] for k in KEYS if not ss["f_" + k] and k != "lr_no"]
        if not get_items(ss):
            empty.insert(0, "Items")
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")

def add_item():
    if st.session_state["n_items"] < MAXI:
        st.session_state["n_items"] += 1

def del_item():
    n = st.session_state["n_items"]
    if n > 1:
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{n - 1}"] = ""
        st.session_state["n_items"] = n - 1

def save_current(d, auto=False):
    """LR ko save/update karta hai. auto=True: PDF download par apne aap."""
    ss = st.session_state
    no = str(d.get("lr_no", "")).strip()
    if not no or not d["consignor"] or not d["consignee"]:
        ss["msg2"] = ("warning" if auto else "error", "LR No, Consignor aur Consignee zaroori hain" + (" - isliye LR save nahi hua." if auto else "."))
        return False
    try:
        if lr_exists(no) and ss.get("edit_lr") != no:
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai, naya save nahi hua. LR number badlein, ya 'Saved LR' se use edit karein.")
            return False
        was = ss.get("edit_lr") == no
        lr_save(d)
        ss["edit_lr"] = no
        ss["msg2"] = ("success", f"LR {no} " + ("update ho gaya." if was else "save ho gaya."))
        return True
    except Exception as e:
        ss["msg2"] = ("error", f"LR save nahi hua: {e}")
        return False

def dl_cb(d, *wa):
    save_current(d, auto=True)
    if wa:
        wa_after_download(*wa)

def edit_lr_cb(d):
    ss = st.session_state
    for k in KEYS:
        ss["f_" + k] = str(d.get(k, "") or "")
    items = d.get("items") or []
    ss["n_items"] = max(1, min(len(items), MAXI))
    for i in range(MAXI):
        it = items[i] if i < len(items) else {}
        ss[f"f_ipk_{i}"] = str(it.get("packages", "") or "")
        ss[f"f_ipack_{i}"] = str(it.get("packing", "") or "")
        ss[f"f_idesc_{i}"] = str(it.get("descr", "") or "")
    ss["f_ftype"] = d.get("ftype") if d.get("ftype") in ("TBB", "To Pay", "Paid") else "TBB"
    ss["f_weight"] = wtxt(d, "weight")
    ss["f_sign"] = bool(d.get("sign", True))
    gm = gst_master()
    ss["f_cnor_gst"] = d.get("consignor_gst") or gm.get(_pkey(d.get("consignor")), "")
    ss["f_cnee_gst"] = d.get("consignee_gst") or gm.get(_pkey(d.get("consignee")), "")
    try:
        ss["f_date"] = dt.date.fromisoformat(str(d.get("date")))
    except ValueError:
        ss["f_date"] = dt.date.today()
    ss["edit_lr"] = d["lr_no"]
    ss["page"] = "Naya LR"

def reset_form():
    st.session_state["edit_lr"] = None
    st.session_state["n_items"] = 1
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{i}"] = ""
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "TBB"
    st.session_state["f_cnor_gst"] = ""; st.session_state["f_cnee_gst"] = ""
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None
    # mic recording aur upload ki hui file bhi hatao: naya key = naya khaali widget
    _g = st.session_state.get("audio_gen", 0)
    for _k in (f"mic_{_g}", f"upl_{_g}"):
        st.session_state.pop(_k, None)
    st.session_state["audio_gen"] = _g + 1

# ---------- QR viewer: QR scan karne par LR khulta hai ----------
if "lr" in st.query_params:
    try:
        _d = lr_from_token(str(st.query_params["lr"]))
        st.title("🚚 " + (cfg("COMPANY_NAME") or "LR"))
        st.subheader(f"LR No: {_d['lr_no']}")
        _pdf = make_pdf(_d)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        else:
            st.info(f"{_d['frm']} se {_d['to']} | {_d['consignor']} -> {_d['consignee']} | Truck {_d['truck']}")
        st.download_button("📄 LR PDF download karein", _pdf, file_name=pdf_name(_d), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye LR link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()


# ---------- BILL / INVOICE (har LR ka ek bill, Tally jaisa format) ----------
GST_STATES = {"01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
TAX_OPTS = {   # GST: RCM 5% ki table dikhe (total mein nahi judta) | Non GST: tax ka kuch nahi chhapta
    "RCM5": "GST (RCM 5%)",
    "NONE": "Non GST",
}

def tax_mode(v):
    """Purane bill/party mein 5%/12%/18% wala option tha - ab GST matlab RCM 5%."""
    v = str(v or "")
    return "RCM5" if v.startswith(("RCM", "FCM")) else "NONE"
TAX_RATE = {"NONE": 0, "RCM5": 5, "FCM5": 5, "FCM12": 12, "FCM18": 18}

def state_of(gstin, fallback=""):
    """GSTIN ke pehle 2 ank se state code. Na ho to fallback code."""
    g = str(gstin or "").strip()
    code = g[:2] if len(g) >= 2 and g[:2].isdigit() else str(fallback or "")
    return code, GST_STATES.get(code, "")

def inr(x):
    """Indian style: 1,23,456.00"""
    v = round(float(x or 0) + 1e-9, 2)
    neg = v < 0; v = abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return ("-" if neg else "") + whole + "." + dec

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
def _w99(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
def _w999(n):
    h, r = divmod(n, 100)
    return ((_ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_w99(r) if r else "")
def words_in(n):
    n = int(n)
    if n == 0:
        return "Zero"
    out = []
    for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, div)
        if q:
            out.append((words_in(q) if q > 99 else _w99(q)) + " " + name)
    if n:
        out.append(_w999(n))
    return " ".join(out)
def amount_words(x):
    v = round(float(x or 0) + 1e-9, 2)
    r, p = int(v), int(round((v - int(v)) * 100))
    return "INR " + words_in(r) + (f" and {words_in(p)} paise" if p else "") + " Only"

def tax_calc(b):
    """(rate, igst?, taxable, half/igst amount, total tax, grand total)"""
    mode = tax_mode(b.get("tax")); rate = TAX_RATE.get(mode, 0)
    taxable = num(b.get("amount"))
    comp = state_of(cfg("GSTIN"), "22")[0] or "22"
    buyer = b.get("buyer_state") or comp
    igst = buyer != comp
    tax = round(taxable * rate / 100, 2)
    grand = taxable + (tax if mode.startswith("FCM") else 0)
    return rate, igst, taxable, tax, grand

def fmt_d(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%b-%y")
    except ValueError:
        return str(x or "")

# ---- chhoti key-value jagah (online: Supabase special row, laptop: settings) ----
def kv_get(key):
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/lr_store?select=data&lr_no=eq.{key}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] else ""

def kv_set(key, val):
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/lr_store?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values(?,?)", (key, val))

PARTY_KEY = "__BILL_PARTIES__"
def bill_parties():
    try:
        return json.loads(kv_get(PARTY_KEY) or "{}")
    except Exception:
        return {}

def bill_party_save(name, addr, gstin, state, tax):
    if not str(name).strip():
        return
    p = bill_parties()
    p[_pkey(name)] = {"name": str(name).strip(), "addr": addr, "gstin": str(gstin).strip().upper(), "state": state, "tax": tax}
    kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False))

def bill_numbers(skip_lr=None, rows=None):
    out = {}
    try:
        for x in (rows if rows is not None else lr_all()):
            b = x.get("bill") or {}
            if b.get("inv_no") and _norm_no(x["lr_no"]) != _norm_no(skip_lr):
                out[_norm_no(b["inv_no"])] = x["lr_no"]
    except Exception:
        pass
    return out

def next_bill_no():
    pre = cfg("BILL_PREFIX", "INV/")
    try:
        start = int(cfg("BILL_START", "1") or 1)
    except ValueError:
        start = 1
    nums = []
    for k in bill_numbers():
        if k.startswith(pre.upper()) and (m := re.search(r"(\d+)$", k)):
            nums.append(int(m.group(1)))
    return f"{pre}{max(nums + [start - 1]) + 1}"

def bill_defaults(d):
    """LR se bill ke shuru ke details."""
    qty = "1 Fixed"
    if d.get("wunit") in ("MT", "KG"):
        m = re.search(r"\d[\d,]*(?:\.\d+)?", str(d.get("weight") or ""))
        if m:
            qty = f"{m.group(0)} {d['wunit']}"
    descr = f"{d.get('consignor', '')} {d.get('frm', '')} TO {d.get('consignee', '')} {d.get('to', '')}"
    return {"inv_no": next_bill_no(), "inv_date": str(dt.date.today()), "bill_to": "Consignor",
            "buyer": d.get("consignor", ""), "ship_same": True, "shipto": d.get("consignee", ""),
            "dn": d.get("lr_no", ""), "dn_date": str(d.get("date", "")), "disp_doc": d.get("lr_no", ""),
            "through": "BY TRUCK", "dest": d.get("to", ""), "vehicle": d.get("truck", ""),
            "ref": "", "order": "", "other": "", "lading": "",
            "descr": re.sub(r"\s+", " ", descr).strip().upper(), "hsn": "996791", "qty": qty,
            "amount": str(d.get("freight", "") or ""), "sign": True}

def _rupee(c, x, y, sz):
    """Rupee ka nishaan (Helvetica mein nahi hota), x,y = baseline ka baayan kona."""
    w = sz * 0.55; t = y + sz * 0.70
    c.setLineWidth(sz * 0.07); c.setStrokeColorRGB(0, 0, 0)
    c.line(x, t, x + w, t); c.line(x, t - sz * 0.22, x + w, t - sz * 0.22)
    p = c.beginPath(); p.moveTo(x, t); p.curveTo(x + w * 0.95, t, x + w * 0.95, t - sz * 0.42, x, t - sz * 0.42)
    c.drawPath(p, stroke=1, fill=0)
    c.line(x, t - sz * 0.42, x + w * 0.8, y)
    return w + sz * 0.25

def make_bill_pdf(d, b):
    from reportlab.lib.utils import simpleSplit, ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    W, H = 595.0, 841.0
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Invoice {b.get('inv_no', '')}")
    Y = lambda y: H - y
    def T(x, y, s, sz=7, f="Helvetica", al="l", maxw=None):
        s = str(s or "")
        if not s:
            return
        while maxw and stringWidth(s, f, sz) > maxw and sz > 4:
            sz -= 0.25
        c.setFillColorRGB(0, 0, 0); c.setFont(f, sz)
        {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[al](x, Y(y), s)
    def L(x1, y1, x2, y2, w=0.5):
        g_ = 0.55 if w < 0.6 else 0.0   # (if/else ek line mein likhne par Streamlit screen par "None" chhapta tha)
        c.setStrokeColorRGB(g_, g_, g_)
        c.setLineWidth(w); c.line(x1, Y(y1), x2, Y(y2))
    def wrap(s, f, sz, w):
        out = []
        for part in str(s or "").split("\n"):
            out += simpleSplit(part, f, sz, w) or [""]
        return out

    COMPANY = cfg("COMPANY_NAME", "Your Transport Company")
    ccode, cstate = state_of(cfg("GSTIN"), "22")
    T(W / 2, 22, "INVOICE", 10, "Helvetica-Bold", "c")
    X0, X1, XM, XC = 7, 561, 376, 465
    TOP, BOT = 31, 778
    c.setStrokeColorRGB(0.55, 0.55, 0.55); c.setLineWidth(0.5); c.rect(X0, Y(BOT), X1 - X0, BOT - TOP)

    # --- company ---
    tx = 12
    if os.path.exists(LOGO):
        try:
            c.drawImage(ImageReader(LOGO), 9, Y(74), 46, 40, preserveAspectRatio=True, anchor="c", mask="auto")
            tx = 61
        except Exception:
            pass
    T(tx, 42, COMPANY.upper(), 7.5, "Helvetica-Bold", maxw=XM - tx - 6)
    yy = 52
    for ln in wrap(cfg("COMPANY_ADDRESS").upper(), "Helvetica", 7, XM - tx - 8)[:3]:
        T(tx, yy, ln, 7); yy += 9.5
    mob = ",".join(m.strip().replace("-", "") for m in cfg("MOBILES").split(",") if m.strip())
    if mob:
        T(tx, yy, f"Contact : {mob}", 7); yy += 9.5
    if cfg("GSTIN"):
        T(tx, yy, f"GSTIN/UIN: {cfg('GSTIN')}", 7); yy += 9.5
    if cstate:
        T(tx, yy, f"State Name :  {cstate}, Code : {ccode}", 6.3)
    L(X0, 105, XM, 105)

    # --- consignee / buyer ---
    def party(y0, label, name, addr, gstin, scode):
        T(12, y0, label, 7.5)
        T(12, y0 + 12, name or "", 7.5, "Helvetica-Bold", maxw=XM - 18)
        yv = y0 + 22
        for ln in wrap(addr, "Helvetica", 7, XM - 20)[:5]:
            T(12, yv, ln, 7); yv += 9
        sname = GST_STATES.get(scode, "")
        if gstin:
            T(12, yv + 2, "GSTIN/UIN", 7.5); T(55, yv + 2, f":  {gstin}", 7.5); yv += 10
        if sname:
            T(12, yv + 2, "State Name", 7.5); T(55, yv + 2, f":  {sname}, Code : {scode}", 7.5)
    if b.get("ship_same", True):
        sname, saddr, sg, sst = b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state")
    else:
        sname, saddr, sg, sst = b.get("shipto"), b.get("ship_addr"), b.get("ship_gstin"), b.get("ship_state")
    party(113, "Consignee (Ship to)", sname, saddr, sg, sst)
    L(X0, 201, XM, 201)
    party(209, "Buyer (Bill to)", b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state"))

    # --- right grid ---
    L(XM, TOP, XM, 267)
    rows = [("Invoice No.", b.get("inv_no"), "Dated", fmt_d(b.get("inv_date"))),
            ("Delivery Note", b.get("dn"), "", ""),
            ("Reference No. & Date.", b.get("ref"), "Other References", b.get("other")),
            ("Buyer's Order No.", b.get("order"), "Dated", ""),
            ("Dispatch Doc No.", b.get("disp_doc"), "Delivery Note Date", fmt_d(b.get("dn_date"))),
            ("Dispatched through", b.get("through"), "Destination", b.get("dest")),
            ("Bill of Lading/LR-RR No.", b.get("lading"), "Motor Vehicle No.", b.get("vehicle"))]
    y0 = TOP
    for i, (l1, v1, l2, v2) in enumerate(rows):
        h = 22.5 if i != 2 else 21
        T(XM + 2, y0 + 9, l1, 7 if len(l1) < 20 else 6.2); T(XM + 2, y0 + 18.5, v1, 7.5, "Helvetica-Bold", maxw=XC - XM - 4)
        T(XC + 2, y0 + 9, l2, 7); T(XC + 2, y0 + 18.5, v2, 7.5, "Helvetica-Bold", maxw=X1 - XC - 10)
        L(XM, y0 + h, XC - 2, y0 + h); L(XC, y0 + h, X1 - 6, y0 + h)
        y0 += h
    L(XC, TOP, XC, y0)
    rate, igst, taxable, tax, grand = tax_calc(b)
    upi = cfg("UPI_ID").strip()
    if upi:
        import urllib.parse as _u
        T(XM + 2, 200, "Scan & Pay", 7, "Helvetica-Bold")
        try:
            pay = f"upi://pay?pa={upi}&pn={_u.quote(COMPANY)}&am={grand:.2f}&cu=INR&tn={_u.quote('Invoice ' + str(b.get('inv_no', '')))}"
            mat = qr_matrix(pay); nq = len(mat); qs = 54.0; cq = qs / nq; qx, qy = XM + 10, 206
            c.setFillColorRGB(0, 0, 0)
            for r_, row_ in enumerate(mat):
                for k_, v_ in enumerate(row_):
                    if v_:
                        c.rect(qx + k_ * cq, Y(qy + (r_ + 1) * cq), cq + 0.1, cq + 0.1, stroke=0, fill=1)
        except Exception:
            pass

    # --- items table ---
    CX = [X0, 16, 43, 421, 461, 501, X1]
    HT, HB = 301, 328
    c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(0.9); c.line(X0, Y(HT), X1, Y(HT))
    TOT_T, TOT_B = 505, 520
    for xv in CX[1:-1]:
        L(xv, HT, xv, TOT_B)
    L(X0, HB, X1, HB)
    T(9, 310, "Sl", 6.5); T(8, 324, "No.", 5.5); T(18, 310, "Bilty No..", 5.3)
    T((CX[2] + CX[3]) / 2, 310, "Description of", 7, al="c"); T((CX[2] + CX[3]) / 2, 324, "Services", 7, al="c")
    T((CX[3] + CX[4]) / 2, 310, "HSN/SAC", 7, al="c"); T((CX[4] + CX[5]) / 2, 310, "Quantity", 7, al="c")
    T((CX[5] + CX[6]) / 2, 310, "Amount", 7, al="c")
    T(9, 349, "1", 8.5, "Helvetica-Bold"); T(18, 349, d.get("lr_no"), 8, "Helvetica-Bold", maxw=24)
    lines = wrap(str(b.get("descr", "")).upper(), "Helvetica-Bold", 8.5, CX[3] - CX[2] - 8)[:6]
    ly = 349
    for ln in lines:
        T((CX[2] + CX[3]) / 2, ly, ln, 8.5, "Helvetica-Bold", "c"); ly += 11
    T(CX[3] + 3, 349, b.get("hsn"), 8, "Helvetica-Bold", maxw=37)
    T(CX[4] + 3, 349, b.get("qty"), 8, "Helvetica-Bold", maxw=37)
    T(X1 - 4, 349, inr(taxable), 8.5, "Helvetica-Bold", "r")
    L(CX[2], ly - 4, X1, ly - 4)
    mode = tax_mode(b.get("tax"))
    if mode.startswith("FCM"):
        ty = max(ly + 12, 380)
        parts = [(f"IGST @ {rate:g}%", tax)] if igst else [(f"CGST @ {rate / 2:g}%", round(tax / 2, 2)), (f"SGST @ {rate / 2:g}%", round(tax - round(tax / 2, 2), 2))]
        for lab, amt in parts:
            T(CX[3] - 6, ty, lab, 8, "Helvetica-Bold", "r"); T(X1 - 4, ty, inr(amt), 8.5, "Helvetica-Bold", "r"); ty += 12
    L(X0, TOT_T, X1, TOT_T); L(X0, TOT_B, X1, TOT_B)
    T(CX[3] - 6, 516, "Total", 7.5, al="r")
    T(CX[4] + 3, 516, b.get("qty"), 8.5, "Helvetica-Bold", maxw=37)
    gs = inr(grand); gw = stringWidth(gs, "Helvetica-Bold", 9.5)
    T(X1 - 4, 516, gs, 9.5, "Helvetica-Bold", "r")
    _rupee(c, X1 - 4 - gw - 9, Y(516), 8.5)
    T(9, 528, "Amount Chargeable (in words)", 5.8); T(X1 - 8, 528, "E. & O.E", 7, "Helvetica-Oblique", "r")
    T(9, 540, amount_words(grand), 8.5, "Helvetica-Bold", maxw=X1 - 20)

    # --- tax table ---
    if mode != "NONE":
        L(X0, 547, X1, 547)
        if igst:
            cols = [7, 330, 400, 445, 500, X1]
            T((cols[0] + cols[1]) / 2, 556, "HSN/SAC", 7, al="c"); T(cols[2] - 3, 556, "Taxable", 7, al="r"); T(cols[2] - 3, 565, "Value", 7, al="r")
            T((cols[2] + cols[4]) / 2, 556, "Integrated Tax", 7, al="c"); T((cols[2] + cols[3]) / 2, 565, "Rate", 6.5, al="c"); T((cols[3] + cols[4]) / 2, 565, "Amount", 6.5, al="c")
            T(X1 - 3, 556, "Total", 7, al="r"); T(X1 - 3, 565, "Tax Amount", 6, al="r")
            for i_, xv in enumerate(cols[1:-1], 1):
                L(xv, 559 if i_ == 3 else 547, xv, 593)
            L(cols[2], 559, cols[4], 559); L(X0, 568, X1, 568); L(X0, 581, X1, 581)
            T(9, 577, b.get("hsn"), 7); T(cols[2] - 3, 577, inr(taxable), 7, al="r"); T(cols[3] - 3, 577, f"{rate:g}%", 7, al="r")
            T(cols[4] - 3, 577, inr(tax), 7, al="r"); T(X1 - 3, 577, inr(tax), 7, al="r")
            T(cols[1] - 3, 590, "Total", 7, "Helvetica-Bold", "r"); T(cols[2] - 3, 590, inr(taxable), 7, "Helvetica-Bold", "r")
            T(cols[4] - 3, 590, inr(tax), 7, "Helvetica-Bold", "r"); T(X1 - 3, 590, inr(tax), 7, "Helvetica-Bold", "r")
        else:
            cols = [7, 325, 369, 398, 437, 472, 511, X1]
            half = round(tax / 2, 2); other = round(tax - half, 2)
            T((cols[0] + cols[1]) / 2, 556, "HSN/SAC", 7, al="c"); T(cols[2] - 3, 556, "Taxable", 7, al="r"); T(cols[2] - 3, 565, "Value", 7, al="r")
            T((cols[2] + cols[4]) / 2, 556, "CGST", 7, al="c"); T((cols[4] + cols[6]) / 2, 556, "SGST/UTGST", 7, al="c")
            for a_, b_ in ((2, 3), (4, 5)):
                T((cols[a_] + cols[b_]) / 2, 565, "Rate", 6.5, al="c"); T((cols[b_] + cols[b_ + 1]) / 2, 565, "Amount", 6.5, al="c")
            T(X1 - 3, 556, "Total", 7, al="r"); T(X1 - 3, 565, "Tax Amount", 6, al="r")
            for i_, xv in enumerate(cols[1:-1], 1):
                L(xv, 559 if i_ in (3, 5) else 547, xv, 593)
            L(cols[2], 559, cols[6], 559); L(X0, 568, X1, 568); L(X0, 581, X1, 581)
            T(9, 577, b.get("hsn"), 7); T(cols[2] - 3, 577, inr(taxable), 7, al="r")
            T(cols[3] - 2, 577, f"{rate / 2:g}%", 7, al="r"); T(cols[4] - 3, 577, inr(half), 7, al="r")
            T(cols[5] - 2, 577, f"{rate / 2:g}%", 7, al="r"); T(cols[6] - 3, 577, inr(other), 7, al="r"); T(X1 - 3, 577, inr(tax), 7, al="r")
            T(cols[1] - 3, 590, "Total", 7, "Helvetica-Bold", "r"); T(cols[2] - 3, 590, inr(taxable), 7, "Helvetica-Bold", "r")
            T(cols[4] - 3, 590, inr(half), 7, "Helvetica-Bold", "r"); T(cols[6] - 3, 590, inr(other), 7, "Helvetica-Bold", "r"); T(X1 - 3, 590, inr(tax), 7, "Helvetica-Bold", "r")
        L(X0, 593, X1, 593)
        T(9, 607, "Tax Amount (in words) :", 5.8); T(80, 607, amount_words(tax), 8.5, "Helvetica-Bold", maxw=X1 - 90)
        if mode.startswith("RCM"):
            T(9, 618, "Amount of tax subject to Reverse Charge", 7.5)

    # --- declaration + sign ---
    T(9, 724, "Declaration", 5.8); L(9, 726, 39, 726, 0.4)
    T(9, 734, "We declare that this invoice shows the actual price of the goods described and that all particulars are true and correct.", 7, maxw=X1 - 16)
    L(X0, 738, X1, 738); L(285, 738, 285, BOT)
    T(12, 748, "Customer's Seal and Signature", 7.5)
    T(X1 - 18, 749, f"For {COMPANY.upper()}", 5.5, "Helvetica-Bold", "r", maxw=X1 - 300)
    if b.get("sign", True) and os.path.exists(SIGN):
        try:
            c.drawImage(ImageReader(SIGN), X1 - 130, Y(771), 110, 20, preserveAspectRatio=True, anchor="c", mask="auto")
        except Exception:
            pass
    T(X1 - 24, 775, "Authorised Signatory", 7, al="r")
    c.save()
    return buf.getvalue()

def bill_pdf_name(d, b):
    s = re.sub(r"[^A-Za-z0-9 ._-]+", " ", f"Bill {b.get('inv_no', '')} {b.get('buyer', '')} LR {d.get('lr_no', '')}")
    return re.sub(r"\s+", "_", s.strip())[:120] + ".pdf"

def save_bill(d, b, auto=False):
    """Bill ko usi LR ke saath save karta hai, aur party ke details yaad rakhta hai."""
    ss = st.session_state
    if not str(b.get("inv_no", "")).strip():
        ss["bmsg"] = ("error", "Invoice No zaroori hai."); return False
    if not str(b.get("buyer", "")).strip():
        ss["bmsg"] = ("error", "Buyer (Bill to) ka naam zaroori hai."); return False
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(b["inv_no"]) in used:
        ss["bmsg"] = ("error", f"Invoice No {b['inv_no']} pehle se LR {used[_norm_no(b['inv_no'])]} ke bill mein hai. Bill save nahi hua.")
        return False
    try:
        old = (lr_get(d["lr_no"]) or {}).get("bill") or {}
        if old.get("tally") and "tally" not in b:   # Tally mein bheja gaya - ye yaad rahe
            b = dict(b); b["tally"] = old["tally"]
        nd = dict(d); nd["bill"] = b
        lr_save(nd)
        bill_party_save(b["buyer"], b.get("buyer_addr", ""), b.get("buyer_gstin", ""), b.get("buyer_state", ""), b.get("tax", "NONE"))
        if not b.get("ship_same", True):
            old = bill_parties().get(_pkey(b.get("shipto", "")), {})
            bill_party_save(b.get("shipto", ""), b.get("ship_addr", ""), b.get("ship_gstin", ""), b.get("ship_state", ""), old.get("tax", "NONE"))
        ss["bmsg"] = ("success", f"Bill {b['inv_no']} (LR {d['lr_no']}) save ho gaya.")
        if cfg("TALLY_AUTO") == "1" and not ss.get("_tally_busy") and not (lr_get(d["lr_no"]) or {}).get("bill", {}).get("tally"):
            ss["_tally_busy"] = True
            try:
                ok, m = send_to_tally(d, b)
                if ok:
                    nd = lr_get(d["lr_no"]) or dict(d)
                    nb = dict(nd.get("bill") or b); nb["tally"] = dt.datetime.now().strftime("%d-%m-%Y %H:%M")
                    nd["bill"] = nb; lr_save(nd)
                ss["bmsg"] = ("success" if ok else "warning", f"Bill save ho gaya. " + ("✅ " + m if ok else "Tally: " + m))
            finally:
                ss["_tally_busy"] = False
        return True
    except Exception as e:
        ss["bmsg"] = ("error", f"Bill save nahi hua: {e}")
        return False

def open_bill_cb(lr_no):
    st.session_state["bill_lr"] = lr_no
    st.session_state["b_for"] = None
    st.session_state["page"] = "🧾 Bill"

def bill_from_form_cb(d):
    """Naya LR page se: LR save karke uska bill kholo."""
    ss = st.session_state
    if not (_norm_no(d.get("lr_no")) in lr_numbers() and ss.get("edit_lr") == d.get("lr_no")):
        if not save_current(d):
            return
    open_bill_cb(d["lr_no"])

def _fill_party(prefix):
    """Party ka naam badla to uske yaad rakhe hue address/GSTIN/tax bhar do."""
    ss = st.session_state
    nm = _pkey(ss.get(f"b_{prefix}", ""))
    p = bill_parties().get(nm)
    if p:
        ss[f"b_{prefix}_addr"] = p.get("addr", ""); ss[f"b_{prefix}_gstin"] = p.get("gstin", "")
        if p.get("state") in GST_STATES:
            ss[f"b_{prefix}_state"] = p["state"]
        if prefix == "buyer" and p.get("tax"):
            ss["b_tax"] = tax_mode(p["tax"])

def _lr_gst_into(prefix, gstin):
    """LR mein bhara GSTIN bill mein lagao (state bhi usi se)."""
    g = str(gstin or "").strip().upper()
    if g:
        ss = st.session_state
        ss[f"b_{prefix}_gstin"] = g
        code = state_of(g)[0]
        if code in GST_STATES:
            ss[f"b_{prefix}_state"] = code

def _bill_to_cb(d):
    ss = st.session_state
    ch = ss.get("b_bill_to")
    if ch == "Consignor":
        ss["b_buyer"] = d.get("consignor", "")
    elif ch == "Consignee":
        ss["b_buyer"] = d.get("consignee", "")
    _fill_party("buyer")
    if ch in ("Consignor", "Consignee"):
        _lr_gst_into("buyer", d.get(ch.lower() + "_gst"))

def _load_bill_state(d):
    ss = st.session_state
    b = dict(bill_defaults(d)); b.update(d.get("bill") or {})
    comp = state_of(cfg("GSTIN"), "22")[0] or "22"
    for k in ("inv_no", "bill_to", "buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle",
              "ref", "order", "other", "lading", "descr", "hsn", "qty", "amount"):
        ss["b_" + k] = str(b.get(k, "") or "")
    for k, dflt in (("inv_date", dt.date.today()), ("dn_date", None)):
        try:
            ss["b_" + k] = dt.date.fromisoformat(str(b.get(k)))
        except ValueError:
            ss["b_" + k] = dflt or dt.date.today()
    ss["b_ship_same"] = bool(b.get("ship_same", True)); ss["b_sign"] = bool(b.get("sign", True))
    if ss["b_bill_to"] not in ("Consignor", "Consignee", "Doosri party"):
        ss["b_bill_to"] = "Consignor"
    for pre in ("buyer", "ship"):
        src = "buyer" if pre == "buyer" else "ship"
        ss[f"b_{pre}_addr"] = str(b.get(f"{src}_addr", "") or "")
        ss[f"b_{pre}_gstin"] = str(b.get(f"{src}_gstin", "") or "")
        ss[f"b_{pre}_state"] = b.get(f"{src}_state") if b.get(f"{src}_state") in GST_STATES else comp
    ss["b_tax"] = tax_mode(b.get("tax"))
    if not d.get("bill"):   # naya bill: party master se details, GSTIN LR se
        _fill_party("buyer")
        if ss["b_bill_to"] in ("Consignor", "Consignee"):
            _lr_gst_into("buyer", d.get(ss["b_bill_to"].lower() + "_gst"))
        p = bill_parties().get(_pkey(ss["b_shipto"]))
        if p:
            ss["b_ship_addr"] = p.get("addr", ""); ss["b_ship_gstin"] = p.get("gstin", "")
            if p.get("state") in GST_STATES:
                ss["b_ship_state"] = p["state"]
        _lr_gst_into("ship", d.get("consignee_gst"))
    ss["b_for"] = d["lr_no"]

def _gst_state_cb(prefix):
    ss = st.session_state
    g = str(ss.get(f"b_{prefix}_gstin", "")).strip().upper()
    ss[f"b_{prefix}_gstin"] = g
    code = state_of(g)[0]
    if code in GST_STATES:
        ss[f"b_{prefix}_state"] = code

def bill_page():
    ss = st.session_state
    try:
        rows = lr_all()
    except Exception as e:
        st.error(f"Saved LR nahi mil paye: {e}"); return
    if not rows:
        st.info("Pehle LR save karein, phir uska bill yahan banega."); return
    nos = [r["lr_no"] for r in rows]
    want = ss.get("bill_lr")
    if want in nos:
        ss["b_pick"] = want; ss["bill_lr"] = None
    if ss.get("b_pick") not in nos:
        ss["b_pick"] = nos[0]
    byno = {r["lr_no"]: r for r in rows}
    st.selectbox("Kis LR ka bill?", nos, key="b_pick",
                 format_func=lambda n: f"{n} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {byno[n]['freight']}"
                                       + ("  ✅ Bill: " + str(byno[n]['bill'].get('inv_no')) if byno[n].get('bill') else ""))
    d = byno[ss["b_pick"]]
    if ss.get("b_for") != d["lr_no"]:
        _load_bill_state(d)
    if d.get("bill"):
        st.caption(f"Is LR ka bill {d['bill'].get('inv_no')} pehle se bana hai - badlaav karke dobara save/download kar sakte hain.")

    c1, c2 = st.columns(2)
    c1.text_input("Invoice No.", key="b_inv_no")
    c2.date_input("Bill Date", key="b_inv_date", format="DD-MM-YYYY")
    used = bill_numbers(skip_lr=d["lr_no"], rows=rows)
    if _norm_no(ss["b_inv_no"]) in used:
        st.warning(f"⚠️ Invoice No {ss['b_inv_no']} pehle se LR {used[_norm_no(ss['b_inv_no'])]} ke bill mein hai! Doosra number daalein.")

    st.markdown("**Buyer (Bill to)**")
    st.radio("Bill kiske naam?", ["Consignor", "Consignee", "Doosri party"], key="b_bill_to", horizontal=True,
             on_change=_bill_to_cb, args=(d,))
    st.text_input("Party ka naam", key="b_buyer", on_change=_fill_party, args=("buyer",))
    st.text_area("Address", key="b_buyer_addr", height=80, placeholder="Address (har line alag)")
    g1, g2 = st.columns(2)
    g1.text_input("GSTIN", key="b_buyer_gstin", on_change=_gst_state_cb, args=("buyer",))
    g2.selectbox("State", list(GST_STATES), key="b_buyer_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.checkbox("Consignee (Ship to) bhi yahi party hai", key="b_ship_same")
    if not ss["b_ship_same"]:
        st.markdown("**Consignee (Ship to)**")
        st.text_input("Ship to - naam", key="b_shipto", on_change=_fill_party, args=("ship",))
        st.text_area("Ship to - address", key="b_ship_addr", height=80)
        s1, s2 = st.columns(2)
        s1.text_input("Ship to - GSTIN", key="b_ship_gstin", on_change=_gst_state_cb, args=("ship",))
        s2.selectbox("Ship to - State", list(GST_STATES), key="b_ship_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.markdown("**Bill ki line**")
    st.text_area("Description", key="b_descr", height=68)
    h1, h2, h3 = st.columns(3)
    h1.text_input("HSN/SAC", key="b_hsn"); h2.text_input("Quantity", key="b_qty"); h3.text_input("Amount Rs.", key="b_amount")
    st.radio("GST", list(TAX_OPTS), key="b_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True,
             help="GST: bill par RCM 5% ki tax table chhapegi (total mein nahi judta). Non GST: tax ka kuch nahi chhapega.")

    with st.expander("Dispatch details (LR se apne aap bhare hain)"):
        e1, e2 = st.columns(2)
        e1.text_input("Delivery Note", key="b_dn"); e2.date_input("Delivery Note Date", key="b_dn_date", format="DD-MM-YYYY")
        e1.text_input("Dispatch Doc No.", key="b_disp_doc"); e2.text_input("Dispatched through", key="b_through")
        e1.text_input("Destination", key="b_dest"); e2.text_input("Motor Vehicle No.", key="b_vehicle")
        e1.text_input("Reference No. & Date", key="b_ref"); e2.text_input("Other References", key="b_other")
        e1.text_input("Buyer's Order No.", key="b_order"); e2.text_input("Bill of Lading/LR-RR No.", key="b_lading")
    st.checkbox("✍️ Digital signature lagayein", key="b_sign")

    b = {k: ss["b_" + k] for k in ("inv_no", "bill_to", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "ship_same",
                                    "shipto", "ship_addr", "ship_gstin", "ship_state", "dn", "disp_doc", "through", "dest",
                                    "vehicle", "ref", "order", "other", "lading", "descr", "hsn", "qty", "amount", "tax", "sign")}
    b["inv_no"] = str(b["inv_no"]).strip()
    b["inv_date"] = str(ss["b_inv_date"]); b["dn_date"] = str(ss["b_dn_date"])
    rate, igst, taxable, tax, grand = tax_calc(b)
    msg = f"**Taxable: Rs {inr(taxable)}**"
    if b["tax"] != "NONE":
        msg += f"  |  {'IGST' if igst else 'CGST+SGST'} {rate:g}%: Rs {inr(tax)}" + ("  (RCM - total mein nahi juda)" if b["tax"].startswith("RCM") else "")
    st.write(msg + f"  |  **Bill Total: Rs {inr(grand)}**")
    if not cfg("UPI_ID"):
        st.caption("Bill par 'Scan & Pay' QR chahiye to Company Details mein UPI ID daalein.")

    pdf = make_bill_pdf(d, b)
    k1, k2 = st.columns(2)
    k1.button("💾 Bill save karein", use_container_width=True, on_click=save_bill, args=(d, b))
    k2.download_button("🧾 Bill PDF (save bhi hoga)", pdf, file_name=bill_pdf_name(d, b), mime="application/pdf",
                       use_container_width=True, type="primary", on_click=save_bill, args=(d, b, True))
    print_button(pdf, "🖨️ Bill Print karein", "pbill")
    if not (d.get("bill") or {}).get("inv_no"):
        st.caption("Dhyan dein: Print karne se bill save nahi hota. '💾 Bill save karein' bhi dabayein.")
    if "bmsg" in ss:
        kind, txt = ss.pop("bmsg")
        getattr(st, kind)(txt)
    tsent = (d.get("bill") or {}).get("tally")
    st.markdown("**Tally**")
    t1, t2 = st.columns(2)
    if tsent:
        t1.caption(f"✅ Ye bill {tsent} ko Tally mein bheja ja chuka hai. Dobara bhejne se Tally mein doosri entry ban jaayegi.")
        again = t1.checkbox("Haan, dobara bhejna hai", key="t_again")
    else:
        again = True
    t1.button("📤 Tally mein bhejein", use_container_width=True, disabled=not again, on_click=tally_send_cb, args=(d, b))
    try:
        party_guess = str(b.get("buyer", "")).strip()
        txml = tally_voucher_xml(d, b, party_guess)
        t2.download_button("⬇️ Tally import file (XML)", txml.encode("utf-8"), file_name=f"Tally_{re.sub(r'[^A-Za-z0-9_-]+', '_', b['inv_no'])}.xml",
                           mime="application/xml", use_container_width=True,
                           help="Tally mein: Import > Transactions se ye file daalein (party ledger pehle se Tally mein hona chahiye).")
    except Exception:
        pass
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")


# ---------- TALLY (TallyPrime) - bill ko GST SALE voucher bana kar seedhe Tally mein ----------
# Tally mein: F1 Help > Settings > Connectivity > "TallyPrime acts as" = Both / Server, Port 9000.
import html as _html

def _x(v):
    return _html.escape(str(v if v is not None else ""), quote=True)

def tally_url():
    u = cfg("TALLY_URL", "http://localhost:9000").strip() or "http://localhost:9000"
    return u if u.startswith("http") else "http://" + u

def tally_post(xml, timeout=15):
    import requests
    r = requests.post(tally_url(), data=xml.encode("utf-8"), timeout=timeout,
                      headers={"Content-Type": "text/xml;charset=utf-8"})
    r.raise_for_status()
    t = r.content.decode("utf-8", "ignore")
    return t.replace("\x00", "")

def _company_xml():
    c = cfg("TALLY_COMPANY").strip()
    return f"<SVCURRENTCOMPANY>{_x(c)}</SVCURRENTCOMPANY>" if c else ""

def tally_list(kind):
    """Tally se naamon ki list: kind = Company / Ledger / StockItem / VoucherType. Ledger par (naam, group)."""
    fetch = "<NATIVEMETHOD>Name</NATIVEMETHOD><NATIVEMETHOD>Parent</NATIVEMETHOD>" if kind in ("Ledger", "VoucherType") else "<NATIVEMETHOD>Name</NATIVEMETHOD>"
    xml = ("<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
           "<ID>SNList</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
           + ("" if kind == "Company" else _company_xml()) +
           f"</STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME=\"SNList\" ISMODIFY=\"No\"><TYPE>{kind}</TYPE>{fetch}"
           "</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>")
    t = tally_post(xml)
    tag = kind.upper()
    out = []
    for m in re.finditer(rf"<{tag}\s+NAME=\"([^\"]*)\"[^>]*>(.*?)</{tag}>", t, re.S):
        par = re.search(r"<PARENT[^>]*>(.*?)</PARENT>", m.group(2), re.S)
        out.append((_html.unescape(m.group(1)).strip(), _html.unescape(par.group(1)).strip() if par else ""))
    if not out:   # kuch versions mein NAME tag andar hota hai
        for m in re.finditer(rf"<{tag}\b[^>]*>.*?<NAME[^>]*>(.*?)</NAME>", t, re.S):
            out.append((_html.unescape(m.group(1)).strip(), ""))
    seen, res = set(), []
    for n, pa in out:
        if n and n.lower() not in seen:
            seen.add(n.lower()); res.append((n, pa))
    return res

def tally_result(t):
    """Import ka jawab: (created, altered, errors, error text)"""
    g = lambda k: int((re.search(rf"<{k}>(\d+)</{k}>", t) or [0, 0])[1])
    errs = [_html.unescape(e).strip() for e in re.findall(r"<LINEERROR>(.*?)</LINEERROR>", t, re.S)]
    return g("CREATED"), g("ALTERED"), g("ERRORS") + (0 if g("ERRORS") else len(errs)), "; ".join(errs)

def _import_xml(report, body):
    return ("<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC>"
            f"<REPORTNAME>{report}</REPORTNAME><STATICVARIABLES>{_company_xml()}</STATICVARIABLES></REQUESTDESC>"
            f"<REQUESTDATA><TALLYMESSAGE xmlns:UDF=\"TallyUDF\">{body}</TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")

def tally_party_xml(b):
    """Party ledger (Sundry Debtors) GSTIN, address, state ke saath."""
    name = str(b.get("buyer", "")).strip()
    state = GST_STATES.get(b.get("buyer_state") or "", "")
    g = str(b.get("buyer_gstin", "")).strip().upper()
    addr = "".join(f"<ADDRESS>{_x(a)}</ADDRESS>" for a in str(b.get("buyer_addr", "")).splitlines() if a.strip())
    reg = "Regular" if g else "Unregistered/Consumer"
    body = (f"<LEDGER NAME=\"{_x(name)}\" ACTION=\"Create\"><NAME.LIST><NAME>{_x(name)}</NAME></NAME.LIST>"
            f"<PARENT>{_x(cfg('TALLY_PARTY_GROUP', 'Sundry Debtors'))}</PARENT><ISBILLWISEON>Yes</ISBILLWISEON>"
            f"<COUNTRYOFRESIDENCE>India</COUNTRYOFRESIDENCE><LEDSTATENAME>{_x(state)}</LEDSTATENAME>"
            + (f"<ADDRESS.LIST TYPE=\"String\">{addr}</ADDRESS.LIST>" if addr else "") +
            f"<GSTREGISTRATIONTYPE>{reg}</GSTREGISTRATIONTYPE>" + (f"<PARTYGSTIN>{_x(g)}</PARTYGSTIN>" if g else "") +
            # TallyPrime 4+ ke naye GST/address tags
            f"<LEDGSTREGDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM><GSTREGISTRATIONTYPE>{reg}</GSTREGISTRATIONTYPE>"
            f"<STATE>{_x(state)}</STATE><PLACEOFSUPPLY>{_x(state)}</PLACEOFSUPPLY>" + (f"<GSTIN>{_x(g)}</GSTIN>" if g else "") +
            "</LEDGSTREGDETAILS.LIST>"
            f"<LEDMAILINGDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM><MAILINGNAME>{_x(name)}</MAILINGNAME>"
            + (f"<ADDRESS.LIST TYPE=\"String\">{addr}</ADDRESS.LIST>" if addr else "") +
            f"<STATE>{_x(state)}</STATE><COUNTRY>India</COUNTRY></LEDMAILINGDETAILS.LIST></LEDGER>")
    return _import_xml("All Masters", body)

def _qty_unit(b):
    """'1 Fixed' -> (1.0, 'Fixed'); '3 MT' -> (3.0, 'MT')"""
    m = re.match(r"\s*([\d,]*\.?\d+)\s*(.*)$", str(b.get("qty", "") or ""))
    if not m:
        return 1.0, "Fixed"
    q = float(m.group(1).replace(",", "") or 1)
    u = m.group(2).strip() or "Fixed"
    return (q if q > 0 else 1.0), u

def tally_item_for(b):
    _, u = _qty_unit(b)
    unit = "MT" if u.upper() in ("MT", "TON", "TONS") else "KG" if u.upper().startswith("KG") else "FIXED"
    key = ("TALLY_ITEM_GST_" if tax_mode(b.get("tax")) == "RCM5" else "TALLY_ITEM_NOGST_") + unit
    return cfg(key).strip(), unit

def tally_voucher_xml(d, b, party_ledger):
    amt = round(num(b.get("amount")), 2)
    q, u = _qty_unit(b)
    item, _ = tally_item_for(b)
    vtype = cfg("TALLY_VCH_TYPE", "GST SALE").strip() or "GST SALE"
    sales = cfg("TALLY_SALES_LEDGER").strip()
    date = str(b.get("inv_date", "")).replace("-", "")
    state = GST_STATES.get(b.get("buyer_state") or "", "")
    g = str(b.get("buyer_gstin", "")).strip().upper()
    descr = str(b.get("descr", ""))
    rate = round(amt / q, 2) if q else amt
    no = str(b.get("inv_no", ""))
    addr = "".join(f"<ADDRESS>{_x(a)}</ADDRESS>" for a in str(b.get("buyer_addr", "")).splitlines() if a.strip())
    body = (f"<VOUCHER VCHTYPE=\"{_x(vtype)}\" ACTION=\"Create\" OBJVIEW=\"Invoice Voucher View\">"
            f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE><VOUCHERTYPENAME>{_x(vtype)}</VOUCHERTYPENAME>"
            f"<VOUCHERNUMBER>{_x(no)}</VOUCHERNUMBER><REFERENCE>{_x(no)}</REFERENCE>"
            f"<PARTYLEDGERNAME>{_x(party_ledger)}</PARTYLEDGERNAME><PARTYNAME>{_x(party_ledger)}</PARTYNAME>"
            f"<BASICBUYERNAME>{_x(b.get('buyer'))}</BASICBUYERNAME><PARTYMAILINGNAME>{_x(b.get('buyer'))}</PARTYMAILINGNAME>"
            + (f"<ADDRESS.LIST TYPE=\"String\">{addr}</ADDRESS.LIST><BASICBUYERADDRESS.LIST TYPE=\"String\">{addr}</BASICBUYERADDRESS.LIST>" if addr else "") +
            (f"<PARTYGSTIN>{_x(g)}</PARTYGSTIN><CONSIGNEEGSTIN>{_x(g)}</CONSIGNEEGSTIN>" if g else "") +
            f"<STATENAME>{_x(state)}</STATENAME><PLACEOFSUPPLY>{_x(state)}</PLACEOFSUPPLY><COUNTRYOFRESIDENCE>India</COUNTRYOFRESIDENCE>"
            f"<GSTREGISTRATIONTYPE>{'Regular' if g else 'Unregistered/Consumer'}</GSTREGISTRATIONTYPE>"
            f"<BASICSHIPDOCUMENTNO>{_x(b.get('disp_doc'))}</BASICSHIPDOCUMENTNO><BASICSHIPPEDBY>{_x(b.get('through'))}</BASICSHIPPEDBY>"
            f"<BASICFINALDESTINATION>{_x(b.get('dest'))}</BASICFINALDESTINATION><BASICSHIPVESSELNO>{_x(b.get('vehicle'))}</BASICSHIPVESSELNO>"
            f"<BILLOFLADINGNO>{_x(b.get('lading'))}</BILLOFLADINGNO>"
            f"<BASICSHIPPINGDATE>{str(b.get('dn_date', '')).replace('-', '')}</BASICSHIPPINGDATE>"
            f"<BASICORDERREF>{_x(b.get('order'))}</BASICORDERREF><BASICDUEDATEOFPYMT></BASICDUEDATEOFPYMT>"
            f"<NARRATION>{_x('LR ' + str(d.get('lr_no', '')) + ' - ' + descr)}</NARRATION>"
            "<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW><ISINVOICE>Yes</ISINVOICE><VCHENTRYMODE>Item Invoice</VCHENTRYMODE>"
            "<ALLINVENTORYENTRIES.LIST>"
            f"<STOCKITEMNAME>{_x(item)}</STOCKITEMNAME>"
            f"<BASICUSERDESCRIPTION.LIST TYPE=\"String\"><BASICUSERDESCRIPTION>{_x(str(d.get('lr_no', '')) + ' ' + descr)}</BASICUSERDESCRIPTION></BASICUSERDESCRIPTION.LIST>"
            f"<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><RATE>{rate:.2f}/{_x(u)}</RATE><AMOUNT>{amt:.2f}</AMOUNT>"
            f"<ACTUALQTY> {q:g} {_x(u)}</ACTUALQTY><BILLEDQTY> {q:g} {_x(u)}</BILLEDQTY>"
            f"<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{_x(sales)}</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{amt:.2f}</AMOUNT></ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST>"
            f"<LEDGERENTRIES.LIST><LEDGERNAME>{_x(party_ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>"
            f"<ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>{-amt:.2f}</AMOUNT>"
            f"<BILLALLOCATIONS.LIST><NAME>{_x(no)}</NAME><BILLTYPE>New Ref</BILLTYPE><AMOUNT>{-amt:.2f}</AMOUNT></BILLALLOCATIONS.LIST>"
            "</LEDGERENTRIES.LIST></VOUCHER>")
    return _import_xml("Vouchers", body)

def tally_party_ledger(b, ledgers):
    """Tally mein party ledger dhoondho (naam se, chhote-bade akshar/space ka farak chhod kar)."""
    want = _pkey(b.get("buyer"))
    alias = bill_parties().get(want, {}).get("tally_ledger")
    names = {_pkey(n): n for n, _ in ledgers}
    if alias and _pkey(alias) in names:
        return names[_pkey(alias)]
    if want in names:
        return names[want]
    m = difflib.get_close_matches(want, list(names), n=1, cutoff=0.92)
    return names[m[0]] if m else None

def tally_check_settings(b):
    miss = []
    if not cfg("TALLY_SALES_LEDGER").strip():
        miss.append("Sales/Freight ledger")
    item, unit = tally_item_for(b)
    if not item:
        miss.append(f"{'GST' if tax_mode(b.get('tax')) == 'RCM5' else 'Non GST'} {unit} ka stock item")
    return miss

def send_to_tally(d, b, create_party=True):
    """Bill ko Tally mein bhejta hai. Return (ok, message)."""
    miss = tally_check_settings(b)
    if miss:
        return False, "Pehle '⚙️ Tally' page par chunein: " + ", ".join(miss)
    try:
        ledgers = tally_list("Ledger")
    except Exception as e:
        return False, f"Tally se connect nahi hua ({tally_url()}). Tally khula hai aur Connectivity (port 9000) on hai? [{e}]"
    party = tally_party_ledger(b, ledgers)
    made = ""
    if not party:
        if not create_party:
            return False, f"Tally mein '{b.get('buyer')}' naam ka ledger nahi mila."
        c, a, er, msg = tally_result(tally_post(tally_party_xml(b)))
        if er or not (c or a):
            return False, f"Tally mein party ledger nahi bana: {msg or 'Tally ne mana kiya'}"
        party = str(b.get("buyer", "")).strip(); made = f" (naya ledger '{party}' bhi bana)"
    c, a, er, msg = tally_result(tally_post(tally_voucher_xml(d, b, party)))
    if er or not (c or a):
        return False, f"Tally ne voucher nahi liya: {msg or 'koi error'}"
    return True, f"Bill {b.get('inv_no')} Tally mein '{cfg('TALLY_VCH_TYPE', 'GST SALE')}' voucher ban gaya{made}."

def tally_send_cb(d, b):
    ss = st.session_state
    ss["_tally_busy"] = True   # save_bill khud na bheje (do baar entry na bane)
    try:
        if not save_bill(d, b):
            return
    finally:
        ss["_tally_busy"] = False
    ok, msg = send_to_tally(d, b)
    if ok:
        try:
            nd = lr_get(d["lr_no"]) or dict(d)
            nb = dict(nd.get("bill") or b); nb["tally"] = dt.datetime.now().strftime("%d-%m-%Y %H:%M")
            nd["bill"] = nb; lr_save(nd)
        except Exception:
            pass
        ss["bmsg"] = ("success", "✅ " + msg)
    else:
        ss["bmsg"] = ("error", msg)

def tally_page():
    ss = st.session_state
    st.subheader("⚙️ Tally (TallyPrime) settings")
    st.caption("Bill ko seedhe Tally mein GST SALE voucher bana kar bhejne ke liye. Ye sirf laptop (offline) software mein chalega, "
               "jahan Tally usi computer ya office network par ho.")
    with st.expander("Tally mein ek baar ye setting karein", expanded=False):
        st.markdown("1. TallyPrime kholein, apni company kholein.\n"
                    "2. **F1 (Help) > Settings > Connectivity** (purane version: F12 > Advanced Configuration).\n"
                    "3. **TallyPrime acts as** = `Both` (ya `Server`), **Port** = `9000`. Save karke Tally ek baar band-chalu karein.\n"
                    "4. Entry bhejte waqt Tally khula rahe.")
    url = st.text_input("Tally ka address", value=tally_url(), help="Usi computer par: http://localhost:9000 | Doosre computer par: http://192.168.x.x:9000")
    if st.button("🔌 Tally se connect karke list laayein", type="primary", use_container_width=True):
        with db() as c:
            c.execute("insert or replace into settings values('TALLY_URL', ?)", (url.strip(),))
        try:
            ss["t_companies"] = [n for n, _ in tally_list("Company")]
            ss["t_ledgers"] = tally_list("Ledger")
            ss["t_items"] = [n for n, _ in tally_list("StockItem")]
            ss["t_vtypes"] = tally_list("VoucherType")
            ss["t_msg"] = ("success", f"Tally se jud gaya: {len(ss['t_ledgers'])} ledger, {len(ss['t_items'])} stock item mile.")
        except Exception as e:
            ss["t_msg"] = ("error", f"Tally se connect nahi hua: {e}. Tally khula hai aur Connectivity on hai?")
    if "t_msg" in ss:
        getattr(st, ss["t_msg"][0])(ss["t_msg"][1])
    if not ss.get("t_ledgers"):
        st.info("Pehle upar wala button dabayein - phir Tally ke ledger/item yahan dropdown mein aayenge.")
        return
    def pick(label, opts, key, default="", help=None):
        opts = [""] + list(opts)
        cur = cfg(key, default)
        if cur and cur not in opts:
            opts.append(cur)
        return st.selectbox(label, opts, index=opts.index(cur) if cur in opts else 0, key="tsel_" + key, help=help,
                            format_func=lambda x: x or "— chunein —")
    vals = {}
    vals["TALLY_COMPANY"] = pick("Company", ss.get("t_companies", []), "TALLY_COMPANY", help="Khaali = Tally mein jo company abhi khuli hai")
    vt = [n for n, pa in ss.get("t_vtypes", []) if "sale" in (n + pa).lower()] or [n for n, _ in ss.get("t_vtypes", [])]
    vals["TALLY_VCH_TYPE"] = pick("Voucher type", vt, "TALLY_VCH_TYPE", "GST SALE")
    sales = [n for n, pa in ss["t_ledgers"] if "sales" in pa.lower() or "income" in pa.lower()] or [n for n, _ in ss["t_ledgers"]]
    vals["TALLY_SALES_LEDGER"] = pick("Sales / Freight ledger (item ke saath lagne wala)", sales, "TALLY_SALES_LEDGER")
    groups = sorted({pa for _, pa in ss["t_ledgers"] if pa}) or ["Sundry Debtors"]
    vals["TALLY_PARTY_GROUP"] = pick("Nayi party ka ledger kis group mein bane", groups, "TALLY_PARTY_GROUP", "Sundry Debtors")
    st.markdown("**Stock item** (bill ki Quantity ke unit ke hisaab se)")
    items = ss.get("t_items", [])
    up = {i.upper(): i for i in items}
    c1, c2 = st.columns(2)
    for unit in ("FIXED", "MT", "KG"):
        vals["TALLY_ITEM_GST_" + unit] = c1.selectbox(f"GST bill - {unit}", [""] + items,
            index=([""] + items).index(cfg("TALLY_ITEM_GST_" + unit, up.get(unit, ""))) if cfg("TALLY_ITEM_GST_" + unit, up.get(unit, "")) in items else 0,
            key="tsel_g_" + unit, format_func=lambda x: x or "— chunein —")
        dflt = up.get("RCM " + unit, "")
        vals["TALLY_ITEM_NOGST_" + unit] = c2.selectbox(f"Non GST bill - {unit}", [""] + items,
            index=([""] + items).index(cfg("TALLY_ITEM_NOGST_" + unit, dflt)) if cfg("TALLY_ITEM_NOGST_" + unit, dflt) in items else 0,
            key="tsel_n_" + unit, format_func=lambda x: x or "— chunein —")
    st.checkbox("Bill save karte hi apne aap Tally mein bhi bhejein", value=cfg("TALLY_AUTO") == "1", key="t_auto")
    if st.button("💾 Tally settings save karein", use_container_width=True):
        with db() as c:
            for k, v in vals.items():
                c.execute("insert or replace into settings values(?,?)", (k, str(v or "").strip()))
            c.execute("insert or replace into settings values('TALLY_AUTO', ?)", ("1" if ss.get("t_auto") else "0",))
        st.success("Tally settings save ho gayi.")

# ---------- Password (login ID nahi, sirf password) ----------
import secrets as _secrets

def _pw_hash(pw, salt=None):
    salt = salt or _secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def _pw_ok(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(_pw_hash(pw, salt).split("$", 1)[1], h)
    except Exception:
        return False

def pw_get():
    """Saved password ka hash ('' = abhi password nahi bana). Online ho to Supabase, warna lr.db."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/lr_store?select=data&lr_no=eq.{PW_ROW}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k='APP_PASSWORD_HASH'").fetchone()
    return r[0] if r and r[0] else ""

def pw_set(pw):
    hv = _pw_hash(pw)
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/lr_store?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": PW_ROW, "data": hv, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values('APP_PASSWORD_HASH', ?)", (hv,))

def pw_check(pw, stored):
    """Saved password, ya secrets ka MASTER_PASSWORD (password bhool jaane par)."""
    master = str(S.get("MASTER_PASSWORD", "")).strip()
    return bool(pw) and ((stored and _pw_ok(pw, stored)) or (master and hmac.compare_digest(pw, master)))

def login_gate():
    ss = st.session_state
    if ss.get("auth"):
        return
    try:
        stored = pw_get()
    except Exception as e:
        st.error(f"Password check nahi ho paya: {e}")
        st.stop()
    st.title("🚚 " + (cfg("COMPANY_NAME") or "SN Voice LR"))
    if not stored:
        st.subheader("🔐 Naya password banayein")
        st.caption("Pehli baar: app ke liye password rakhein. Aage se app kholne par sirf yahi password daalna hoga.")
        with st.form("pw_new"):
            p1 = st.text_input("Naya password", type="password")
            p2 = st.text_input("Password dobara", type="password")
            if st.form_submit_button("✅ Password set karein", type="primary", use_container_width=True):
                if len(p1) < 4:
                    st.error("Password kam se kam 4 akshar ka rakhein.")
                elif p1 != p2:
                    st.error("Dono password ek jaise nahi hain.")
                else:
                    try:
                        pw_set(p1); ss["auth"] = True; st.rerun()
                    except Exception as e:
                        st.error(f"Password save nahi hua: {e}")
    else:
        st.subheader("🔐 Password daalein")
        with st.form("pw_login"):
            p = st.text_input("Password", type="password")
            if st.form_submit_button("🔓 Kholein", type="primary", use_container_width=True):
                if pw_check(p, stored):
                    ss["auth"] = True; st.rerun()
                else:
                    st.error("Password galat hai.")
    st.stop()

login_gate()

# ---------- UI ----------
init()   # yahan, taaki saare helper functions pehle ban chuke hon (warna agla LR number galat aata tha)
st.title("🚚 Bolkar LR Bharein")
st.caption(cfg("COMPANY_NAME"))
page = st.radio("Menu", ["Naya LR", "Saved LR", "🧾 Bill", "⚙️ Tally", "Company Details", "🔐 Password"], horizontal=True, key="page", label_visibility="collapsed")

if page == "🔐 Password":
    st.subheader("Password badlein")
    with st.form("pw_change", clear_on_submit=True):
        old = st.text_input("Purana password", type="password")
        n1 = st.text_input("Naya password", type="password")
        n2 = st.text_input("Naya password dobara", type="password")
        if st.form_submit_button("💾 Password badlein", type="primary", use_container_width=True):
            try:
                if not pw_check(old, pw_get()):
                    st.error("Purana password galat hai.")
                elif len(n1) < 4:
                    st.error("Naya password kam se kam 4 akshar ka rakhein.")
                elif n1 != n2:
                    st.error("Naye dono password ek jaise nahi hain.")
                else:
                    pw_set(n1)
                    st.success("Password badal gaya. Agli baar naya password daalein.")
            except Exception as e:
                st.error(f"Password nahi badla: {e}")
    st.caption("Password bhool jaayein to Streamlit Secrets mein MASTER_PASSWORD = \"koi password\" daalkar usse khol sakte hain, phir yahan naya password rakh dein.")
    st.divider()
    if st.button("🚪 Logout", use_container_width=True):
        st.session_state["auth"] = False
        st.rerun()

if page == "🧾 Bill":
    bill_page()

if page == "⚙️ Tally":
    tally_page()

if page == "Naya LR":
    if st.session_state.get("edit_lr"):
        st.info(f"✏️ Edit mode: LR {st.session_state['edit_lr']} - badlav karke PDF download karein, LR apne aap update ho jaayega.")
    _g = st.session_state.get("audio_gen", 0)
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key=f"mic_{_g}")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key=f"upl_{_g}")
    st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    st.button("🤖 Form bharein", type="primary", use_container_width=True, on_click=do_fill)
    if "msg" in st.session_state:
        kind, txt = st.session_state.pop("msg")
        getattr(st, kind)(txt)

    st.subheader("LR Form")
    plist = parties()
    c1, c2 = st.columns(2)
    c1.text_input("LR No.", key="f_lr_no")
    c2.date_input("Date", key="f_date")
    _no = _norm_no(st.session_state["f_lr_no"])
    if _no and _no in lr_numbers() and _norm_no(st.session_state.get("edit_lr")) != _no:
        st.warning(f"⚠️ LR {st.session_state['f_lr_no'].strip()} pehle se ban chuki hai! Naya LR number daalein, "
                   "ya purani LR badalni ho to 'Saved LR' se Edit karein.")
    for who, gk in (("consignor", "f_cnor_gst"), ("consignee", "f_cnee_gst")):
        n1, n2 = st.columns([2, 1])
        n1.text_input(who.capitalize(), key="f_" + who, on_change=_party_gst_cb, args=(who,))
        n2.text_input(f"{who.capitalize()} GSTIN", key=gk, on_change=_gst_upper_cb, args=(gk,),
                      placeholder="ek baar daalne par yaad rahega")
        g = str(st.session_state.get(gk, "")).strip()
        if g and not GSTIN_RE.match(g):
            n2.caption("⚠️ GSTIN sahi nahi lag raha (15 akshar, jaise 22AAACJ7097D1ZQ)")
    c1, c2 = st.columns(2)
    c1.text_input("From", key="f_frm"); c2.text_input("To", key="f_to")
    st.text_input("Truck No.", key="f_truck")
    st.markdown("**Items** (Packages · Method of Packing · Description · Weight sirf pehli line mein)")
    _wtext, _wunit = parse_wt(st.session_state["f_weight"])
    for i in range(int(st.session_state["n_items"])):
        a, b, c, w1, w2 = st.columns([1, 1.6, 3, 1.5, 1.1])
        hide = "visible" if i == 0 else "collapsed"
        a.text_input("Packages", key=f"f_ipk_{i}", label_visibility=hide, placeholder="Pkgs")
        b.text_input("Method of Packing", key=f"f_ipack_{i}", label_visibility=hide, placeholder="Packing")
        c.text_input("Description (said to contain)", key=f"f_idesc_{i}", label_visibility=hide, placeholder="Description")
        if i == 0:   # Actual / Charged weight sirf pehle item ke saath; 2nd, 3rd item mein khaali
            w1.text_input("Weight Actual", key="f_weight", placeholder="2 MT / 500 KG / Fixed",
                          help="Unit saath mein likhein: 2 MT, 500 KG ya Fixed. Sirf number likha to KG maana jaayega.")
            w2.text_input("Weight Charged", value=wtxt({"weight": _wtext, "wunit": _wunit}, "cweight"), disabled=True,
                          help="Apne aap bharta hai: MT, KG ya FIXED")
    i1, i2 = st.columns(2)
    i1.button("➕ Item jodein", use_container_width=True, on_click=add_item, disabled=st.session_state["n_items"] >= MAXI)
    i2.button("➖ Aakhri item hatayein", use_container_width=True, on_click=del_item, disabled=st.session_state["n_items"] <= 1)
    c1, c2, c3 = st.columns(3)
    c1.selectbox("Freight", ["TBB", "To Pay", "Paid"], key="f_ftype")
    c2.text_input("Freight Rs.", key="f_freight"); c3.text_input("Advance Rs.", key="f_advance")
    c1, c2 = st.columns(2)
    c1.text_input("Value", key="f_value")
    c2.text_input("Invoice Number (ek se zyada ho to comma se alag karein)", key="f_invoice")
    tot = num(st.session_state["f_freight"])
    st.write(f"**Total: Rs {tot:g}  |  Balance: Rs {tot - num(st.session_state['f_advance']):g}**")

    st.checkbox("✍️ Digital signature lagayein", value=True, key="f_sign")
    d = {k: st.session_state["f_" + k] for k in KEYS}
    d["items"] = get_items(st.session_state)
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["sign"] = st.session_state["f_sign"]
    d["weight"], d["wunit"] = parse_wt(st.session_state["f_weight"])
    d["cweight"] = ""; d["cunit"] = d["wunit"]
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"])
    d["consignor_gst"] = str(st.session_state["f_cnor_gst"]).strip().upper()
    d["consignee_gst"] = str(st.session_state["f_cnee_gst"]).strip().upper()
    b1, b2, b3 = st.columns(3)
    editing = st.session_state.get("edit_lr")
    b1.button("💾 Update LR" if editing else "💾 Save LR", use_container_width=True, on_click=save_current, args=(d,))
    pdf = make_pdf(d)
    fname = pdf_name(d)
    wa_to = cfg("WA_TO", "918085848888")
    if wa_ready() and wa_number(wa_to):
        st.checkbox(f"📲 PDF download karte hi WhatsApp par {wa_number(wa_to)} ko bhejein", value=True, key="f_wa")
    send = wa_ready() and wa_number(wa_to) and st.session_state.get("f_wa", True)
    if send:
        summary = f"{d['lr_no']} | {d['frm']} se {d['to']} | {d['consignor']}"[:200]
        caption = f"LR No: {d['lr_no']}\n{d['frm']} to {d['to']}\nConsignor: {d['consignor']}\nConsignee: {d['consignee']}\nTruck: {d['truck']}\nGoods: {d['packages']} {d['packing']} {d['descr']}"
        b2.download_button("📄 PDF + WhatsApp", pdf, file_name=fname, mime="application/pdf", use_container_width=True,
                           on_click=dl_cb, args=(d, pdf, fname, wa_to, caption, summary))
    else:
        b2.download_button("📄 PDF", pdf, file_name=fname, mime="application/pdf", use_container_width=True, on_click=dl_cb, args=(d,))
        if not wa_ready():
            st.caption("WhatsApp par apne aap bhejne ke liye secrets mein WA_TOKEN aur WA_PHONE_ID daalein.")
    try:
        b3.download_button("🔳 QR (PNG)", qr_png(lr_qr_payload(d)), file_name=f"{d['lr_no']}_QR.png", mime="image/png", use_container_width=True)
    except Exception as e:
        b3.caption(f"QR nahi bana: {e}")
    print_button(pdf, "🖨️ LR Print karein", "plr")
    if _norm_no(d.get("lr_no")) not in lr_numbers():
        st.caption("Dhyan dein: Print karne se LR save nahi hota. Save ke liye '💾 Save LR' dabayein ya PDF download karein.")
    if "msg2" in st.session_state:
        kind, txt = st.session_state.pop("msg2")
        getattr(st, kind)(txt)
    st.button("🧾 Is LR ka Bill banayein", use_container_width=True, on_click=bill_from_form_cb, args=(d,))
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)

if page == "Saved LR":
    st.caption("Storage: " + storage_mode())
    try:
        rows = lr_all()
    except Exception as e:
        rows = []
        st.error(f"Saved LR nahi mil paye: {e}")
    if not rows:
        st.info("Abhi koi LR save nahi hua. PDF download karte hi LR apne aap save ho jaata hai.")
    else:
        q = st.text_input("🔎 Khojein (LR number, party, truck, city...)", key="lr_q").strip().lower()
        def _line(r):
            return " ".join(str(r.get(k, "")) for k in ("lr_no", "consignor", "consignee", "frm", "to", "truck", "invoice")).lower()
        shown = [r for r in rows if q in _line(r)] if q else rows
        def _dd(x):
            try:
                return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
            except ValueError:
                return str(x)
        df = pd.DataFrame([{"LR No": r["lr_no"], "Date": _dd(r["date"]), "Consignor": r["consignor"], "Consignee": r["consignee"],
                            "From": r["frm"], "To": r["to"], "Truck": r["truck"], "Weight": wtxt(r), "Freight": r["freight"],
                            "Advance": r["advance"], "Invoice": r["invoice"],
                            "Bill No": (r.get("bill") or {}).get("inv_no", "")} for r in shown])
        st.dataframe(df, use_container_width=True, hide_index=True)
        if shown:
            idx = st.selectbox("Edit karne ke liye LR chunein", range(len(shown)), key="lr_pick",
                               format_func=lambda i: f"{shown[i]['lr_no']} | {_dd(shown[i]['date'])} | {shown[i]['consignee']}")
            e1, e2 = st.columns(2)
            e1.button("✏️ Ye LR edit karein / PDF dobara banayein", type="primary", use_container_width=True,
                      on_click=edit_lr_cb, args=(shown[idx],))
            e2.button("🧾 Bill dekhein" if shown[idx].get("bill") else "🧾 Is LR ka Bill banayein", use_container_width=True,
                      on_click=open_bill_cb, args=(shown[idx]["lr_no"],))
            p1, p2 = st.columns(2)
            with p1:
                try:
                    print_button(make_pdf(shown[idx]), f"🖨️ LR {shown[idx]['lr_no']} Print", "slr")
                except Exception as e:
                    st.caption(f"LR print nahi bana: {e}")
            with p2:
                if shown[idx].get("bill"):
                    try:
                        print_button(make_bill_pdf(shown[idx], shown[idx]["bill"]), f"🖨️ Bill {shown[idx]['bill'].get('inv_no', '')} Print", "sbill")
                    except Exception as e:
                        st.caption(f"Bill print nahi bana: {e}")
        else:
            st.warning("Koi LR nahi mila.")
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode("utf-8-sig"), "lr_list.csv", "text/csv")

if page == "Company Details":
    st.caption("Ye details LR ke PDF mein upar chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam", ""), ("TAGLINE", "Tagline (naam ke neeche wali line)", "FLEET OWNER, TRANSPORT CONTRACTORS & COMMISSION AGENT"),
              ("COMPANY_ADDRESS", "Poora address", ""), ("GSTIN", "GSTIN", ""),
              ("MOBILES", "Mobile numbers (comma se alag, max 3)", ""), ("EMAIL", "Email", ""),
              ("JURISDICTION", "Jurisdiction (jaise Raipur)", ""),
              ("APP_URL", "App ka online link (QR scan par LR isi se khulega, jaise https://xxxx.streamlit.app)", ""), ("LR_PREFIX", "LR number ka prefix (jaise JB)", "LR"),
              ("WA_TO", "WhatsApp number jis par LR PDF jaana hai (country code ke saath)", "918085848888"),
              ("BILL_PREFIX", "Bill number ka prefix (jaise JBC26-27/)", "INV/"),
              ("BILL_START", "Pehla bill number (is software se banne wala, jaise 286)", "1"),
              ("UPI_ID", "UPI ID - bill par 'Scan & Pay' QR ke liye (jaise name@okhdfcbank, khaali = QR nahi)", "")]
    with st.form("company"):
        vals = {k: st.text_input(lab, value=cfg(k, dflt), key="cfg_" + k) for k, lab, dflt in FIELDS}
        logo = st.file_uploader("Logo (png/jpg) - LR ke upar-baayen kone mein lagega", type=["png", "jpg", "jpeg"])
        sign_up = st.file_uploader("Digital signature (png/jpg) - LR ke neeche Signature of Booking Official par lagega", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("💾 Save Company Details", use_container_width=True):
            with db() as c:
                for k, v in vals.items():
                    c.execute("insert or replace into settings values(?,?)", (k, v.strip()))
            try:
                if logo is not None:
                    open(LOGO, "wb").write(prep_png(logo.getvalue(), max_w=420))
                if sign_up is not None:
                    open(SIGN, "wb").write(prep_png(sign_up.getvalue(), ink=(20, 50, 200), max_w=700))
            except Exception as e:
                st.error(f"Image process nahi hui: {e}")
            st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
    cc1, cc2 = st.columns(2)
    if os.path.exists(LOGO):
        cc1.image(LOGO, width=90, caption="Current logo")
    if os.path.exists(SIGN):
        cc2.image(SIGN, width=140, caption="Current signature")
