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
    c.execute("""create table if not exists lr(id integer primary key autoincrement,
        lr_no text, date text, consignor text, consignee text, frm text, to_ text,
        truck text, packages text, packing text, descr text, weight text, cweight text,
        ftype text, freight text, advance text, created text)""")
    return c

def parties():
    with db() as c:
        return [r[0] for r in c.execute("select name from parties order by name")]

def next_lr_no():
    with db() as c:
        n = c.execute("select count(*) from lr").fetchone()[0]
    return f"{PREFIX}{1001 + n}"

def match_party(name):
    if not name:
        return name
    p = parties()
    low = {x.lower(): x for x in p}
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.75)
    return low[m[0]] if m else name

# ---------- voice + AI ----------
GEM_MODEL = S.get("GEMINI_MODEL", "gemini-2.5-flash")

def _gem():
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def transcribe(audio_bytes):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gem().models.generate_content(model=GEM_MODEL, contents=[
            "Transcribe this Hindi/Hinglish/Marathi transport LR dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type="audio/wav")])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=("voice.wav", audio_bytes), language="hi",
        prompt="Transport LR bilty: from, to, consignor, consignee, packages, wooden box, "
               "weight kg, freight, TBB, To Pay, Paid, truck number, advance")
    return r.text

PROMPT = """Extract transport LR (consignment note) fields from the spoken text (Hindi/Hinglish/Marathi/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no, date (YYYY-MM-DD or ""), consignor, consignee, frm, to, truck (uppercase, no spaces, e.g. MH31AB1234),
packages (number), packing (e.g. wooden box, bori, drum), descr (goods), weight (kg number; convert tons to kg),
ftype (one of TBB, To Pay, Paid, or ""), freight (rupees number), advance (rupees number).
Write names in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gem().models.generate_content(model=GEM_MODEL, contents=PROMPT + text,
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
        "packing", "descr", "weight", "cweight", "freight", "advance"]
def init():
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("f_ftype", "TBB")
    st.session_state.setdefault("f_date", dt.date.today())
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()
init()

def apply(d):
    for k in KEYS:
        v = str(d.get(k, "") or "").strip()
        if k in ("consignor", "consignee"):
            v = match_party(v)
        if v:
            st.session_state["f_" + k] = v
    if d.get("ftype") in ("TBB", "To Pay", "Paid"):
        st.session_state["f_ftype"] = d["ftype"]
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass

def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

# ---------- PDF ----------
def make_pdf(d):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    W, H = landscape(A4)
    c.setFont("Helvetica-Bold", 20); c.drawCentredString(W/2, H-40, COMPANY)
    c.setFont("Helvetica", 9); c.drawCentredString(W/2, H-55, ADDRESS)
    c.setFont("Helvetica-Bold", 12); c.drawCentredString(W/2, H-75, "CONSIGNMENT NOTE")
    c.rect(25, 30, W-50, H-110)
    c.setFont("Helvetica", 11)
    def row(y, a, b, x2=W/2):
        c.drawString(35, y, a); c.drawString(x2+10, y, b)
    row(H-100, f"LR No: {d['lr_no']}", f"Date: {d['date']}")
    row(H-125, f"Consignor: {d['consignor']}", f"Truck No: {d['truck']}")
    row(H-150, f"Consignee: {d['consignee']}", f"From: {d['frm']}")
    row(H-175, "", f"To: {d['to']}")
    c.line(25, H-190, W-25, H-190)
    y = H-210
    c.setFont("Helvetica-Bold", 10)
    for x, t in [(35, "Packages"), (110, "Packing"), (200, "Description"), (450, "Wt Actual"), (530, "Wt Charged"), (620, "Freight")]:
        c.drawString(x, y, t)
    c.setFont("Helvetica", 11); y -= 25
    for x, t in [(35, d["packages"]), (110, d["packing"]), (200, d["descr"]), (450, d["weight"]), (530, d["cweight"]), (620, d["ftype"])]:
        c.drawString(x, y, str(t))
    bal = num(d["freight"]) - num(d["advance"])
    c.drawString(35, 120, f"Freight: Rs {d['freight']}    Advance: Rs {d['advance']}    Balance: Rs {bal:g}")
    c.drawString(W-250, 60, "Booking Official Signature")
    c.save()
    return buf.getvalue()

# ---------- UI ----------
st.title("🚚 Bolkar LR Bharein")
st.caption(COMPANY)
tab1, tab2 = st.tabs(["Naya LR", "Saved LR"])

with tab1:
    audio = st.audio_input("🎤 Mic dabake bolein, phir rok dein")
    text = st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    if st.button("🤖 Form bharein", type="primary", use_container_width=True):
        try:
            if audio is not None and not text.strip():
                with st.spinner("Sun raha hoon..."):
                    st.session_state["spoken"] = text = transcribe(audio.getvalue())
            if not text.strip():
                st.warning("Pehle bolein ya likhein.")
            else:
                with st.spinner("Fields nikal raha hoon..."):
                    apply(extract(text))
                st.success("Form bhar gaya. Neeche check karke theek karein.")
                st.rerun()
        except Exception as e:
            st.error(f"Error: {e}")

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
    st.write(f"**Balance: Rs {num(st.session_state['f_freight']) - num(st.session_state['f_advance']):g}**")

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
                c.execute("""insert into lr(lr_no,date,consignor,consignee,frm,to_,truck,packages,packing,
                    descr,weight,cweight,ftype,freight,advance,created) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (d["lr_no"], d["date"], d["consignor"], d["consignee"], d["frm"], d["to"], d["truck"],
                     d["packages"], d["packing"], d["descr"], d["weight"], d["cweight"], d["ftype"],
                     d["freight"], d["advance"], dt.datetime.now().isoformat(timespec="seconds")))
            st.success(f"LR {d['lr_no']} save ho gaya.")
    b2.download_button("📄 PDF", make_pdf(d), file_name=f"{d['lr_no']}.pdf", mime="application/pdf", use_container_width=True)
    if st.button("➕ Naya LR (form saaf)", use_container_width=True):
        for k in KEYS:
            st.session_state["f_" + k] = ""
        st.session_state["f_ftype"] = "TBB"; st.session_state["spoken"] = ""
        st.rerun()

with tab2:
    with db() as c:
        df = pd.read_sql("select * from lr order by id desc", c)
    if df.empty:
        st.info("Abhi koi LR save nahi hua.")
    else:
        st.dataframe(df.drop(columns=["id"]), use_container_width=True, hide_index=True)
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode(), "lr_list.csv", "text/csv")
