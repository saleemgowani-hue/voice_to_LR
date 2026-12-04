"""SN Voice LR - bolkar Transport LR (Bilty) bharein.
Mic -> Whisper (Hindi) -> Claude (fields) -> editable form -> SQLite -> PDF."""
import io, json, re, sqlite3, difflib, datetime as dt
import pandas as pd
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
    for col in ("rate", "stch", "gench", "value", "invoice", "items"):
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

def next_lr_no():
    with db() as c:
        n = c.execute("select count(*) from lr").fetchone()[0]
    return f"{cfg('LR_PREFIX', 'LR')}{1001 + n}"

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
items (LIST, one entry per different goods/item mentioned; each entry is an object with: packages (number), packing (e.g. wooden box, bori, drum), descr (goods name); example: "2 wooden box copper rod aur 5 bori chawal" gives two entries), weight (actual weight, kg number; convert tons to kg), cweight (charged weight, kg number; convert tons to kg), stch (St. charges / statistical charges, rupees number), gench (Gen. charges / general charges, rupees number),
ftype (one of TBB, To Pay, Paid, or ""), freight (rupees number), advance (rupees number), rate (rupees per MT number), value (declared value of goods as said, text, e.g. "As per challan" or an amount), invoice (INVOICE NUMBER(S) / bill number as text, exactly as said, e.g. INV-2456; several invoices separated by comma).
If only one weight is said, put it in weight and leave cweight empty. Write names in English letters. Text: """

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

# ---------- form state ----------
MAXI = 8   # ek LR mein max item lines
KEYS = ["lr_no", "consignor", "consignee", "frm", "to", "truck",
        "weight", "cweight", "freight", "advance", "rate", "stch", "gench", "value", "invoice"]
def init():
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("n_items", 1)
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state.setdefault(f"f_{p}_{i}", "")
    st.session_state.setdefault("f_ftype", "TBB")
    st.session_state.setdefault("f_date", dt.date.today())
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()
init()

LABEL = {"lr_no": "LR No.", "consignor": "Consignor", "consignee": "Consignee", "frm": "From", "to": "To",
         "truck": "Truck No.",
         "weight": "Weight Actual", "cweight": "Weight Charged", "freight": "Freight Rs.", "advance": "Advance",
         "rate": "Rate/MT", "stch": "St. Charges", "gench": "Gen. Charges", "value": "Value", "invoice": "Invoice No."}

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
    if d.get("ftype") in ("TBB", "To Pay", "Paid"):
        st.session_state["f_ftype"] = d["ftype"]
        filled.append("Freight type")
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass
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
            ("Wt", (d["weight"] + " kg") if d["weight"] else ""), ("Freight", (d["ftype"] + " " + d["freight"]).strip()),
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
    head = "\x1f".join(_clean(d.get(k, "")) for k in _F) + "\x1f" + ("1" if d.get("sign", True) else "0")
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
    """PDF ki file ka naam = consignee ka naam + LR ki date (consignee khali ho to LR number)."""
    import unicodedata
    n = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(d.get("consignee") or ""))
    n = re.sub(r"\s+", " ", n).strip(" .")[:60]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (n or str(d.get("lr_no") or "LR"), ds) if x) + ".pdf"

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
    T(125, 462, d["consignor"], 13, "Helvetica-Bold", INK, maxw=620)
    T(125, 528, d["consignee"], 13, "Helvetica-Bold", INK, maxw=620)
    # truck / from / to
    for y1, y2, lab, val in [(415, 460, "Truck No. :", d["truck"]), (460, 505, "From", d["frm"]), (505, 543, "To :", d["to"])]:
        R(765, y1, 1108, y2)
        T(775, y2 - 17, lab, 9.5, "Helvetica-Bold")
        T(865, y2 - 17, val, 13, "Helvetica-Bold", INK, maxw=235)
    # table
    R(3, 557, 1122, 880)
    for x in (98, 200, 625, 812):
        L(x, 557, x, 880)
    L(718, 585, 718, 828); L(625, 828, 812, 828); L(938, 557, 938, 880); L(1083, 585, 1083, 880)
    L(3, 636, 812, 636); L(625, 585, 812, 585); L(938, 585, 1122, 585)
    T(50, 612, "Packages", 8.5, "Helvetica-Bold", al="c"); T(149, 604, "Method", 8.5, "Helvetica-Bold", al="c"); T(149, 620, "of Packing", 8.5, "Helvetica-Bold", al="c")
    T(412, 598, "DESCRIPTION (said to contain)", 9.5, "Helvetica-Bold", al="c")
    T(718, 574, "WEIGHT", 9, "Helvetica-Bold", al="c"); T(671, 607, "Actual", 8.5, al="c"); T(765, 607, "Charged", 8.5, al="c")
    T(875, 578, "RATE", 9, "Helvetica-Bold", al="c"); T(875, 596, "per MT", 9, "Helvetica-Bold", al="c")
    T(1030, 575, "Freight to Pay/TBB/Paid", 7, al="c"); T(1010, 601, "Rs.", 8.5, al="c"); T(1102, 601, "P.", 8.5, al="c")
    freight, st, gen, adv = num(d["freight"]), num(d["stch"]), num(d["gench"]), num(d["advance"])
    total = freight + st + gen
    rows = [(612, 657, "Freight", d["freight"]), (657, 702, "St. Charges", d["stch"]),
            (702, 747, "Gen. Charges", d["gench"]), (747, 793, "TOTAL", f"{total:g}" if total else ""),
            (793, 838, "Advance", d["advance"]), (838, 880, "BALANCE", f"{total - adv:g}" if (total or adv) else "")]
    for y1, y2, lab, val in rows:
        L(812, y2, 1122, y2) if y2 < 880 else None
        T(820, y1 + 24, lab, 9)
        T(1076, y1 + 24, val, 11, "Helvetica-Bold", INK, "r", maxw=130)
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
    T(671, 668, (d["weight"] + " kg") if d["weight"] else "", 12, "Helvetica-Bold", INK, "c", maxw=86)
    T(765, 668, (d["cweight"] + (" kg" if d["cweight"] else "")), 12, "Helvetica-Bold", INK, "c", maxw=86)
    T(718, 866, d["ftype"], 25, "Helvetica-Bold", INK, "c", maxw=170)   # TBB / To Pay / Paid: Weight ke dono column ke beech, sabse niche
    if d["rate"]:
        T(875, 609, d["rate"], 9, "Helvetica-Bold", INK, "c")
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
    up, mic = ss.get("upl"), ss.get("mic")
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

def reset_form():
    st.session_state["n_items"] = 1
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{i}"] = ""
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "TBB"
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None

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

# ---------- UI ----------
st.title("🚚 Bolkar LR Bharein")
st.caption(cfg("COMPANY_NAME"))
tab1, tab2, tab3 = st.tabs(["Naya LR", "Saved LR", "Company Details"])

with tab1:
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key="mic")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key="upl")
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
    st.text_input("Consignor", key="f_consignor")
    st.text_input("Consignee", key="f_consignee")
    c1, c2 = st.columns(2)
    c1.text_input("From", key="f_frm"); c2.text_input("To", key="f_to")
    st.text_input("Truck No.", key="f_truck")
    st.markdown("**Items** (Packages · Method of Packing · Description)")
    for i in range(int(st.session_state["n_items"])):
        a, b, c = st.columns([1, 2, 4])
        hide = "visible" if i == 0 else "collapsed"
        a.text_input("Packages", key=f"f_ipk_{i}", label_visibility=hide, placeholder="Pkgs")
        b.text_input("Method of Packing", key=f"f_ipack_{i}", label_visibility=hide, placeholder="Packing")
        c.text_input("Description (said to contain)", key=f"f_idesc_{i}", label_visibility=hide, placeholder="Description")
    i1, i2 = st.columns(2)
    i1.button("➕ Item jodein", use_container_width=True, on_click=add_item, disabled=st.session_state["n_items"] >= MAXI)
    i2.button("➖ Aakhri item hatayein", use_container_width=True, on_click=del_item, disabled=st.session_state["n_items"] <= 1)
    c1, c2 = st.columns(2)
    c1.text_input("Weight Actual (kg)", key="f_weight"); c2.text_input("Weight Charged (kg)", key="f_cweight")
    c1, c2, c3 = st.columns(3)
    c1.selectbox("Freight", ["TBB", "To Pay", "Paid"], key="f_ftype")
    c2.text_input("Freight Rs.", key="f_freight"); c3.text_input("Advance Rs.", key="f_advance")
    c1, c2, c3 = st.columns(3)
    c1.text_input("Rate per MT", key="f_rate"); c2.text_input("St. Charges", key="f_stch"); c3.text_input("Gen. Charges", key="f_gench")
    c1, c2 = st.columns(2)
    c1.text_input("Value", key="f_value")
    c2.text_input("Invoice Number (ek se zyada ho to comma se alag karein)", key="f_invoice")
    tot = num(st.session_state["f_freight"]) + num(st.session_state["f_stch"]) + num(st.session_state["f_gench"])
    st.write(f"**Total: Rs {tot:g}  |  Balance: Rs {tot - num(st.session_state['f_advance']):g}**")

    st.checkbox("✍️ Digital signature lagayein", value=True, key="f_sign")
    d = {k: st.session_state["f_" + k] for k in KEYS}
    d["items"] = get_items(st.session_state)
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["sign"] = st.session_state["f_sign"]
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"])
    b1, b2, b3 = st.columns(3)
    if b1.button("💾 Save LR", use_container_width=True):
        if not d["consignor"] or not d["consignee"]:
            st.error("Consignor aur Consignee zaroori hain.")
        else:
            with db() as c:
                for p in (d["consignor"], d["consignee"]):
                    c.execute("insert or ignore into parties values(?)", (p,))
                cols = ["lr_no", "date", "consignor", "consignee", "frm", "to", "truck", "packages", "packing", "descr",
                        "weight", "cweight", "ftype", "freight", "advance", "rate", "stch", "gench", "value", "invoice"]
                c.execute(f"insert into lr({','.join(x if x != 'to' else 'to_' for x in cols)},items,created) values({','.join('?' * (len(cols) + 2))})",
                          [d[x] for x in cols] + [json.dumps(d["items"], ensure_ascii=False), dt.datetime.now().isoformat(timespec="seconds")])
            st.success(f"LR {d['lr_no']} save ho gaya.")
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
                           on_click=wa_after_download, args=(pdf, fname, wa_to, caption, summary))
    else:
        b2.download_button("📄 PDF", pdf, file_name=fname, mime="application/pdf", use_container_width=True)
        if not wa_ready():
            st.caption("WhatsApp par apne aap bhejne ke liye secrets mein WA_TOKEN aur WA_PHONE_ID daalein.")
    try:
        b3.download_button("🔳 QR (PNG)", qr_png(lr_qr_payload(d)), file_name=f"{d['lr_no']}_QR.png", mime="image/png", use_container_width=True)
    except Exception as e:
        b3.caption(f"QR nahi bana: {e}")
    if "msg2" in st.session_state:
        kind, txt = st.session_state.pop("msg2")
        getattr(st, kind)(txt)
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)

with tab2:
    with db() as c:
        df = pd.read_sql("select * from lr order by id desc", c)
    if df.empty:
        st.info("Abhi koi LR save nahi hua.")
    else:
        st.dataframe(df.drop(columns=["id", "items"], errors="ignore"), use_container_width=True, hide_index=True)
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode(), "lr_list.csv", "text/csv")

with tab3:
    st.caption("Ye details LR ke PDF mein upar chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam", ""), ("TAGLINE", "Tagline (naam ke neeche wali line)", "FLEET OWNER, TRANSPORT CONTRACTORS & COMMISSION AGENT"),
              ("COMPANY_ADDRESS", "Poora address", ""), ("GSTIN", "GSTIN", ""),
              ("MOBILES", "Mobile numbers (comma se alag, max 3)", ""), ("EMAIL", "Email", ""),
              ("JURISDICTION", "Jurisdiction (jaise Raipur)", ""),
              ("APP_URL", "App ka online link (QR scan par LR isi se khulega, jaise https://xxxx.streamlit.app)", ""), ("LR_PREFIX", "LR number ka prefix (jaise JB)", "LR"),
              ("WA_TO", "WhatsApp number jis par LR PDF jaana hai (country code ke saath)", "918085848888")]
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
