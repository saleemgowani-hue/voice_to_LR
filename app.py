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

# ---------- login (optional) ----------
if S.get("APP_PASSWORD"):
    if st.session_state.get("ok") is not True:
        pw = st.text_input("Password", type="password")
        if st.button("Login"):
            st.session_state.ok = (pw == S["APP_PASSWORD"])
            st.rerun()
        st.stop()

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
    for col in ("rate", "stch", "gench", "value"):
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
packages (number), packing (e.g. wooden box, bori, drum), descr (goods), weight (actual weight, kg number; convert tons to kg), cweight (charged weight, kg number; convert tons to kg), stch (St. charges / statistical charges, rupees number), gench (Gen. charges / general charges, rupees number),
ftype (one of TBB, To Pay, Paid, or ""), freight (rupees number), advance (rupees number), rate (rupees per MT number), value (declared goods value rupees number).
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
KEYS = ["lr_no", "consignor", "consignee", "frm", "to", "truck", "packages",
        "packing", "descr", "weight", "cweight", "freight", "advance", "rate", "stch", "gench", "value"]
def init():
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("f_ftype", "TBB")
    st.session_state.setdefault("f_date", dt.date.today())
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()
init()

LABEL = {"lr_no": "LR No.", "consignor": "Consignor", "consignee": "Consignee", "frm": "From", "to": "To",
         "truck": "Truck No.", "packages": "Packages", "packing": "Packing", "descr": "Description",
         "weight": "Weight Actual", "cweight": "Weight Charged", "freight": "Freight Rs.", "advance": "Advance",
         "rate": "Rate/MT", "stch": "St. Charges", "gench": "Gen. Charges", "value": "Value"}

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

# ---------- PDF (pink LR, original format) ----------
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
K = 0.726
PW, PH = 1159 * K, 1020 * K
PINK = (0.97, 0.78, 0.95); RED = (0.70, 0.10, 0.18); INK = (0.04, 0.10, 0.55)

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

    c.setFillColorRGB(*PINK); c.rect(0, 0, PW, PH, fill=1, stroke=0)
    # header
    T(16, 81, "GSTIN -: " + GSTIN, 9, "Helvetica-Bold")
    T(570, 80, f"All Subject to {JURIS} Jurisdiction", 8, "Helvetica-Bold", al="c")
    L(455, 84, 685, 84, 0.6)
    for i, m in enumerate(MOBILES[:3]):
        T(1095, 72 + i * 20, ("Mob.: " if i == 0 else "") + m, 9, "Helvetica-Bold", al="r")
    if os.path.exists(LOGO):
        c.drawImage(ImageReader(LOGO), X(48), Y(232), 95 * K, 115 * K, preserveAspectRatio=True, mask="auto")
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
    L(718, 585, 718, 636); L(938, 557, 938, 880); L(1083, 585, 1083, 880)
    L(3, 636, 812, 636); L(625, 585, 812, 585); L(938, 585, 1122, 585)
    T(50, 612, "Packages", 8.5, "Helvetica-Bold", al="c"); T(149, 604, "Method", 8.5, "Helvetica-Bold", al="c"); T(149, 620, "of Packing", 8.5, "Helvetica-Bold", al="c")
    T(412, 598, "DESCRIPTION (said to contain)", 9.5, "Helvetica-Bold", al="c")
    T(718, 574, "WEIGHT", 9, "Helvetica-Bold", al="c"); T(671, 607, "Actual", 8.5, al="c"); T(765, 607, "Charged", 8.5, al="c")
    T(875, 578, "RATE", 9, "Helvetica-Bold", al="c"); T(875, 596, "per MT", 9, "Helvetica-Bold", al="c")
    T(1030, 575, "Freight to Pay/TBB/Paid", 7, al="c"); T(1010, 601, "Rs.", 8.5, al="c"); T(1102, 601, "P.", 8.5, al="c")
    freight, st, gen, adv = num(d["freight"]), num(d["stch"]), num(d["gench"]), num(d["advance"])
    total = freight + st + gen
    rows = [(612, 657, "Freight", d["freight"] or d["ftype"]), (657, 702, "St. Charges", d["stch"]),
            (702, 747, "Gen. Charges", d["gench"]), (747, 793, "TOTAL", f"{total:g}" if total else ""),
            (793, 838, "Advance", d["advance"]), (838, 880, "BALANCE", f"{total - adv:g}" if (total or adv) else "")]
    for y1, y2, lab, val in rows:
        L(812, y2, 1122, y2) if y2 < 880 else None
        T(820, y1 + 24, lab, 9)
        T(1076, y1 + 24, val, 11, "Helvetica-Bold", INK, "r", maxw=130)
    if d["freight"] and d["ftype"] != "TBB":
        T(944, 636, d["ftype"], 8, "Helvetica-Bold", INK)
    # body values
    T(50, 760, d["packages"], 13, "Helvetica-Bold", INK, "c")
    y = 752
    for ln in simpleSplit(d["packing"], "Helvetica-Bold", 11, 88 * K):
        T(104, y, ln, 11, "Helvetica-Bold", INK); y += 20
    y = 705
    for ln in simpleSplit(d["descr"], "Helvetica-Bold", 13, 400 * K):
        T(212, y, ln, 13, "Helvetica-Bold", INK); y += 24
    T(671, 705, (d["weight"] + (" kg" if d["weight"] else "")) or ("TBB" if d["ftype"] == "TBB" and not d["freight"] else ""), 12, "Helvetica-Bold", INK, "c")
    T(765, 705, (d["cweight"] + (" kg" if d["cweight"] else "")), 12, "Helvetica-Bold", INK, "c")
    if d["rate"]:
        T(875, 609, d["rate"], 9, "Helvetica-Bold", INK, "c")
    # footer
    T(5, 960, "Value", 9.5); L(42, 963, 330, 963, 0.5, [1, 2])
    T(48, 957, d["value"], 12, "Helvetica-Bold", INK, maxw=270)
    T(640, 925, "Signature of Booking Official ...............................................", 9.5)
    T(5, 1000, "Goods accepted for carriage on the terms and conditions printed overleaf .", 8.5)
    c.save()
    return buf.getvalue()
