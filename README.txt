SN VOICE LR  -  Bolkar Transport LR (Bilty) Bharein
SN Softech Solutions

LAPTOP PAR CHALANE KE STEPS (Windows)
1. Python 3.10+ install karein (python.org) - "Add Python to PATH" zaroor tick karein.
2. Is ZIP ko extract karein.
3. run.bat par double-click karein.
   - Pehli baar internet chahiye (libraries install hongi, 2-5 minute).
   - Notepad khulega: .streamlit\secrets.toml mein GEMINI_API_KEY daalein, save karein.
4. Browser mein http://localhost:8501 khulega.

PHONE SE CHALANE KE LIYE (same WiFi)
- Laptop ka IP dekhein (cmd mein: ipconfig), phir phone Chrome mein  http://LAPTOP-IP:8501
- Dhyan: plain http par phone ka mic block ho sakta hai. Phone mic ke liye
  online (HTTPS) Streamlit Cloud version ya type karne wala box use karein.
- Windows Firewall puchhe to "Allow" karein.

KYA KAM KARTA HAI
- Mic/type -> AI se fields -> edit -> Save LR -> pink LR PDF (original format) -> saved list (CSV).
- Data lr.db file mein laptop par save hota hai. Backup ke liye is file ko copy karein.

INTERNET KAB CHAHIYE
- Setup ke waqt aur voice/AI (Gemini) ke liye. LR form, save, PDF aur list internet ke bina chalte hain,
  par bina internet ke "Form bharein" (AI) kaam nahi karega, form haath se bharna hoga.

STREAMLIT CLOUD PAR LE JANE KE LIYE
- app.py, requirements.txt GitHub par daalein, secrets Streamlit Cloud ke Settings > Secrets mein paste karein.
- Online par SQLite permanent nahi rehta, database Supabase/Postgres par shift karna hoga.

LR KE UPAR KI DETAILS / LOGO
- .streamlit\secrets.toml mein COMPANY_NAME, GSTIN, MOBILES, EMAIL, JURISDICTION badlein - ye PDF mein chhapti hain.
- Hanuman ji wala logo lagane ke liye logo.png naam ki file app.py ke saath wale folder mein rakhein.
- PDF ka size A4 landscape se thoda lamba hai; print karte waqt "Fit to page" chunein.

UPDATE KAISE KAREIN
- Purane folder mein sirf app.py aur .streamlit\config.toml badlein.
- lr.db (saved LR + company details), .streamlit\secrets.toml aur logo.png ko mat chhedein.