'''
exec(compile(_PDF_SRC, 'pdf_code', 'exec'), globals())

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
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")

def reset_form():
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "TBB"
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None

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
    c1, c2 = st.columns(2)
    c1.text_input("Packages", key="f_packages"); c2.text_input("Method of Packing", key="f_packing")
    st.text_input("Description (said to contain)", key="f_descr")
    c1, c2 = st.columns(2)
    c1.text_input("Weight Actual (kg)", key="f_weight"); c2.text_input("Weight Charged (kg)", key="f_cweight")
    c1, c2, c3 = st.columns(3)
    c1.selectbox("Freight", ["TBB", "To Pay", "Paid"], key="f_ftype")
    c2.text_input("Freight Rs.", key="f_freight"); c3.text_input("Advance Rs.", key="f_advance")
    c1, c2, c3 = st.columns(3)
    c1.text_input("Rate per MT", key="f_rate"); c2.text_input("St. Charges", key="f_stch"); c3.text_input("Gen. Charges", key="f_gench")
    st.text_input("Value (declared)", key="f_value")
    tot = num(st.session_state["f_freight"]) + num(st.session_state["f_stch"]) + num(st.session_state["f_gench"])
    st.write(f"**Total: Rs {tot:g}  |  Balance: Rs {tot - num(st.session_state['f_advance']):g}**")

    d = {k: st.session_state["f_" + k] for k in KEYS}
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"])
    b1, b2 = st.columns(2)
    if b1.button("💾 Save LR", use_container_width=True):
        if not d["consignor"] or not d["consignee"]:
            st.error("Consignor aur Consignee zaroori hain.")
        else:
            with db() as c:
                for p in (d["consignor"], d["consignee"]):
                    c.execute("insert or ignore into parties values(?)", (p,))
                cols = ["lr_no", "date", "consignor", "consignee", "frm", "to", "truck", "packages", "packing", "descr",
                        "weight", "cweight", "ftype", "freight", "advance", "rate", "stch", "gench", "value"]
                c.execute(f"insert into lr({','.join(x if x != 'to' else 'to_' for x in cols)},created) values({','.join('?' * (len(cols) + 1))})",
                          [d[x] for x in cols] + [dt.datetime.now().isoformat(timespec="seconds")])
            st.success(f"LR {d['lr_no']} save ho gaya.")
    b2.download_button("📄 PDF", make_pdf(d), file_name=f"{d['lr_no']}.pdf", mime="application/pdf", use_container_width=True)
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)

with tab2:
    with db() as c:
        df = pd.read_sql("select * from lr order by id desc", c)
    if df.empty:
        st.info("Abhi koi LR save nahi hua.")
    else:
        st.dataframe(df.drop(columns=["id"]), use_container_width=True, hide_index=True)
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode(), "lr_list.csv", "text/csv")

with tab3:
    st.caption("Ye details LR ke PDF mein upar chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam", ""), ("TAGLINE", "Tagline (naam ke neeche wali line)", "FLEET OWNER, TRANSPORT CONTRACTORS & COMMISSION AGENT"),
              ("COMPANY_ADDRESS", "Poora address", ""), ("GSTIN", "GSTIN", ""),
              ("MOBILES", "Mobile numbers (comma se alag, max 3)", ""), ("EMAIL", "Email", ""),
              ("JURISDICTION", "Jurisdiction (jaise Raipur)", ""), ("LR_PREFIX", "LR number ka prefix (jaise JB)", "LR")]
    with st.form("company"):
        vals = {k: st.text_input(lab, value=cfg(k, dflt), key="cfg_" + k) for k, lab, dflt in FIELDS}
        logo = st.file_uploader("Logo (png/jpg) - LR ke upar-baayen kone mein lagega", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("💾 Save Company Details", use_container_width=True):
            with db() as c:
                for k, v in vals.items():
                    c.execute("insert or replace into settings values(?,?)", (k, v.strip()))
            if logo is not None:
                open(LOGO, "wb").write(logo.getvalue())
            st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
    if os.path.exists(LOGO):
        st.image(LOGO, width=90, caption="Current logo")
